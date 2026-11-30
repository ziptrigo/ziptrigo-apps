"""The endpoints that ask a vendor for a W-9 (`/api/w9/requests`)."""

from datetime import timedelta

import pytest
from django.conf import settings as django_settings
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.receipts.tests.factories import create_vendor
from apps.vendors.models import Vendor

from ..limits import MAX_OPEN_REQUESTS
from ..models import W9Account, W9Request
from ..services import vendor_requests as vr
from .api_support import auth, get, limit_rule, other_auth, patch, post  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

REQUEST_KEYS = {
    'id', 'state', 'vendor', 'vendor_name', 'email', 'message', 'url', 'expires_at',
    'revoked_at', 'fulfilled_at', 'form_id', 'last_sent_at', 'created_at',
}  # fmt: skip


def ask(client, auth, **payload):
    return post(client, '/requests', auth, payload)


class TestCreate:
    def test_a_new_vendor_and_the_link(self, client, auth, funded_user):
        response = ask(client, auth, vendor='Brand New Co', message='Please send it.')

        assert response.status_code == 201
        body = response.json()
        assert set(body) == REQUEST_KEYS
        assert body['state'] == 'open' and body['vendor_name'] == 'Brand New Co'
        assert body['url'].startswith(f'{django_settings.BASE_URL.rstrip("/")}/w9r/')
        assert body['email'] == '' and body['last_sent_at'] is None
        vendor = Vendor.objects.get(user=funded_user, name='Brand New Co')
        assert vendor.vetted and body['vendor'] == {'id': vendor.pk, 'name': 'Brand New Co'}

    def test_a_picked_vendor_and_an_email(self, client, auth, funded_user):
        vendor = create_vendor(funded_user, 'ACME')

        body = ask(client, auth, vendor_id=vendor.pk, email='Sales@Acme.COM').json()

        assert body['vendor']['id'] == vendor.pk and body['email'] == 'Sales@acme.com'
        assert body['last_sent_at'] is not None

    def test_vendor_and_vendor_id_together_are_a_400(self, client, auth, funded_user):
        vendor = create_vendor(funded_user, 'ACME')

        response = ask(client, auth, vendor='ACME', vendor_id=vendor.pk)

        assert response.status_code == 400
        assert response.json() == {
            'detail': 'vendor_id: Send either vendor or vendor_id, not both.'
        }

    def test_no_vendor_and_a_foreign_one_are_400s(self, client, auth, other_user):
        theirs = create_vendor(other_user, 'Theirs')

        none = ask(client, auth)
        foreign = ask(client, auth, vendor_id=theirs.pk)

        assert none.status_code == 400 and none.json() == {
            'detail': "vendor: Enter the vendor's name."
        }
        assert foreign.status_code == 400 and foreign.json()['detail'].startswith('vendor_id:')
        assert W9Request.objects.count() == 0

    def test_an_open_request_for_the_vendor_is_a_409_naming_it(self, client, auth, funded_user):
        first = ask(client, auth, vendor='Northwind Studio').json()

        response = ask(client, auth, vendor='Northwind Studio')

        assert response.status_code == 409
        body = response.json()
        assert body['existing_request_id'] == first['id']
        assert 'already requested' in body['detail']
        assert W9Request.objects.count() == 1

    def test_a_name_that_only_looks_like_a_vendor_is_a_409_until_confirmed(
        self, client, auth, funded_user
    ):
        existing = create_vendor(funded_user, 'Northwind Studio', vetted=True)

        near = ask(client, auth, vendor='Northwind Studios')
        confirmed = ask(client, auth, vendor='Northwind Studios', confirm_new=True)

        assert near.status_code == 409
        assert near.json()['similar_vendor_id'] == existing.pk
        assert near.json()['similar_vendor_name'] == 'Northwind Studio'
        assert confirmed.status_code == 201
        assert confirmed.json()['vendor']['id'] != existing.pk

    def test_account_refusals(self, client, auth, funded_user):
        funded_user.email_confirmed = False
        funded_user.save()
        unconfirmed = ask(client, auth, vendor='ACME')
        funded_user.email_confirmed = True
        funded_user.save()
        W9Account.objects.update_or_create(user=funded_user, defaults={'frozen_at': timezone.now()})
        frozen = ask(client, auth, vendor='ACME')

        assert unconfirmed.status_code == 400
        assert unconfirmed.json() == {'detail': 'Confirm your email address to request W-9s.'}
        assert frozen.status_code == 402

    def test_no_w9_storage_is_a_503(self, client, auth, unconfigured):
        assert ask(client, auth, vendor='ACME').status_code == 503

    def test_the_message_and_address_and_the_cap(self, client, auth, funded_user):
        bad_email = ask(client, auth, vendor='ACME', email='nope')
        tin = ask(client, auth, vendor='ACME', message='EIN 12-3456789')

        assert bad_email.json()['detail'].startswith('email: "nope"')
        assert tin.json()['detail'].startswith('message: ')
        assert '3456789' not in tin.content.decode()
        W9Request.objects.bulk_create(
            W9Request(
                user=funded_user,
                vendor_name=f'Vendor {index}',
                expires_at=timezone.now() + timedelta(days=5),
            )
            for index in range(MAX_OPEN_REQUESTS)
        )
        full = ask(client, auth, vendor='One More Co')
        assert full.status_code == 400 and 'at most 100 open' in full.json()['detail']

    def test_the_budget_a_request_and_an_email_each_and_refusals_spend_none(
        self, client, auth, settings
    ):
        limit_rule(settings, 'W9_REQUEST_USER', 3)

        assert ask(client, auth, vendor='ACME', email='nope').status_code == 400
        assert ask(client, auth).status_code == 400
        first = ask(
            client, auth, vendor='A One Co', email='a@x.org'
        )  # 2 hits: a request + an email
        # One hit is left: a request with an email needs two, so it is refused whole.
        refused = ask(client, auth, vendor='B Two Co', email='b@x.org')

        assert first.status_code == 201
        assert refused.status_code == 429 and 'Retry-After' in refused
        assert not W9Request.objects.filter(vendor_name='B Two Co').exists()
        assert ask(client, auth, vendor='C Three Co').status_code == 201  # one hit, link only

    def test_unknown_keys_are_a_422(self, client, auth):
        assert ask(client, auth, vendor='ACME', status='open').status_code == 422


class TestRead:
    def test_list_open_first_then_newest_and_get(self, client, auth, funded_user):
        old = vr.create_request(funded_user, vendor_name='Older Co')
        vr.revoke_request(old)
        newer = vr.create_request(funded_user, vendor_name='Newer Co')

        body = get(client, '/requests', auth).json()

        assert body['count'] == 2
        assert [r['vendor_name'] for r in body['results']] == ['Newer Co', 'Older Co']
        assert [r['state'] for r in body['results']] == ['open', 'revoked']
        assert get(client, f'/requests/{newer.pk}', auth).json()['id'] == str(newer.pk)

    def test_the_list_costs_the_same_queries_whatever_its_size(self, client, auth, funded_user):
        vr.create_request(funded_user, vendor_name='First Co')
        with CaptureQueriesContext(connection) as small:
            get(client, '/requests', auth)
        for name in ('Alpha Co', 'Bravo Ltd', 'Charlie Inc', 'Delta GmbH', 'Echo Corp', 'Fox Co'):
            vr.create_request(funded_user, vendor_name=name)
        with CaptureQueriesContext(connection) as large:
            assert get(client, '/requests', auth).json()['count'] == 7

        assert len(large) == len(small) <= 4

    def test_another_users_request_is_a_404_everywhere(self, client, other_auth, funded_user):
        found = vr.create_request(funded_user, vendor_name='Mine Co', email='a@x.org')

        assert get(client, f'/requests/{found.pk}', other_auth).status_code == 404
        assert (
            patch(client, f'/requests/{found.pk}', other_auth, {'message': 'x'}).status_code == 404
        )
        assert post(client, f'/requests/{found.pk}/resend', other_auth).status_code == 404
        assert post(client, f'/requests/{found.pk}/revoke', other_auth).status_code == 404
        assert get(client, '/requests', other_auth).json()['count'] == 0


class TestChange:
    def test_patch_the_address_and_the_message_and_null_clears(self, client, auth, funded_user):
        found = vr.create_request(funded_user, vendor_name='ACME Co', email='a@x.org', message='hi')

        changed = patch(client, f'/requests/{found.pk}', auth, {'email': 'b@x.org'}).json()
        cleared = patch(
            client, f'/requests/{found.pk}', auth, {'message': None, 'email': None}
        ).json()

        assert changed['email'] == 'b@x.org' and changed['message'] == 'hi'
        assert cleared['email'] == '' and cleared['message'] == ''

    def test_nothing_changed_spends_nothing_and_refusals_spend_nothing(
        self, client, auth, funded_user, settings
    ):
        found = vr.create_request(funded_user, vendor_name='ACME Co', email='a@x.org')
        limit_rule(settings, 'W9_REQUEST_USER', 1)

        assert patch(client, f'/requests/{found.pk}', auth, {}).status_code == 200
        assert patch(client, f'/requests/{found.pk}', auth, {'email': 'a@x.org'}).status_code == 200
        assert patch(client, f'/requests/{found.pk}', auth, {'email': 'bad'}).status_code == 400
        assert patch(client, f'/requests/{found.pk}', auth, {'email': 'b@x.org'}).status_code == 200
        limited = patch(client, f'/requests/{found.pk}', auth, {'email': 'c@x.org'})
        assert limited.status_code == 429

    def test_a_revoked_request_cannot_be_changed(self, client, auth, funded_user):
        found = vr.create_request(funded_user, vendor_name='ACME Co')
        vr.revoke_request(found)

        response = patch(client, f'/requests/{found.pk}', auth, {'message': 'x'})

        assert response.status_code == 400
        assert response.json() == {'detail': 'This request is no longer open.'}


class TestResendAndRevoke:
    def test_resend_after_the_cooldown(self, client, auth, funded_user):
        found = vr.create_request(funded_user, vendor_name='ACME Co', email='a@x.org')

        early = post(client, f'/requests/{found.pk}/resend', auth)
        W9Request.objects.filter(pk=found.pk).update(
            last_sent_at=timezone.now() - timedelta(minutes=11)
        )
        later = post(client, f'/requests/{found.pk}/resend', auth)

        assert early.status_code == 400 and 'emailed recently' in early.json()['detail']
        assert later.status_code == 200 and later.json()['last_sent_at'] is not None

    def test_a_request_with_no_address_cannot_be_resent_and_spends_nothing(
        self, client, auth, funded_user, settings
    ):
        found = vr.create_request(funded_user, vendor_name='ACME Co')
        limit_rule(settings, 'W9_REQUEST_USER', 1)

        response = post(client, f'/requests/{found.pk}/resend', auth)

        assert response.status_code == 400
        assert response.json() == {'detail': 'This request has no email address to send to.'}
        assert patch(client, f'/requests/{found.pk}', auth, {'email': 'a@x.org'}).status_code == 200

    def test_revoke_is_final_idempotent_and_never_rate_limited(
        self, client, auth, funded_user, settings
    ):
        found = vr.create_request(funded_user, vendor_name='ACME Co')
        limit_rule(settings, 'W9_REQUEST_USER', 1)
        W9Account.objects.update_or_create(user=funded_user, defaults={'frozen_at': timezone.now()})

        first = post(client, f'/requests/{found.pk}/revoke', auth)
        second = post(client, f'/requests/{found.pk}/revoke', auth)

        assert first.status_code == 200 and first.json()['state'] == 'revoked'
        assert second.json()['revoked_at'] == first.json()['revoked_at']
        assert vr.get_available(found.code) is None
