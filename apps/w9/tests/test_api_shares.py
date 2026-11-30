"""The endpoints that send W-9s to accounting (`/api/w9/shares`)."""

from datetime import timedelta

import pytest
from django.conf import settings as django_settings
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from ..models import W9Account, W9Contact, W9Form, W9Share, W9ShareDownload, W9ShareRecipient
from ..services import contacts, shares
from .api_support import auth, delete, get, limit_rule, other_auth, post  # noqa: F401
from .share_support import make_share, sent_mail  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def form(make_ready):
    return make_ready('Northwind Studio LLC', vendor='Northwind')


def send(client, auth, forms, **overrides):
    payload = {
        'form_ids': [str(f.pk) for f in forms],
        'emails': ['books@harbor-cpa.com'],
        'message': '',
    }
    payload.update(overrides)
    return post(client, '/shares', auth, payload)


class TestCreate:
    def test_sends_a_link_marks_the_w9s_as_sent_and_answers_the_share(
        self, client, auth, form, funded_user
    ):
        response = send(client, auth, [form], message='Please file these.')

        assert response.status_code == 201
        body = response.json()
        assert set(body) == {
            'id', 'url', 'state', 'message', 'expires_at', 'revoked_at', 'created_at',
            'recipients', 'forms', 'downloads',
        }  # fmt: skip
        assert body['url'].startswith(f'{django_settings.BASE_URL.rstrip("/")}/w9s/')
        assert body['state'] == 'active' and body['message'] == 'Please file these.'
        assert [r['email'] for r in body['recipients']] == ['books@harbor-cpa.com']
        assert body['recipients'][0]['last_sent_at'] is not None
        assert body['forms'] == [
            {
                'id': str(form.pk),
                'label': 'Northwind (Northwind Studio LLC)',
                'vendor_id': form.vendor_id,
            }
        ]
        assert body['downloads'] == []
        stamped = W9Form.objects.get(pk=form.pk)
        assert stamped.sent_at is not None and stamped.sent_note.startswith('Shared with')

    def test_contacts_and_addresses_together(self, client, auth, form, funded_user):
        contact = contacts.create_contact(funded_user, 'Pat', 'pat@harbor-cpa.com')

        body = send(
            client,
            auth,
            [form],
            contact_ids=[str(contact.pk)],
            emails=['extra@x.org', 'PAT@harbor-cpa.com'],
        ).json()

        assert sorted(r['email'] for r in body['recipients']) == [
            'extra@x.org',
            'pat@harbor-cpa.com',
        ]

    def test_refusals_by_field_name_of_the_body(self, client, auth, form, make_w9, other_user):
        review = make_w9(legal_name='Not ready')
        theirs = W9Contact.objects.create(user=other_user, name='T', email='t@x.org')

        not_ready = send(client, auth, [review])
        gone = send(
            client, auth, [form], form_ids=[str(form.pk), '00000000-0000-0000-0000-000000000000']
        )
        none = send(client, auth, [form], form_ids=[])
        bad_id = send(client, auth, [form], form_ids=['nope'])
        no_address = send(client, auth, [form], emails=[])
        bad_address = send(client, auth, [form], emails=['nope'])
        foreign = send(client, auth, [form], contact_ids=[str(theirs.pk)])
        tin = send(client, auth, [form], message='EIN 12-3456789')

        assert not_ready.json() == {'detail': 'form_ids: Only W-9s that are filled in can be sent.'}
        assert gone.json() == {'detail': "form_ids: Some of those W-9s can't be found."}
        assert none.json() == {'detail': 'form_ids: Choose at least one W-9 to send.'}
        assert bad_id.json() == {'detail': "form_ids: Some of those W-9s can't be found."}
        assert no_address.json() == {'detail': 'emails: Add at least one email address.'}
        assert bad_address.json()['detail'].startswith('emails: "nope"')
        assert foreign.json() == {'detail': 'contact_ids: Choose your own contacts.'}
        assert tin.json()['detail'].startswith("message: Don't put a taxpayer ID")
        assert '3456789' not in tin.content.decode()
        for response in (not_ready, gone, none, bad_id, no_address, bad_address, foreign, tin):
            assert response.status_code == 400
        assert W9Share.objects.count() == 0
        assert W9Form.objects.get(pk=form.pk).sent_at is None

    def test_an_unconfirmed_account_email_is_a_400(self, client, auth, form, funded_user):
        funded_user.email_confirmed = False
        funded_user.save()

        response = send(client, auth, [form])

        assert response.status_code == 400
        assert response.json() == {'detail': 'Confirm your email address to send W-9s.'}

    def test_no_w9_storage_is_a_503(self, client, auth, form, unconfigured):
        response = send(client, auth, [form])

        assert response.status_code == 503
        assert response.json() == {'detail': "W-9 uploads aren't set up on this site yet."}

    def test_a_frozen_account_is_a_402(self, client, auth, form, funded_user):
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        response = send(client, auth, [form])

        assert response.status_code == 402
        assert response.json() == {'detail': 'Your W-9s are paused until you add credits.'}

    def test_the_budget_is_one_hit_per_email_and_a_refusal_spends_none(
        self, client, auth, form, make_w9, settings
    ):
        limit_rule(settings, 'W9_SEND_USER', 2)
        review = make_w9(legal_name='Not ready')

        assert send(client, auth, [review]).status_code == 400
        assert send(client, auth, [form], emails=[]).status_code == 400
        too_many = send(client, auth, [form], emails=['a@x.org', 'b@x.org', 'c@x.org'])
        assert too_many.status_code == 429 and 'Retry-After' in too_many
        assert W9Share.objects.count() == 0  # the request that did not fit emailed nobody
        assert send(client, auth, [form], emails=['a@x.org', 'b@x.org']).status_code == 201
        assert send(client, auth, [form], emails=['c@x.org']).status_code == 429

    def test_unknown_keys_and_too_long_lists_are_a_422(self, client, auth, form):
        assert send(client, auth, [form], extra=1).status_code == 422
        assert send(client, auth, [form], form_ids=['x'] * 500).status_code == 422
        assert send(client, auth, [form], emails=['a@x.org'] * 50).status_code == 422


class TestRead:
    def test_list_has_each_share_with_its_people_and_counts(
        self, client, auth, form, funded_user, other_user
    ):
        share = make_share(funded_user, [form], ['a@x.org', 'b@x.org'], 'hello')
        W9ShareDownload.objects.create(
            share=share, form=form, email='a@x.org', label='Northwind', ip='203.0.113.9'
        )
        other_form = W9Form.objects.create(user=other_user, uploaded=True, status='ready')
        make_share(other_user, [other_form], ['z@x.org'])

        body = get(client, '/shares', auth).json()

        assert body['count'] == 1 and body['limit'] == 50 and body['offset'] == 0
        (item,) = body['results']
        assert item['id'] == str(share.pk) and item['state'] == 'active'
        assert item['url'].endswith(f'/w9s/{share.code}')
        assert item['recipients'] == ['a@x.org', 'b@x.org']
        assert (item['recipient_count'], item['form_count'], item['download_count']) == (2, 1, 1)
        assert '203.0.113.9' not in str(body)

    def test_the_list_costs_the_same_queries_whatever_its_size(
        self, client, auth, funded_user, make_ready
    ):
        make_share(funded_user, [make_ready('One LLC', vendor='One')])
        with CaptureQueriesContext(connection) as small:
            get(client, '/shares', auth)
        for index in range(6):
            make_share(
                funded_user,
                [make_ready(f'V{index} LLC', vendor=f'V{index}')],
                ['a@x.org', 'b@x.org'],
            )
        with CaptureQueriesContext(connection) as large:
            assert get(client, '/shares', auth).json()['count'] == 7

        assert len(large) == len(small) <= 5

    def test_paging(self, client, auth, form, funded_user):
        for _ in range(3):
            make_share(funded_user, [form])

        page = get(client, '/shares', auth, limit=2, offset=2).json()

        assert (page['count'], len(page['results'])) == (3, 1)

    def test_detail_has_people_w9s_and_a_download_log_without_ips(
        self, client, auth, form, funded_user
    ):
        share = make_share(funded_user, [form], ['a@x.org'])
        W9ShareDownload.objects.create(
            share=share, form=form, email='a@x.org', label='Northwind', ip='203.0.113.9'
        )
        W9ShareDownload.objects.create(share=share, email='a@x.org', label='All', is_zip=True)

        response = get(client, f'/shares/{share.pk}', auth)

        assert response.status_code == 200
        body = response.json()
        assert {d['label'] for d in body['downloads']} == {'Northwind', 'All'}
        assert set(body['downloads'][0]) == {'id', 'email', 'label', 'is_zip', 'created_at'}
        assert '203.0.113.9' not in response.content.decode()
        assert body['forms'][0]['id'] == str(form.pk)

    def test_the_detail_costs_the_same_queries_whatever_its_size(
        self, client, auth, funded_user, make_ready
    ):
        small_share = make_share(funded_user, [make_ready('One LLC', vendor='One')], ['a@x.org'])
        W9ShareDownload.objects.create(share=small_share, email='a@x.org', label='One')
        with CaptureQueriesContext(connection) as small:
            assert get(client, f'/shares/{small_share.pk}', auth).status_code == 200

        forms = [make_ready(f'V{i} LLC', vendor=f'V{i}') for i in range(6)]
        big_share = make_share(funded_user, forms, [f'p{i}@x.org' for i in range(5)])
        for form in forms:
            W9ShareDownload.objects.create(
                share=big_share, form=form, email='p0@x.org', label=form.legal_name
            )
        with CaptureQueriesContext(connection) as large:
            body = get(client, f'/shares/{big_share.pk}', auth).json()

        assert (len(body['forms']), len(body['recipients']), len(body['downloads'])) == (6, 5, 6)
        assert len(large) == len(small)

    def test_a_taxpayer_id_in_a_vendor_name_or_a_log_label_is_masked(
        self, client, auth, funded_user, make_ready
    ):
        form = make_ready('Store LLC', vendor='Store 12-3456789')
        share = make_share(funded_user, [form], ['a@x.org'])
        W9ShareDownload.objects.create(
            share=share, form=form, email='a@x.org', label='w9 123-45-6789.pdf'
        )

        body = get(client, f'/shares/{share.pk}', auth).json()

        assert body['forms'][0]['label'] == 'Store ••6789 (Store LLC)'
        assert body['downloads'][0]['label'] == 'w9 ••6789.pdf'
        assert '3456789' not in str(body) and '45-6789' not in str(body)

    def test_another_users_share_is_a_404_everywhere(self, client, other_auth, form, funded_user):
        share = make_share(funded_user, [form])
        person = share.recipients.get()

        assert get(client, f'/shares/{share.pk}', other_auth).status_code == 404
        assert post(client, f'/shares/{share.pk}/revoke', other_auth).status_code == 404
        path = f'/shares/{share.pk}/recipients/{person.pk}'
        assert post(client, f'{path}/resend', other_auth).status_code == 404
        assert delete(client, path, other_auth).status_code == 404
        assert get(client, '/shares', other_auth).json()['count'] == 0


class TestResend:
    def test_resends_after_the_cooldown_and_not_before(self, client, auth, form, funded_user):
        share = make_share(funded_user, [form])
        person = share.recipients.get()
        path = f'/shares/{share.pk}/recipients/{person.pk}/resend'

        early = post(client, path, auth)
        W9ShareRecipient.objects.filter(pk=person.pk).update(
            last_sent_at=timezone.now() - timedelta(minutes=11)
        )
        later = post(client, path, auth)

        assert early.status_code == 400 and 'emailed recently' in early.json()['detail']
        assert later.status_code == 200 and later.json()['id'] == str(share.pk)

    def test_a_refusal_spends_none_of_the_budget(self, client, auth, form, funded_user, settings):
        share = make_share(funded_user, [form])
        person = share.recipients.get()
        path = f'/shares/{share.pk}/recipients/{person.pk}/resend'
        limit_rule(settings, 'W9_SEND_USER', 1)

        assert post(client, path, auth).status_code == 400  # cooldown
        W9ShareRecipient.objects.filter(pk=person.pk).update(
            last_sent_at=timezone.now() - timedelta(minutes=11)
        )
        assert post(client, path, auth).status_code == 200
        W9ShareRecipient.objects.filter(pk=person.pk).update(
            last_sent_at=timezone.now() - timedelta(minutes=11)
        )
        assert post(client, path, auth).status_code == 429

    def test_a_revoked_share_cannot_be_resent(self, client, auth, form, funded_user):
        share = make_share(funded_user, [form])
        person = share.recipients.get()
        post(client, f'/shares/{share.pk}/revoke', auth)
        W9ShareRecipient.objects.filter(pk=person.pk).update(
            last_sent_at=timezone.now() - timedelta(minutes=11)
        )

        response = post(client, f'/shares/{share.pk}/recipients/{person.pk}/resend', auth)

        assert response.status_code == 400
        assert response.json() == {'detail': 'This link no longer works.'}

    def test_a_person_of_another_share_is_a_404(self, client, auth, form, funded_user):
        mine = make_share(funded_user, [form])
        other = make_share(funded_user, [form], ['z@x.org'])
        person = other.recipients.get()

        assert (
            post(client, f'/shares/{mine.pk}/recipients/{person.pk}/resend', auth).status_code
            == 404
        )


class TestRemoveAndRevoke:
    def test_removing_a_person_is_a_204_and_then_a_404(self, client, auth, form, funded_user):
        share = make_share(funded_user, [form], ['a@x.org', 'b@x.org'])
        person = share.recipients.get(email='a@x.org')
        path = f'/shares/{share.pk}/recipients/{person.pk}'

        assert delete(client, path, auth).status_code == 204
        assert delete(client, path, auth).status_code == 404
        assert [p.email for p in share.recipients.all()] == ['b@x.org']

    def test_revoke_is_idempotent_final_and_never_rate_limited(
        self, client, auth, form, funded_user, settings
    ):
        share = make_share(funded_user, [form])
        limit_rule(settings, 'W9_SEND_USER', 1)
        funded_user.status = type(funded_user).STATUS_ACTIVE

        first = post(client, f'/shares/{share.pk}/revoke', auth)
        second = post(client, f'/shares/{share.pk}/revoke', auth)

        assert first.status_code == 200 and first.json()['state'] == 'revoked'
        assert second.json()['revoked_at'] == first.json()['revoked_at']
        assert shares.get_available(share.code) is None
