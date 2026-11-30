"""The shared vendors JWT API (`/api/vendors/...`) with Receipts and a fake second app registered
(W-9 Tracker's own use is tested in `apps/w9/tests/test_api_vendors.py`): list, read, rename,
vet, delete and merge, the 404s for other users' vendors, and the query counts."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.receipts.models import ReceiptStatus
from apps.receipts.tests.factories import create_receipt, create_vendor
from apps.vendors import registry
from apps.vendors.models import Vendor, VendorAlias

from ..schemas import MAX_MERGE_IDS
from .api_support import (  # noqa: F401 -- the fixtures are used by name
    auth,
    delete,
    get,
    other_auth,
    patch,
    post,
)
from .support import FakeApp

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def filed(funded_user, fake_storage):
    """Create a receipt filed under `vendor` (its text is the vendor's name)."""

    def _filed(vendor: Vendor, **fields):
        fields.setdefault('status', ReceiptStatus.PROCESSED)
        return create_receipt(
            funded_user, fake_storage, vendor_ref=vendor, vendor=vendor.name, **fields
        )

    return _filed


@pytest.fixture
def forms_app():
    """A second app that uses vendors, with rows `{row id: vendor id}` kept in memory."""
    app = FakeApp()
    registry.register(app.use())
    return app


def names(response) -> list[str]:
    return [v['name'] for v in response.json()['results']]


VENDOR_FIELDS = {
    'id',
    'name',
    'vetted',
    'vetted_at',
    'aliases',
    'usage',
    'usage_text',
    'created_at',
}


class TestList:
    def test_the_shape_and_the_order(self, client, auth, funded_user):
        create_vendor(funded_user, 'zeta', vetted=True)
        create_vendor(funded_user, 'Alpha', aliases=('Alpha Industries',))

        response = get(client, '/', auth)

        assert response.status_code == 200
        body = response.json()
        assert (body['count'], body['limit'], body['offset']) == (2, 20, 0)
        assert names(response) == ['Alpha', 'zeta']
        first = body['results'][0]
        assert set(first) == VENDOR_FIELDS
        assert first['vetted'] is False and first['vetted_at'] is None
        assert first['aliases'] == [{'name': 'Alpha Industries', 'source': 'extracted'}]
        assert first['usage'] == [] and first['usage_text'] == ''
        assert body['results'][1]['vetted_at'] is not None

    def test_the_vendors_own_name_is_not_an_alias(self, client, auth, funded_user):
        create_vendor(funded_user, 'ACME')
        VendorAlias.objects.create(
            user=funded_user,
            vendor=Vendor.objects.get(name='ACME'),
            key='acme worldwide',
            name='ACME Worldwide',
            source='merge',
        )

        [vendor] = get(client, '/', auth).json()['results']

        assert vendor['aliases'] == [{'name': 'ACME Worldwide', 'source': 'merge'}]

    def test_usage_comes_from_every_registered_app(
        self, client, auth, funded_user, filed, forms_app
    ):
        acme = create_vendor(funded_user, 'ACME')
        filed(acme)
        filed(acme)
        forms_app.rows[1] = acme.pk
        create_vendor(funded_user, 'Unused')

        by_name = {v['name']: v for v in get(client, '/', auth).json()['results']}

        assert by_name['ACME']['usage'] == [
            {'app': 'receipts', 'noun': 'receipts', 'count': 2},
            {'app': 'fake', 'noun': 'forms', 'count': 1},
        ]
        assert by_name['ACME']['usage_text'] == '2 receipts and 1 form'
        assert by_name['Unused']['usage'] == []

    def test_a_receipt_in_the_trash_counts(self, client, auth, funded_user, filed):
        from django.utils import timezone

        acme = create_vendor(funded_user, 'ACME')
        filed(acme, deleted_at=timezone.now())

        [vendor] = get(client, '/', auth).json()['results']

        assert vendor['usage_text'] == '1 receipt'

    def test_status_filter(self, client, auth, funded_user):
        create_vendor(funded_user, 'Vetted Co', vetted=True)
        create_vendor(funded_user, 'New Co')

        assert names(get(client, '/', auth, status='to_vet')) == ['New Co']
        assert names(get(client, '/', auth, status='vetted')) == ['Vetted Co']
        assert len(names(get(client, '/', auth, status='all'))) == 2

    def test_an_unknown_status_is_a_400(self, client, auth):
        response = get(client, '/', auth, status='nope')

        assert response.status_code == 400
        assert 'Unknown status' in response.json()['detail']

    def test_search_matches_names_and_aliases(self, client, auth, funded_user):
        create_vendor(funded_user, 'Northwind', aliases=('NW Traders',))
        create_vendor(funded_user, 'Other')

        assert names(get(client, '/', auth, q='northw')) == ['Northwind']
        assert names(get(client, '/', auth, q='traders')) == ['Northwind']
        assert names(get(client, '/', auth, q='nothing-like-it')) == []

    def test_paging(self, client, auth, funded_user):
        for letter in 'abcde':
            create_vendor(funded_user, letter)

        body = get(client, '/', auth, limit=2, offset=2).json()

        assert body['count'] == 5 and [v['name'] for v in body['results']] == ['c', 'd']

    def test_the_limit_is_clamped(self, client, auth):
        assert get(client, '/', auth, limit=5000).json()['limit'] == 100
        assert get(client, '/', auth, limit=0, offset=-4).json()['limit'] == 1

    def test_only_your_vendors(self, client, auth, funded_user, other_user):
        create_vendor(funded_user, 'Mine')
        create_vendor(other_user, 'Theirs')

        assert names(get(client, '/', auth)) == ['Mine']

    def test_the_query_count_does_not_depend_on_the_number_of_vendors_or_apps(
        self, client, auth, funded_user, filed, forms_app
    ):
        def queries():
            with CaptureQueriesContext(connection) as captured:
                assert get(client, '/', auth, limit=100).status_code == 200
            return len(captured)

        acme = create_vendor(funded_user, 'ACME')
        filed(acme)
        forms_app.rows[1] = acme.pk
        few = queries()
        for n in range(25):
            vendor = create_vendor(funded_user, f'Vendor {n}', aliases=(f'Alias {n}',))
            filed(vendor)
            forms_app.rows[100 + n] = vendor.pk
        many = queries()

        assert few == many <= 5, (few, many)


class TestGet:
    def test_one_vendor(self, client, auth, funded_user, filed, forms_app):
        acme = create_vendor(funded_user, 'ACME', vetted=True, aliases=('ACME Industries',))
        filed(acme)
        forms_app.rows[1] = acme.pk

        response = get(client, f'/{acme.pk}', auth)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == VENDOR_FIELDS
        assert body['id'] == acme.pk and body['vetted'] is True
        assert body['aliases'] == [{'name': 'ACME Industries', 'source': 'user'}]
        assert body['usage_text'] == '1 receipt and 1 form'
        assert 'receipt_count' not in body  # app-neutral: no field of any one app

    def test_another_users_vendor_is_a_404(self, client, auth, other_user):
        theirs = create_vendor(other_user, 'Theirs')

        assert get(client, f'/{theirs.pk}', auth).status_code == 404

    def test_an_unknown_id_is_a_404(self, client, auth):
        assert get(client, '/999999', auth).status_code == 404


class TestUpdate:
    def test_a_rename_vets_and_keeps_the_old_name_as_an_alias(
        self, client, auth, funded_user, filed
    ):
        acme = create_vendor(funded_user, 'ACME')
        receipt = filed(acme)

        response = patch(client, f'/{acme.pk}', auth, {'name': 'ACME Industrial'})

        assert response.status_code == 200
        body = response.json()
        assert body['name'] == 'ACME Industrial' and body['vetted'] is True
        assert {a['name'] for a in body['aliases']} == {'ACME'}
        receipt.refresh_from_db()
        assert receipt.vendor == 'ACME Industrial'  # the app's own text followed (its hook)

    def test_a_rename_can_leave_it_unvetted(self, client, auth, funded_user):
        acme = create_vendor(funded_user, 'ACME')

        body = patch(client, f'/{acme.pk}', auth, {'name': 'ACME Ltd', 'vetted': False}).json()

        assert body['name'] == 'ACME Ltd' and body['vetted'] is False

    def test_vetting_and_unvetting(self, client, auth, funded_user):
        acme = create_vendor(funded_user, 'ACME')

        assert patch(client, f'/{acme.pk}', auth, {'vetted': True}).json()['vetted'] is True
        assert patch(client, f'/{acme.pk}', auth, {'vetted': False}).json()['vetted'] is False

    def test_a_name_another_vendor_has_is_a_409_naming_it(self, client, auth, funded_user):
        other = create_vendor(funded_user, 'Acme LLC')
        acme = create_vendor(funded_user, 'Zed')

        response = patch(client, f'/{acme.pk}', auth, {'name': 'ACME'})

        assert response.status_code == 409
        assert response.json() == {
            'detail': 'You already have a vendor called Acme LLC.',
            'conflicting_vendor_id': other.pk,
            'conflicting_vendor_name': 'Acme LLC',
        }
        acme.refresh_from_db()
        assert acme.name == 'Zed'

    def test_null_means_unchanged(self, client, auth, funded_user):
        acme = create_vendor(funded_user, 'ACME', vetted=True)

        body = patch(client, f'/{acme.pk}', auth, {'name': None, 'vetted': None}).json()

        assert body['name'] == 'ACME' and body['vetted'] is True

    def test_an_empty_name_is_a_400(self, client, auth, funded_user):
        acme = create_vendor(funded_user, 'ACME')

        assert patch(client, f'/{acme.pk}', auth, {'name': '   '}).status_code == 400

    def test_an_unknown_key_is_a_422(self, client, auth, funded_user):
        acme = create_vendor(funded_user, 'ACME')

        assert patch(client, f'/{acme.pk}', auth, {'color': 'red'}).status_code == 422

    def test_another_users_vendor_is_a_404_and_unchanged(
        self, client, auth, other_auth, funded_user, other_user
    ):
        theirs = create_vendor(other_user, 'Theirs')

        assert patch(client, f'/{theirs.pk}', auth, {'name': 'Mine now'}).status_code == 404
        theirs.refresh_from_db()
        assert theirs.name == 'Theirs'

    def test_a_hook_that_fails_rolls_the_rename_back(self, client, auth, funded_user, forms_app):
        acme = create_vendor(funded_user, 'ACME')
        forms_app.fail_on = 'renamed'

        with pytest.raises(RuntimeError):
            patch(client, f'/{acme.pk}', auth, {'name': 'Something else'})

        acme.refresh_from_db()
        assert acme.name == 'ACME'


class TestDelete:
    def test_an_unused_vendor_is_deleted(self, client, auth, funded_user):
        acme = create_vendor(funded_user, 'ACME')

        assert delete(client, f'/{acme.pk}', auth).status_code == 204
        assert not Vendor.objects.filter(pk=acme.pk).exists()
        assert get(client, f'/{acme.pk}', auth).status_code == 404

    def test_a_used_vendor_is_refused_with_the_apps_nouns(
        self, client, auth, funded_user, filed, forms_app
    ):
        acme = create_vendor(funded_user, 'ACME')
        filed(acme)
        forms_app.rows[1] = acme.pk

        response = delete(client, f'/{acme.pk}', auth)

        assert response.status_code == 400
        detail = response.json()['detail']
        assert 'still has' in detail and 'receipts' in detail and 'forms' in detail
        assert Vendor.objects.filter(pk=acme.pk).exists()

    def test_another_users_vendor_is_a_404(self, client, auth, other_user):
        theirs = create_vendor(other_user, 'Theirs')

        assert delete(client, f'/{theirs.pk}', auth).status_code == 404
        assert Vendor.objects.filter(pk=theirs.pk).exists()


class TestMerge:
    def test_it_moves_what_every_app_filed_and_keeps_the_names(
        self, client, auth, funded_user, filed, forms_app
    ):
        keep = create_vendor(funded_user, 'ACME')
        one = create_vendor(funded_user, 'Acme Industrial')
        two = create_vendor(funded_user, 'ACME Worldwide')
        receipt = filed(one)
        forms_app.rows[7] = two.pk

        response = post(client, '/merge', auth, {'keep': keep.pk, 'merge': [one.pk, two.pk]})

        assert response.status_code == 200
        body = response.json()
        assert body['id'] == keep.pk and body['vetted'] is True
        assert body['usage_text'] == '1 receipt and 1 form'
        assert {a['name'] for a in body['aliases']} == {'Acme Industrial', 'ACME Worldwide'}
        assert set(Vendor.objects.filter(user=funded_user).values_list('pk', flat=True)) == {
            keep.pk
        }
        receipt.refresh_from_db()
        assert receipt.vendor_ref_id == keep.pk and receipt.vendor == 'ACME'
        assert forms_app.rows[7] == keep.pk

    def test_a_repeated_id_and_keep_itself_are_ignored(self, client, auth, funded_user):
        keep = create_vendor(funded_user, 'ACME')
        other = create_vendor(funded_user, 'Other')

        response = post(
            client, '/merge', auth, {'keep': keep.pk, 'merge': [other.pk, other.pk, keep.pk]}
        )

        assert response.status_code == 200

    def test_nothing_to_merge_is_a_400(self, client, auth, funded_user):
        keep = create_vendor(funded_user, 'ACME')

        for merge in ([], [keep.pk]):
            response = post(client, '/merge', auth, {'keep': keep.pk, 'merge': merge})
            assert response.status_code == 400
            assert 'at least two' in response.json()['detail']

    def test_a_foreign_id_is_a_404_and_nothing_is_merged(
        self, client, auth, funded_user, other_user
    ):
        keep = create_vendor(funded_user, 'ACME')
        mine = create_vendor(funded_user, 'Mine')
        theirs = create_vendor(other_user, 'Theirs')

        for body in (
            {'keep': keep.pk, 'merge': [mine.pk, theirs.pk]},
            {'keep': theirs.pk, 'merge': [mine.pk]},
            {'keep': keep.pk, 'merge': [999999]},
        ):
            assert post(client, '/merge', auth, body).status_code == 404
        assert Vendor.objects.filter(pk__in=[mine.pk, theirs.pk]).count() == 2

    def test_too_many_ids_is_a_422(self, client, auth, funded_user):
        keep = create_vendor(funded_user, 'ACME')

        response = post(
            client, '/merge', auth, {'keep': keep.pk, 'merge': list(range(MAX_MERGE_IDS + 1))}
        )

        assert response.status_code == 422

    def test_a_failing_hook_rolls_the_merge_back(self, client, auth, funded_user, forms_app):
        keep = create_vendor(funded_user, 'ACME')
        other = create_vendor(funded_user, 'Other')
        forms_app.rows[1] = other.pk
        forms_app.fail_on = 'merged'

        with pytest.raises(RuntimeError):
            post(client, '/merge', auth, {'keep': keep.pk, 'merge': [other.pk]})

        assert Vendor.objects.filter(pk=other.pk).exists()

    def test_an_unknown_key_is_a_422(self, client, auth, funded_user):
        keep = create_vendor(funded_user, 'ACME')

        assert (
            post(client, '/merge', auth, {'keep': keep.pk, 'merge': [], 'x': 1}).status_code == 422
        )
