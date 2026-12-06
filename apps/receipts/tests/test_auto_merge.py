"""The automatic merge (`services.auto_merge`, issue #383), end to end through the pipeline: a
receipt that has just been read is folded into the one it is the other half of."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from ..models import (
    MergeKind,
    Receipt,
    ReceiptPage,
    ReceiptSource,
    ReceiptsSettings,
    ReceiptStatus,
)
from ..services import auto_merge, merging, processing
from .factories import create_inbound_email, create_receipt
from .fakes import sample_extraction
from .merge_support import distinct_jpeg, settled

pytestmark = [pytest.mark.django_db, pytest.mark.unit, pytest.mark.auto_merge]

TOP = {'vendor': "Trader Joe's", 'amount': None, 'receipt_date': date(2026, 11, 28)}
BOTTOM = {'vendor': None, 'amount': Decimal('84.17'), 'receipt_date': None}


def arrives(funded_user, fake_storage, number, *, email=None, minutes_ago=0, **fields):
    """A receipt that has just come in (`received`), with its own file."""
    receipt = create_receipt(
        funded_user,
        fake_storage,
        data=distinct_jpeg(number),
        original_filename=f'part{number}.jpg',
        source=ReceiptSource.EMAIL if email is not None else ReceiptSource.UPLOAD,
        inbound_email=email,
        **fields,
    )
    if minutes_ago:
        Receipt.objects.filter(pk=receipt.pk).update(
            created_at=timezone.now() - timedelta(minutes=minutes_ago)
        )
    return receipt


def read(receipt, fake_ai, **extraction):
    fake_ai.queue.append(sample_extraction(**extraction))
    processing.process(str(receipt.pk))


class TestTwoHalves:
    def test_the_top_and_the_bottom_of_a_receipt_emailed_twice_become_one(
        self, funded_user, fake_storage, fake_ai
    ):
        first_email = create_inbound_email(funded_user, from_address='me@example.com')
        second_email = create_inbound_email(funded_user, from_address='me@example.com')
        top = arrives(funded_user, fake_storage, 1, email=first_email, minutes_ago=4)
        bottom = arrives(funded_user, fake_storage, 2, email=second_email)

        read(top, fake_ai, **TOP)
        assert Receipt.objects.count() == 2  # alone it is just a receipt with no amount
        read(bottom, fake_ai, **BOTTOM)

        (merged,) = Receipt.objects.all()
        assert merged.pk == top.pk and merged.page_count == 2
        assert merged.vendor == "Trader Joe's" and merged.amount == Decimal('84.17')
        assert merged.receipt_date == date(2026, 11, 28)
        assert merged.status == ReceiptStatus.PROCESSED
        assert merged.merge_kind == MergeKind.AUTO
        assert merged.merge_seen_at is None  # announced on the dashboard
        assert ReceiptPage.objects.get(receipt=merged).original_filename == 'part2.jpg'

    def test_whichever_settles_last_does_the_merge(self, funded_user, fake_storage, fake_ai):
        first_email = create_inbound_email(funded_user, from_address='me@example.com')
        second_email = create_inbound_email(funded_user, from_address='me@example.com')
        top = arrives(funded_user, fake_storage, 1, email=first_email, minutes_ago=4)
        bottom = arrives(funded_user, fake_storage, 2, email=second_email)

        read(bottom, fake_ai, **BOTTOM)  # the later one is read first
        read(top, fake_ai, **TOP)

        (merged,) = Receipt.objects.all()
        assert merged.pk == top.pk  # the earlier one survives, the later one is page 2

    def test_a_long_receipt_in_two_uploads(self, funded_user, fake_storage, fake_ai):
        top = arrives(funded_user, fake_storage, 1, minutes_ago=3)
        bottom = arrives(funded_user, fake_storage, 2)

        read(top, fake_ai, vendor='Costco', amount=None)
        read(bottom, fake_ai, vendor='Costco', amount=Decimal('212.40'), receipt_date=None)

        assert Receipt.objects.count() == 1

    def test_the_same_store_and_the_same_amount(self, funded_user, fake_storage, fake_ai):
        a = arrives(funded_user, fake_storage, 1, minutes_ago=3)
        b = arrives(funded_user, fake_storage, 2)

        read(a, fake_ai, vendor='Costco', amount=Decimal('9.00'))
        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        (merged,) = Receipt.objects.all()
        assert merged.page_count == 2

    def test_two_attachments_of_one_email_that_are_two_halves(
        self, funded_user, fake_storage, fake_ai
    ):
        email = create_inbound_email(funded_user)
        a = arrives(funded_user, fake_storage, 1, email=email, minutes_ago=1)
        b = arrives(funded_user, fake_storage, 2, email=email)

        read(a, fake_ai, **TOP)
        read(b, fake_ai, **BOTTOM)

        assert Receipt.objects.count() == 1


class TestStaysSeparate:
    @pytest.mark.parametrize(
        ('first', 'second'),
        [
            (
                {'vendor': 'Costco', 'amount': Decimal('9.00')},
                {'vendor': 'Costco', 'amount': Decimal('9.50')},
            ),
            (
                {'vendor': 'Costco', 'amount': Decimal('9.00')},
                {'vendor': 'Shell', 'amount': Decimal('9.00')},
            ),
            (
                {'vendor': None, 'amount': Decimal('9.00')},
                {'vendor': None, 'amount': Decimal('9.00')},
            ),
            (
                {'vendor': 'Costco', 'receipt_date': date(2026, 1, 1)},
                {'vendor': 'Costco', 'amount': Decimal('9.00'), 'receipt_date': date(2026, 1, 3)},
            ),
        ],
    )
    def test_receipts_that_do_not_fit(self, funded_user, fake_storage, fake_ai, first, second):
        a = arrives(funded_user, fake_storage, 1, minutes_ago=3)
        b = arrives(funded_user, fake_storage, 2)

        read(a, fake_ai, **{'amount': None, **first})
        read(b, fake_ai, **{'amount': None, **second})

        assert Receipt.objects.count() == 2 and not ReceiptPage.objects.exists()

    def test_too_far_apart_in_time(self, funded_user, fake_storage, fake_ai):
        a = arrives(funded_user, fake_storage, 1, minutes_ago=300)
        b = arrives(funded_user, fake_storage, 2)

        read(a, fake_ai, vendor='Costco', amount=None)
        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.count() == 2

    def test_the_window_is_the_admins_setting(self, funded_user, fake_storage, fake_ai):
        ReceiptsSettings.objects.update_or_create(pk=1, defaults={'auto_merge_window_minutes': 600})
        a = arrives(funded_user, fake_storage, 1, minutes_ago=300)
        b = arrives(funded_user, fake_storage, 2)

        read(a, fake_ai, vendor='Costco', amount=None)
        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.count() == 1

    def test_switched_off(self, funded_user, fake_storage, fake_ai):
        ReceiptsSettings.objects.update_or_create(pk=1, defaults={'auto_merge_enabled': False})
        a = arrives(funded_user, fake_storage, 1, minutes_ago=3)
        b = arrives(funded_user, fake_storage, 2)

        read(a, fake_ai, vendor='Costco', amount=None)
        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.count() == 2

    def test_different_senders(self, funded_user, fake_storage, fake_ai):
        a = arrives(
            funded_user,
            fake_storage,
            1,
            email=create_inbound_email(funded_user, from_address='me@example.com'),
            minutes_ago=3,
        )
        b = arrives(
            funded_user,
            fake_storage,
            2,
            email=create_inbound_email(funded_user, from_address='you@example.com'),
        )

        read(a, fake_ai, vendor='Costco', amount=None)
        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.count() == 2

    def test_two_emails_from_a_sender_ses_did_not_authenticate(
        self, funded_user, fake_storage, fake_ai
    ):
        """A `From` that anyone can write is not enough to join receipts across two emails."""
        a = arrives(
            funded_user,
            fake_storage,
            1,
            email=create_inbound_email(
                funded_user, from_address='me@example.com', sender_authenticated=False
            ),
            minutes_ago=3,
        )
        b = arrives(
            funded_user,
            fake_storage,
            2,
            email=create_inbound_email(
                funded_user, from_address='me@example.com', sender_authenticated=False
            ),
        )

        read(a, fake_ai, vendor='Costco', amount=None)
        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.count() == 2

    def test_another_users_receipt_is_never_a_candidate(
        self, funded_user, other_user, fake_storage, fake_ai
    ):
        theirs = create_receipt(
            other_user,
            fake_storage,
            data=distinct_jpeg(7),
            status=ReceiptStatus.PROCESSED,
            vendor='Costco',
        )
        mine = arrives(funded_user, fake_storage, 1)

        read(mine, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.filter(pk__in=[theirs.pk, mine.pk]).count() == 2

    def test_a_receipt_the_user_edited_or_wrote_notes_on(self, funded_user, fake_storage, fake_ai):
        edited = settled(
            lambda **kw: create_receipt(funded_user, fake_storage, **kw),
            vendor='Costco',
            data=distinct_jpeg(1),
            minutes_ago=3,
            user_edited_fields=['vendor'],
        )
        noted = settled(
            lambda **kw: create_receipt(funded_user, fake_storage, **kw),
            vendor='Costco',
            data=distinct_jpeg(3),
            minutes_ago=2,
            notes='for taxes',
        )
        new = arrives(funded_user, fake_storage, 2)

        read(new, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.filter(pk__in=[edited.pk, noted.pk, new.pk]).count() == 3

    def test_a_receipt_whose_image_the_user_cropped_or_rotated_is_left_alone(
        self, funded_user, fake_storage, fake_ai
    ):
        """They have looked at it (issue #385), like a field edited by hand."""
        cropped = settled(
            lambda **kw: create_receipt(funded_user, fake_storage, **kw),
            vendor='Costco',
            data=distinct_jpeg(1),
            minutes_ago=3,
            image_edit={'quarter': 1, 'fine': 0.0, 'crop': [0.0, 0.0, 1.0, 1.0]},
        )
        new = arrives(funded_user, fake_storage, 2)

        read(new, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.filter(pk__in=[cropped.pk, new.pk]).count() == 2

    def test_an_automatically_cropped_receipt_is_still_merged_by_itself(
        self, funded_user, fake_storage, fake_ai
    ):
        """Auto-crop (issue #388) is nobody having looked at it: the rule of #383 stands."""
        cropped = settled(
            lambda **kw: create_receipt(funded_user, fake_storage, **kw),
            vendor='Costco',
            data=distinct_jpeg(1),
            minutes_ago=3,
            image_edit={'quarter': 0, 'fine': 0.0, 'crop': [0.1, 0.1, 0.8, 0.8], 'auto': True},
        )
        new = arrives(funded_user, fake_storage, 2)

        read(new, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert auto_merge.eligible(cropped)
        merged = Receipt.objects.get()
        assert merged.pk == cropped.pk and merged.page_count == 2
        assert merged.image_edit['auto'] is True  # the crop of page 1 is kept

    def test_an_automatic_crop_the_person_then_changed_is_theirs(
        self, funded_user, fake_storage, fake_ai
    ):
        auto = {'quarter': 0, 'fine': 0.0, 'crop': [0.1, 0.1, 0.8, 0.8], 'auto': True}
        cropped = settled(
            lambda **kw: create_receipt(funded_user, fake_storage, **kw),
            vendor='Costco',
            data=distinct_jpeg(1),
            minutes_ago=3,
            image_edit=auto,
        )
        assert auto_merge.eligible(cropped)

        cropped.image_edit = {key: value for key, value in auto.items() if key != 'auto'}

        assert not auto_merge.eligible(cropped)

    def test_a_merged_receipt_with_an_automatically_cropped_page_is_still_a_candidate(
        self, funded_user, fake_storage, fake_ai
    ):
        a = arrives(funded_user, fake_storage, 1, minutes_ago=6)
        b = arrives(funded_user, fake_storage, 2, minutes_ago=5)
        read(a, fake_ai, vendor='Costco', amount=None)
        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))
        merged = Receipt.objects.get()
        ReceiptPage.objects.filter(receipt=merged).update(
            image_edit={'quarter': 0, 'fine': 0.0, 'crop': [0.0, 0.0, 0.9, 0.9], 'auto': True}
        )
        assert auto_merge.eligible(Receipt.objects.get(pk=merged.pk))

    def test_a_merged_receipt_with_an_edited_page_is_left_alone_too(
        self, funded_user, fake_storage, fake_ai
    ):
        a = arrives(funded_user, fake_storage, 1, minutes_ago=6)
        b = arrives(funded_user, fake_storage, 2, minutes_ago=5)
        read(a, fake_ai, vendor='Costco', amount=None)
        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))
        merged = Receipt.objects.get()
        ReceiptPage.objects.filter(receipt=merged).update(
            image_edit={'quarter': 1, 'fine': 0.0, 'crop': [0.0, 0.0, 1.0, 1.0]}
        )
        c = arrives(funded_user, fake_storage, 3)

        read(c, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.count() == 2
        merged.refresh_from_db()
        assert merged.page_count == 2

    def test_a_receipt_that_was_split_is_never_merged_again(
        self, funded_user, fake_storage, fake_ai
    ):
        a = arrives(funded_user, fake_storage, 1, minutes_ago=3)
        b = arrives(funded_user, fake_storage, 2, minutes_ago=2)
        read(a, fake_ai, vendor='Costco', amount=None)
        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))
        merged = Receipt.objects.get()
        merging.split_receipt(merged, [2])
        c = arrives(funded_user, fake_storage, 3)

        read(c, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.count() == 3  # none of the three joins another

    def test_a_failed_reading_is_left_alone(self, funded_user, fake_storage, fake_ai):
        a = arrives(funded_user, fake_storage, 1, minutes_ago=3)
        b = arrives(funded_user, fake_storage, 2)

        read(a, fake_ai, vendor='Costco', amount=None)
        read(b, fake_ai, is_receipt=False)

        assert Receipt.objects.count() == 2

    def test_a_receipt_in_the_trash_is_not_a_candidate(self, funded_user, fake_storage, fake_ai):
        a = arrives(funded_user, fake_storage, 1, minutes_ago=3)
        b = arrives(funded_user, fake_storage, 2)
        read(a, fake_ai, vendor='Costco', amount=None)
        Receipt.objects.filter(pk=a.pk).update(deleted_at=timezone.now())

        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.count() == 2

    def test_a_receipt_still_being_read_waits_for_its_turn(
        self, funded_user, fake_storage, fake_ai
    ):
        a = arrives(funded_user, fake_storage, 1, minutes_ago=3)  # still `received`
        b = arrives(funded_user, fake_storage, 2)

        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.count() == 2
        read(a, fake_ai, vendor='Costco', amount=None)  # now that one settles: it merges
        assert Receipt.objects.count() == 1

    def test_two_possible_halves_are_ambiguous_and_nothing_is_merged(
        self, funded_user, fake_storage, fake_ai
    ):
        a = arrives(funded_user, fake_storage, 1, minutes_ago=5)
        b = arrives(funded_user, fake_storage, 2, minutes_ago=4)
        # Two receipts that do not fit each other (different amounts) but both fit the third.
        read(a, fake_ai, vendor='Costco', amount=Decimal('9.00'))
        read(b, fake_ai, vendor='Costco', amount=Decimal('9.50'))
        c = arrives(funded_user, fake_storage, 3)

        read(c, fake_ai, vendor='Costco', amount=None)

        assert Receipt.objects.count() == 3

    def test_identical_files_are_a_duplicate_and_stay_flagged(
        self, funded_user, fake_storage, fake_ai
    ):
        a = (
            create_receipt(
                funded_user, fake_storage, data=distinct_jpeg(1), sha256='same', minutes_ago=0
            )
            if False
            else create_receipt(funded_user, fake_storage, data=distinct_jpeg(1), sha256='same')
        )
        b = create_receipt(funded_user, fake_storage, data=distinct_jpeg(1), sha256='same')
        read(a, fake_ai, vendor='Costco', amount=Decimal('9.00'))
        read(b, fake_ai, vendor='Costco', amount=Decimal('9.00'))

        assert Receipt.objects.count() == 2
        assert Receipt.objects.filter(possible_duplicate_of__isnull=False).count() == 1


class TestThreeParts:
    def test_a_third_part_joins_the_merged_receipt(self, funded_user, fake_storage, fake_ai):
        parts = [arrives(funded_user, fake_storage, n, minutes_ago=10 - n) for n in (1, 2, 3)]

        read(parts[0], fake_ai, vendor='Costco', amount=None)
        read(parts[1], fake_ai, vendor='Costco', amount=None, receipt_date=None)
        assert Receipt.objects.filter(page_count=2).count() == 1
        read(parts[2], fake_ai, vendor='Costco', amount=Decimal('212.40'))

        (merged,) = Receipt.objects.all()
        assert merged.page_count == 3 and merged.amount == Decimal('212.40')
        assert list(ReceiptPage.objects.values_list('number', flat=True).order_by('number')) == [
            2,
            3,
        ]


class TestAttempt:
    def test_a_missing_receipt_is_nothing(self, db):
        assert auto_merge.attempt('00000000-0000-0000-0000-000000000000') is None

    def test_a_failure_inside_is_logged_not_raised(self, funded_user, monkeypatch, caplog):
        def boom(receipt_id):
            raise RuntimeError('boom')

        monkeypatch.setattr(auto_merge, 'attempt', boom)

        auto_merge.attempt_safely('x')

        assert 'automatic merge' in caplog.text


class TestCandidateLimit:
    @pytest.fixture
    def nearby(self, funded_user, fake_storage):
        """The target and, oldest first, three settled receipts near it: only the first fits."""
        make = lambda **kw: create_receipt(funded_user, fake_storage, **kw)  # noqa: E731
        fits = settled(make, vendor='Costco', data=distinct_jpeg(1), minutes_ago=30)
        settled(make, vendor='Shell', amount='3.00', data=distinct_jpeg(2), minutes_ago=29)
        settled(make, vendor='Ikea', amount='4.00', data=distinct_jpeg(3), minutes_ago=28)
        target = settled(
            make,
            vendor='Costco',
            amount='9.00',
            data=distinct_jpeg(4),
            minutes_ago=1,
            status=ReceiptStatus.PROCESSED,
        )
        return target, fits

    def window(self):
        return timedelta(minutes=120)

    def test_a_single_match_in_a_complete_look_is_merged(self, nearby):
        target, fits = nearby

        found, cut = auto_merge.candidates(target, self.window())

        assert found == [fits] and cut is False
        assert auto_merge.attempt(target.pk) is not None

    def test_a_full_slice_with_one_match_is_ambiguous(self, nearby, monkeypatch):
        target, fits = nearby
        monkeypatch.setattr(auto_merge, 'CANDIDATE_LIMIT', 2)  # three are near, two are looked at

        found, cut = auto_merge.candidates(target, self.window())

        assert found == [fits] and cut is True
        assert auto_merge.attempt(target.pk) is None
        assert Receipt.objects.count() == 4  # nothing was merged

    def test_the_search_stops_at_the_second_match(self, funded_user, fake_storage, monkeypatch):
        make = lambda **kw: create_receipt(funded_user, fake_storage, **kw)  # noqa: E731
        settled(make, vendor='Costco', data=distinct_jpeg(1), minutes_ago=30)
        settled(make, vendor='Costco', data=distinct_jpeg(2), minutes_ago=29)
        settled(make, vendor='Costco', data=distinct_jpeg(3), minutes_ago=28)
        target = settled(
            make,
            vendor='Costco',
            amount='9.00',
            data=distinct_jpeg(4),
            minutes_ago=1,
            status=ReceiptStatus.PROCESSED,
        )
        monkeypatch.setattr(auto_merge, 'CANDIDATE_LIMIT', 2)

        found, cut = auto_merge.candidates(target, self.window())

        assert len(found) == 2 and cut is False
        assert auto_merge.attempt(target.pk) is None
