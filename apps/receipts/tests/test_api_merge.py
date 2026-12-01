"""Merging and splitting through the JWT API (`api/merging.py`, issue #383)."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from django.utils import timezone

from apps.billing.services import get_balance, spend_credits

from ..models import Receipt, ReceiptPage, ReceiptStatus
from ..services import merging
from .api_support import auth, delete, get, limit_rule, other_auth, patch, post  # noqa: F401
from .factories import create_receipt
from .merge_support import distinct_jpeg, settled

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def top(make_receipt):
    return settled(
        make_receipt,
        vendor="Trader Joe's",
        receipt_date=date(2026, 11, 28),
        minutes_ago=5,
        data=distinct_jpeg(1),
        original_filename='top.jpg',
    )


@pytest.fixture
def bottom(make_receipt):
    return settled(
        make_receipt,
        amount='84.17',
        status=ReceiptStatus.NEEDS_REVIEW,
        minutes_ago=1,
        data=distinct_jpeg(2),
        original_filename='bottom.jpg',
    )


def ids(*receipts):
    return [str(r.pk) for r in receipts]


class TestMerge:
    def test_it_merges_and_answers_the_receipt_with_its_pages(self, client, auth, top, bottom):
        response = post(client, '/receipts/merge', auth, {'ids': ids(top, bottom)})

        assert response.status_code == 200
        body = response.json()
        assert body['id'] == str(top.pk) and body['page_count'] == 2
        assert body['vendor'] == "Trader Joe's" and body['amount'] == '84.17'
        assert body['status'] == 'processed' and body['merge_kind'] == 'manual'
        assert [(p['number'], p['original_filename']) for p in body['pages']] == [
            (1, 'top.jpg'),
            (2, 'bottom.jpg'),
        ]
        assert not Receipt.objects.filter(pk=bottom.pk).exists()

    def test_keep_chooses_whose_details_win(self, client, auth, make_receipt):
        a = settled(make_receipt, vendor='Costco', amount='1.00', data=distinct_jpeg(1))
        b = settled(make_receipt, vendor='Shell', amount='2.00', data=distinct_jpeg(2))

        body = post(client, '/receipts/merge', auth, {'ids': ids(a, b), 'keep': str(b.pk)}).json()

        assert body['vendor'] == 'Shell' and body['amount'] == '2.00' and body['id'] == str(a.pk)

    def test_the_merge_route_is_not_mistaken_for_a_receipt_id(self, client, auth):
        response = post(client, '/receipts/merge', auth, {'ids': [str(uuid4()), str(uuid4())]})

        assert response.status_code == 404

    def test_another_users_receipt_is_a_404_and_nothing_is_merged(
        self, client, auth, top, other_user, fake_storage
    ):
        theirs = create_receipt(other_user, fake_storage, status=ReceiptStatus.PROCESSED)

        response = post(client, '/receipts/merge', auth, {'ids': ids(top, theirs)})

        assert response.status_code == 404
        assert Receipt.objects.filter(pk__in=[top.pk, theirs.pk]).count() == 2

    @pytest.mark.parametrize(
        'payload',
        [
            {'ids': []},
            {'ids': ['x']},
            {'ids': [str(uuid4())] * 21},
            {'ids': [], 'unknown': 1},
            {'ids': [str(uuid4()), str(uuid4())], 'expected_cost': -1},
        ],
    )
    def test_a_malformed_body_is_a_422(self, client, auth, payload):
        assert post(client, '/receipts/merge', auth, payload).status_code == 422

    def test_refusals_are_a_400_with_the_services_message(self, client, auth, top, bottom):
        Receipt.objects.filter(pk=bottom.pk).update(deleted_at=timezone.now())

        response = post(client, '/receipts/merge', auth, {'ids': ids(top, bottom)})

        assert response.status_code == 400 and 'in the Trash' in response.json()['detail']
        response = post(client, '/receipts/merge', auth, {'ids': [str(top.pk)] * 2})
        assert response.status_code == 400 and 'at least two' in response.json()['detail']
        response = post(
            client, '/receipts/merge', auth, {'ids': ids(top, bottom), 'keep': str(uuid4())}
        )
        assert response.status_code == 400

    def test_reading_it_again_needs_the_price_to_match(
        self, client, auth, funded_user, top, bottom, django_capture_on_commit_callbacks
    ):
        wrong = post(
            client,
            '/receipts/merge',
            auth,
            {'ids': ids(top, bottom), 'reread': True, 'expected_cost': 5},
        )
        assert wrong.status_code == 409 and 'expected_cost=1' in wrong.json()['detail']
        assert wrong.json()['cost'] == 1  # a client keys on this, not on the wording
        assert Receipt.objects.filter(pk=bottom.pk).exists() and get_balance(funded_user) == 100

        with django_capture_on_commit_callbacks(execute=True):
            right = post(
                client,
                '/receipts/merge',
                auth,
                {'ids': ids(top, bottom), 'reread': True, 'expected_cost': 1},
            )
        assert right.status_code == 200 and get_balance(funded_user) == 99

    def test_a_changed_price_on_a_free_reread_is_the_structured_409_too(
        self, client, auth, top, bottom
    ):
        from ..models import ReceiptsSettings

        ReceiptsSettings.objects.update_or_create(pk=1, defaults={'price_per_file': 0})

        response = post(
            client,
            '/receipts/merge',
            auth,
            {'ids': ids(top, bottom), 'reread': True, 'expected_cost': 4},
        )

        assert response.status_code == 409 and response.json()['cost'] == 0

    def test_a_price_that_is_not_confirmed_is_accepted(
        self, client, auth, top, bottom, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = post(
                client, '/receipts/merge', auth, {'ids': ids(top, bottom), 'reread': True}
            )

        assert response.status_code == 200

    def test_a_reread_with_no_credits_or_a_frozen_account_is_a_402(
        self, client, auth, funded_user, top, bottom, freeze
    ):
        assert (
            post(
                client, '/receipts/merge', auth, {'ids': ids(top, bottom), 'reread': True}
            ).status_code
            == 402
        )
        assert Receipt.objects.filter(pk=bottom.pk).exists()

    def test_not_enough_credits_is_a_402(self, client, auth, funded_user, top, bottom):
        spend_credits(funded_user, 100, description='all', source='test')

        response = post(client, '/receipts/merge', auth, {'ids': ids(top, bottom), 'reread': True})

        assert response.status_code == 402

    def test_the_rate_limit_after_the_checks(
        self, client, auth, settings, make_receipt, top, bottom
    ):
        limit_rule(settings, 'RECEIPTS_MERGE_USER', 1)
        Receipt.objects.filter(pk=bottom.pk).update(deleted_at=timezone.now())
        assert post(client, '/receipts/merge', auth, {'ids': ids(top, bottom)}).status_code == 400
        Receipt.objects.filter(pk=bottom.pk).update(deleted_at=None)
        assert post(client, '/receipts/merge', auth, {'ids': ids(top, bottom)}).status_code == 200
        third = settled(make_receipt, vendor='A', data=distinct_jpeg(3))
        fourth = settled(make_receipt, vendor='A', data=distinct_jpeg(4))

        response = post(client, '/receipts/merge', auth, {'ids': ids(third, fourth)})

        assert response.status_code == 429 and 'Retry-After' in response
        assert Receipt.objects.filter(pk=fourth.pk).exists()

    def test_a_token_is_needed(self, client, top, bottom):
        assert (
            client.post(
                '/api/receipts/receipts/merge', data='{}', content_type='application/json'
            ).status_code
            == 401
        )


class TestQuote:
    def test_it_quotes_the_reread_and_writes_nothing(self, client, auth, funded_user, top, bottom):
        response = post(
            client, '/receipts/merge/quote', auth, {'ids': ids(top, bottom), 'reread': True}
        )

        assert response.status_code == 200
        assert response.json() == {'cost': 1, 'balance': 100}
        assert Receipt.objects.filter(pk=bottom.pk).exists() and get_balance(funded_user) == 100

    def test_without_a_reread_it_is_free_and_expected_cost_is_ignored(
        self, client, auth, top, bottom
    ):
        response = post(
            client, '/receipts/merge/quote', auth, {'ids': ids(top, bottom), 'expected_cost': 9}
        )

        assert response.status_code == 200 and response.json()['cost'] == 0
        assert Receipt.objects.filter(pk=bottom.pk).exists()

    def test_a_free_reread_is_quoted_as_free(self, client, auth, top, bottom):
        from ..models import ReceiptsSettings

        ReceiptsSettings.objects.update_or_create(pk=1, defaults={'price_per_file': 0})

        response = post(
            client, '/receipts/merge/quote', auth, {'ids': ids(top, bottom), 'reread': True}
        )

        assert response.json()['cost'] == 0 and Receipt.objects.filter(pk=bottom.pk).exists()

    def test_it_has_the_refusals_of_a_merge(self, client, auth, funded_user, top, bottom, freeze):
        assert (
            post(
                client, '/receipts/merge/quote', auth, {'ids': ids(top, bottom), 'reread': True}
            ).status_code
            == 402
        )
        Receipt.objects.filter(pk=bottom.pk).update(deleted_at=timezone.now())
        assert (
            post(client, '/receipts/merge/quote', auth, {'ids': ids(top, bottom)}).status_code
            == 400
        )
        assert (
            post(
                client, '/receipts/merge/quote', auth, {'ids': [str(uuid4()), str(uuid4())]}
            ).status_code
            == 404
        )

    def test_it_spends_only_the_view_budget_after_the_checks(
        self, client, auth, settings, top, bottom
    ):
        limit_rule(settings, 'RECEIPTS_MERGE_VIEW_USER', 1)
        Receipt.objects.filter(pk=bottom.pk).update(deleted_at=timezone.now())
        assert (
            post(client, '/receipts/merge/quote', auth, {'ids': ids(top, bottom)}).status_code
            == 400
        )
        Receipt.objects.filter(pk=bottom.pk).update(deleted_at=None)
        assert (
            post(client, '/receipts/merge/quote', auth, {'ids': ids(top, bottom)}).status_code
            == 200
        )

        response = post(client, '/receipts/merge/quote', auth, {'ids': ids(top, bottom)})

        assert response.status_code == 429
        # ... and the merge itself has its own budget.
        assert post(client, '/receipts/merge', auth, {'ids': ids(top, bottom)}).status_code == 200

    def test_a_token_is_needed(self, client, top, bottom):
        assert (
            client.post(
                '/api/receipts/receipts/merge/quote', data='{}', content_type='application/json'
            ).status_code
            == 401
        )


class TestFoldedIds:
    def test_getting_a_folded_receipt_is_a_404_that_names_the_one_that_took_it(
        self, client, auth, top, bottom
    ):
        merged = merging.merge_receipts(top.user, [top.pk, bottom.pk])

        response = get(client, f'/receipts/{bottom.pk}', auth)

        assert response.status_code == 404
        assert response.json()['merged_into'] == str(merged.pk)
        assert 'merged' in response.json()['detail']

    def test_a_receipt_that_never_existed_is_a_plain_404(self, client, auth, top):
        response = get(client, f'/receipts/{uuid4()}', auth)

        assert response.status_code == 404 and 'merged_into' not in response.json()

    def test_another_users_folded_id_is_a_plain_404(
        self, client, other_auth, top, bottom, other_user
    ):
        merging.merge_receipts(top.user, [top.pk, bottom.pk])

        response = get(client, f'/receipts/{bottom.pk}', other_auth)

        assert response.status_code == 404 and 'merged_into' not in response.json()

    def test_completing_an_upload_that_was_folded_answers_the_receipt_that_took_it(
        self, client, auth, top, bottom
    ):
        merged = merging.merge_receipts(top.user, [top.pk, bottom.pk])

        response = post(client, f'/uploads/{bottom.pk}/complete', auth)

        assert response.status_code == 200
        assert response.json()['id'] == str(merged.pk) and response.json()['page_count'] == 2

    def test_completing_an_unknown_upload_is_still_a_404(self, client, auth, top):
        assert post(client, f'/uploads/{uuid4()}/complete', auth).status_code == 404


class TestSplit:
    @pytest.fixture
    def merged(self, funded_user, top, bottom):
        return merging.merge_receipts(funded_user, [top.pk, bottom.pk])

    def test_it_splits_and_answers_both_sides(self, client, auth, merged, bottom):
        response = post(client, f'/receipts/{merged.pk}/split', auth, {'pages': [2]})

        assert response.status_code == 200
        body = response.json()
        assert body['receipt']['page_count'] == 1 and body['receipt']['merge_kind'] == ''
        (created,) = body['created']
        assert created['id'] == str(bottom.pk) and created['amount'] == '84.17'
        assert created['vendor'] == '' and created['status'] == 'needs_review'

    def test_refusals(self, client, auth, merged):
        url = f'/receipts/{merged.pk}/split'

        assert post(client, url, auth, {'pages': [1]}).status_code == 400
        assert post(client, url, auth, {'pages': [5]}).status_code == 400
        assert post(client, url, auth, {'pages': []}).status_code == 422
        assert post(client, url, auth, {'pages': [2], 'x': 1}).status_code == 422
        assert Receipt.objects.get(pk=merged.pk).page_count == 2

    def test_another_users_receipt_is_a_404(self, client, other_auth, merged):
        assert (
            post(client, f'/receipts/{merged.pk}/split', other_auth, {'pages': [2]}).status_code
            == 404
        )

    def test_a_trashed_receipt_must_be_restored_first(self, client, auth, merged):
        Receipt.objects.filter(pk=merged.pk).update(deleted_at=timezone.now())

        response = post(client, f'/receipts/{merged.pk}/split', auth, {'pages': [2]})

        assert response.status_code == 400 and 'Restore the receipt' in response.json()['detail']

    def test_the_rate_limit_is_charged_after_the_checks(self, client, auth, settings, merged):
        limit_rule(settings, 'RECEIPTS_MERGE_USER', 1)
        url = f'/receipts/{merged.pk}/split'
        assert post(client, url, auth, {'pages': [1]}).status_code == 400  # spends none

        assert post(client, url, auth, {'pages': [2]}).status_code == 200


class TestPagesOnTheReceipt:
    @pytest.fixture
    def merged(self, funded_user, top, bottom):
        return merging.merge_receipts(funded_user, [top.pk, bottom.pk])

    def test_a_receipt_of_one_page_lists_itself(self, client, auth, top):
        body = get(client, f'/receipts/{top.pk}', auth).json()

        assert body['page_count'] == 1 and body['merge_kind'] == ''
        assert [p['number'] for p in body['pages']] == [1]
        assert body['pages'][0]['original_filename'] == 'top.jpg'

    def test_the_list_carries_the_pages_in_one_query_for_all(
        self, client, auth, merged, make_receipt, django_assert_max_num_queries
    ):
        settled(make_receipt, vendor='A', data=distinct_jpeg(7))
        settled(make_receipt, vendor='B', data=distinct_jpeg(8))

        with django_assert_max_num_queries(8):
            body = get(client, '/receipts', auth, limit=10).json()

        by_id = {r['id']: r for r in body['results']}
        assert len(by_id[str(merged.pk)]['pages']) == 2

    def test_a_page_has_its_own_download_url(self, client, auth, merged, fake_storage):
        page = ReceiptPage.objects.get(receipt=merged)

        body = get(client, f'/receipts/{merged.pk}/file', auth, page=2).json()

        assert page.file_key in body['url'] and body['filename'] == 'bottom.jpg'
        first = get(client, f'/receipts/{merged.pk}/file', auth).json()
        assert merged.file_key in first['url'] and first['filename'] == 'top.jpg'
        inline = get(
            client, f'/receipts/{merged.pk}/file', auth, page=2, disposition='inline'
        ).json()
        assert page.file_key in inline['url'] and inline['disposition'] == 'inline'

    def test_a_page_that_does_not_exist_is_a_404(self, client, auth, merged, top):
        assert get(client, f'/receipts/{merged.pk}/file', auth, page=3).status_code == 404
        assert get(client, f'/receipts/{merged.pk}/file', auth, page=0).status_code == 404

    def test_the_amount_is_text_and_page_one_describes_the_file(self, client, auth, merged):
        body = get(client, f'/receipts/{merged.pk}', auth).json()

        assert body['amount'] == '84.17' and body['original_filename'] == 'top.jpg'
        assert Decimal(body['amount']) == Decimal('84.17')
