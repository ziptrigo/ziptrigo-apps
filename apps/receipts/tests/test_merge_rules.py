"""The strict rule for two receipts that look like parts of one (`services.merge_rules`, issue #383),
and the looser one that orders the picker."""

from datetime import date, timedelta

import pytest
from django.utils import timezone

from ..models import Receipt, ReceiptSource, ReceiptStatus
from ..services.merge_rules import look_related, matches
from .factories import create_inbound_email, create_vendor
from .merge_support import distinct_jpeg, settled

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

WINDOW = timedelta(hours=2)


def pair_of(make_receipt, first: dict, second: dict) -> tuple[Receipt, Receipt]:
    a = settled(make_receipt, data=distinct_jpeg(1), minutes_ago=10, **first)
    b = settled(make_receipt, data=distinct_jpeg(2), minutes_ago=5, **second)
    return a, b


class TestStrictRule:
    def test_same_store_and_the_same_amount(self, make_receipt):
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'amount': '9.00'},
            {'vendor': 'Costco', 'amount': '9.00'},
        )

        assert matches(a, b, WINDOW) and matches(b, a, WINDOW)

    def test_same_store_and_one_without_an_amount(self, make_receipt):
        a, b = pair_of(make_receipt, {'vendor': 'Costco'}, {'vendor': 'Costco', 'amount': '9.00'})

        assert matches(a, b, WINDOW)

    def test_the_same_store_spelled_differently_or_through_the_same_vendor(
        self, funded_user, make_receipt
    ):
        vendor = create_vendor(funded_user, 'Acme')
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Acme', 'vendor_ref': vendor, 'amount': '9.00'},
            {'vendor': 'ACME, Inc.', 'amount': '9.00'},
        )
        c, d = pair_of(
            make_receipt,
            {'vendor': 'Acme Industries LLC'},
            {'vendor': 'acme industries', 'amount': '1.00'},
        )

        assert matches(a, b, WINDOW) and matches(c, d, WINDOW)

    def test_one_without_a_vendor_when_there_is_an_amount_on_one_side(self, make_receipt):
        a, b = pair_of(make_receipt, {'vendor': 'Costco'}, {'amount': '212.40'})

        assert matches(a, b, WINDOW)

    def test_one_without_a_vendor_and_none_have_an_amount_is_not_enough(self, make_receipt):
        a, b = pair_of(make_receipt, {'vendor': 'Costco'}, {})

        assert not matches(a, b, WINDOW)

    def test_two_without_a_vendor_never_match(self, make_receipt):
        a, b = pair_of(make_receipt, {'amount': '9.00'}, {'amount': '9.00'})

        assert not matches(a, b, WINDOW)

    def test_different_vendors_never_match(self, make_receipt):
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'amount': '9.00'},
            {'vendor': 'Shell', 'amount': '9.00'},
        )

        assert not matches(a, b, WINDOW)

    def test_different_amounts_never_match(self, make_receipt):
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'amount': '9.00'},
            {'vendor': 'Costco', 'amount': '9.01'},
        )

        assert not matches(a, b, WINDOW)

    def test_the_same_amount_in_two_currencies_is_not_the_same(self, make_receipt):
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'amount': '9.00'},
            {'vendor': 'Costco', 'amount': '9.00', 'currency': 'EUR'},
        )

        assert not matches(a, b, WINDOW)

    def test_two_different_dates_or_numbers_contradict(self, make_receipt):
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'receipt_date': date(2026, 1, 1)},
            {'vendor': 'Costco', 'amount': '9.00', 'receipt_date': date(2026, 1, 2)},
        )
        c, d = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'document_number': 'A-1'},
            {'vendor': 'Costco', 'amount': '9.00', 'document_number': 'a-2'},
        )
        e, f = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'document_number': 'A-1'},
            {'vendor': 'Costco', 'amount': '9.00', 'document_number': ' a-1 '},
        )

        assert not matches(a, b, WINDOW) and not matches(c, d, WINDOW)
        assert matches(e, f, WINDOW)

    def test_the_time_window(self, make_receipt):
        a = settled(make_receipt, vendor='Costco', data=distinct_jpeg(1), minutes_ago=200)
        b = settled(
            make_receipt, vendor='Costco', amount='9.00', data=distinct_jpeg(2), minutes_ago=100
        )
        c = settled(
            make_receipt, vendor='Costco', amount='9.00', data=distinct_jpeg(3), minutes_ago=1
        )

        assert matches(a, b, WINDOW)  # 100 minutes apart
        assert not matches(a, c, WINDOW)  # 199 minutes apart
        assert matches(a, c, timedelta(hours=4))

    def test_a_receipt_that_took_a_page_in_is_measured_from_its_newest_page(self, make_receipt):
        a = settled(make_receipt, vendor='Costco', data=distinct_jpeg(1), minutes_ago=300)
        Receipt.objects.filter(pk=a.pk).update(last_page_at=timezone.now() - timedelta(minutes=3))
        a.refresh_from_db()
        b = settled(
            make_receipt, vendor='Costco', amount='9.00', data=distinct_jpeg(2), minutes_ago=1
        )

        assert matches(a, b, WINDOW)

    def test_the_same_file_is_a_duplicate_not_two_halves(self, make_receipt):
        a = settled(
            make_receipt, vendor='Costco', amount='9.00', data=distinct_jpeg(1), minutes_ago=3
        )
        b = settled(
            make_receipt, vendor='Costco', amount='9.00', data=distinct_jpeg(1), minutes_ago=2
        )
        Receipt.objects.filter(pk__in=[a.pk, b.pk]).update(sha256='same')
        a.refresh_from_db()
        b.refresh_from_db()

        assert not matches(a, b, WINDOW)

    def test_a_receipt_does_not_match_itself(self, make_receipt):
        a = settled(make_receipt, vendor='Costco')

        assert not matches(a, a, WINDOW)


class TestChannel:
    def email(self, funded_user, **fields):
        return create_inbound_email(funded_user, **fields)

    def test_two_emails_from_the_same_sender(self, funded_user, make_receipt):
        one = self.email(funded_user, from_address='Me@Example.com')
        two = self.email(funded_user, from_address='me@example.com')
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'source': ReceiptSource.EMAIL, 'inbound_email': one},
            {
                'vendor': 'Costco',
                'amount': '9.00',
                'source': ReceiptSource.EMAIL,
                'inbound_email': two,
            },
        )

        assert matches(a, b, WINDOW)

    @pytest.mark.parametrize(
        ('first_ok', 'second_ok'), [(False, True), (True, False), (False, False)]
    )
    def test_two_emails_need_both_senders_authenticated(
        self, funded_user, make_receipt, first_ok, second_ok
    ):
        one = self.email(funded_user, sender_authenticated=first_ok)
        two = self.email(funded_user, sender_authenticated=second_ok)
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'source': ReceiptSource.EMAIL, 'inbound_email': one},
            {
                'vendor': 'Costco',
                'amount': '9.00',
                'source': ReceiptSource.EMAIL,
                'inbound_email': two,
            },
        )

        assert not matches(a, b, WINDOW)

    def test_the_same_email_needs_no_authentication(self, funded_user, make_receipt):
        email = self.email(funded_user, sender_authenticated=False)
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'source': ReceiptSource.EMAIL, 'inbound_email': email},
            {
                'vendor': 'Costco',
                'amount': '9.00',
                'source': ReceiptSource.EMAIL,
                'inbound_email': email,
            },
        )

        assert matches(a, b, WINDOW)

    def test_the_envelope_sender_counts_too(self, funded_user, make_receipt):
        one = self.email(funded_user, from_address='a@x.com', envelope_sender='bounce@me.com')
        two = self.email(funded_user, from_address='b@y.com', envelope_sender='bounce@me.com')
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'source': ReceiptSource.EMAIL, 'inbound_email': one},
            {
                'vendor': 'Costco',
                'amount': '9.00',
                'source': ReceiptSource.EMAIL,
                'inbound_email': two,
            },
        )

        assert matches(a, b, WINDOW)

    def test_two_emails_from_different_senders_never_match(self, funded_user, make_receipt):
        one = self.email(funded_user, from_address='me@example.com')
        two = self.email(funded_user, from_address='someone@else.com')
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'source': ReceiptSource.EMAIL, 'inbound_email': one},
            {
                'vendor': 'Costco',
                'amount': '9.00',
                'source': ReceiptSource.EMAIL,
                'inbound_email': two,
            },
        )

        assert not matches(a, b, WINDOW)

    def test_two_attachments_of_one_email_are_held_to_the_same_rule(
        self, funded_user, make_receipt
    ):
        email = self.email(funded_user)
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'source': ReceiptSource.EMAIL, 'inbound_email': email},
            {
                'vendor': 'Costco',
                'amount': '9.00',
                'source': ReceiptSource.EMAIL,
                'inbound_email': email,
            },
        )
        c, d = pair_of(
            make_receipt,
            {
                'vendor': 'Costco',
                'amount': '5.00',
                'source': ReceiptSource.EMAIL,
                'inbound_email': email,
            },
            {
                'vendor': 'Shell',
                'amount': '9.00',
                'source': ReceiptSource.EMAIL,
                'inbound_email': email,
            },
        )

        assert matches(a, b, WINDOW) and not matches(c, d, WINDOW)

    def test_an_email_and_an_upload_never_match(self, funded_user, make_receipt):
        a, b = pair_of(
            make_receipt,
            {
                'vendor': 'Costco',
                'source': ReceiptSource.EMAIL,
                'inbound_email': self.email(funded_user),
            },
            {'vendor': 'Costco', 'amount': '9.00', 'source': ReceiptSource.UPLOAD},
        )

        assert not matches(a, b, WINDOW)

    def test_the_website_and_the_api_are_the_same_channel(self, make_receipt):
        a, b = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'source': ReceiptSource.UPLOAD},
            {'vendor': 'Costco', 'amount': '9.00', 'source': ReceiptSource.API},
        )

        assert matches(a, b, WINDOW)


class TestLooseRule:
    def test_vendors_that_are_the_same_or_missing_and_amounts_that_agree(self, make_receipt):
        a, b = pair_of(make_receipt, {'vendor': 'Costco'}, {'amount': '9.00'})
        c, d = pair_of(make_receipt, {'vendor': 'Costco', 'amount': '1.00'}, {'vendor': 'Shell'})
        e, f = pair_of(
            make_receipt,
            {'vendor': 'Costco', 'amount': '1.00'},
            {'vendor': 'Costco', 'amount': '2.00'},
        )

        assert look_related(a, b)
        assert not look_related(c, d)
        assert not look_related(e, f)

    def test_status_is_not_part_of_the_rule(self, make_receipt):
        a, b = pair_of(
            make_receipt, {'vendor': 'Costco'}, {'vendor': 'Costco', 'status': ReceiptStatus.FAILED}
        )

        assert look_related(a, b)
