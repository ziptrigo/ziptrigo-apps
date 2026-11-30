"""Receipts' column and section on the shared vendor pages (`services/vendor_pages.py`)."""

from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from ..models import ReceiptStatus, Vendor
from ..services.vendor_pages import vendor_column, vendor_section
from ..services.vendors import (
    annotate_receipt_count,
    count_by_vendor,
    count_receipts,
    delete_vendor,
    exists_for_vendor,
    list_vendors,
)
from .factories import create_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def test_the_column_is_one_query_whatever_the_number_of_vendors(funded_user, make_receipt):
    vendors = [create_vendor(funded_user, f'Vendor {n}') for n in range(10)]
    for vendor in vendors:
        make_receipt(vendor=vendor.name, vendor_ref=vendor)

    with CaptureQueriesContext(connection) as captured:
        column = vendor_column(funded_user, vendors)

    assert len(captured) == 1
    assert column.numeric and column.heading == 'Receipts' and len(column.cells) == 10


def test_the_cells_count_live_and_trashed_receipts_and_the_latest_live_date(
    funded_user, make_receipt
):
    vendor = create_vendor(funded_user, 'ACME')
    empty = create_vendor(funded_user, 'Empty')
    make_receipt(vendor='ACME', vendor_ref=vendor, receipt_date=date(2026, 1, 5))
    make_receipt(vendor='ACME', vendor_ref=vendor, receipt_date=date(2026, 3, 5))
    make_receipt(
        vendor='ACME', vendor_ref=vendor, receipt_date=date(2026, 9, 9), deleted_at=timezone.now()
    )

    column = vendor_column(funded_user, [vendor, empty])

    assert column.cells[vendor.pk] == {'count': 2, 'trashed': 1, 'last': date(2026, 3, 5)}
    assert column.cells[empty.pk] == {'count': 0, 'trashed': 0, 'last': None}


def test_the_section_totals_processed_receipts_per_year_and_currency(funded_user, make_receipt):
    vendor = create_vendor(funded_user, 'ACME')
    for day, amount, currency in (
        (date(2026, 1, 1), '10.00', 'USD'),
        (date(2026, 2, 1), '5.50', 'USD'),
        (date(2026, 2, 2), '3.00', 'EUR'),
        (date(2025, 2, 2), '1.00', 'USD'),
    ):
        make_receipt(
            vendor='ACME',
            vendor_ref=vendor,
            receipt_date=day,
            amount=Decimal(amount),
            currency=currency,
            status=ReceiptStatus.PROCESSED,
        )
    make_receipt(vendor='ACME', vendor_ref=vendor, status=ReceiptStatus.PROCESSED)  # no date

    section = vendor_section(funded_user, vendor)
    context = section.context

    rows = [(r['year'], r['currency'], r['count'], r['total']) for r in context['years']]
    assert rows[:3] == [
        (2026, 'EUR', 1, '3.00'),
        (2026, 'USD', 2, '15.50'),
        (2025, 'USD', 1, '1.00'),
    ]
    assert rows[3][0] is None  # the receipt with no date comes last
    assert context['last'] == date(2026, 2, 2)
    assert (
        section.link_url.endswith(f'?vendor={vendor.pk}&date_range=any')
        and section.link_label == 'View receipts'
    )


class TestUnfinishedUploads:
    """A receipt still uploading (`uploaded=False`) is invisible everywhere in Receipts, so no number
    the user sees counts it; but it references its vendor, so the guards that stop a delete do."""

    @pytest.fixture
    def vendor(self, funded_user, make_receipt):
        vendor = create_vendor(funded_user, 'ACME')
        make_receipt(vendor='ACME', vendor_ref=vendor, receipt_date=date(2026, 1, 5))
        make_receipt(
            vendor='ACME', vendor_ref=vendor, receipt_date=date(2026, 9, 9), uploaded=False
        )
        make_receipt(
            vendor='ACME',
            vendor_ref=vendor,
            receipt_date=date(2026, 9, 9),
            uploaded=False,
            deleted_at=timezone.now(),
        )
        return vendor

    def test_the_column_leaves_them_out(self, funded_user, vendor):
        column = vendor_column(funded_user, [vendor])

        assert column.cells[vendor.pk] == {'count': 1, 'trashed': 0, 'last': date(2026, 1, 5)}

    def test_the_card_and_the_receipt_count_leave_them_out(self, funded_user, vendor):
        context = vendor_section(funded_user, vendor).context

        assert context['live_count'] == 1 and context['trashed_count'] == 0
        assert count_receipts(vendor) == 1

    def test_the_display_numbers_leave_them_out(self, funded_user, vendor):
        annotated = annotate_receipt_count(Vendor.objects.filter(pk=vendor.pk)).get()
        stats = list_vendors(funded_user).get(pk=vendor.pk)

        assert annotated.receipts_count == 1
        assert (stats.receipt_count, stats.trashed_count) == (1, 0)
        assert stats.last_receipt_date == date(2026, 1, 5)

    def test_the_guards_count_them(self, funded_user, vendor):
        assert count_by_vendor(funded_user.pk, [vendor.pk]) == {vendor.pk: 3}
        assert exists_for_vendor(funded_user.pk, vendor.pk)

    def test_a_vendor_with_only_an_unfinished_upload_cannot_be_deleted(
        self, funded_user, make_receipt
    ):
        vendor = create_vendor(funded_user, 'Only Upload')
        make_receipt(vendor='Only Upload', vendor_ref=vendor, uploaded=False)

        assert exists_for_vendor(funded_user.pk, vendor.pk)
        assert vendor_column(funded_user, [vendor]).cells[vendor.pk]['count'] == 0
        with pytest.raises(ValidationError):
            delete_vendor(vendor)
        assert Vendor.objects.filter(pk=vendor.pk).exists()
