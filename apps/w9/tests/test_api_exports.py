"""The file export endpoints of the API (`/api/w9/exports`) and the free CSV."""

import csv
import io
from datetime import UTC, datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.billing.services import get_balance, spend_credits

from ..models import ExportStatus, W9Export, W9Form
from ..services import exports as svc
from .api_support import auth, delete, get, limit_rule, other_auth, post  # noqa: F401
from .exports_support import build_all, freeze, price, three  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

QUOTE_KEYS = {
    'file_count', 'total_bytes', 'part_count', 'price_per_file', 'cost', 'balance', 'affordable',
    'frozen', 'retention_days', 'part_bytes',
}  # fmt: skip
EXPORT_KEYS = {
    'id', 'status', 'filters', 'file_count', 'skipped_count', 'total_bytes', 'part_count',
    'price_per_file', 'charged_credits', 'refunded_credits', 'parts', 'created_at', 'ready_at',
    'expires_at',
}  # fmt: skip


def create(client, auth, **payload):
    return post(client, '/exports', auth, payload)


def quote(client, auth, **payload):
    return post(client, '/exports/quote', auth, payload)


def added(form: W9Form, year: int, month: int, day: int) -> None:
    W9Form.objects.filter(pk=form.pk).update(created_at=datetime(year, month, day, tzinfo=UTC))


def ready_export(client, auth) -> dict:
    created = create(client, auth).json()
    export = W9Export.objects.get(pk=created['id'])
    build_all(export)
    return get(client, f'/exports/{created["id"]}', auth).json()


class TestQuote:
    def test_what_an_export_would_be(self, client, auth, three):
        response = quote(client, auth)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == QUOTE_KEYS
        assert (body['file_count'], body['price_per_file'], body['cost']) == (3, 3, 9)
        assert body['affordable'] is True and body['frozen'] is False
        assert body['balance'] == 100 and body['retention_days'] == 30

    def test_the_range_selects_by_date_added(self, client, auth, three):
        added(three[0], 2026, 1, 10)
        added(three[1], 2026, 2, 10)
        added(three[2], 2026, 3, 10)

        assert (
            quote(client, auth, date_from='2026-02-01', date_to='2026-02-28').json()['file_count']
            == 1
        )
        assert (
            quote(client, auth, date_range='custom', date_from='2026-02-01').json()['file_count']
            == 2
        )
        assert quote(client, auth, date_range='any').json()['file_count'] == 3

    @pytest.mark.parametrize(
        'payload',
        [
            {'date_range': 'last_year'},
            {'date_range': 'this_year', 'date_from': '2026-01-01'},
            {'date_range': 'any', 'date_to': '2026-01-01'},
            {'date_from': '20260101'},
            {'date_from': '2026-W01-1'},
            {'date_from': '2026-13-01'},
            {'date_from': '2026-02-10', 'date_to': '2026-02-01'},
        ],
    )
    def test_a_range_that_is_not_what_it_says_is_a_400_that_spends_nothing(
        self, client, auth, three, settings, payload
    ):
        limit_rule(settings, 'W9_EXPORT_DIALOG_USER', 1)

        assert quote(client, auth, **payload).status_code == 400
        assert quote(client, auth).status_code == 200  # the budget is whole

    def test_the_quote_is_limited_per_user(self, client, auth, three, settings):
        limit_rule(settings, 'W9_EXPORT_DIALOG_USER', 1)

        assert quote(client, auth).status_code == 200
        limited = quote(client, auth)
        assert limited.status_code == 429 and 'Retry-After' in limited

    def test_a_frozen_account_says_so(self, client, auth, three, freeze):
        body = quote(client, auth).json()

        assert body['frozen'] is True

    def test_unknown_keys_are_a_422(self, client, auth):
        assert quote(client, auth, layout='x').status_code == 422


class TestCreate:
    def test_charges_and_starts_the_build(self, client, auth, three, funded_user):
        response = create(client, auth, expected_cost=9)

        assert response.status_code == 201
        body = response.json()
        assert set(body) == EXPORT_KEYS
        assert body['status'] == 'building' and body['charged_credits'] == 9
        assert (body['file_count'], body['part_count'], body['price_per_file']) == (3, 1, 3)
        assert body['parts'][0]['built'] is False and body['ready_at'] is None
        assert get_balance(funded_user) == 100 - 9

    def test_without_expected_cost_it_costs_whatever_it_is(self, client, auth, three, funded_user):
        assert create(client, auth).status_code == 201
        assert get_balance(funded_user) == 91

    def test_a_cost_that_changed_is_a_409_naming_the_real_total_and_charges_nothing(
        self, client, auth, three, funded_user
    ):
        response = create(client, auth, expected_cost=1)

        assert response.status_code == 409
        detail = response.json()['detail']
        assert 'now 9 credits' in detail and 'expected_cost=9' in detail
        assert get_balance(funded_user) == 100
        assert W9Export.objects.count() == 0

    def test_a_negative_expected_cost_is_a_422(self, client, auth, three):
        assert create(client, auth, expected_cost=-1).status_code == 422

    def test_one_export_at_a_time(self, client, auth, three, funded_user):
        assert create(client, auth).status_code == 201

        again = create(client, auth)

        assert again.status_code == 409
        assert get_balance(funded_user) == 91  # only the first was charged

    def test_nothing_to_export_is_a_400(self, client, auth):
        response = create(client, auth)

        assert response.status_code == 400
        assert response.json() == {'detail': 'No W-9s in this range; use Export CSV for the list.'}

    def test_account_refusals(self, client, auth, three, funded_user, freeze):
        frozen = create(client, auth)
        W9Export.objects.all().delete()

        assert frozen.status_code == 402
        assert get_balance(funded_user) == 100

    def test_too_few_credits_is_a_402(self, client, auth, three, funded_user):
        spend_credits(funded_user, 95, description='x', source='test')

        response = create(client, auth)

        assert response.status_code == 402
        assert W9Export.objects.count() == 0

    def test_no_w9_storage_is_a_503(self, client, auth, three, unconfigured):
        response = create(client, auth)

        assert response.status_code == 503
        assert "aren't set up" in response.json()['detail']

    def test_a_refused_request_spends_none_of_the_files_budget(self, client, auth, three, settings):
        limit_rule(settings, 'W9_EXPORT_FILES_USER', 1)

        assert create(client, auth, date_range='bogus').status_code == 400
        assert create(client, auth, expected_cost=1).status_code == 409
        assert create(client, auth, date_from='2000-01-01', date_to='2000-01-02').status_code == 400
        assert create(client, auth, expected_cost=9).status_code == 201
        limited = create(client, auth)
        assert limited.status_code == 429 and 'Retry-After' in limited

    def test_a_refusal_that_read_the_files_spends_the_dialog_budget(
        self, client, auth, three, settings
    ):
        limit_rule(settings, 'W9_EXPORT_DIALOG_USER', 2)

        assert create(client, auth, expected_cost=1).status_code == 409
        assert create(client, auth, expected_cost=1).status_code == 409
        limited = create(client, auth, expected_cost=9)
        assert limited.status_code == 429 and 'Retry-After' in limited


class TestReadAndDownload:
    def test_a_ready_export_has_its_zip_files(self, client, auth, three, fake_storage):
        export = ready_export(client, auth)

        assert export['status'] == 'ready' and export['skipped_count'] == 0
        assert export['ready_at'] is not None and export['expires_at'] is not None
        (part,) = export['parts']
        assert part['built'] is True and part['number'] == 1 and part['file_count'] == 3
        assert part['filename'].startswith('w9s-') and part['filename'].endswith('.zip')
        assert part['size_bytes'] > 0

    def test_a_part_url_is_presigned_and_has_a_name_and_a_size(
        self, client, auth, three, fake_storage
    ):
        export = ready_export(client, auth)

        response = get(client, f'/exports/{export["id"]}/parts/1/url', auth)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {'url', 'filename', 'size_bytes', 'expires_in'}
        assert body['filename'] == export['parts'][0]['filename']
        assert body['size_bytes'] == export['parts'][0]['size_bytes'] and body['expires_in'] > 0

    def test_part_url_refusals_spend_none_of_the_budget(
        self, client, auth, three, fake_storage, settings
    ):
        export = ready_export(client, auth)
        limit_rule(settings, 'W9_EXPORT_DOWNLOAD_USER', 1)
        path = f'/exports/{export["id"]}/parts'

        assert get(client, f'{path}/9/url', auth).status_code == 404
        assert get(client, f'{path}/0/url', auth).status_code == 404
        assert get(client, f'{path}/1/url', auth).status_code == 200
        assert get(client, f'{path}/1/url', auth).status_code == 429

    def test_an_export_that_is_not_ready_is_a_400_and_a_frozen_account_a_402(
        self, client, auth, three, funded_user
    ):
        building = create(client, auth).json()
        refused = get(client, f'/exports/{building["id"]}/parts/1/url', auth)
        W9Export.objects.filter(pk=building['id']).update(status=ExportStatus.READY)
        from ..models import W9Account

        W9Account.objects.update_or_create(user=funded_user, defaults={'frozen_at': timezone.now()})
        frozen = get(client, f'/exports/{building["id"]}/parts/1/url', auth)

        assert refused.status_code == 400
        assert frozen.status_code == 402

    def test_list_newest_first_with_paging_and_a_fixed_number_of_queries(
        self, client, auth, three, fake_storage
    ):
        first = ready_export(client, auth)
        with CaptureQueriesContext(connection) as small:
            assert get(client, '/exports', auth).json()['count'] == 1
        second = ready_export(client, auth)
        third = ready_export(client, auth)
        with CaptureQueriesContext(connection) as large:
            body = get(client, '/exports', auth).json()

        assert body['count'] == 3
        assert [e['id'] for e in body['results']] == [third['id'], second['id'], first['id']]
        assert len(large) == len(small)
        assert len(get(client, '/exports', auth, limit=2, offset=2).json()['results']) == 1

    def test_delete_removes_the_zip_files_and_a_building_one_is_a_409(
        self, client, auth, three, fake_storage
    ):
        building = create(client, auth).json()
        busy = delete(client, f'/exports/{building["id"]}', auth)
        export = W9Export.objects.get(pk=building['id'])
        build_all(export)
        keys = [part.key for part in export.parts.all()]

        done = delete(client, f'/exports/{building["id"]}', auth)

        assert busy.status_code == 409
        assert done.status_code == 204
        assert all(key not in fake_storage.objects for key in keys)
        assert get(client, f'/exports/{building["id"]}', auth).status_code == 404
        assert delete(client, f'/exports/{building["id"]}', auth).status_code == 404
        assert get(client, '/exports', auth).json()['count'] == 0

    def test_another_users_export_is_a_404(self, client, auth, other_auth, three, fake_storage):
        export = ready_export(client, auth)

        assert get(client, f'/exports/{export["id"]}', other_auth).status_code == 404
        assert get(client, f'/exports/{export["id"]}/parts/1/url', other_auth).status_code == 404
        assert delete(client, f'/exports/{export["id"]}', other_auth).status_code == 404
        assert get(client, '/exports', other_auth).json()['count'] == 0
        assert get(client, '/exports/not-a-uuid', auth).status_code == 422

    def test_a_failed_export_is_refunded_and_listed(self, client, auth, three, funded_user):
        created = create(client, auth).json()
        svc.fail_export(W9Export.objects.get(pk=created['id']).pk, 'test')

        body = get(client, f'/exports/{created["id"]}', auth).json()

        assert body['status'] == 'failed' and body['refunded_credits'] == 9
        assert body['parts'] == [] and get_balance(funded_user) == 100


class TestCsv:
    def read(self, response) -> list[list[str]]:
        return list(csv.reader(io.StringIO(b''.join(response.streaming_content).decode())))

    def test_the_w9s_added_in_the_range_with_only_the_last_four_digits(self, client, auth, three):
        response = get(client, '/export.csv', auth)

        assert response.status_code == 200
        assert response['Content-Type'].startswith('text/csv')
        assert response['Content-Disposition'].startswith('attachment; filename="w9s-')
        assert response['Cache-Control'] == 'private, no-store'
        rows = self.read(response)
        assert len(rows) == 4  # a header and three W-9s
        text = str(rows)
        assert 'Northwind Studio LLC' in text and '4417' in text

    def test_a_range_narrows_it_and_a_bad_one_is_a_400_that_spends_nothing(
        self, client, auth, three, settings
    ):
        added(three[0], 2026, 1, 10)
        added(three[1], 2026, 2, 10)
        added(three[2], 2026, 3, 10)
        limit_rule(settings, 'W9_EXPORT_CSV_USER', 1)

        assert get(client, '/export.csv', auth, date_range='nope').status_code == 400
        assert (
            get(
                client, '/export.csv', auth, date_from='2026-02-01', date_to='2026-02-28'
            ).status_code
            == 200
        )

    def test_it_is_limited_per_user(self, client, auth, three, settings):
        limit_rule(settings, 'W9_EXPORT_CSV_USER', 1)

        assert get(client, '/export.csv', auth).status_code == 200
        limited = get(client, '/export.csv', auth)
        assert limited.status_code == 429 and 'Retry-After' in limited

    def test_it_works_while_storage_is_paused_or_not_set_up(
        self, client, auth, three, freeze, unconfigured
    ):
        assert get(client, '/export.csv', auth).status_code == 200

    def test_only_the_callers_w9s(self, client, other_auth, three):
        assert len(self.read(get(client, '/export.csv', other_auth))) == 1  # the header only
