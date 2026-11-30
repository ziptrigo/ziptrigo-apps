"""The "Download files" dialog, the free CSV, the exports pages and the actions on them
(`views/exports.py`, issue #360 phase 5c), and W-9 Tracker's block of the account page's App
actions."""

import csv
import html
import io
import re
import uuid
from datetime import date, timedelta

import pytest
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.tests.factories import UserFactory
from apps.billing.models import CreditTransaction
from apps.billing.services import credits_url, get_balance, spend_credits
from apps.core.services import exports as engine

from ..models import ExportStatus, W9Account, W9Export, W9Form, W9Settings
from ..services import exports as svc
from ..services.costs import cost_section
from ..services.errors import EXPORT_STORAGE_MESSAGE
from ..services.export_range import ExportRange
from .exports_support import (  # noqa: F401  (the fixtures are used by name)
    build_all,
    freeze,
    price,
    three,
)

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.unit,
    # Two requests per fixed rate-limit window: a real clock crossing a boundary breaks them.
    pytest.mark.usefixtures('ratelimit_clock'),
]

HTMX = {'HTTP_HX_REQUEST': 'true'}
NEW = 'w9:export-new'


def flashed(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request)]


def post_new(web, **data):
    body = {'confirm_cost': '9', **data}
    return web.post(reverse(NEW), body, **HTMX)


def added(form: W9Form, year: int, month: int, day: int) -> None:
    from datetime import UTC, datetime

    W9Form.objects.filter(pk=form.pk).update(created_at=datetime(year, month, day, tzinfo=UTC))


@pytest.fixture
def ready(funded_user, three):
    export = svc.create_export(funded_user, None)
    build_all(export)
    export.refresh_from_db()
    return export


# -- The account page ---------------------------------------------------------------------------


class TestAccountActions:
    def block(self, web, **query) -> str:
        content = web.get(reverse('accounts:account'), query).content.decode()
        return content.split('data-app-actions="w9"')[1].split('data-app-actions="')[0]

    def test_the_account_page_has_the_w9_block(self, web, three):
        content = web.get(reverse('accounts:account')).content.decode()
        block = self.block(web)

        assert 'data-app-actions="w9"' in content
        assert 'Download your W-9s as zip files, or the list as a CSV.' in block
        assert 'id="w9-export-files"' in block and 'Download files' in block
        assert f'hx-get="{reverse(NEW)}"' in block and 'hx-include="closest form"' in block
        assert 'hx-target="#w9-export-modal"' in block and 'id="w9-export-modal"' in block
        assert 'id="w9-export-csv"' in block and 'Export CSV' in block
        assert f'action="{reverse("w9:export-csv")}"' in block
        assert 'Date added' in block and 'name="date_range"' in block
        assert 'Last 15 days' in block and 'Custom' in block
        assert 'name="date_from"' in block and 'name="date_to"' in block
        assert reverse('w9:exports') in block and 'Your exports' in block

    def test_it_sits_next_to_receipts_and_todo_without_colliding(self, web, three):
        content = web.get(reverse('accounts:account')).content.decode()
        blocks = {
            label: content.split(f'data-app-actions="{label}"')[1].split('data-app-actions="')[0]
            for label in ('receipts', 'todo', 'w9')
        }
        assert 'Date added' in blocks['w9']
        assert 'Date added' not in blocks['todo'] and 'Date added' not in blocks['receipts']
        ids = lambda html: set(re.findall(r'\sid="([^"]+)"', html))  # noqa: E731
        assert not ids(blocks['w9']) & ids(blocks['todo'])
        assert not ids(blocks['w9']) & ids(blocks['receipts'])
        assert all(i.startswith('w9-export') for i in ids(blocks['w9']) if 'export' in i)
        assert '#w9-export-modal' not in blocks['todo'] + blocks['receipts']
        assert '#todo-export-modal' not in blocks['w9']

    def test_the_dialog_script_is_loaded_once_before_the_blocks(self, web):
        content = web.get(reverse('accounts:account')).content.decode()
        assert content.count('core/js/fragment_modal.js') == 1
        assert content.index('core/js/fragment_modal.js') < content.index('data-app-actions="w9"')

    def test_any_date_is_preselected_and_the_custom_dates_are_disabled(self, web):
        block = self.block(web)
        assert '<option value="any" selected>' in block
        assert re.search(r'name="date_from"[^>]*\sdisabled(?=[\s>])', block, re.S)

    def test_a_range_in_the_query_is_preselected(self, web):
        block = self.block(web, w9_date_from='2026-01-01', w9_date_to='2026-02-28')
        assert '<option value="custom" selected>' in block
        assert 'value="2026-01-01"' in block and 'value="2026-02-28"' in block
        assert not re.search(r'name="date_from"[^>]*\sdisabled(?=[\s>])', block, re.S)
        assert '<option value="this_month" selected>' in self.block(web, w9_date_range='this_month')

    def test_unprefixed_or_bad_values_are_ignored(self, web):
        block = self.block(web, date_range='this_month', todo_date_range='this_year')
        assert '<option value="any" selected>' in block
        assert '<option value="any" selected>' in self.block(web, w9_date_range='nope')

    def test_viewing_the_account_page_creates_no_w9_account(self, web, user):
        web.get(reverse('accounts:account'))
        assert not W9Account.objects.filter(pk=user.pk).exists()

    def test_the_block_is_there_for_a_user_who_switched_the_app_off(self, web, user):
        user.hidden_apps = ['w9']
        user.save()
        assert 'data-app-actions="w9"' in web.get(reverse('accounts:account')).content.decode()


# -- The dialog ---------------------------------------------------------------------------------


class TestDialog:
    def test_states_the_files_parts_and_cost(self, web, three):
        response = web.get(reverse(NEW), **HTMX)
        content = response.content.decode()

        assert response.status_code == 200
        assert '3 W-9s' in content and '1 zip file' in content
        assert 'of about 100.0\xa0MB each' in content
        assert 'This costs <strong class="font-semibold">9 credits</strong> (3 per W-9)' in content
        assert 'Your balance is 100' in content
        assert 'name="confirm_cost" value="9"' in content
        assert 'Download for 9 credits' in content
        assert 'w9s.csv' in content and '1099_decisions.csv' in content and '30 days' in content
        assert 'last 4 digits' in content
        assert 'W-9s in the Trash are not included' in content
        assert 'id="w9-export-modal-title"' in content and 'id="w9-export-msg"' in content
        assert 'x-data="fragmentModal"' in content and 'role="dialog"' in content

    def test_the_price_is_read_from_the_setting(self, web, three, price):
        price.export_price_per_file = 4
        price.save()
        content = web.get(reverse(NEW), **HTMX).content.decode()
        assert '12 credits' in content and '(4 per W-9)' in content

    def test_a_free_export_says_so(self, web, three, price):
        price.export_price_per_file = 0
        price.save()
        assert 'This is free.' in web.get(reverse(NEW), **HTMX).content.decode()

    def test_too_few_credits_offers_a_top_up(self, web, funded_user, three):
        spend_credits(funded_user, 95, description='x', source='test')
        content = web.get(reverse(NEW), **HTMX).content.decode()
        assert 'Your balance is 5' in content and credits_url('history') in content

    def test_nothing_to_download_points_at_the_csv(self, web):
        content = web.get(reverse(NEW), **HTMX).content.decode()
        assert 'No W-9s in this range; use Export CSV for the list.' in content
        assert re.search(r'<button type="button" disabled', content)

    def test_a_frozen_account_cannot_start_one(self, web, three, freeze):
        content = web.get(reverse(NEW), **HTMX).content.decode()
        assert 'Storage is paused' in content
        assert re.search(r'<button type="button" disabled', content)

    def test_a_site_with_no_storage_cannot_start_one(self, web, three, unconfigured):
        content = html.unescape(web.get(reverse(NEW), **HTMX).content.decode())
        assert "aren't set up on this site yet" in content
        assert re.search(r'<button type="button" disabled', content)

    def test_opened_directly_it_goes_to_the_account_page(self, web):
        response = web.get(reverse(NEW), {'date_range': 'this_year'})
        assert response.status_code == 302
        assert response['Location'] == f'{reverse("accounts:account")}#apps'

    def test_a_custom_range_quotes_only_w9s_added_in_it(self, web, three):
        added(three[0], 2024, 5, 5)
        added(three[1], 2026, 5, 5)
        added(three[2], 2026, 6, 5)
        content = web.get(
            reverse(NEW),
            {'date_range': 'custom', 'date_from': '2026-01-01', 'date_to': '2026-12-31'},
            **HTMX,
        ).content.decode()
        assert '2 W-9s' in content and 'name="confirm_cost" value="6"' in content
        assert 'Only W-9s added in this range: Date added: Jan 1, 2026 to Dec 31, 2026' in content
        assert 'name="date_from" value="2026-01-01"' in content
        assert 'name="date_to" value="2026-12-31"' in content

    def test_a_preset_range_quotes_the_w9s_in_it(self, web, three, freeze_now):
        freeze_now(2026, 11, 16, 12)
        added(three[0], 2026, 11, 10)
        added(three[1], 2026, 11, 12)
        added(three[2], 2026, 1, 10)
        content = web.get(reverse(NEW), {'date_range': 'last_15_days'}, **HTMX).content.decode()
        assert '2 W-9s' in content and 'name="date_range" value="last_15_days"' in content

    def test_any_date_quotes_everything_and_says_so(self, web, three):
        content = web.get(reverse(NEW), {'date_range': 'any'}, **HTMX).content.decode()
        assert '3 W-9s' in content and 'choose a date range first' in content

    def test_a_bad_range_falls_back_to_any_date(self, web, three):
        content = web.get(
            reverse(NEW), {'date_range': 'nope', 'date_from': 'garbage'}, **HTMX
        ).content.decode()
        assert '3 W-9s' in content

    def test_it_needs_a_login(self, client):
        response = client.get(reverse(NEW), **HTMX)
        assert response.status_code == 200 and 'login' in response['HX-Redirect']
        assert client.get(reverse(NEW)).status_code == 302


# -- Confirming ---------------------------------------------------------------------------------


class TestConfirm:
    def test_charges_creates_and_goes_to_the_exports_page(self, web, funded_user, three):
        response = post_new(web)

        export = W9Export.objects.get()
        assert response.status_code == 200
        assert response['HX-Redirect'] == reverse('w9:export-detail', args=[export.pk])
        assert get_balance(funded_user) == 91
        assert export.status == ExportStatus.BUILDING and export.charged_credits == 9
        assert any('preparing your zip files' in m for m in flashed(response))

    def test_without_htmx_it_redirects(self, web, three):
        response = web.post(reverse(NEW), {'confirm_cost': '9'})
        export = W9Export.objects.get()
        assert response.status_code == 302
        assert response['Location'] == reverse('w9:export-detail', args=[export.pk])

    def test_the_range_in_the_form_is_what_is_exported(self, web, three):
        added(three[2], 2024, 5, 5)
        response = post_new(
            web, confirm_cost='6', date_range='custom', date_from='2026-01-01', date_to='2030-12-31'
        )
        assert response.status_code == 200
        export = W9Export.objects.get()
        assert export.file_count == 2
        assert export.filters['summary'] == ['Date added: Jan 1, 2026 to Dec 31, 2030']
        assert export.filters['params'] == {'date_from': '2026-01-01', 'date_to': '2030-12-31'}

    def test_a_changed_cost_charges_nothing_and_asks_again(self, web, funded_user, three, make_w9):
        make_w9(legal_name='Late LLC')

        response = post_new(web)

        content = response.content.decode()
        assert response.status_code == 422
        assert 'The cost changed. Please confirm the new total.' in content
        assert 'name="confirm_cost" value="12"' in content and 'Download for 12 credits' in content
        assert get_balance(funded_user) == 100 and not W9Export.objects.exists()
        assert post_new(web, confirm_cost='12').status_code == 200
        assert get_balance(funded_user) == 88

    def test_not_enough_credits(self, web, funded_user, three):
        spend_credits(funded_user, 95, description='x', source='test')
        response = post_new(web)
        content = response.content.decode()
        assert response.status_code == 422
        assert 'enough credits' in content and credits_url('history') in content
        assert get_balance(funded_user) == 5 and not W9Export.objects.exists()

    def test_a_frozen_account(self, web, funded_user, three, freeze):
        response = post_new(web)
        content = response.content.decode()
        assert response.status_code == 422 and not W9Export.objects.exists()
        assert 'paused' in content and credits_url('history') in content

    def test_a_site_with_no_storage(self, web, funded_user, three, unconfigured):
        response = post_new(web)
        assert response.status_code == 422
        content = html.unescape(response.content.decode())
        assert "aren't set up on this site yet" in content and 'W-9 uploads' not in content
        # The dialog says it once (in its notice), not again as an error under it.
        assert content.count(EXPORT_STORAGE_MESSAGE) == 1
        assert get_balance(funded_user) == 100 and not W9Export.objects.exists()

    def test_one_at_a_time(self, web, three):
        assert post_new(web).status_code == 200
        response = post_new(web)
        assert response.status_code == 422
        assert 'already being prepared' in response.content.decode()
        assert W9Export.objects.count() == 1

    def test_nothing_to_export(self, web):
        response = post_new(web, confirm_cost='0')
        assert response.status_code == 422
        assert 'No W-9s in this range; use Export CSV for the list.' in response.content.decode()

    @pytest.mark.parametrize('value', [None, '', 'abc', '-3'])
    def test_the_confirmed_cost_is_required(self, web, funded_user, three, value):
        body = {} if value is None else {'confirm_cost': value}
        response = web.post(reverse(NEW), body, **HTMX)
        assert response.status_code == 422 and get_balance(funded_user) == 100
        assert not W9Export.objects.exists()

    def test_a_refusal_without_htmx_is_a_flash_and_the_account_page(self, web, three):
        response = web.post(reverse(NEW), {'confirm_cost': '1'})
        assert response.status_code == 302
        assert response['Location'] == f'{reverse("accounts:account")}#apps'
        assert 'cost changed' in ' '.join(flashed(response))

    def test_a_refusal_without_htmx_keeps_the_chosen_range(self, web, three):
        response = web.post(
            reverse(NEW),
            {'confirm_cost': '99', 'date_from': '2026-01-01', 'date_to': '2026-12-31'},
        )
        assert response['Location'] == (
            f'{reverse("accounts:account")}?w9_date_from=2026-01-01&w9_date_to=2026-12-31#apps'
        )
        preset = web.post(reverse(NEW), {'confirm_cost': '99', 'date_range': 'this_year'})
        assert preset['Location'] == f'{reverse("accounts:account")}?w9_date_range=this_year#apps'

    def test_get_and_post_only(self, web):
        assert web.put(reverse(NEW)).status_code == 405

    def test_it_needs_a_login(self, client):
        assert client.post(reverse(NEW), {}).status_code == 302

    def test_another_users_w9s_are_never_exported(self, web, other_user, three, fake_storage):
        from .conftest import create_w9

        create_w9(other_user, fake_storage, legal_name='Theirs')
        assert post_new(web).status_code == 200
        assert W9Export.objects.get().file_count == 3


class TestRateLimit:
    @pytest.fixture(autouse=True)
    def limit(self, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {
            **settings.RATELIMIT_RULES,
            'W9_EXPORT_FILES_USER': (1, 3600),
            'W9_EXPORT_DIALOG_USER': (1, 60),
        }

    def test_the_second_export_in_the_window_is_limited(self, web, three):
        first = post_new(web)
        W9Export.objects.update(status=ExportStatus.READY)
        second = post_new(web)

        assert first.status_code == 200
        assert second.status_code == 429 and second['Retry-After']
        assert second['HX-Retarget'] == '#w9-export-msg'
        assert W9Export.objects.count() == 1

    def test_a_refused_request_spends_none_of_the_export_budget(
        self, web, funded_user, three, settings
    ):
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_EXPORT_DIALOG_USER': (100, 60)}
        for _ in range(3):
            assert post_new(web, confirm_cost='1').status_code == 422  # the cost changed
        assert post_new(web).status_code == 200

    def test_a_refusal_that_read_the_w9s_spends_the_dialog_budget(self, web, three):
        assert post_new(web, confirm_cost='1').status_code == 422  # reads the W-9s: one hit
        second = post_new(web, confirm_cost='1')
        assert second.status_code == 429 and second['HX-Retarget'] == '#w9-export-msg'
        assert not W9Export.objects.exists()

    def test_over_the_files_limit_nothing_is_read_or_spent(
        self, web, funded_user, three, settings, monkeypatch
    ):
        from apps.core import ratelimit

        from ..views import exports as views

        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_EXPORT_DIALOG_USER': (5, 60)}
        assert post_new(web).status_code == 200
        W9Export.objects.update(status=ExportStatus.READY)
        reads: list[int] = []
        real = views.prepare_export
        monkeypatch.setattr(
            views, 'prepare_export', lambda *a, **k: reads.append(1) or real(*a, **k)
        )
        dialog_left = ratelimit.peek_user(funded_user, 'W9_EXPORT_DIALOG_USER').remaining

        for data in ({}, {}, {'confirm_cost': '1'}):
            limited = post_new(web, **data)
            assert limited.status_code == 429 and limited['HX-Retarget'] == '#w9-export-msg'

        assert reads == []
        assert ratelimit.peek_user(funded_user, 'W9_EXPORT_DIALOG_USER').remaining == dialog_left
        assert W9Export.objects.count() == 1

    def test_opening_the_dialog_is_limited(self, web, three):
        first = web.get(reverse(NEW), **HTMX)
        second = web.get(reverse(NEW), **HTMX)
        assert first.status_code == 200
        assert second.status_code == 429 and second['Retry-After']
        assert 'This costs' not in second.content.decode()

    def test_a_dialog_redirected_to_the_account_page_spends_none_of_it(self, web, three):
        assert web.get(reverse(NEW)).status_code == 302
        assert web.get(reverse(NEW)).status_code == 302
        assert web.get(reverse(NEW), **HTMX).status_code == 200

    def test_an_invalid_form_spends_none_of_it(self, web, three):
        assert post_new(web, confirm_cost='x').status_code == 422
        assert post_new(web).status_code == 200

    def test_the_csv_has_its_own_limit(self, web, three, settings):
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_EXPORT_CSV_USER': (1, 60)}
        assert web.get(reverse('w9:export-csv')).status_code == 200
        limited = web.get(reverse('w9:export-csv'))
        assert limited.status_code == 429 and limited['Retry-After']

    def test_the_rules_are_the_planned_ones(self, settings):
        rules = settings.RATELIMIT_RULES
        assert rules['W9_EXPORT_FILES_USER'] == (1, 3600)  # overridden above
        from importlib import reload

        import config.settings as module

        reload(module)  # the file's own numbers, whatever a test overrode
        assert module.RATELIMIT_RULES['W9_EXPORT_DOWNLOAD_USER'] == (60, 60)
        assert module.RATELIMIT_RULES['W9_EXPORT_CSV_USER'] == (10, 60)
        assert module.RATELIMIT_RULES['W9_EXPORT_DIALOG_USER'] == (30, 60)
        assert module.RATELIMIT_RULES['W9_EXPORT_FILES_USER'] == (5, 3600)


class TestReadsTheW9sOnce:
    @pytest.fixture
    def reads(self, monkeypatch):
        calls = []
        real = svc.select_rows
        monkeypatch.setattr(svc, 'select_rows', lambda *a, **k: calls.append(1) or real(*a, **k))
        return calls

    def test_the_dialog(self, web, three, reads):
        web.get(reverse(NEW), **HTMX)
        assert len(reads) == 1

    def test_a_confirm(self, web, three, reads):
        assert post_new(web).status_code == 200
        assert len(reads) == 1

    def test_a_refusal_with_a_changed_cost(self, web, three, reads, make_w9):
        make_w9(legal_name='Late LLC')
        assert post_new(web).status_code == 422
        assert len(reads) == 1

    def test_a_refusal_for_too_few_credits(self, web, funded_user, three, reads):
        spend_credits(funded_user, 95, description='x', source='test')
        assert post_new(web).status_code == 422
        assert len(reads) == 1


# -- The free CSV -------------------------------------------------------------------------------


class TestCsv:
    URL = 'w9:export-csv'

    def rows(self, response) -> list[list[str]]:
        return list(csv.reader(io.StringIO(self.text(response), newline='')))

    def text(self, response) -> str:
        return b''.join(response.streaming_content).decode('utf-8')

    def test_it_is_streamed_a_line_at_a_time(self, web, three):
        from django.http import StreamingHttpResponse

        response = web.get(reverse(self.URL))
        assert isinstance(response, StreamingHttpResponse)
        chunks = list(response.streaming_content)
        # The header and a chunk per W-9, each a whole CSV line.
        assert len(chunks) == 4 and all(chunk.endswith(b'\r\n') for chunk in chunks)
        assert chunks[0].startswith(b'vendor,legal name')

    def test_a_refused_request_streams_nothing_and_reads_nothing(
        self, web, three, settings, monkeypatch
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_EXPORT_CSV_USER': (1, 60)}
        assert web.get(reverse(self.URL)).status_code == 200
        monkeypatch.setattr(
            'apps.w9.views.exports.free_csv_stream',
            lambda *args: pytest.fail('the W-9s were read for a refused request'),
        )
        limited = web.get(reverse(self.URL))
        assert limited.status_code == 429 and not hasattr(limited, 'streaming_content')

    def test_the_last_four_digits_keep_their_leading_zeros(self, web, three):
        by_name = {line[1]: line for line in self.rows(web.get(reverse(self.URL)))[1:]}
        assert by_name['Acme Inc'][10] == '="0921"'

    def test_downloads_the_csv(self, web, three, freeze_now):
        freeze_now(2026, 11, 16, 12)
        response = web.get(reverse(self.URL))

        assert response.status_code == 200
        assert response['Content-Type'] == 'text/csv; charset=utf-8'
        assert response['Content-Disposition'] == 'attachment; filename="w9s-2026-11-16.csv"'
        assert response['Cache-Control'] == 'private, no-store'
        header, *lines = self.rows(response)
        assert header[0] == 'vendor' and 'file' not in header and 'part' not in header
        # By vendor: Acme, Northwind, then the one with none (empty sorts first in Postgres'
        # `NULLS LAST`; here the names are what matter).
        assert sorted(line[1] for line in lines) == [
            'Acme Inc',
            'Loose LLC',
            'Northwind Studio LLC',
        ]

    def test_it_is_free_and_stores_nothing(self, web, funded_user, three, fake_storage):
        before = dict(fake_storage.objects)
        web.get(reverse(self.URL))
        assert get_balance(funded_user) == 100 and not W9Export.objects.exists()
        assert fake_storage.objects == before
        assert not CreditTransaction.objects.filter(description__icontains='export').exists()

    def test_it_works_while_storage_is_paused_and_where_it_is_not_set_up(
        self, web, three, freeze, unconfigured
    ):
        response = web.get(reverse(self.URL))
        assert response.status_code == 200 and len(self.rows(response)) == 4

    def test_only_the_last_four_digits_of_a_taxpayer_id_are_in_it(self, web, three):
        W9Form.objects.filter(pk=three[0].pk).update(tin_last4='123456789')
        text = self.text(web.get(reverse(self.URL)))
        assert '123456789' not in text and '6789' in text

    def test_a_w9_in_the_trash_or_not_uploaded_is_left_out(self, web, three, make_w9):
        W9Form.objects.filter(pk=three[0].pk).update(deleted_at=timezone.now())
        make_w9(uploaded=False, legal_name='Pending')
        assert len(self.rows(web.get(reverse(self.URL)))) == 3

    def test_the_range_narrows_it(self, web, three):
        added(three[0], 2024, 5, 5)
        response = web.get(
            reverse(self.URL),
            {'date_range': 'custom', 'date_from': '2026-01-01', 'date_to': '2030-12-31'},
        )
        assert len(self.rows(response)) == 3

    def test_a_bad_range_means_every_w9(self, web, three):
        response = web.get(reverse(self.URL), {'date_range': 'nope', 'date_from': 'x'})
        assert len(self.rows(response)) == 4

    def test_another_users_w9s_are_not_in_it(self, web, other_user, fake_storage):
        from .conftest import create_w9

        create_w9(other_user, fake_storage, legal_name='Theirs')
        assert len(self.rows(web.get(reverse(self.URL)))) == 1

    def test_a_name_that_looks_like_a_formula_is_neutralised(self, web, make_w9):
        make_w9(legal_name='=HYPERLINK("http://evil","x")')
        assert self.rows(web.get(reverse(self.URL)))[1][1].startswith("'=HYPERLINK")

    def test_the_dates_are_in_the_users_zone(self, web, funded_user, three):
        funded_user.timezone = 'America/Chicago'
        funded_user.save()
        W9Form.objects.filter(pk=three[0].pk).update(
            sent_at=timezone.now().replace(year=2026, month=11, day=1, hour=3, minute=30)
        )
        lines = self.rows(web.get(reverse(self.URL)))
        header = lines[0]
        sent = [dict(zip(header, line, strict=True))['sent at'] for line in lines[1:]]
        assert '2026-10-31T22:30-05:00' in sent

    def test_it_needs_a_login_and_get_only(self, web):
        assert Client().get(reverse(self.URL)).status_code == 302
        assert web.post(reverse(self.URL)).status_code == 405


# -- The pages ----------------------------------------------------------------------------------


class TestPages:
    def test_the_list(self, web, ready, funded_user):
        deleted = svc.create_export(funded_user, None)
        W9Export.objects.filter(pk=deleted.pk).update(status=ExportStatus.DELETED)

        content = web.get(reverse('w9:exports')).content.decode()

        assert reverse('w9:export-detail', args=[ready.pk]) in content
        assert reverse('w9:export-detail', args=[deleted.pk]) not in content
        assert '3 W-9s' in content and 'Ready' in content and 'until' in content
        assert 'Exports - W-9 Tracker - ZipTrigo' in content

    def test_an_empty_list(self, web):
        assert 'No exports yet' in web.get(reverse('w9:exports')).content.decode()

    def test_a_ready_export_has_a_download_button_per_part(self, web, ready):
        content = web.get(reverse('w9:export-detail', args=[ready.pk])).content.decode()

        assert 'Ready' in content and 'Available to download until' in content
        assert reverse('w9:export-part-download', args=[ready.pk, 1]) in content
        assert svc.part_name(ready, 1) in content
        assert 'with w9s.csv and 1099_decisions.csv' in content
        assert 'hx-get' not in content.split('id="w9-export-panel"')[1].split('>')[0]
        assert reverse('w9:export-delete', args=[ready.pk]) in content

    def test_a_building_export_polls_and_cannot_be_deleted(self, web, funded_user, three):
        export = svc.create_export(funded_user, None)

        content = web.get(reverse('w9:export-detail', args=[export.pk])).content.decode()

        assert 'Preparing your zip files: 0 of 1 done' in content
        assert f'hx-get="{reverse("w9:export-panel", args=[export.pk])}?polls=1"' in content
        assert reverse('w9:export-delete', args=[export.pk]) not in content
        assert reverse('w9:export-part-download', args=[export.pk, 1]) not in content

    def test_polling_stops_after_a_while(self, web, funded_user, three):
        export = svc.create_export(funded_user, None)
        response = web.get(reverse('w9:export-panel', args=[export.pk]), {'polls': 40}, **HTMX)
        assert 'hx-get' not in response.content.decode().split('>')[1]
        assert 'Reload the page' in response.content.decode()

    def test_the_panel_swaps_to_the_buttons_when_ready(self, web, funded_user, three):
        export = svc.create_export(funded_user, None)
        build_all(export)
        content = web.get(reverse('w9:export-panel', args=[export.pk]), **HTMX).content.decode()
        assert reverse('w9:export-part-download', args=[export.pk, 1]) in content

    def test_the_panel_opened_directly_goes_to_the_page(self, web, ready):
        response = web.get(reverse('w9:export-panel', args=[ready.pk]))
        assert response.status_code == 302
        assert response['Location'] == reverse('w9:export-detail', args=[ready.pk])

    def test_the_page_shows_what_was_selected(self, web, funded_user, three):
        export = svc.create_export(funded_user, ExportRange('custom', date(2020, 1, 1), None))
        content = web.get(reverse('w9:export-detail', args=[export.pk])).content.decode()
        assert 'Only: Date added: from Jan 1, 2020.' in content

    def test_a_failed_export_says_the_credits_came_back(self, web, funded_user, three):
        export = svc.create_export(funded_user, None)
        svc.fail_export(export.pk, 'boom')
        content = web.get(reverse('w9:export-detail', args=[export.pk])).content.decode()
        assert "couldn't prepare" in content or 'couldn&#x27;t prepare' in content
        assert 'The 9 credits you paid were refunded.' in content and 'Failed' in content

    def test_an_expired_export_stays_listed_with_its_state(self, web, ready):
        engine.end(svc.KIND, ready, to=ExportStatus.EXPIRED)
        content = web.get(reverse('w9:export-detail', args=[ready.pk])).content.decode()
        assert 'Expired' in content and 'were deleted' in content
        assert reverse('w9:export-part-download', args=[ready.pk, 1]) not in content

    def test_skipped_files_are_explained(self, web, funded_user, three, fake_storage):
        export = svc.create_export(funded_user, None)
        del fake_storage.objects[three[0].file_key]
        build_all(export)
        content = web.get(reverse('w9:export-detail', args=[export.pk])).content.decode()
        assert '1 W-9 was no longer there and left out; 3 credits refunded' in content

    def test_the_dashboard_links_to_the_exports(self, web):
        content = web.get(reverse('w9:dashboard')).content.decode()
        assert reverse('w9:exports') in content and 'Exports' in content

    def test_the_pages_keep_the_w9_layout(self, web, ready):
        content = web.get(reverse('w9:export-detail', args=[ready.pk])).content.decode()
        assert 'W-9 Tracker' in content
        assert content.count('x-data="confirmModal"') == 1

    def test_everything_needs_a_login(self, client, ready):
        for name, args in (
            ('exports', []),
            ('export-detail', [ready.pk]),
            ('export-panel', [ready.pk]),
            ('export-part-download', [ready.pk, 1]),
        ):
            assert client.get(reverse(f'w9:{name}', args=args)).status_code == 302
        assert client.post(reverse('w9:export-delete', args=[ready.pk])).status_code == 302

    def test_the_pages_say_so_when_storage_is_not_set_up(self, web, three, unconfigured):
        content = web.get(reverse('w9:exports')).content.decode()
        assert "W-9 uploads aren't set up on this site yet" in content


class TestOtherUsers:
    @pytest.fixture
    def intruder(self, other_user):
        client = Client()
        client.force_login(other_user)
        return client

    def test_another_users_export_is_a_404_everywhere(self, intruder, ready):
        for name, args in (
            ('export-detail', [ready.pk]),
            ('export-panel', [ready.pk]),
            ('export-part-download', [ready.pk, 1]),
        ):
            assert intruder.get(reverse(f'w9:{name}', args=args), **HTMX).status_code == 404
        assert intruder.post(reverse('w9:export-delete', args=[ready.pk])).status_code == 404
        ready.refresh_from_db()
        assert ready.status == ExportStatus.READY

    def test_an_unknown_one_is_a_404(self, web):
        assert web.get(reverse('w9:export-detail', args=[uuid.uuid4()])).status_code == 404

    def test_a_deleted_export_is_a_404(self, web, ready):
        svc.delete_export(ready)
        assert web.get(reverse('w9:export-detail', args=[ready.pk])).status_code == 404

    def test_the_list_shows_only_my_exports(self, intruder, ready):
        assert str(ready.pk) not in intruder.get(reverse('w9:exports')).content.decode()


# -- Downloading and deleting -------------------------------------------------------------------


class TestPartDownload:
    def url(self, export, number=1):
        return reverse('w9:export-part-download', args=[export.pk, number])

    def test_redirects_to_a_presigned_url(self, web, ready, fake_storage):
        response = web.get(self.url(ready))

        assert response.status_code == 302
        assert response['Location'].startswith('https://fake-s3.test/')
        assert 'part-01.zip' in response['Location']
        assert response['Cache-Control'] == 'private, no-store'
        assert fake_storage.get_urls[-1]['disposition'] == 'attachment'
        assert fake_storage.get_urls[-1]['filename'].startswith('w9s-')

    def test_a_frozen_account_is_sent_back_with_a_message(self, web, ready, freeze):
        response = web.get(self.url(ready))
        assert response.status_code == 302
        assert response['Location'] == reverse('w9:export-detail', args=[ready.pk])
        assert 'paused' in ' '.join(flashed(response))

    def test_an_export_that_is_not_ready_is_sent_back(self, web, funded_user, three):
        export = svc.create_export(funded_user, None)
        response = web.get(self.url(export))
        assert response.status_code == 302 and flashed(response)

    def test_an_unknown_part_is_sent_back(self, web, ready):
        response = web.get(self.url(ready, 7))
        assert response.status_code == 302 and flashed(response)

    def test_it_is_rate_limited(self, web, ready, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_EXPORT_DOWNLOAD_USER': (1, 60)}
        assert web.get(self.url(ready)).status_code == 302
        limited = web.get(self.url(ready))
        assert limited.status_code == 429 and limited['Retry-After']

    def test_post_is_not_allowed(self, web, ready):
        assert web.post(self.url(ready)).status_code == 405


class TestDelete:
    def test_deletes_the_export_and_its_files(self, web, ready, fake_storage):
        key = ready.parts.get().key

        response = web.post(reverse('w9:export-delete', args=[ready.pk]))

        assert response.status_code == 302 and response['Location'] == reverse('w9:exports')
        ready.refresh_from_db()
        assert ready.status == ExportStatus.DELETED and key not in fake_storage.objects
        assert 'The export was deleted.' in flashed(response)

    def test_a_building_export_is_refused(self, web, funded_user, three):
        export = svc.create_export(funded_user, None)
        response = web.post(reverse('w9:export-delete', args=[export.pk]))
        assert response.status_code == 302
        assert 'still being prepared' in ' '.join(flashed(response))
        export.refresh_from_db()
        assert export.status == ExportStatus.BUILDING

    def test_get_is_not_allowed(self, web, ready):
        assert web.get(reverse('w9:export-delete', args=[ready.pk])).status_code == 405

    def test_no_refund(self, web, funded_user, ready):
        balance = get_balance(funded_user)
        web.post(reverse('w9:export-delete', args=[ready.pk]))
        assert get_balance(funded_user) == balance

    def test_expiry_makes_the_old_export_say_so(self, web, ready):
        W9Export.objects.filter(pk=ready.pk).update(expires_at=timezone.now() - timedelta(days=1))
        svc.expire_exports()
        assert 'Expired' in web.get(reverse('w9:exports')).content.decode()


# -- Costs, admin -------------------------------------------------------------------------------


def download_line(user):
    [line] = [
        line
        for line in cost_section(user).lines
        if getattr(line, 'action', '') == 'Download all W-9s as zip'
    ]
    return line


class TestCostsPage:
    def test_the_costs_section_lists_the_download_at_the_live_price(self, funded_user, price):
        line = download_line(funded_user)
        assert line.cost == '3 credits' and line.unit == 'per W-9'
        assert 'You confirm the cost first.' in line.note and '30 days' in line.note

        price.export_price_per_file = 8
        price.export_retention_days = 14
        price.save()
        line = download_line(funded_user)
        assert line.cost == '8 credits' and '14 days' in line.note

    def test_a_free_download_shows_as_free(self, funded_user, price):
        price.export_price_per_file = 0
        price.save()
        assert download_line(funded_user).free

    def test_the_free_line_mentions_the_csv(self, funded_user):
        free = [line for line in cost_section(funded_user).lines if line.free]
        assert 'CSV' in free[0].action

    def test_the_costs_page_shows_it(self, web):
        content = web.get(reverse('billing:costs')).content.decode()
        assert 'Download all W-9s as zip' in content and 'You confirm the cost first.' in content


class TestAdmin:
    @pytest.fixture
    def admin_client(self):
        client = Client()
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        return client

    def test_the_settings_page_has_the_export_settings(self, admin_client):
        response = admin_client.get(reverse('admin:w9_w9settings_changelist'))
        content = admin_client.get(response['Location']).content.decode()

        assert 'Export per W-9' in content
        assert 'name="export_price_per_file"' in content
        assert 'name="export_retention_days"' in content and 'name="export_part_bytes"' in content

    def test_the_exports_are_listed_read_only_and_never_show_a_key(
        self, admin_client, funded_user, three
    ):
        export = svc.create_export(funded_user, None)

        listing = admin_client.get(reverse('admin:w9_w9export_changelist'))
        detail = admin_client.get(reverse('admin:w9_w9export_change', args=[export.pk]))

        assert listing.status_code == 200 and str(funded_user.email) in listing.content.decode()
        assert detail.status_code == 200
        assert 'part-01.zip' not in detail.content.decode()
        assert 'w9/users/' not in detail.content.decode()
        assert b'name="_save"' not in detail.content

    def test_an_error_that_names_a_key_is_never_shown_only_its_type(
        self, admin_client, funded_user, three
    ):
        export = svc.create_export(funded_user, None)
        key = f'w9/users/{funded_user.pk}/exports/{export.pk}/part-01.zip'
        W9Export.objects.filter(pk=export.pk).update(
            last_error=f'RuntimeError: could not delete {key}'
        )

        detail = admin_client.get(reverse('admin:w9_w9export_change', args=[export.pk]))
        content = detail.content.decode()
        assert detail.status_code == 200
        assert 'RuntimeError' in content and 'could not delete' not in content
        assert key not in content and 'w9/users/' not in content
        listing = admin_client.get(reverse('admin:w9_w9export_changelist'), {'q': 'could not'})
        assert listing.status_code == 200 and str(export.pk)[:8] not in listing.content.decode()

    def test_an_export_with_no_error_says_so(self, admin_client, funded_user, three):
        export = svc.create_export(funded_user, None)
        detail = admin_client.get(reverse('admin:w9_w9export_change', args=[export.pk]))
        assert detail.status_code == 200 and 'Last error (type)' in detail.content.decode()
        assert admin_client.get(reverse('admin:w9_w9export_add')).status_code == 403
        assert (
            admin_client.post(
                reverse('admin:w9_w9export_delete', args=[export.pk]), {'post': 'yes'}
            ).status_code
            == 403
        )

    def test_filters_by_status(self, admin_client):
        response = admin_client.get(
            reverse('admin:w9_w9export_changelist') + '?status__exact=ready'
        )
        assert response.status_code == 200

    def test_deleting_a_user_with_an_export_is_not_blocked(self, admin_client, funded_user, three):
        svc.create_export(funded_user, None)
        response = admin_client.get(reverse('admin:accounts_user_delete', args=[funded_user.pk]))
        assert response.status_code == 200 and 'Cannot delete' not in response.content.decode()


def test_the_settings_defaults_are_the_issues(db):
    row = W9Settings.load()
    assert (row.export_price_per_file, row.export_retention_days) == (3, 30)
