"""`GET /api/vendors/suggest`, `/lookup` and `/{id}/activity`."""

from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.receipts.models import ReceiptStatus
from apps.receipts.tests.factories import create_receipt, create_vendor
from apps.vendors.models import Vendor

from .api_support import auth, get, other_auth  # noqa: F401 -- the fixtures are used by name

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def filed(funded_user, fake_storage):
    def _filed(vendor: Vendor, **fields):
        fields.setdefault('status', ReceiptStatus.PROCESSED)
        return create_receipt(
            funded_user, fake_storage, vendor_ref=vendor, vendor=vendor.name, **fields
        )

    return _filed


class TestSuggest:
    def test_vetted_first_then_the_most_used_then_by_name(self, client, auth, funded_user, filed):
        create_vendor(funded_user, 'Acme Zero')
        busy = create_vendor(funded_user, 'Acme Busy')
        vetted = create_vendor(funded_user, 'Acme Vetted', vetted=True)
        filed(busy)
        filed(busy)

        response = get(client, '/suggest', auth, q='acme')

        assert response.status_code == 200
        assert response.json() == [
            {'id': vetted.pk, 'name': 'Acme Vetted', 'vetted': True},
            {'id': busy.pk, 'name': 'Acme Busy', 'vetted': False},
            {'id': Vendor.objects.get(name='Acme Zero').pk, 'name': 'Acme Zero', 'vetted': False},
        ]

    def test_it_matches_other_names_too(self, client, auth, funded_user):
        create_vendor(funded_user, 'Northwind', aliases=('NW Traders',))

        assert [v['name'] for v in get(client, '/suggest', auth, q='traders').json()] == [
            'Northwind'
        ]

    def test_a_short_or_missing_q_is_empty(self, client, auth, funded_user):
        create_vendor(funded_user, 'Acme')

        assert get(client, '/suggest', auth).json() == []
        assert get(client, '/suggest', auth, q='a').json() == []
        assert get(client, '/suggest', auth, q=' a ').json() == []

    def test_at_most_ten(self, client, auth, funded_user):
        for n in range(15):
            create_vendor(funded_user, f'Acme {n:02d}')

        assert len(get(client, '/suggest', auth, q='acme').json()) == 10

    def test_only_your_vendors(self, client, auth, funded_user, other_user):
        create_vendor(other_user, 'Acme Theirs')

        assert get(client, '/suggest', auth, q='acme').json() == []


def limit_rule(settings, rule: str = 'VENDORS_LOOKUP_USER', limit: int = 1) -> None:
    """Turn rate limiting on with a tiny budget for one rule."""
    settings.RATELIMIT_ENABLE = True
    settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, rule: (limit, 3600)}


class TestRateLimit:
    def test_the_rule_exists_and_is_loose(self, settings):
        limit, window = settings.RATELIMIT_RULES['VENDORS_LOOKUP_USER']
        assert (limit, window) == (120, 60)

    def test_suggest_spends_it_once_the_text_can_search(
        self, client, auth, funded_user, settings, ratelimit_clock
    ):
        create_vendor(funded_user, 'Acme')
        limit_rule(settings)
        # Too short to search: `[]`, nothing spent.
        for q in ('', 'a', ' a ', '  '):
            assert get(client, '/suggest', auth, q=q).json() == []

        assert get(client, '/suggest', auth, q='ac').status_code == 200
        over = get(client, '/suggest', auth, q='ac')

        assert over.status_code == 429 and 'Retry-After' in over.headers

    def test_lookup_spends_it_once_the_name_is_not_empty(
        self, client, auth, funded_user, settings, ratelimit_clock
    ):
        create_vendor(funded_user, 'Acme')
        limit_rule(settings)
        assert get(client, '/lookup', auth, name='   ').json()['match'] == 'none'

        assert get(client, '/lookup', auth, name='Acme').status_code == 200
        over = get(client, '/lookup', auth, name='Acme')

        assert over.status_code == 429 and 'Retry-After' in over.headers

    def test_both_share_one_budget_and_the_other_endpoints_have_none(
        self, client, auth, funded_user, settings, ratelimit_clock
    ):
        acme = create_vendor(funded_user, 'Acme')
        limit_rule(settings)
        assert get(client, '/lookup', auth, name='Acme').status_code == 200

        assert get(client, '/suggest', auth, q='ac').status_code == 429
        assert get(client, '/', auth).status_code == 200
        assert get(client, f'/{acme.pk}', auth).status_code == 200
        assert get(client, f'/{acme.pk}/activity', auth).status_code == 200

    def test_it_is_per_user(self, client, auth, other_auth, funded_user, settings, ratelimit_clock):
        limit_rule(settings)
        assert get(client, '/lookup', auth, name='Acme').status_code == 200
        assert get(client, '/lookup', auth, name='Acme').status_code == 429

        assert get(client, '/lookup', other_auth, name='Acme').status_code == 200


class TestLookup:
    def test_an_exact_name_ignoring_case(self, client, auth, funded_user):
        acme = create_vendor(funded_user, 'ACME', vetted=True)

        body = get(client, '/lookup', auth, name='acme').json()

        assert body == {'vendor': {'id': acme.pk, 'name': 'ACME', 'vetted': True}, 'match': 'exact'}

    def test_the_same_name_once_endings_and_punctuation_are_ignored_is_an_alias_match(
        self, client, auth, funded_user
    ):
        acme = create_vendor(funded_user, 'ACME', vetted=True)

        body = get(client, '/lookup', auth, name='Acme, LLC').json()

        assert body['vendor']['id'] == acme.pk and body['match'] == 'alias'

    def test_a_name_it_is_known_by(self, client, auth, funded_user):
        acme = create_vendor(funded_user, 'ACME', aliases=('Roadrunner Supply',))

        body = get(client, '/lookup', auth, name='roadrunner')
        assert body.json()['vendor'] is None  # not the same name

        body = get(client, '/lookup', auth, name='Roadrunner Supply, Inc.').json()
        assert body['vendor']['id'] == acme.pk and body['match'] == 'alias'

    def test_a_close_spelling_of_a_vetted_vendor_is_near(self, client, auth, funded_user):
        acme = create_vendor(funded_user, 'Acme Industries', vetted=True)

        body = get(client, '/lookup', auth, name='Acme Industires').json()

        assert body['vendor']['id'] == acme.pk and body['match'] == 'near'

    def test_no_match(self, client, auth, funded_user):
        create_vendor(funded_user, 'ACME')

        assert get(client, '/lookup', auth, name='Totally Different').json() == {
            'vendor': None,
            'match': 'none',
        }
        assert get(client, '/lookup', auth, name='   ').json() == {'vendor': None, 'match': 'none'}

    def test_it_creates_and_changes_nothing(self, client, auth, funded_user):
        create_vendor(funded_user, 'ACME')
        before = list(Vendor.objects.values_list('pk', 'name', 'vetted_at', 'updated_at'))

        get(client, '/lookup', auth, name='Brand New Vendor')
        get(client, '/lookup', auth, name='acme')

        assert list(Vendor.objects.values_list('pk', 'name', 'vetted_at', 'updated_at')) == before

    def test_name_is_required(self, client, auth):
        assert get(client, '/lookup', auth).status_code == 422

    def test_another_users_vendor_is_never_found(self, client, auth, other_user):
        create_vendor(other_user, 'ACME', vetted=True)

        assert get(client, '/lookup', auth, name='ACME').json()['match'] == 'none'


class TestActivity:
    def test_totals_per_currency_never_added(self, client, auth, funded_user, filed):
        acme = create_vendor(funded_user, 'ACME', vetted=True)
        filed(acme, amount='10.50', currency='USD', receipt_date=date(2026, 3, 1))
        filed(acme, amount='4.25', currency='USD', receipt_date=date(2026, 7, 9))
        filed(acme, amount='99.00', currency='EUR', receipt_date=date(2026, 5, 5))
        filed(acme, amount='500.00', currency='USD', receipt_date=date(2025, 5, 5))

        body = get(client, f'/{acme.pk}/activity', auth, year=2026).json()

        assert body == {
            'vendor_id': acme.pk,
            'year': 2026,
            'count': 3,
            'totals': [
                {'currency': 'EUR', 'amount': '99.00'},
                {'currency': 'USD', 'amount': '14.75'},
            ],
            'last_date': '2026-07-09',
        }

    def test_the_no_currency_group_is_last(self, client, auth, funded_user, filed):
        acme = create_vendor(funded_user, 'ACME', vetted=True)
        filed(acme, amount='1.00', currency='', receipt_date=date(2026, 1, 1))
        filed(acme, amount='2.00', currency='USD', receipt_date=date(2026, 1, 2))
        filed(acme, amount='3.00', currency='EUR', receipt_date=date(2026, 1, 3))

        body = get(client, f'/{acme.pk}/activity', auth, year=2026).json()

        assert [t['currency'] for t in body['totals']] == ['EUR', 'USD', '']

    def test_a_vendor_without_activity_is_zeros(self, client, auth, funded_user):
        acme = create_vendor(funded_user, 'ACME')

        body = get(client, f'/{acme.pk}/activity', auth, year=2026).json()

        assert body == {
            'vendor_id': acme.pk,
            'year': 2026,
            'count': 0,
            'totals': [],
            'last_date': None,
        }

    def test_the_default_year_is_this_one_where_you_are(self, client, auth, funded_user):
        from apps.accounts.services.timezones import user_today

        acme = create_vendor(funded_user, 'ACME')

        body = get(client, f'/{acme.pk}/activity', auth).json()

        assert body['year'] == user_today(funded_user).year

    @pytest.mark.parametrize('year', [1999, 3000])
    def test_a_year_out_of_range_is_a_400(self, client, auth, funded_user, year):
        acme = create_vendor(funded_user, 'ACME')

        response = get(client, f'/{acme.pk}/activity', auth, year=year)

        assert response.status_code == 400 and 'year' in response.json()['detail']

    def test_a_malformed_year_is_a_422(self, client, auth, funded_user):
        acme = create_vendor(funded_user, 'ACME')

        assert get(client, f'/{acme.pk}/activity', auth, year='abc').status_code == 422

    def test_another_users_vendor_is_a_404(self, client, auth, other_user):
        theirs = create_vendor(other_user, 'Theirs')

        assert get(client, f'/{theirs.pk}/activity', auth).status_code == 404

    def test_it_is_one_activity_query_for_the_vendor(self, client, auth, funded_user, filed):
        acme = create_vendor(funded_user, 'ACME', vetted=True)
        filed(acme, receipt_date=date(2026, 3, 1))

        with CaptureQueriesContext(connection) as captured:
            get(client, f'/{acme.pk}/activity', auth, year=2026)

        assert len(captured) <= 4, [q['sql'] for q in captured]
