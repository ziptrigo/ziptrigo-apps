"""Putting the pages of a merged receipt in another order (`services/page_order.py`, the
thumbnails' drag and drop and `POST /receipts/{id}/pages/reorder`; issue #383 follow-up)."""

from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from ..models import FailureReason, Receipt, ReceiptPage, ReceiptStatus
from ..services import merging, pages
from ..services.page_order import check_reorder, reorder_pages
from .api_support import auth, limit_rule, other_auth, post  # noqa: F401
from .factories import create_inbound_email
from .merge_support import distinct_jpeg, settled

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


def names(receipt: Receipt) -> list[str]:
    return [page.original_filename for page in pages.list_pages(receipt)]


@pytest.fixture
def three(funded_user, make_receipt):
    """Three receipts merged into one: a.jpg (survivor, vendor A), b.jpg (amount), c.jpg."""
    a = settled(
        make_receipt,
        vendor='A Store',
        receipt_date=date(2026, 11, 28),
        minutes_ago=9,
        data=distinct_jpeg(1),
        original_filename='a.jpg',
    )
    b = settled(
        make_receipt,
        amount='12.50',
        status=ReceiptStatus.NEEDS_REVIEW,
        minutes_ago=5,
        data=distinct_jpeg(2),
        original_filename='b.jpg',
    )
    c = settled(
        make_receipt,
        vendor='C Store',
        status=ReceiptStatus.NEEDS_REVIEW,
        minutes_ago=1,
        data=distinct_jpeg(3),
        original_filename='c.jpg',
    )
    merged = merging.merge_receipts(funded_user, [a.pk, b.pk, c.pk])
    return merged, a, b, c


class TestMerge:
    def test_a_merge_keeps_page_ones_origin_once(self, funded_user, three, make_receipt):
        merged, a, _, _ = three

        assert merged.first_page_origin['id'] == str(a.pk)
        assert merged.first_page_origin['vendor'] == 'A Store'
        first = dict(merged.first_page_origin)
        extra = settled(make_receipt, vendor='D', data=distinct_jpeg(4), original_filename='d.jpg')

        again = merging.merge_receipts(funded_user, [merged.pk, extra.pk])

        assert again.first_page_origin == first  # not overwritten by the second merge

    def test_splitting_everything_clears_it(self, three):
        merged, *_ = three

        result = merging.split_receipt(merged, [2, 3])

        assert result.receipt.first_page_origin == {}


class TestReorder:
    def test_the_front_page_swaps_with_page_two_and_back(self, three):
        merged, a, b, c = three

        done = reorder_pages(merged, [2, 1, 3])

        assert names(done) == ['b.jpg', 'a.jpg', 'c.jpg']
        assert done.original_filename == 'b.jpg' and done.file_key == b.file_key
        assert done.sha256 == b.sha256 and done.size_bytes == b.size_bytes
        assert done.page_count == 3
        assert done.vendor == 'A Store'  # the details stay
        assert sorted(ReceiptPage.objects.values_list('number', flat=True)) == [2, 3]
        back = reorder_pages(done, [2, 1, 3])
        assert names(back) == ['a.jpg', 'b.jpg', 'c.jpg']
        assert back.file_key == a.file_key

    def test_any_permutation_of_three_or_more(self, funded_user, make_receipt):
        files = [
            settled(make_receipt, vendor='X', data=distinct_jpeg(n), original_filename=f'{n}.jpg')
            for n in range(1, 5)
        ]
        merged = merging.merge_receipts(funded_user, [f.pk for f in files])

        done = reorder_pages(merged, [3, 4, 1, 2])
        assert names(done) == ['3.jpg', '4.jpg', '1.jpg', '2.jpg']

        done = reorder_pages(done, [4, 3, 2, 1])
        assert names(done) == ['2.jpg', '1.jpg', '4.jpg', '3.jpg']
        assert [p.number for p in pages.list_pages(done)] == [1, 2, 3, 4]

    def test_nothing_is_read_billed_or_moved(self, funded_user, three, fake_storage):
        from apps.billing.services import get_balance

        from ..models import ReceiptsAccount

        merged, *_ = three
        before = ReceiptsAccount.objects.get(pk=funded_user.pk).stored_bytes
        balance = get_balance(funded_user)

        done = reorder_pages(merged, [3, 2, 1])

        assert done.status == merged.status
        assert get_balance(funded_user) == balance
        assert ReceiptsAccount.objects.get(pk=funded_user.pk).stored_bytes == before
        assert not fake_storage.deleted

    def test_the_identity_order_changes_nothing(self, three):
        merged, *_ = three
        before = Receipt.objects.get(pk=merged.pk).updated_at

        reorder_pages(merged, [1, 2, 3])

        assert Receipt.objects.get(pk=merged.pk).updated_at == before

    def test_the_inbound_email_travels_with_its_file(self, funded_user, make_receipt):
        email = create_inbound_email(funded_user)
        first = settled(make_receipt, vendor='A', data=distinct_jpeg(1))
        second = settled(
            make_receipt, vendor='B', data=distinct_jpeg(2), source='email', inbound_email=email
        )
        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])
        assert merged.inbound_email_id is None

        done = reorder_pages(merged, [2, 1])

        assert done.inbound_email_id == email.pk
        (page,) = ReceiptPage.objects.filter(receipt=done)
        assert page.inbound_email_id is None

    def test_split_after_a_reorder_gives_each_page_its_own_details(self, three):
        merged, a, b, c = three

        done = reorder_pages(merged, [3, 1, 2])  # c, a, b
        result = merging.split_receipt(done, [2, 3])

        by_file = {r.original_filename: r for r in result.created}
        assert set(by_file) == {'a.jpg', 'b.jpg'}
        assert by_file['b.jpg'].pk == b.pk and by_file['b.jpg'].amount == b.amount
        assert by_file['a.jpg'].vendor == 'A Store' and by_file['a.jpg'].pk != a.pk  # id is taken
        assert result.receipt.original_filename == 'c.jpg'
        # c's file is still in front: its pre-merge details and source are kept with it.
        assert result.receipt.first_page_origin['id'] == str(c.pk)
        assert result.receipt.first_page_source_id == c.pk
        assert pages.folded_into(c.user, c.pk) == merged.pk

    def test_a_page_moved_to_the_front_is_found_by_its_old_id(self, funded_user, three):
        merged, _, b, _ = three

        done = reorder_pages(merged, [2, 1, 3])

        assert done.first_page_source_id == b.pk
        assert pages.folded_into(funded_user, b.pk) == merged.pk
        # The survivor's own file has no source id of its own (its id is the receipt's).
        assert ReceiptPage.objects.get(receipt=done, number=2).source_receipt_id is None
        assert pages.folded_into(funded_user, three[1].pk) is None

    def test_a_receipt_merged_before_page_one_kept_an_origin(self, funded_user, three):
        merged, a, *_ = three
        Receipt.objects.filter(pk=merged.pk).update(first_page_origin={})
        merged.refresh_from_db()

        done = reorder_pages(merged, [2, 1, 3])
        (second,) = ReceiptPage.objects.filter(receipt=done, number=2)

        assert second.origin['vendor'] == 'A Store'  # the receipt as it was when it moved
        assert second.origin['id'] == str(done.pk)
        result = merging.split_receipt(done, [2])
        assert result.created[0].original_filename == 'a.jpg'

    def test_page_ones_failure_is_known_wherever_the_file_is(self, funded_user, make_receipt):
        bad = settled(
            make_receipt,
            vendor='A',
            status=ReceiptStatus.FAILED,
            failure_reason=FailureReason.UNSUPPORTED_TYPE,
            data=distinct_jpeg(1),
        )
        good = settled(make_receipt, vendor='B', data=distinct_jpeg(2))
        merged = merging.merge_receipts(funded_user, [bad.pk, good.pk])
        assert pages.unreadable_page(merged) == 1

        done = reorder_pages(merged, [2, 1])

        assert pages.unreadable_page(done) == 2

    def test_the_new_order_is_what_the_pages_are_listed_in(self, three):
        merged, *_ = three

        done = reorder_pages(merged, [2, 3, 1])

        assert [p.number for p in pages.list_pages(done)] == [1, 2, 3]
        assert pages.page_file(done, 3).original_filename == 'a.jpg'
        assert pages.total_bytes(done) == sum(p.size_bytes for p in pages.list_pages(done))


class TestMergingAReorderedReceipt:
    def test_both_old_ids_still_find_the_survivor_and_a_split_restores_each(
        self, funded_user, three, make_receipt
    ):
        merged, a, b, c = three
        reordered = reorder_pages(merged, [2, 1, 3])  # b in front; a's own file on page 2
        extra = settled(make_receipt, vendor='D', data=distinct_jpeg(4), original_filename='d.jpg')

        survivor = merging.merge_receipts(funded_user, [extra.pk, reordered.pk], keep_id=extra.pk)

        assert names(survivor) == ['d.jpg', 'b.jpg', 'a.jpg', 'c.jpg']
        # `reordered` is `merged` (id a); b was folded into it earlier.
        assert pages.folded_into(funded_user, b.pk) == survivor.pk
        assert pages.folded_into(funded_user, a.pk) == survivor.pk
        assert pages.folded_into(funded_user, c.pk) == survivor.pk
        result = merging.split_receipt(survivor, [2, 3, 4])
        by_file = {r.original_filename: r for r in result.created}
        assert by_file['b.jpg'].pk == b.pk and by_file['b.jpg'].amount == b.amount
        assert by_file['a.jpg'].vendor == 'A Store'
        assert by_file['c.jpg'].pk == c.pk
        assert result.receipt.original_filename == 'd.jpg'


class TestFrontOrigin:
    def test_a_file_the_site_cannot_read_is_recorded_when_it_leaves_the_front(self, three):
        merged, *_ = three
        Receipt.objects.filter(pk=merged.pk).update(first_page_origin={}, content_type='image/bmp')
        merged.refresh_from_db()

        done = reorder_pages(merged, [2, 1, 3])

        assert pages.unreadable_page(done) == 2

    def test_keeping_page_one_changes_only_the_update_time(self, three):
        merged, *_ = three
        before = Receipt.objects.get(pk=merged.pk)

        done = reorder_pages(merged, [1, 3, 2])

        assert names(done) == ['a.jpg', 'c.jpg', 'b.jpg']
        assert done.first_page_origin == before.first_page_origin
        assert done.first_page_source_id == before.first_page_source_id


class TestRefusals:
    @pytest.mark.parametrize('order', [[1, 2], [1, 1, 2], [0, 1, 2], [2, 3, 4], [1, 2, 3, 4]])
    def test_not_each_page_once(self, three, order):
        merged, *_ = three

        with pytest.raises(ValidationError, match='every page number'):
            reorder_pages(merged, order)

    def test_not_numbers(self, three):
        with pytest.raises(ValidationError, match='Send the page numbers'):
            check_reorder(three[0], ['a', 'b', 'c'])

    def test_one_page_the_trash_and_a_receipt_being_read(self, three, make_receipt):
        merged, *_ = three
        with pytest.raises(ValidationError, match='only one page'):
            reorder_pages(settled(make_receipt, vendor='Z'), [1, 2])
        Receipt.objects.filter(pk=merged.pk).update(status=ReceiptStatus.PROCESSING)
        merged.refresh_from_db()
        with pytest.raises(ValidationError, match='being read'):
            reorder_pages(merged, [2, 1, 3])
        Receipt.objects.filter(pk=merged.pk).update(
            status=ReceiptStatus.PROCESSED, deleted_at=timezone.now()
        )
        merged.refresh_from_db()
        with pytest.raises(ValidationError, match='Restore the receipt'):
            reorder_pages(merged, [2, 1, 3])
        assert names(merged) == ['a.jpg', 'b.jpg', 'c.jpg']

    def test_a_page_count_that_changed_since_it_was_read(self, three):
        merged, *_ = three
        stale = Receipt.objects.get(pk=merged.pk)
        merging.split_receipt(merged, [3])

        with pytest.raises(ValidationError, match='every page number'):
            reorder_pages(stale, [3, 2, 1])


class TestView:
    def url(self, receipt):
        return reverse('receipts:reorder-pages', args=[receipt.pk])

    def test_it_reorders_and_goes_back_to_the_same_file(self, web, three):
        merged, *_ = three

        response = web.post(self.url(merged), {'order': ['2', '1', '3'], 'current': '1'}, **HTMX)

        assert response.status_code == 200
        # The file that was page 1 is now page 2.
        assert response['HX-Redirect'] == f'{reverse("receipts:detail", args=[merged.pk])}?page=2'
        assert names(Receipt.objects.get(pk=merged.pk)) == ['b.jpg', 'a.jpg', 'c.jpg']

    def test_the_file_shown_at_page_one_again_goes_to_the_plain_url(self, web, three):
        merged, *_ = three

        response = web.post(self.url(merged), {'order': ['2', '1', '3'], 'current': '2'}, **HTMX)

        assert response['HX-Redirect'] == reverse('receipts:detail', args=[merged.pk])

    def test_a_refusal_is_a_422_in_the_slot(self, web, three):
        merged, *_ = three

        response = web.post(self.url(merged), {'order': ['1', '1', '3']}, **HTMX)

        assert response.status_code == 422 and response['HX-Retarget'] == '#page-order-msg'
        assert 'every page number' in response.content.decode()
        assert names(Receipt.objects.get(pk=merged.pk)) == ['a.jpg', 'b.jpg', 'c.jpg']

    def test_a_service_refusal_without_htmx_is_a_flash_and_a_redirect(
        self, web, three, monkeypatch
    ):
        merged, *_ = three

        def refuse(*args, **kwargs):
            raise ValidationError('This receipt was changed. Reload it.')

        monkeypatch.setattr('apps.receipts.views.merge.reorder_pages', refuse)

        response = web.post(self.url(merged), {'order': ['2', '1', '3']})

        assert response.status_code == 302
        assert response['Location'] == reverse('receipts:detail', args=[merged.pk])

    def test_another_users_and_a_trashed_receipt_are_404s(self, web, three, django_user_model):
        merged, *_ = three
        Receipt.objects.filter(pk=merged.pk).update(deleted_at=timezone.now())
        assert web.post(self.url(merged), {'order': ['2', '1', '3']}, **HTMX).status_code == 404
        Receipt.objects.filter(pk=merged.pk).update(deleted_at=None)
        web.logout()
        stranger = django_user_model.objects.create_user(email='s@x.org', password='pw-123456!')
        web.force_login(stranger)
        assert web.post(self.url(merged), {'order': ['2', '1', '3']}, **HTMX).status_code == 404

    def test_the_rate_limit_is_charged_only_for_a_change(self, web, three, settings):
        merged, *_ = three
        limit_rule(settings, 'RECEIPTS_REORDER_USER', 1)

        same = web.post(self.url(merged), {'order': ['1', '2', '3']}, **HTMX)
        first = web.post(self.url(merged), {'order': ['2', '1', '3']}, **HTMX)
        second = web.post(self.url(merged), {'order': ['2', '1', '3']}, **HTMX)

        assert same.status_code == first.status_code == 200
        assert second.status_code == 429
        assert names(Receipt.objects.get(pk=merged.pk)) == ['b.jpg', 'a.jpg', 'c.jpg']

    def test_the_page_offers_the_handles_only_when_it_can(self, web, three, make_receipt):
        merged, *_ = three

        page = web.get(reverse('receipts:detail', args=[merged.pk])).content.decode()
        single = web.get(
            reverse('receipts:detail', args=[settled(make_receipt, vendor='Z').pk])
        ).content.decode()
        Receipt.objects.filter(pk=merged.pk).update(deleted_at=timezone.now())
        trashed = web.get(reverse('receipts:detail', args=[merged.pk])).content.decode()

        assert 'data-page-order' in page and page.count('Move page') == 3
        assert 'Sortable.min.js' in page
        assert 'data-page-order' not in single and 'data-page-order' not in trashed


class TestApi:
    def url(self, receipt):
        return f'/receipts/{receipt.pk}/pages/reorder'

    def test_it_reorders_and_answers_the_receipt(self, client, auth, three):
        merged, _, b, _ = three

        response = post(client, self.url(merged), auth, {'order': [2, 1, 3]})

        assert response.status_code == 200
        body = response.json()
        assert [p['original_filename'] for p in body['pages']] == ['b.jpg', 'a.jpg', 'c.jpg']
        assert body['original_filename'] == 'b.jpg' and body['sha256'] == b.sha256
        assert body['page_count'] == 3 and body['vendor'] == 'A Store'

    def test_refusals(self, client, auth, three, make_receipt):
        merged, *_ = three
        url = self.url(merged)

        assert post(client, url, auth, {'order': [1, 1, 3]}).status_code == 400
        assert post(client, url, auth, {'order': [1, 2]}).status_code == 400
        assert post(client, url, auth, {'order': [1]}).status_code == 422
        assert post(client, url, auth, {'order': [2, 1, 3], 'x': 1}).status_code == 422
        only = settled(make_receipt, vendor='Z')
        assert post(client, self.url(only), auth, {'order': [1, 2]}).status_code == 400
        Receipt.objects.filter(pk=merged.pk).update(deleted_at=timezone.now())
        assert post(client, url, auth, {'order': [2, 1, 3]}).status_code == 400
        Receipt.objects.filter(pk=merged.pk).update(deleted_at=None)
        assert names(Receipt.objects.get(pk=merged.pk)) == ['a.jpg', 'b.jpg', 'c.jpg']

    def test_another_users_receipt_is_a_404(self, client, other_auth, three):
        assert post(client, self.url(three[0]), other_auth, {'order': [2, 1, 3]}).status_code == 404

    def test_a_refused_request_and_a_no_op_spend_no_budget(self, client, auth, three, settings):
        merged, *_ = three
        limit_rule(settings, 'RECEIPTS_REORDER_USER', 1)

        assert post(client, self.url(merged), auth, {'order': [1, 1, 3]}).status_code == 400
        assert post(client, self.url(merged), auth, {'order': [1, 2, 3]}).status_code == 200
        assert post(client, self.url(merged), auth, {'order': [2, 1, 3]}).status_code == 200
        assert post(client, self.url(merged), auth, {'order': [2, 1, 3]}).status_code == 429
