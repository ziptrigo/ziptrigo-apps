"""The "W-9 not needed" endpoints of the API (`/api/w9/not-needed`), and their effect on `/missing`."""

from datetime import date

import pytest

from apps.receipts.tests.factories import create_vendor

from ..models import W9NotNeeded
from ..services import is_not_needed, set_not_needed
from .api_support import auth, get, other_auth, put  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def vendor(funded_user):
    return create_vendor(funded_user, 'Ross', vetted=True)


def mark(client, auth, vendor, value=True):
    return put(client, '/not-needed', auth, {'vendor_id': vendor.pk, 'not_needed': value})


class TestSet:
    def test_marks_and_unmarks(self, client, auth, vendor, funded_user):
        marked = mark(client, auth, vendor)
        undone = mark(client, auth, vendor, False)

        assert marked.status_code == 200
        assert marked.json() == {'vendor_id': vendor.pk, 'vendor_name': 'Ross', 'not_needed': True}
        assert undone.json()['not_needed'] is False
        assert not is_not_needed(funded_user, vendor.pk)

    def test_it_is_idempotent(self, client, auth, vendor):
        mark(client, auth, vendor)
        again = mark(client, auth, vendor)

        assert again.status_code == 200 and again.json()['not_needed'] is True
        assert W9NotNeeded.objects.count() == 1

    def test_a_vendor_that_isnt_yours_is_a_400_and_nothing_is_written(
        self, client, auth, other_user
    ):
        theirs = create_vendor(other_user, 'Theirs')

        response = mark(client, auth, theirs)

        assert response.status_code == 400
        assert response.json()['detail'] == 'vendor_id: Unknown vendor.'
        assert W9NotNeeded.objects.count() == 0

    def test_an_unknown_key_is_a_422(self, client, auth, vendor):
        response = put(
            client, '/not-needed', auth, {'vendor_id': vendor.pk, 'not_needed': True, 'x': 1}
        )

        assert response.status_code == 422

    def test_a_change_spends_the_budget_and_a_repeat_does_not(
        self, client, auth, vendor, settings, ratelimit_clock
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_EDIT_USER': (1, 60)}

        first = mark(client, auth, vendor)
        repeat = mark(client, auth, vendor)
        over = mark(client, auth, vendor, False)

        assert (first.status_code, repeat.status_code, over.status_code) == (200, 200, 429)
        assert 'Retry-After' in over.headers
        assert W9NotNeeded.objects.count() == 1

    def test_needs_a_token(self, client, vendor):
        assert (
            client.put('/api/w9/not-needed', data='{}', content_type='application/json').status_code
            == 401
        )


class TestList:
    def test_lists_your_marked_vendors_by_name(self, client, auth, funded_user, other_user, vendor):
        set_not_needed(funded_user, create_vendor(funded_user, 'Acme'), True)
        set_not_needed(funded_user, vendor, True)
        create_vendor(funded_user, 'Unmarked')
        set_not_needed(other_user, create_vendor(other_user, 'Theirs'), True)

        body = get(client, '/not-needed', auth).json()

        assert body['count'] == 2 and (body['limit'], body['offset']) == (50, 0)
        assert [row['vendor_name'] for row in body['results']] == ['Acme', 'Ross']
        assert body['results'][1]['vendor_id'] == vendor.pk and body['results'][1]['marked_at']

    def test_pages(self, client, auth, funded_user):
        for name in ('A', 'B', 'C'):
            set_not_needed(funded_user, create_vendor(funded_user, name), True)

        body = get(client, '/not-needed', auth, limit=2, offset=2).json()

        assert body['count'] == 3 and [row['vendor_name'] for row in body['results']] == ['C']


def test_a_marked_vendor_leaves_the_missing_list(client, auth, funded_user, vendor, make_receipt):
    make_receipt(vendor, day=date(2026, 3, 1))
    assert get(client, '/missing', auth, year=2026).json()['count'] == 1

    mark(client, auth, vendor)
    assert get(client, '/missing', auth, year=2026).json()['count'] == 0

    mark(client, auth, vendor, False)
    assert get(client, '/missing', auth, year=2026).json()['count'] == 1
