"""Receipts' `VendorUse.activity` (issue #360): what other apps read of its use of each vendor."""

from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.vendors import registry

from ..models import ReceiptStatus
from ..services.vendor_pages import vendor_activity
from .factories import create_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def stock(funded_user, make_receipt):
    vendor = create_vendor(funded_user, 'ACME', vetted=True)

    def add(amount='10.00', *, day=date(2026, 3, 1), currency='USD', **fields):
        fields.setdefault('status', ReceiptStatus.PROCESSED)
        return make_receipt(
            vendor_ref=vendor,
            vendor='ACME',
            amount=Decimal(amount),
            receipt_date=day,
            currency=currency,
            **fields,
        )

    return vendor, add


def test_counts_totals_and_the_last_date_of_the_year(funded_user, stock):
    vendor, add = stock
    add('10.00', day=date(2026, 1, 3))
    add('5.25', day=date(2026, 8, 20))

    found = vendor_activity(funded_user, 2026)

    assert found[vendor.pk].count == 2
    assert dict(found[vendor.pk].totals) == {'USD': Decimal('15.25')}
    assert found[vendor.pk].last_date == date(2026, 8, 20)


def test_only_the_calendar_year_counts_both_ends_included(funded_user, stock):
    vendor, add = stock
    add(day=date(2025, 12, 31))
    add(day=date(2026, 1, 1))
    add(day=date(2026, 12, 31))
    add(day=date(2027, 1, 1))
    add(day=None)

    assert vendor_activity(funded_user, 2026)[vendor.pk].count == 2


def test_the_reports_definition_processed_live_finished_only(funded_user, stock):
    vendor, add = stock
    add(status=ReceiptStatus.NEEDS_REVIEW)
    add(status=ReceiptStatus.FAILED)
    add(deleted_at=timezone.now())
    add(uploaded=False)

    assert vendor_activity(funded_user, 2026) == {}


def test_currencies_stay_apart(funded_user, stock):
    vendor, add = stock
    add('10', currency='USD')
    add('20', currency='EUR')

    totals = dict(vendor_activity(funded_user, 2026)[vendor.pk].totals)

    assert totals == {'USD': Decimal('10.00'), 'EUR': Decimal('20.00')}


def test_it_can_be_limited_to_some_vendors(funded_user, stock, make_receipt):
    vendor, add = stock
    other = create_vendor(funded_user, 'Other', vetted=True)
    add()
    make_receipt(
        vendor_ref=other,
        vendor='Other',
        amount=Decimal('1'),
        receipt_date=date(2026, 5, 5),
        status=ReceiptStatus.PROCESSED,
    )

    assert set(vendor_activity(funded_user, 2026, [other.pk])) == {other.pk}
    assert set(vendor_activity(funded_user, 2026)) == {vendor.pk, other.pk}
    assert vendor_activity(funded_user, 2026, []) == {}


def test_receipts_without_a_vendor_and_other_users_are_left_out(
    funded_user, other_user, stock, make_receipt, fake_storage
):
    from .factories import create_receipt

    add = stock[1]
    add()
    make_receipt(
        vendor_ref=None,
        vendor='',
        amount=Decimal('1'),
        receipt_date=date(2026, 5, 5),
        status=ReceiptStatus.PROCESSED,
    )
    theirs = create_vendor(other_user, 'ACME', vetted=True)
    create_receipt(
        other_user,
        fake_storage,
        store=False,
        count_bytes=False,
        vendor_ref=theirs,
        status=ReceiptStatus.PROCESSED,
        receipt_date=date(2026, 5, 5),
        amount=Decimal('1'),
    )

    assert set(vendor_activity(funded_user, 2026)) == {stock[0].pk}


def test_it_is_one_query(funded_user, stock):
    _, add = stock
    for _ in range(5):
        add()

    with CaptureQueriesContext(connection) as queries:
        vendor_activity(funded_user, 2026)

    assert len(queries) == 1


def test_the_registry_adds_it_up_through_activity_of(funded_user, stock):
    vendor, add = stock
    add('7.00')

    found = registry.activity_of(funded_user, 2026)

    assert dict(found[vendor.pk].totals) == {'USD': Decimal('7.00')}
