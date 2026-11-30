"""The 1099 decision endpoints and the "Missing W-9" list of the API."""

from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.receipts.tests.factories import create_vendor

from ..models import W9Decision, W9Request
from ..services import current_tax_year
from .api_support import auth, get, other_auth, put  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def vendor(funded_user):
    return create_vendor(funded_user, 'Northwind', vetted=True)


def decide(client, auth, vendor, year=2026, decision='needed', note=''):
    return put(
        client,
        '/decisions',
        auth,
        {'vendor_id': vendor.pk, 'tax_year': year, 'decision': decision, 'note': note},
    )


class TestSet:
    def test_records_and_updates_a_decision(self, client, auth, vendor, funded_user):
        year = current_tax_year(funded_user)

        created = decide(client, auth, vendor, year, 'needed', 'Paid 2,000')
        updated = decide(client, auth, vendor, year, 'not_needed')

        assert created.status_code == 200
        assert created.json()['decision'] == 'needed'
        assert created.json()['vendor_name'] == 'Northwind'
        assert created.json()['note'] == 'Paid 2,000'
        assert created.json()['decided_at'] is not None
        assert updated.json()['decision'] == 'not_needed' and updated.json()['note'] == ''
        assert W9Decision.objects.filter(user=funded_user).count() == 1

    def test_undecided_removes_the_row_unless_there_is_a_note(
        self, client, auth, vendor, funded_user
    ):
        year = current_tax_year(funded_user)
        decide(client, auth, vendor, year, 'needed')

        removed = decide(client, auth, vendor, year, 'undecided')
        assert W9Decision.objects.filter(user=funded_user).count() == 0
        kept = decide(client, auth, vendor, year, 'undecided', 'ask Sam')

        assert removed.json() == {
            'vendor_id': vendor.pk,
            'vendor_name': 'Northwind',
            'tax_year': year,
            'decision': 'undecided',
            'note': '',
            'decided_at': None,
        }
        assert kept.json()['note'] == 'ask Sam' and kept.json()['decided_at'] is None
        assert W9Decision.objects.filter(user=funded_user).count() == 1

    def test_refusals(self, client, auth, vendor, funded_user):
        year = current_tax_year(funded_user)

        bad_year = decide(client, auth, vendor, year - 5)
        bad_decision = decide(client, auth, vendor, year, 'maybe')
        long_note = decide(client, auth, vendor, year, note='x' * 600)
        tin_note = decide(client, auth, vendor, year, note='EIN 12-3456789')

        assert bad_year.status_code == 400
        assert bad_year.json() == {'detail': 'tax_year: Choose one of the last five years.'}
        assert bad_decision.status_code == 400
        assert bad_decision.json()['detail'].startswith('decision:')
        assert long_note.json()['detail'].startswith('note: Keep the note')
        assert tin_note.json()['detail'].startswith('note: Only the last 4 digits')
        assert '3456789' not in tin_note.content.decode()
        assert W9Decision.objects.count() == 0

    def test_another_users_vendor_is_a_400_like_every_body_reference(
        self, client, auth, other_user, vendor
    ):
        theirs = create_vendor(other_user, 'Theirs')

        response = decide(client, auth, theirs)

        assert response.status_code == 400
        assert response.json() == {'detail': 'vendor_id: Unknown vendor.'}
        assert decide(client, auth, create_vendor(other_user, 'X')).status_code == 400
        assert (
            put(
                client,
                '/decisions',
                auth,
                {'vendor_id': 10**9, 'tax_year': 2026, 'decision': 'needed'},
            ).status_code
            == 400
        )
        assert put(client, '/decisions', auth, {'tax_year': 2026}).status_code == 422
        assert W9Decision.objects.count() == 0

    def test_a_vendor_gone_since_it_was_looked_up_is_a_400_too(
        self, client, auth, vendor, monkeypatch
    ):
        from ..services.errors import UnknownVendorError

        def gone(*args, **kwargs):
            raise UnknownVendorError()

        monkeypatch.setattr('apps.w9.api.decisions.services.set_decision', gone)

        response = decide(client, auth, vendor)

        assert response.status_code == 400
        assert response.json() == {'detail': 'vendor_id: Unknown vendor.'}


class TestList:
    def test_lists_the_callers_decisions_by_vendor_then_newest_year(
        self, client, auth, vendor, funded_user, other_user
    ):
        year = current_tax_year(funded_user)
        acme = create_vendor(funded_user, 'Acme', vetted=True)
        decide(client, auth, vendor, year, 'needed')
        decide(client, auth, vendor, year - 1, 'not_needed')
        decide(client, auth, acme, year, 'needed')
        theirs = create_vendor(other_user, 'Theirs')
        W9Decision.objects.create(user=other_user, vendor=theirs, tax_year=year, decision='needed')

        body = get(client, '/decisions', auth).json()

        assert body['count'] == 3
        assert [(r['vendor_name'], r['tax_year']) for r in body['results']] == [
            ('Acme', year),
            ('Northwind', year),
            ('Northwind', year - 1),
        ]

    def test_filters_and_paging(self, client, auth, vendor, funded_user):
        year = current_tax_year(funded_user)
        decide(client, auth, vendor, year, 'needed')
        decide(client, auth, vendor, year - 1, 'needed')

        assert get(client, '/decisions', auth, vendor=vendor.pk, year=year).json()['count'] == 1
        assert get(client, '/decisions', auth, vendor=999999).json()['count'] == 0
        assert len(get(client, '/decisions', auth, limit=1).json()['results']) == 1
        assert get(client, '/decisions', auth, year='abc').status_code == 422

    def test_a_page_costs_a_fixed_number_of_queries(self, client, auth, funded_user):
        year = current_tax_year(funded_user)
        for index in range(6):
            decide(client, auth, create_vendor(funded_user, f'V{index}'), year)

        with CaptureQueriesContext(connection) as queries:
            assert get(client, '/decisions', auth).json()['count'] == 6

        assert len(queries) <= 3  # the token's user, the count, the page (vendors joined)


class TestMissing:
    def test_lists_vendors_with_receipts_and_no_w9_with_totals_per_currency(
        self, client, auth, vendor, make_receipt, make_ready, funded_user
    ):
        make_receipt(vendor, amount='100.00', currency='USD', day=date(2026, 3, 1))
        make_receipt(vendor, amount='50.50', currency='USD', day=date(2026, 5, 9))
        make_receipt(vendor, amount='20.00', currency='EUR', day=date(2026, 4, 1))
        covered = create_vendor(funded_user, 'Covered', vetted=True)
        make_receipt(covered, day=date(2026, 3, 2))
        make_ready('Covered LLC', vendor='Covered')

        body = get(client, '/missing', auth, year=2026).json()

        assert body['year'] == 2026 and body['vetted_only'] is True and body['count'] == 1
        row = body['results'][0]
        assert row['vendor_id'] == vendor.pk and row['vendor_name'] == 'Northwind'
        assert row['vetted'] is True and row['receipt_count'] == 3
        assert row['totals'] == [
            {'currency': 'EUR', 'total': '20.00'},
            {'currency': 'USD', 'total': '150.50'},
        ]
        assert row['last_date'] == '2026-05-09' and row['open_request_id'] is None

    def test_vetted_only_and_the_year(self, client, auth, funded_user, make_receipt):
        unvetted = create_vendor(funded_user, 'Maybe', vetted=False)
        make_receipt(unvetted, day=date(2026, 3, 1))

        assert get(client, '/missing', auth, year=2026).json()['count'] == 0
        assert get(client, '/missing', auth, year=2026, vetted_only='false').json()['count'] == 1
        assert get(client, '/missing', auth, year=2025, vetted_only='false').json()['count'] == 0
        assert get(client, '/missing', auth).json()['year'] == current_tax_year(funded_user)
        assert get(client, '/missing', auth, year=1999).status_code == 422

    def test_an_open_request_is_named(self, client, auth, vendor, make_receipt, funded_user):
        make_receipt(vendor, day=date(2026, 3, 1))
        found = W9Request.objects.create(
            user=funded_user,
            vendor=vendor,
            vendor_name='Northwind',
            expires_at=timezone.now() + timezone.timedelta(days=5),
        )

        row = get(client, '/missing', auth, year=2026).json()['results'][0]

        assert row['open_request_id'] == str(found.pk)

    def test_another_users_activity_is_not_listed(self, client, other_auth, vendor, make_receipt):
        make_receipt(vendor, day=date(2026, 3, 1))

        assert get(client, '/missing', other_auth, year=2026).json()['count'] == 0


class TestMissingQueries:
    def test_the_list_costs_the_same_queries_whatever_its_size(
        self, client, auth, funded_user, make_receipt
    ):
        def build(count):
            for index in range(count):
                vendor = create_vendor(funded_user, f'Vendor {count}-{index}', vetted=True)
                make_receipt(vendor, day=date(2026, 3, 1))
                make_receipt(vendor, amount='5.00', currency='EUR', day=date(2026, 4, 1))
                if index % 2:
                    W9Request.objects.create(
                        user=funded_user,
                        vendor=vendor,
                        vendor_name=vendor.name,
                        expires_at=timezone.now() + timezone.timedelta(days=5),
                    )

        def measure():
            with CaptureQueriesContext(connection) as queries:
                body = get(client, '/missing', auth, year=2026).json()
            return len(queries), body['count']

        build(2)
        few_queries, few = measure()
        build(8)
        many_queries, many = measure()

        assert (few, many) == (2, 10)
        assert many_queries == few_queries
