"""Merging receipts into one with several pages, and splitting them again (issue #383)."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.http import Http404
from django.utils import timezone

from apps.billing.services import InsufficientCreditsError, get_balance

from ..models import (
    MAX_PAGES,
    InboundEmail,
    MergeKind,
    Receipt,
    ReceiptPage,
    ReceiptsAccount,
    ReceiptSource,
    ReceiptStatus,
)
from ..services import actions, lifecycle, merging, pages
from ..services.errors import AccountFrozenError, MergeCostChangedError
from .factories import create_inbound_email, create_receipt, create_vendor
from .merge_support import distinct_jpeg, settled

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def pair(make_receipt):
    """Two halves of one receipt: the top has the store and the date, the bottom the total."""
    top = settled(
        make_receipt,
        vendor="Trader Joe's",
        receipt_date=date(2026, 11, 28),
        minutes_ago=5,
        data=distinct_jpeg(1),
        original_filename='top.jpg',
    )
    bottom = settled(
        make_receipt,
        amount='84.17',
        status=ReceiptStatus.NEEDS_REVIEW,
        minutes_ago=1,
        data=distinct_jpeg(2),
        original_filename='bottom.jpg',
    )
    return top, bottom


class TestMerge:
    def test_the_second_receipt_becomes_page_two_and_the_details_are_combined(
        self, funded_user, pair
    ):
        top, bottom = pair

        merged = merging.merge_receipts(funded_user, [top.pk, bottom.pk])

        assert merged.pk == top.pk and merged.page_count == 2
        assert merged.vendor == "Trader Joe's"
        assert merged.amount == Decimal('84.17') and merged.currency == 'USD'
        assert merged.receipt_date == date(2026, 11, 28)
        assert merged.status == ReceiptStatus.PROCESSED  # vendor, amount and date are all set
        assert merged.processed_at is not None
        assert not Receipt.objects.filter(pk=bottom.pk).exists()
        page = ReceiptPage.objects.get(receipt=merged)
        assert page.number == 2 and page.original_filename == 'bottom.jpg'
        assert page.origin['id'] == str(bottom.pk) and page.origin['amount'] == '84.17'
        assert merged.merge_kind == MergeKind.MANUAL and merged.merged_at is not None
        assert merged.merge_seen_at is not None  # the user did it: no notice
        assert merged.last_page_at == bottom.created_at

    def test_nothing_is_copied_or_billed(self, funded_user, fake_storage, pair):
        top, bottom = pair
        before = ReceiptsAccount.objects.get(pk=funded_user.pk).stored_bytes
        objects = dict(fake_storage.objects)

        merging.merge_receipts(funded_user, [top.pk, bottom.pk])

        assert ReceiptsAccount.objects.get(pk=funded_user.pk).stored_bytes == before
        assert fake_storage.objects == objects and not fake_storage.deleted
        assert get_balance(funded_user) == 100

    def test_the_page_order_is_the_order_given_and_the_first_survives(self, funded_user, pair):
        top, bottom = pair

        merged = merging.merge_receipts(funded_user, [bottom.pk, top.pk])

        assert merged.pk == bottom.pk
        assert [p.original_filename for p in pages.list_pages(merged)] == [
            'bottom.jpg',
            'top.jpg',
        ]
        assert merged.vendor == "Trader Joe's"  # the details of the first win; empty ones fill in

    def test_keep_says_whose_details_win(self, funded_user, make_receipt):
        first = settled(make_receipt, vendor='Costco', amount='10.00', data=distinct_jpeg(1))
        second = settled(make_receipt, vendor='Shell', amount='20.00', data=distinct_jpeg(2))

        merged = merging.merge_receipts(funded_user, [first.pk, second.pk], keep_id=second.pk)

        assert merged.pk == first.pk  # the first survives (page 1) whoever's details win
        assert merged.vendor == 'Shell' and merged.amount == Decimal('20.00')

    def test_the_amount_brings_its_currency(self, funded_user, make_receipt):
        first = settled(make_receipt, vendor='Costco', data=distinct_jpeg(1), currency='USD')
        second = settled(make_receipt, vendor='Costco', amount='9.00', data=distinct_jpeg(2))
        Receipt.objects.filter(pk=second.pk).update(currency='EUR')

        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])

        assert (merged.amount, merged.currency) == (Decimal('9.00'), 'EUR')

    def test_notes_are_joined_and_edited_fields_are_kept_edited(self, funded_user, make_receipt):
        first = settled(
            make_receipt, vendor='A', notes='for the trip', user_edited_fields=['vendor']
        )
        second = settled(
            make_receipt,
            vendor='B',
            amount='5.00',
            notes='refund pending',
            user_edited_fields=['amount'],
            data=distinct_jpeg(2),
        )

        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])

        assert merged.notes == 'for the trip\n\nrefund pending'
        assert merged.user_edited_fields == ['vendor', 'amount']

    def test_notes_too_long_to_combine_are_refused_and_nothing_changes(
        self, funded_user, make_receipt
    ):
        first = settled(make_receipt, vendor='A', notes='x' * 3000)
        second = settled(make_receipt, vendor='A', notes='y' * 3000, data=distinct_jpeg(2))

        with pytest.raises(ValidationError, match='too long to combine'):
            merging.merge_receipts(funded_user, [first.pk, second.pk])

        assert Receipt.objects.filter(pk__in=[first.pk, second.pk]).count() == 2
        assert not ReceiptPage.objects.exists()

    def test_missing_fields_leave_it_for_review_and_a_failed_receipt_is_not_failed_after(
        self, funded_user, make_receipt
    ):
        first = settled(
            make_receipt,
            status=ReceiptStatus.FAILED,
            failure_reason='not_a_receipt',
        )
        second = settled(make_receipt, vendor='Shell', data=distinct_jpeg(2))

        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])

        assert merged.status == ReceiptStatus.NEEDS_REVIEW and merged.failure_reason == ''
        assert merged.vendor == 'Shell'

    def test_three_receipts_and_a_merged_one_keep_every_page_in_order(
        self, funded_user, make_receipt
    ):
        a = settled(make_receipt, vendor='X', data=distinct_jpeg(1), original_filename='a.jpg')
        b = settled(make_receipt, vendor='X', data=distinct_jpeg(2), original_filename='b.jpg')
        c = settled(make_receipt, vendor='X', data=distinct_jpeg(3), original_filename='c.jpg')
        d = settled(make_receipt, vendor='X', data=distinct_jpeg(4), original_filename='d.jpg')
        bc = merging.merge_receipts(funded_user, [b.pk, c.pk])

        merged = merging.merge_receipts(funded_user, [a.pk, bc.pk, d.pk])

        assert merged.pk == a.pk and merged.page_count == 4
        assert [(p.number, p.original_filename) for p in pages.list_pages(merged)] == [
            (1, 'a.jpg'),
            (2, 'b.jpg'),
            (3, 'c.jpg'),
            (4, 'd.jpg'),
        ]
        assert sorted(ReceiptPage.objects.values_list('number', flat=True)) == [2, 3, 4]
        assert Receipt.objects.filter(user=funded_user).count() == 1

    def test_the_vendor_a_receipt_leaves_is_dropped_when_unvetted_and_unused(
        self, funded_user, make_receipt
    ):
        keep_vendor = create_vendor(funded_user, 'Costco', vetted=True)
        other_vendor = create_vendor(funded_user, 'Costco Wholesale Inc')
        first = settled(make_receipt, vendor='Costco', vendor_ref=keep_vendor)
        second = settled(
            make_receipt,
            vendor='Costco Wholesale Inc',
            vendor_ref=other_vendor,
            data=distinct_jpeg(2),
        )

        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])

        assert merged.vendor_ref_id == keep_vendor.pk
        from ..models import Vendor

        assert not Vendor.objects.filter(pk=other_vendor.pk).exists()
        assert Vendor.objects.filter(pk=keep_vendor.pk).exists()

    def test_a_flag_that_pointed_at_a_folded_receipt_is_cleared(self, funded_user, make_receipt):
        first = settled(make_receipt, vendor='A', amount='5.00')
        second = settled(make_receipt, vendor='A', amount='5.00', data=distinct_jpeg(2))
        third = settled(
            make_receipt,
            vendor='Z',
            amount='1.00',
            possible_duplicate_of=second,
            data=distinct_jpeg(3),
        )

        merging.merge_receipts(funded_user, [first.pk, second.pk])

        third.refresh_from_db()
        assert third.possible_duplicate_of_id is None

    def test_the_merged_receipt_is_not_flagged_as_a_duplicate_of_its_other_half(
        self, funded_user, make_receipt
    ):
        first = settled(make_receipt, vendor='A', amount='5.00', receipt_date=date(2026, 1, 2))
        second = settled(
            make_receipt,
            vendor='A',
            amount='5.00',
            receipt_date=date(2026, 1, 2),
            data=distinct_jpeg(2),
            possible_duplicate_of=first,
        )

        merged = merging.merge_receipts(funded_user, [second.pk, first.pk])

        assert merged.possible_duplicate_of_id is None

    def test_the_stripped_email_of_a_folded_receipt_stays_with_the_pages(
        self, funded_user, make_receipt, fake_storage
    ):
        email_a = create_inbound_email(funded_user, raw_key='k/a.eml', size_bytes=10)
        email_b = create_inbound_email(funded_user, raw_key='k/b.eml', size_bytes=10)
        fake_storage.seed('k/a.eml', b'a')
        fake_storage.seed('k/b.eml', b'b')
        first = settled(make_receipt, vendor='A', inbound_email=email_a, source=ReceiptSource.EMAIL)
        second = settled(
            make_receipt,
            vendor='A',
            inbound_email=email_b,
            source=ReceiptSource.EMAIL,
            data=distinct_jpeg(2),
        )
        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])
        assert ReceiptPage.objects.get(receipt=merged).inbound_email_id == email_b.pk

        Receipt.objects.filter(pk=merged.pk).update(deleted_at=timezone.now())
        assert lifecycle.purge_receipt(merged)

        # Both emails' `.eml` objects go with the one receipt that held their files.
        assert 'k/a.eml' not in fake_storage.objects and 'k/b.eml' not in fake_storage.objects
        assert InboundEmail.objects.get(pk=email_b.pk).raw_key == ''


class TestRefusals:
    def test_fewer_than_two_receipts(self, funded_user, make_receipt):
        only = settled(make_receipt, vendor='A')

        with pytest.raises(ValidationError, match='at least two'):
            merging.merge_receipts(funded_user, [only.pk, only.pk])

    def test_too_many_receipts(self, funded_user):
        with pytest.raises(ValidationError, match='at most'):
            merging.check_merge(funded_user, [uuid4() for _ in range(MAX_PAGES + 1)])

    def test_another_users_receipt_is_a_404_and_nothing_is_merged(
        self, funded_user, other_user, make_receipt, fake_storage
    ):
        mine = settled(make_receipt, vendor='A')
        theirs = create_receipt(other_user, fake_storage, status=ReceiptStatus.PROCESSED)

        with pytest.raises(Http404):
            merging.merge_receipts(funded_user, [mine.pk, theirs.pk])

        assert Receipt.objects.filter(pk__in=[mine.pk, theirs.pk]).count() == 2

    def test_an_unfinished_upload_is_a_404(self, funded_user, make_receipt):
        mine = settled(make_receipt, vendor='A')
        unfinished = make_receipt(uploaded=False)

        with pytest.raises(Http404):
            merging.check_merge(funded_user, [mine.pk, unfinished.pk])

    def test_a_trashed_receipt(self, funded_user, pair):
        top, bottom = pair
        Receipt.objects.filter(pk=bottom.pk).update(deleted_at=timezone.now())

        with pytest.raises(ValidationError, match='in the Trash'):
            merging.merge_receipts(funded_user, [top.pk, bottom.pk])

    @pytest.mark.parametrize(
        'status',
        [ReceiptStatus.RECEIVED, ReceiptStatus.PROCESSING, ReceiptStatus.WAITING_FOR_CREDITS],
    )
    def test_a_receipt_still_being_read(self, funded_user, pair, status):
        top, bottom = pair
        Receipt.objects.filter(pk=bottom.pk).update(status=status)

        with pytest.raises(ValidationError, match='still being read'):
            merging.merge_receipts(funded_user, [top.pk, bottom.pk])

    def test_more_pages_than_a_receipt_can_have(self, funded_user, make_receipt):
        a = settled(make_receipt, vendor='A')
        b = settled(make_receipt, vendor='A', data=distinct_jpeg(2))
        Receipt.objects.filter(pk=a.pk).update(page_count=MAX_PAGES)

        with pytest.raises(ValidationError, match=f'at most {MAX_PAGES} pages'):
            merging.merge_receipts(funded_user, [a.pk, b.pk])

    def test_keep_must_be_one_of_them(self, funded_user, pair):
        top, bottom = pair

        with pytest.raises(ValidationError, match='keeps its details'):
            merging.merge_receipts(funded_user, [top.pk, bottom.pk], keep_id=uuid4())

    def test_a_receipt_that_moved_to_another_vendor_since_it_was_read_is_refused_under_the_lock(
        self, funded_user, make_receipt
    ):
        vendor_a = create_vendor(funded_user, 'A')
        vendor_b = create_vendor(funded_user, 'B')
        first = settled(make_receipt, vendor='A', vendor_ref=vendor_a)
        second = settled(make_receipt, vendor='A', vendor_ref=vendor_a, data=distinct_jpeg(2))
        plan = merging.check_merge(funded_user, [first.pk, second.pk])
        Receipt.objects.filter(pk=second.pk).update(vendor_ref=vendor_b)  # a merge elsewhere

        with pytest.raises(ValidationError, match='changed in another tab'):
            merging.merge_receipts(funded_user, [first.pk, second.pk], plan=plan)

        assert Receipt.objects.filter(pk__in=[first.pk, second.pk]).count() == 2

    def test_a_receipt_trashed_since_it_was_read_is_refused_under_the_lock(self, funded_user, pair):
        top, bottom = pair
        plan = merging.check_merge(funded_user, [top.pk, bottom.pk])
        Receipt.objects.filter(pk=bottom.pk).update(deleted_at=timezone.now())

        with pytest.raises(ValidationError, match='in the Trash'):
            merging.merge_receipts(funded_user, [top.pk, bottom.pk], plan=plan)

        assert not ReceiptPage.objects.exists()

    def test_merging_twice_finds_the_folded_receipt_gone(self, funded_user, pair):
        top, bottom = pair
        merging.merge_receipts(funded_user, [top.pk, bottom.pk])

        with pytest.raises(Http404):
            merging.merge_receipts(funded_user, [top.pk, bottom.pk])

    def test_the_locks_are_taken_vendors_first_then_receipts_in_key_order(
        self, funded_user, make_receipt, monkeypatch
    ):
        vendor = create_vendor(funded_user, 'A')
        first = settled(make_receipt, vendor='A', vendor_ref=vendor)
        second = settled(make_receipt, vendor='A', vendor_ref=vendor, data=distinct_jpeg(2))
        order: list[str] = []
        real_lock = merging.lock_vendor
        monkeypatch.setattr(
            merging, 'lock_vendor', lambda vid: order.append('vendor') or real_lock(vid)
        )
        from django.db.models.query import QuerySet

        real = QuerySet.select_for_update

        def spy(self, *args, **kwargs):
            if self.model is Receipt:
                order.append('receipts')
            return real(self, *args, **kwargs)

        monkeypatch.setattr(QuerySet, 'select_for_update', spy)

        merging.merge_receipts(funded_user, [first.pk, second.pk])

        assert order.index('vendor') < order.index('receipts')


class TestRereadAllPages:
    def test_it_is_a_rerun_with_the_same_price_and_the_ai_gets_every_page(
        self, funded_user, make_receipt, fake_ai
    ):
        from ..services import processing

        first = settled(make_receipt, vendor='A', data=distinct_jpeg(1))
        second = settled(make_receipt, amount='9.00', data=distinct_jpeg(2))

        merged = merging.merge_receipts(
            funded_user, [first.pk, second.pk], reread=True, expected_cost=1
        )

        assert merged.status == ReceiptStatus.RECEIVED
        processing.process(str(merged.pk))
        merged.refresh_from_db()
        assert merged.status == ReceiptStatus.PROCESSED
        request = fake_ai.calls[-1]
        assert request.pages == 2 and len(request.images) == 2
        assert get_balance(funded_user) == 99  # the price of one reading, charged by the claim

    def test_a_different_price_than_confirmed_merges_and_charges_nothing(self, funded_user, pair):
        top, bottom = pair

        with pytest.raises(MergeCostChangedError) as excinfo:
            merging.merge_receipts(funded_user, [top.pk, bottom.pk], reread=True, expected_cost=7)

        assert excinfo.value.cost == 1
        assert Receipt.objects.filter(pk=bottom.pk).exists() and get_balance(funded_user) == 100

    def test_without_a_reread_the_confirmed_cost_is_zero(self, funded_user, pair):
        top, bottom = pair

        with pytest.raises(MergeCostChangedError):
            merging.merge_receipts(funded_user, [top.pk, bottom.pk], expected_cost=3)

        merging.merge_receipts(funded_user, [top.pk, bottom.pk], expected_cost=0)

    def test_a_frozen_account_cannot_reread(self, funded_user, pair, freeze):
        top, bottom = pair

        with pytest.raises(AccountFrozenError):
            merging.merge_receipts(funded_user, [top.pk, bottom.pk], reread=True)

        merging.merge_receipts(funded_user, [top.pk, bottom.pk])  # merging alone is fine

    def test_too_few_credits(self, user, fake_storage):
        mine = create_receipt(user, fake_storage, status=ReceiptStatus.PROCESSED, vendor='A')
        other = create_receipt(
            user, fake_storage, status=ReceiptStatus.PROCESSED, data=distinct_jpeg(2)
        )

        with pytest.raises(InsufficientCreditsError):
            merging.merge_receipts(user, [mine.pk, other.pk], reread=True)

        assert Receipt.objects.filter(pk=other.pk).exists()

    def test_a_file_that_can_never_be_read_again_refuses_the_reread(self, funded_user, pair):
        top, bottom = pair
        Receipt.objects.filter(pk=bottom.pk).update(
            status=ReceiptStatus.FAILED, failure_reason='too_large'
        )

        with pytest.raises(ValidationError, match="Page 2 can't be read again"):
            merging.merge_receipts(funded_user, [top.pk, bottom.pk], reread=True)

    def test_a_merged_receipt_with_an_unreadable_page_cannot_be_read_again(
        self, funded_user, make_receipt
    ):
        good = settled(make_receipt, vendor='A', data=distinct_jpeg(1))
        bad = settled(make_receipt, amount='9.00', data=distinct_jpeg(2))
        Receipt.objects.filter(pk=bad.pk).update(
            status=ReceiptStatus.FAILED, failure_reason='unsupported_type'
        )
        merged = merging.merge_receipts(funded_user, [good.pk, bad.pk])
        merged.refresh_from_db()
        assert merged.status != ReceiptStatus.FAILED and merged.failure_reason == ''
        page = ReceiptPage.objects.get(receipt=merged)
        assert page.origin['failure_reason'] == 'unsupported_type'  # kept in the page's origin

        with pytest.raises(ValidationError, match="Page 2 can't be read again"):
            actions.reprocess(merged)

        merged.refresh_from_db()
        assert merged.status != ReceiptStatus.RECEIVED and get_balance(funded_user) == 100
        # ... and merging it into something else with a re-read says which page it will be.
        third = settled(make_receipt, vendor='A', data=distinct_jpeg(3))
        with pytest.raises(ValidationError, match="Page 2 can't be read again"):
            merging.check_merge(funded_user, [merged.pk, third.pk], reread=True)
        with pytest.raises(ValidationError, match="Page 3 can't be read again"):
            merging.check_merge(funded_user, [third.pk, merged.pk], reread=True)
        # Without a re-read it merges, and the page stays unreadable.
        again = merging.merge_receipts(funded_user, [third.pk, merged.pk])
        assert pages.unreadable_page(again) == 3

    def test_the_position_in_the_message_counts_the_pages_before_it(
        self, funded_user, make_receipt
    ):
        first = settled(make_receipt, vendor='A', data=distinct_jpeg(1))
        second = settled(make_receipt, vendor='A', data=distinct_jpeg(2))
        bad = settled(make_receipt, amount='9.00', data=distinct_jpeg(3))
        Receipt.objects.filter(pk=bad.pk).update(
            status=ReceiptStatus.FAILED, failure_reason='too_large'
        )

        with pytest.raises(ValidationError, match="Page 3 can't be read again"):
            merging.check_merge(funded_user, [first.pk, second.pk, bad.pk], reread=True)

    def test_a_page_that_cannot_be_read_fails_the_receipt_and_refunds(
        self, funded_user, make_receipt, fake_storage
    ):
        from ..services import processing

        first = settled(make_receipt, vendor='A', data=distinct_jpeg(1))
        second = settled(make_receipt, amount='9.00', data=distinct_jpeg(2))
        merged = merging.merge_receipts(funded_user, [first.pk, second.pk], reread=True)
        page = ReceiptPage.objects.get(receipt=merged)
        del fake_storage.objects[page.file_key]

        processing.process(str(merged.pk))

        merged.refresh_from_db()
        assert merged.status == ReceiptStatus.FAILED
        assert 'page 2' in merged.last_error
        assert get_balance(funded_user) == 100  # charged and refunded


class TestPurgeAndDelete:
    def test_every_pages_objects_go_and_the_bytes_are_freed(
        self, funded_user, make_receipt, fake_storage
    ):
        first = settled(make_receipt, vendor='A', data=distinct_jpeg(1))
        second = settled(make_receipt, vendor='A', data=distinct_jpeg(2))
        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])
        page = ReceiptPage.objects.get(receipt=merged)
        assert ReceiptsAccount.objects.get(pk=funded_user.pk).stored_bytes > 0
        actions.trash(merged)

        actions.delete_forever(merged)

        assert merged.file_key not in fake_storage.objects
        assert page.file_key not in fake_storage.objects
        assert ReceiptsAccount.objects.get(pk=funded_user.pk).stored_bytes == 0
        assert not ReceiptPage.objects.exists()

    def test_trashing_a_merged_receipt_trashes_its_pages_with_it(self, funded_user, pair):
        top, bottom = pair
        merged = merging.merge_receipts(funded_user, [top.pk, bottom.pk])

        actions.trash(merged)
        restored = actions.restore(merged)

        assert restored.deleted_at is None and restored.page_count == 2
        assert ReceiptPage.objects.filter(receipt=merged).count() == 1


class TestSplit:
    def test_a_page_becomes_a_receipt_again_with_the_details_it_had(self, funded_user, pair):
        top, bottom = pair
        merged = merging.merge_receipts(funded_user, [top.pk, bottom.pk])

        result = merging.split_receipt(merged, [2])

        (restored,) = result.created
        assert restored.pk == bottom.pk  # its old id is free again
        assert restored.amount == Decimal('84.17') and restored.vendor == ''
        assert restored.status == ReceiptStatus.NEEDS_REVIEW
        assert restored.created_at == bottom.created_at
        assert restored.original_filename == 'bottom.jpg' and restored.page_count == 1
        assert restored.merge_blocked and restored.duplicate_dismissed
        assert restored.file_key == bottom.file_key
        assert result.receipt.page_count == 1 and result.receipt.merge_blocked
        assert result.receipt.merge_kind == '' and result.receipt.merged_at is None
        assert not ReceiptPage.objects.exists()

    def test_nothing_is_billed_and_no_bytes_move(self, funded_user, fake_storage, pair):
        top, bottom = pair
        merged = merging.merge_receipts(funded_user, [top.pk, bottom.pk])
        before = ReceiptsAccount.objects.get(pk=funded_user.pk).stored_bytes

        merging.split_receipt(merged, [2])

        assert ReceiptsAccount.objects.get(pk=funded_user.pk).stored_bytes == before
        assert not fake_storage.deleted and get_balance(funded_user) == 100

    def test_the_pages_that_stay_are_numbered_again(self, funded_user, make_receipt):
        receipts = [
            settled(make_receipt, vendor='X', data=distinct_jpeg(n), original_filename=f'{n}.jpg')
            for n in range(1, 5)
        ]
        merged = merging.merge_receipts(funded_user, [r.pk for r in receipts])

        result = merging.split_receipt(merged, [2, 4])

        assert [p.original_filename for p in pages.list_pages(result.receipt)] == ['1.jpg', '3.jpg']
        assert [r.original_filename for r in result.created] == ['2.jpg', '4.jpg']
        assert result.receipt.page_count == 2
        assert result.receipt.merge_kind == MergeKind.MANUAL  # still merged

    def test_the_old_id_is_not_reused_when_taken(self, funded_user, fake_storage, pair):
        top, bottom = pair
        merged = merging.merge_receipts(funded_user, [top.pk, bottom.pk])
        create_receipt(funded_user, fake_storage, id=bottom.pk, store=False)

        result = merging.split_receipt(merged, [2])

        assert result.created[0].pk != bottom.pk

    def test_a_vendor_that_is_gone_is_left_empty_but_the_name_stays(
        self, funded_user, make_receipt
    ):
        vendor = create_vendor(funded_user, 'Acme')
        first = settled(make_receipt, vendor='Other')
        second = settled(make_receipt, vendor='Acme', vendor_ref=vendor, data=distinct_jpeg(2))
        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])
        vendor.delete()

        restored = merging.split_receipt(merged, [2]).created[0]

        assert restored.vendor == 'Acme' and restored.vendor_ref_id is None

    def test_a_renamed_vendor_is_restored_under_its_current_name(self, funded_user, make_receipt):
        from apps.vendors.services import rename_vendor

        vendor = create_vendor(funded_user, 'Acme', vetted=True)
        first = settled(make_receipt, vendor='Other')
        second = settled(make_receipt, vendor='Acme', vendor_ref=vendor, data=distinct_jpeg(2))
        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])
        rename_vendor(vendor, 'Acme Corp')

        restored = merging.split_receipt(merged, [2]).created[0]

        assert restored.vendor_ref_id == vendor.pk
        assert restored.vendor == 'Acme Corp'  # `Receipt.vendor` equals its vendor's name

    def test_refusals(self, funded_user, pair):
        top, bottom = pair
        merged = merging.merge_receipts(funded_user, [top.pk, bottom.pk])

        with pytest.raises(ValidationError, match='Page 1 stays'):
            merging.split_receipt(merged, [1])
        with pytest.raises(ValidationError, match='no such page'):
            merging.split_receipt(merged, [3])
        with pytest.raises(ValidationError, match='at least one page'):
            merging.split_receipt(merged, [])
        with pytest.raises(ValidationError, match='Choose the pages'):
            merging.split_receipt(merged, ['x'])
        Receipt.objects.filter(pk=merged.pk).update(deleted_at=timezone.now())
        merged.refresh_from_db()
        with pytest.raises(ValidationError, match='Restore the receipt'):
            merging.split_receipt(merged, [2])

    def test_a_receipt_with_one_page_cannot_be_split(self, funded_user, make_receipt):
        only = settled(make_receipt, vendor='A')

        with pytest.raises(ValidationError, match='no such page'):
            merging.split_receipt(only, [2])

    def test_a_merge_then_a_split_then_a_merge_again_works(self, funded_user, pair):
        top, bottom = pair
        merged = merging.merge_receipts(funded_user, [top.pk, bottom.pk])
        result = merging.split_receipt(merged, [2])

        again = merging.merge_receipts(funded_user, [result.receipt.pk, result.created[0].pk])

        assert again.page_count == 2 and again.merge_blocked  # the automatic one stays away


class TestCandidates:
    def test_likely_ones_come_first_then_the_near_then_the_rest(self, funded_user, make_receipt):
        base = settled(
            make_receipt, vendor='Costco', receipt_date=date(2026, 11, 26), minutes_ago=60
        )
        likely = settled(make_receipt, amount='212.40', minutes_ago=59, data=distinct_jpeg(2))
        near_other = settled(
            make_receipt, vendor='Shell', amount='41.00', minutes_ago=180, data=distinct_jpeg(3)
        )
        far = settled(
            make_receipt,
            vendor='Costco',
            amount='88.10',
            minutes_ago=60 * 24 * 14,
            data=distinct_jpeg(4),
        )

        found = merging.merge_candidates(base)

        assert [c.receipt.pk for c in found] == [likely.pk, near_other.pk, far.pk]
        assert [(c.likely, c.near) for c in found] == [(True, True), (False, True), (False, False)]
        assert found[0].when.endswith('after') and found[2].when.endswith('before')

    def test_receipts_still_being_read_and_the_trash_are_not_offered(
        self, funded_user, make_receipt
    ):
        base = settled(make_receipt, vendor='A')
        settled(make_receipt, vendor='A', status=ReceiptStatus.PROCESSING, data=distinct_jpeg(2))
        settled(make_receipt, vendor='A', deleted_at=timezone.now(), data=distinct_jpeg(3))

        assert merging.merge_candidates(base) == []

    def test_the_search_narrows_it(self, funded_user, make_receipt):
        base = settled(make_receipt, vendor='A')
        shell = settled(make_receipt, vendor='Shell', data=distinct_jpeg(2))
        settled(make_receipt, vendor='Costco', data=distinct_jpeg(3))

        assert [c.receipt.pk for c in merging.merge_candidates(base, 'shell')] == [shell.pk]


class TestAutoMergeNotice:
    def test_unseen_automatic_merges_are_listed_until_seen_or_old(self, funded_user, make_receipt):
        fresh = settled(make_receipt, vendor='A')
        Receipt.objects.filter(pk=fresh.pk).update(
            page_count=2, merge_kind=MergeKind.AUTO, merged_at=timezone.now()
        )
        old = settled(make_receipt, vendor='B', data=distinct_jpeg(2))
        Receipt.objects.filter(pk=old.pk).update(
            page_count=2,
            merge_kind=MergeKind.AUTO,
            merged_at=timezone.now() - timedelta(days=merging.NOTICE_DAYS + 1),
        )
        manual = settled(make_receipt, vendor='C', data=distinct_jpeg(3))
        Receipt.objects.filter(pk=manual.pk).update(
            page_count=2, merge_kind=MergeKind.MANUAL, merged_at=timezone.now()
        )

        assert [r.pk for r in merging.unseen_auto_merges(funded_user)] == [fresh.pk]
        fresh.refresh_from_db()
        assert merging.acknowledge_merge(fresh) is True
        assert merging.acknowledge_merge(fresh) is False
        assert merging.unseen_auto_merges(funded_user) == []


class TestReadingSeveralPages:
    def test_a_heic_page_gets_its_jpeg_preview_stored_on_the_page(
        self, funded_user, make_receipt, fake_storage
    ):
        from ..services import processing
        from ..services.storage import preview_key
        from . import samples

        first = settled(make_receipt, vendor='A', data=distinct_jpeg(1))
        second = settled(make_receipt, amount='9.00', data=samples.heic_bytes())
        merged = merging.merge_receipts(funded_user, [first.pk, second.pk], reread=True)
        page = ReceiptPage.objects.get(receipt=merged)
        before = ReceiptsAccount.objects.get(pk=funded_user.pk).stored_bytes

        processing.process(str(merged.pk))

        page.refresh_from_db()
        assert page.preview_key == preview_key(funded_user.pk, page.pk)
        assert page.preview_key in fake_storage.objects and page.preview_size_bytes > 0
        assert (
            ReceiptsAccount.objects.get(pk=funded_user.pk).stored_bytes
            == before + page.preview_size_bytes
        )

    def test_the_input_is_the_pages_text_and_images_in_order_within_the_limits(self):
        from ..services import documents, processing

        parts = [
            documents.PreparedInput(text=f'text {n}', images=[bytes([n]) * 3] * 8)
            for n in (1, 2, 3)
        ]

        combined = processing._combine(parts)

        assert combined.text == '[Page 1]\ntext 1\n\n[Page 2]\ntext 2\n\n[Page 3]\ntext 3'
        assert len(combined.images) == 12 and combined.images[0] == bytes([1]) * 3
        assert [image[0] for image in combined.images] == [1] * 4 + [2] * 4 + [3] * 4
        single = documents.PreparedInput(text='only')
        assert processing._combine([single]) is single

    def test_a_long_merged_receipt_never_sends_more_than_the_image_budget(self):
        from ..services import documents, processing

        parts = [
            documents.PreparedInput(text=f't{n}', images=[bytes([n])] * 2) for n in range(1, 21)
        ]

        combined = processing._combine(parts)

        assert len(combined.images) == processing.MAX_AI_IMAGES == 12
        # Every page that has an image gets its share before any gets a second one.
        assert [image[0] for image in combined.images] == list(range(1, 13))

    def test_pages_without_images_leave_their_share_to_the_others(self):
        from ..services import documents, processing

        parts = [
            documents.PreparedInput(text='text only'),
            documents.PreparedInput(text='', images=[b'a'] * 20),
        ]

        combined = processing._combine(parts)

        assert len(combined.images) == processing.MAX_AI_IMAGES

    def test_the_model_is_told_the_pages_are_one_receipt(self):
        from ..services import ai

        request = ai.ExtractionRequest(categories=[], text='t', pages=3)

        texts = [
            part['text']
            for part in ai.build_messages(request)[1]['content']
            if part['type'] == 'text'
        ]
        assert any('3 parts' in text and 'ONE receipt' in text for text in texts)
        single = ai.build_messages(ai.ExtractionRequest(categories=[], text='t'))[1]['content']
        assert not any('parts' in part.get('text', '') for part in single)


class TestFlagsOfFoldedReceipts:
    def test_the_receipts_pointing_at_a_folded_one_are_locked_with_the_others_and_unflagged_first(
        self, funded_user, make_receipt
    ):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        first = settled(make_receipt, vendor='A', amount='5.00', data=distinct_jpeg(1))
        second = settled(make_receipt, vendor='A', amount='5.00', data=distinct_jpeg(2))
        pointing = settled(
            make_receipt,
            vendor='Z',
            amount='1.00',
            possible_duplicate_of=second,
            data=distinct_jpeg(3),
        )

        with CaptureQueriesContext(connection) as queries:
            merging.merge_receipts(funded_user, [first.pk, second.pk])

        sql = [q['sql'] for q in queries]
        table = Receipt._meta.db_table  # ty: ignore[missing-attribute]
        lock = next(
            i
            for i, text in enumerate(sql)
            if text.startswith('SELECT') and 'ORDER BY' in text and pointing.pk.hex in text
        )
        # One ordered read of the receipts and of the rows pointing at them, then the unflagging,
        # then the delete (the row locks themselves are `FOR UPDATE`, which SQLite drops).
        assert first.pk.hex in sql[lock] and second.pk.hex in sql[lock]
        unflag = next(i for i, text in enumerate(sql) if text.startswith(f'UPDATE "{table}"'))
        delete = next(i for i, text in enumerate(sql) if text.startswith(f'DELETE FROM "{table}"'))
        assert lock < unflag < delete
        pointing.refresh_from_db()
        assert pointing.possible_duplicate_of_id is None

    def test_the_rows_pointing_at_a_folded_one_are_asked_for_in_the_one_locking_query(
        self, funded_user, make_receipt, monkeypatch
    ):
        from django.db.models.query import QuerySet

        first = settled(make_receipt, vendor='A', amount='5.00', data=distinct_jpeg(1))
        second = settled(make_receipt, vendor='A', amount='5.00', data=distinct_jpeg(2))
        settled(make_receipt, vendor='Z', possible_duplicate_of=second, data=distinct_jpeg(3))
        real = QuerySet.select_for_update
        locking: list[str] = []

        def spy(self, *args, **kwargs):
            if self.model is Receipt:
                locking.append('receipts')
            return real(self, *args, **kwargs)

        monkeypatch.setattr(QuerySet, 'select_for_update', spy)

        merging.merge_receipts(funded_user, [first.pk, second.pk])

        assert locking == ['receipts']  # one query, in primary-key order, for all of them

    def test_a_receipt_pointing_at_the_survivor_keeps_its_flag(self, funded_user, make_receipt):
        first = settled(make_receipt, vendor='A', amount='5.00', data=distinct_jpeg(1))
        second = settled(make_receipt, vendor='A', amount='5.00', data=distinct_jpeg(2))
        other = settled(
            make_receipt, vendor='Z', possible_duplicate_of=first, data=distinct_jpeg(3)
        )

        merging.merge_receipts(funded_user, [first.pk, second.pk])

        other.refresh_from_db()
        assert other.possible_duplicate_of_id == first.pk

    def test_a_survivor_that_pointed_at_a_folded_receipt_is_checked_again(
        self, funded_user, make_receipt
    ):
        old = settled(make_receipt, vendor='A', amount='5.00', data=distinct_jpeg(9), minutes_ago=9)
        first = settled(make_receipt, vendor='B', data=distinct_jpeg(1), possible_duplicate_of=old)
        second = settled(make_receipt, vendor='C', data=distinct_jpeg(2))
        Receipt.objects.filter(pk=first.pk).update(possible_duplicate_of=second)

        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])

        assert merged.possible_duplicate_of_id is None


class TestDuplicatesAcrossPages:
    @pytest.fixture
    def halves(self, make_receipt):
        """Two halves with file hashes (the factory leaves them empty)."""
        top = settled(make_receipt, vendor='A', data=distinct_jpeg(1), sha256='a' * 64)
        bottom = settled(make_receipt, amount='9.00', data=distinct_jpeg(2), sha256='b' * 64)
        return top, bottom

    def test_a_reupload_of_page_two_is_a_possible_duplicate_of_the_merged_receipt(
        self, funded_user, make_receipt, halves
    ):
        from ..services.duplicates import find_duplicate

        top, bottom = halves
        merged = merging.merge_receipts(funded_user, [top.pk, bottom.pk])
        again = settled(make_receipt, vendor='Elsewhere', data=distinct_jpeg(2), sha256='b' * 64)

        assert find_duplicate(again) == merged

    def test_a_merged_receipt_is_a_duplicate_of_a_receipt_with_the_same_file_as_a_page(
        self, funded_user, make_receipt, halves
    ):
        from ..services.duplicates import find_duplicate

        top, bottom = halves
        copy = settled(
            make_receipt,
            vendor='Elsewhere',
            data=distinct_jpeg(2),
            sha256='b' * 64,
            minutes_ago=30,
        )
        merged = merging.merge_receipts(funded_user, [top.pk, bottom.pk])

        assert find_duplicate(merged) == copy

    def test_another_users_page_is_never_a_match(
        self, funded_user, other_user, make_receipt, fake_storage, halves
    ):
        from ..services.duplicates import find_duplicate
        from .factories import create_receipt

        top, bottom = halves
        merging.merge_receipts(funded_user, [top.pk, bottom.pk])
        theirs = create_receipt(other_user, fake_storage, data=distinct_jpeg(2), sha256='b' * 64)

        assert find_duplicate(theirs) is None

    def test_a_receipt_that_is_being_merged_away_is_not_pointed_at(
        self, funded_user, make_receipt, monkeypatch
    ):
        from ..services import duplicates

        original = settled(make_receipt, vendor='A', amount='5.00', data=distinct_jpeg(1))
        copy = settled(make_receipt, vendor='A', amount='5.00', data=distinct_jpeg(2))
        monkeypatch.setattr(duplicates, '_can_point_at', lambda match: False)

        assert duplicates.refresh_duplicate(copy) is False
        assert copy.possible_duplicate_of_id is None
        assert original.pk  # (the match exists, it is only not pointed at)

    def test_on_postgresql_a_missing_row_cannot_be_pointed_at(self, make_receipt):
        from django.db import connection

        from ..services import duplicates

        if connection.vendor != 'postgresql':
            pytest.skip('FOR KEY SHARE is a PostgreSQL lock')
        real = settled(make_receipt, vendor='A', data=distinct_jpeg(1))
        gone = Receipt(pk=uuid4())

        assert duplicates._can_point_at(real) is True
        assert duplicates._can_point_at(gone) is False
