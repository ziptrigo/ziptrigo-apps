"""`VendorUse.activity`: what an app did with each vendor in a year, read by apps that don't use
receipts (W-9 Tracker) without importing the app that does."""

from datetime import date
from decimal import Decimal

import pytest

from apps.vendors import registry
from apps.vendors.registry import Activity

from .support import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def use(label, answers, *, calls=None):
    def activity(user, year, vendor_ids):
        if calls is not None:
            calls.append((label, year, None if vendor_ids is None else list(vendor_ids)))
        if isinstance(answers, Exception):
            raise answers
        return answers

    return registry.VendorUse(label=label, activity=activity)


class TestActivity:
    def test_plus_adds_counts_and_totals_per_currency_and_keeps_the_latest_date(self):
        a = Activity(2, {'USD': Decimal('10.00'), 'EUR': Decimal('1.00')}, date(2026, 1, 5))
        b = Activity(3, {'USD': Decimal('5.50')}, date(2026, 3, 1))

        total = a.plus(b)

        assert total.count == 5
        assert dict(total.totals) == {'USD': Decimal('15.50'), 'EUR': Decimal('1.00')}
        assert total.last_date == date(2026, 3, 1)
        assert a.count == 2  # not changed

    def test_plus_with_no_dates(self):
        assert Activity(1).plus(Activity(1)).last_date is None


class TestActivityOf:
    def test_adds_up_every_app_that_has_the_hook(self, user):
        vendor = make_vendor(user, 'ACME')
        first = use('a', {vendor.pk: Activity(1, {'USD': Decimal('10')}, date(2026, 2, 1))})
        second = use('b', {vendor.pk: Activity(2, {'USD': Decimal('5')}, date(2026, 4, 1))})
        with registry.registered(first, second):
            registry.unregister('receipts')

            found = registry.activity_of(user, 2026)

        assert found[vendor.pk].count == 3
        assert dict(found[vendor.pk].totals) == {'USD': Decimal('15')}
        assert found[vendor.pk].last_date == date(2026, 4, 1)

    def test_passes_the_year_and_the_vendors_on(self, user):
        calls = []
        with registry.registered(use('a', {}, calls=calls)):
            registry.unregister('receipts')

            registry.activity_of(user, 2025, [3, 4])
            registry.activity_of(user, 2024)

        assert calls == [('a', 2025, [3, 4]), ('a', 2024, None)]

    def test_an_app_without_the_hook_is_skipped(self, user):
        with registry.registered(registry.VendorUse(label='plain')):
            registry.unregister('receipts')

            assert registry.activity_of(user, 2026) == {}

    def test_a_vendor_with_no_activity_is_left_out(self, user):
        vendor = make_vendor(user, 'ACME')
        with registry.registered(use('a', {vendor.pk: Activity(0)})):
            registry.unregister('receipts')

            assert registry.activity_of(user, 2026) == {}

    def test_an_app_that_raises_is_logged_and_counts_as_having_none(self, user, caplog):
        vendor = make_vendor(user, 'ACME')
        good = use('good', {vendor.pk: Activity(1, {'USD': Decimal('1')})})
        bad = use('bad', RuntimeError('boom'))
        with registry.registered(bad, good):
            registry.unregister('receipts')

            found = registry.activity_of(user, 2026)

        assert found[vendor.pk].count == 1
        assert 'Vendor activity of bad failed' in caplog.text


class TestReceiptsActivity:
    def test_it_has_the_hook(self):
        receipts = next(use for use in registry.uses() if use.label == 'receipts')

        assert receipts.activity is not None
