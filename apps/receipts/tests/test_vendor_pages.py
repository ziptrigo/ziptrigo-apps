"""Receipts' column and section on the shared vendor pages (`services/vendor_pages.py`)."""

from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from ..models import ReceiptStatus
from ..services.vendor_pages import vendor_column, vendor_section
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

    context = vendor_section(funded_user, vendor).context

    rows = [(r['year'], r['currency'], r['count'], r['total']) for r in context['years']]
    assert rows[:3] == [
        (2026, 'EUR', 1, '3.00'),
        (2026, 'USD', 2, '15.50'),
        (2025, 'USD', 1, '1.00'),
    ]
    assert rows[3][0] is None  # the receipt with no date comes last
    assert context['last'] == date(2026, 2, 2)
    assert context['dashboard_url'].endswith(f'?vendor={vendor.pk}')
