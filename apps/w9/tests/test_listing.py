from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from ..models import W9Status
from ..services import current_tax_year
from ..services.listing import (
    TAB_ALL,
    TAB_SENT,
    TAB_TO_SEND,
    filter_forms,
    form_counts,
    missing_vendors,
    year_choices,
)
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


class TestTabs:
    @pytest.fixture
    def forms(self, make_w9):
        return {
            'to_send': make_w9(status=W9Status.READY, legal_name='To Send Co'),
            'sent': make_w9(status=W9Status.READY, sent_at=timezone.now(), legal_name='Sent Co'),
            'review': make_w9(legal_name='Review Co'),
            'trashed': make_w9(status=W9Status.READY, deleted_at=timezone.now()),
            'pending': make_w9(uploaded=False),
        }

    def test_to_send_is_ready_and_not_sent(self, funded_user, forms):
        assert list(filter_forms(funded_user, TAB_TO_SEND)) == [forms['to_send']]

    def test_sent(self, funded_user, forms):
        assert list(filter_forms(funded_user, TAB_SENT)) == [forms['sent']]

    def test_all_has_the_ones_that_need_review_but_not_trashed_or_unfinished(
        self, funded_user, forms
    ):
        found = set(filter_forms(funded_user, TAB_ALL))

        assert found == {forms['to_send'], forms['sent'], forms['review']}

    def test_newest_first(self, funded_user, make_w9):
        first, second = make_w9(), make_w9()

        assert list(filter_forms(funded_user, TAB_ALL)) == [second, first]

    def test_the_search_matches_names_the_vendor_and_the_file(self, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'Harbor Print')
        by_legal = make_w9(legal_name='Northwind Design LLC')
        by_business = make_w9(business_name='Northwind Studio')
        by_vendor = make_w9(vendor=vendor)
        by_file = make_w9(original_filename='scan-0042.pdf')
        make_w9(legal_name='Unrelated')

        assert set(filter_forms(funded_user, TAB_ALL, 'northwind')) == {by_legal, by_business}
        assert set(filter_forms(funded_user, TAB_ALL, 'harbor')) == {by_vendor}
        assert set(filter_forms(funded_user, TAB_ALL, '0042')) == {by_file}

    def test_other_users_forms_are_never_listed(self, funded_user, other_user, fake_storage):
        from .conftest import create_w9

        create_w9(other_user, fake_storage)

        assert list(filter_forms(funded_user, TAB_ALL)) == []
        assert form_counts(funded_user) == {'to_send': 0, 'sent': 0, 'all': 0}

    def test_the_counts(self, funded_user, forms):
        assert form_counts(funded_user) == {'to_send': 1, 'sent': 1, 'all': 3}

    def test_the_counts_are_one_query(self, funded_user, forms):
        with CaptureQueriesContext(connection) as queries:
            form_counts(funded_user)

        assert len(queries) == 1


class TestMissing:
    @pytest.fixture
    def year(self, funded_user):
        return current_tax_year(funded_user)

    def test_vendors_with_receipts_that_year_and_no_w9(
        self, funded_user, make_w9, make_receipt, year
    ):
        missing = make_vendor(funded_user, 'Missing', vetted=True)
        covered = make_vendor(funded_user, 'Covered', vetted=True)
        quiet = make_vendor(funded_user, 'Quiet', vetted=True)
        make_receipt(missing, amount='100.00', day=date(year, 2, 1))
        make_receipt(missing, amount='50.50', day=date(year, 6, 9))
        make_receipt(covered, day=date(year, 2, 1))
        make_w9(vendor=covered)
        assert quiet.pk

        rows = missing_vendors(funded_user, year)

        assert [r.vendor.pk for r in rows] == [missing.pk]
        assert rows[0].activity.count == 2
        assert rows[0].totals == [('USD', Decimal('150.50'))]
        assert rows[0].activity.last_date == date(year, 6, 9)

    def test_a_trashed_w9_does_not_cover_a_vendor(self, funded_user, make_w9, make_receipt, year):
        vendor = make_vendor(funded_user, 'ACME', vetted=True)
        make_receipt(vendor, day=date(year, 2, 1))
        make_w9(vendor=vendor, deleted_at=timezone.now())

        assert [r.vendor.pk for r in missing_vendors(funded_user, year)] == [vendor.pk]

    def test_vetted_only_is_the_default_and_can_be_turned_off(
        self, funded_user, make_receipt, year
    ):
        new = make_vendor(funded_user, 'Newcomer')
        make_receipt(new, day=date(year, 2, 1))

        assert missing_vendors(funded_user, year) == []
        assert [r.vendor.pk for r in missing_vendors(funded_user, year, vetted_only=False)] == [
            new.pk
        ]

    def test_only_the_year_asked_for_counts(self, funded_user, make_receipt, year):
        vendor = make_vendor(funded_user, 'ACME', vetted=True)
        make_receipt(vendor, day=date(year - 1, 12, 31))

        assert missing_vendors(funded_user, year) == []
        assert len(missing_vendors(funded_user, year - 1)) == 1

    def test_only_processed_live_receipts_count(self, funded_user, make_receipt, year):
        from apps.receipts.models import ReceiptStatus

        vendor = make_vendor(funded_user, 'ACME', vetted=True)
        make_receipt(vendor, day=date(year, 2, 1), status=ReceiptStatus.NEEDS_REVIEW)
        make_receipt(vendor, day=date(year, 2, 1), deleted_at=timezone.now())
        make_receipt(vendor, day=date(year, 2, 1), uploaded=False)

        assert missing_vendors(funded_user, year) == []

    def test_currencies_are_never_added_together(self, funded_user, make_receipt, year):
        vendor = make_vendor(funded_user, 'ACME', vetted=True)
        make_receipt(vendor, amount='10.00', currency='USD', day=date(year, 2, 1))
        make_receipt(vendor, amount='20.00', currency='EUR', day=date(year, 2, 1))
        make_receipt(vendor, amount='5.00', currency='', day=date(year, 2, 1))

        (row,) = missing_vendors(funded_user, year)

        assert row.totals == [
            ('EUR', Decimal('20.00')),
            ('USD', Decimal('10.00')),
            ('', Decimal('5.00')),
        ]
        assert row.activity.count == 3

    def test_ordered_by_name(self, funded_user, make_receipt, year):
        for name in ('zebra', 'Apple', 'mango'):
            make_receipt(make_vendor(funded_user, name, vetted=True), day=date(year, 2, 1))

        assert [r.vendor.name for r in missing_vendors(funded_user, year)] == [
            'Apple',
            'mango',
            'zebra',
        ]

    def test_other_users_receipts_do_not_count(self, other_user, funded_user, year):
        from apps.receipts.models import ReceiptStatus
        from apps.receipts.tests.factories import create_receipt
        from apps.receipts.tests.fakes import FakeReceiptsStorage

        theirs = make_vendor(other_user, 'ACME', vetted=True)
        create_receipt(
            other_user,
            FakeReceiptsStorage(),  # (unused: nothing is stored)
            store=False,
            count_bytes=False,
            vendor_ref=theirs,
            status=ReceiptStatus.PROCESSED,
            receipt_date=date(year, 2, 1),
            amount=Decimal('5'),
        )

        assert missing_vendors(funded_user, year) == []

    def test_a_few_queries_whatever_the_number_of_vendors(self, funded_user, make_receipt, year):
        for n in range(25):
            make_receipt(make_vendor(funded_user, f'Vendor {n}', vetted=True), day=date(year, 2, 1))

        with CaptureQueriesContext(connection) as queries:
            rows = missing_vendors(funded_user, year)

        assert len(rows) == 25
        # Receipts' activity, the vendors, and the user's open requests (one, for all of them).
        assert len(queries) <= 3

    def test_the_year_choices(self):
        assert year_choices(2026) == [2026, 2025, 2024, 2023, 2022]
