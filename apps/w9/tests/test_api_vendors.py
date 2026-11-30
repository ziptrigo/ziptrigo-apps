"""The shared vendors API (`/api/vendors/...`) with both apps that use vendors registered:
Receipts and W-9 Tracker. The vendors suite takes W-9 Tracker out of the registry (see
`apps/vendors/tests/conftest.py`); this is where the two apps' usage is read and merged together."""

from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.vendors.models import Vendor
from apps.vendors.tests.api_support import (  # noqa: F401 -- the fixtures are used by name
    auth,
    delete,
    get,
    other_auth,
    patch,
    post,
)

from ..models import Decision, W9Decision, W9Form, W9Status
from ..services import current_tax_year, set_decision
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def usage(vendor: dict) -> dict[str, int]:
    return {item['app']: item['count'] for item in vendor['usage']}


def test_both_apps_usage_is_listed_in_the_registry_order(
    client, auth, funded_user, make_w9, make_receipt
):
    acme = make_vendor(funded_user, 'ACME', vetted=True)
    make_receipt(acme)
    make_receipt(acme)
    make_w9(vendor=acme, status=W9Status.READY)
    make_vendor(funded_user, 'Nothing')

    by_name = {v['name']: v for v in get(client, '/', auth).json()['results']}

    assert by_name['ACME']['usage'] == [
        {'app': 'receipts', 'noun': 'receipts', 'count': 2},
        {'app': 'w9', 'noun': 'W-9 records', 'count': 1},
    ]
    assert by_name['ACME']['usage_text'] == '2 receipts and 1 W-9 record'
    assert by_name['Nothing']['usage'] == []


def test_a_vendor_with_only_a_decision_still_cannot_be_deleted(client, auth, funded_user, make_w9):
    acme = make_vendor(funded_user, 'ACME')
    set_decision(funded_user, acme, current_tax_year(funded_user), Decision.NEEDED)

    # The display number counts finished W-9s; the guard counts the decision too.
    body = get(client, f'/{acme.pk}', auth).json()
    assert usage(body) == {} and body['deletable'] is False
    response = delete(client, f'/{acme.pk}', auth)

    assert response.status_code == 400
    assert 'W-9 records' in response.json()['detail']
    assert Vendor.objects.filter(pk=acme.pk).exists()


def test_a_w9_in_the_trash_is_not_shown_but_blocks_the_delete(client, auth, funded_user, make_w9):
    from django.utils import timezone

    acme = make_vendor(funded_user, 'ACME')
    make_w9(vendor=acme, deleted_at=timezone.now())

    body = get(client, f'/{acme.pk}', auth).json()

    # W-9 Tracker's display number leaves its Trash out; the guard counts every row.
    assert usage(body) == {} and body['usage_text'] == ''
    assert body['deletable'] is False
    assert delete(client, f'/{acme.pk}', auth).status_code == 400
    assert get(client, f'/{make_vendor(funded_user, "Free Co").pk}', auth).json()['deletable']


def test_delete_names_both_apps(client, auth, funded_user, make_w9, make_receipt):
    acme = make_vendor(funded_user, 'ACME')
    make_receipt(acme)
    make_w9(vendor=acme)

    response = delete(client, f'/{acme.pk}', auth)

    assert response.status_code == 400
    detail = response.json()['detail']
    assert 'receipts' in detail and 'W-9 records' in detail
    assert Vendor.objects.filter(pk=acme.pk).exists()


def test_a_merge_moves_both_apps_rows_and_decisions(
    client, auth, funded_user, make_w9, make_receipt
):
    keep = make_vendor(funded_user, 'ACME')
    other = make_vendor(funded_user, 'Acme Industrial')
    receipt = make_receipt(other)
    form = make_w9(vendor=other, status=W9Status.READY)
    year = current_tax_year(funded_user)
    set_decision(funded_user, other, year, Decision.NEEDED)

    response = post(client, '/merge', auth, {'keep': keep.pk, 'merge': [other.pk]})

    assert response.status_code == 200
    body = response.json()
    assert body['id'] == keep.pk and body['vetted'] is True
    assert usage(body) == {'receipts': 1, 'w9': 1}
    receipt.refresh_from_db()
    form = W9Form.objects.get(pk=form.pk)
    assert receipt.vendor_ref_id == keep.pk and form.vendor_id == keep.pk
    assert W9Decision.objects.get(vendor=keep, tax_year=year).decision == Decision.NEEDED
    assert not Vendor.objects.filter(pk=other.pk).exists()


def test_the_activity_is_the_receipts_activity(client, auth, funded_user, make_w9, make_receipt):
    acme = make_vendor(funded_user, 'ACME', vetted=True)
    make_receipt(acme, amount='12.00', day=date(2026, 2, 3))
    make_w9(vendor=acme)  # W-9 Tracker reports no activity of its own

    body = get(client, f'/{acme.pk}/activity', auth, year=2026).json()

    assert body['count'] == 1
    assert body['totals'] == [{'currency': 'USD', 'amount': '12.00'}]


def test_other_users_vendors_are_a_404(client, auth, other_user, make_w9):
    theirs = make_vendor(other_user, 'Theirs')

    for path in (f'/{theirs.pk}', f'/{theirs.pk}/activity'):
        assert get(client, path, auth).status_code == 404
    assert patch(client, f'/{theirs.pk}', auth, {'vetted': True}).status_code == 404
    assert delete(client, f'/{theirs.pk}', auth).status_code == 404


def test_the_list_is_the_same_queries_whatever_the_number_of_vendors(
    client, auth, funded_user, make_w9, make_receipt
):
    def queries():
        with CaptureQueriesContext(connection) as captured:
            assert get(client, '/', auth, limit=100).status_code == 200
        return len(captured)

    one = make_vendor(funded_user, 'One')
    make_receipt(one)
    make_w9(vendor=one)
    few = queries()
    for n in range(20):
        vendor = make_vendor(funded_user, f'Vendor {n}')
        make_receipt(vendor)
        make_w9(vendor=vendor)
    many = queries()

    assert few == many <= 5, (few, many)
