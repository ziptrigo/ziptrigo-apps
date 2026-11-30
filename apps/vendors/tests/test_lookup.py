"""`lookup_vendor`: the vendor a name would be matched to, without creating or changing anything."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.vendors.models import Vendor, VendorAlias
from apps.vendors.services import lookup_vendor, match_vendor

from .support import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def test_nothing_for_a_name_that_matches_nothing(user):
    assert lookup_vendor(user, 'Northwind Design') is None
    assert lookup_vendor(user, '   ') is None
    assert lookup_vendor(user, None) is None


def test_it_creates_and_changes_nothing(user):
    make_vendor(user, 'Staples', vetted=True)
    before = (Vendor.objects.count(), VendorAlias.objects.count())

    lookup_vendor(user, 'Staples Inc')
    lookup_vendor(user, 'Nobody Heard of Them')

    assert (Vendor.objects.count(), VendorAlias.objects.count()) == before


@pytest.mark.parametrize('name', ['Staples', 'staples', 'STAPLES INC', 'Staples, Inc.'])
def test_an_exact_match_by_name_or_key(user, name):
    vendor = make_vendor(user, 'Staples')

    assert lookup_vendor(user, name) == vendor


def test_a_near_match_on_a_vetted_vendor(user):
    vendor = make_vendor(user, 'Acme Industries', vetted=True)

    assert lookup_vendor(user, 'Acme Industires') == vendor


def test_a_near_match_is_never_made_on_an_unvetted_vendor(user):
    make_vendor(user, 'Acme Industries')

    assert lookup_vendor(user, 'Acme Industires') is None


def test_a_vetted_vendor_beats_an_unvetted_one_that_holds_the_key(user):
    from apps.vendors.services import normalize_key

    unvetted = make_vendor(user, 'Other')
    vetted = make_vendor(user, 'Staples Office', vetted=True)
    VendorAlias.objects.filter(vendor=vetted).delete()  # the vetted one has no alias for its name
    VendorAlias.objects.filter(vendor=unvetted).update(key=normalize_key('Staples Office'))

    assert lookup_vendor(user, 'Staples Office') == vetted


def test_it_answers_what_match_vendor_would(user):
    make_vendor(user, 'Acme Industries', vetted=True)
    make_vendor(user, 'Harbor Print')

    for name in ('Acme Industires', 'harbor print', 'ACME INDUSTRIES LLC'):
        assert lookup_vendor(user, name) == match_vendor(user, name)


def test_other_users_vendors_are_not_found(user, other_user):
    make_vendor(other_user, 'Staples', vetted=True)

    assert lookup_vendor(user, 'Staples') is None


def test_a_few_queries(user):
    make_vendor(user, 'Staples', vetted=True)

    with CaptureQueriesContext(connection) as queries:
        lookup_vendor(user, 'Staplez')

    assert len(queries) <= 4
