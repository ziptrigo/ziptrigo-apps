"""The inbox and settings endpoints of the API."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from ..models import (
    W9Account,
    W9Form,
    W9InboundEmail,
    W9InboundEmailStatus,
    W9InboundMessage,
    W9InboxCode,
    W9Settings,
)
from ..services import current_tax_year, get_account
from .api_support import auth, get, limit_rule, other_auth, patch, post  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def inbound(user, *, status=W9InboundEmailStatus.ACCEPTED, forms=(), **fields) -> W9InboundEmail:
    message = W9InboundMessage.objects.create(s3_key=f'w9/inbound/{timezone.now().timestamp()}')
    email = W9InboundEmail.objects.create(
        message=message,
        user=user,
        recipient='w9+x@ziptrigo.com',
        from_address=fields.pop('from_address', 'vendor@acme.com'),
        subject=fields.pop('subject', 'My W-9'),
        status=status,
        **fields,
    )
    for form in forms:
        W9Form.objects.filter(pk=form.pk).update(inbound_email=email)
    return email


class TestInbox:
    def test_the_address_the_senders_and_the_recent_emails(
        self, client, auth, funded_user, make_w9
    ):
        form = make_w9()
        email = inbound(funded_user, forms=[form], sender_authenticated=True)
        inbound(funded_user, status=W9InboundEmailStatus.REJECTED_SENDER, subject='Spam')

        body = get(client, '/inbox', auth).json()

        code = W9InboxCode.objects.get(account__user=funded_user, active=True).code
        assert body['address'] == f'w9+{code}@ziptrigo.com'
        assert body['sender_allowlist'] == []
        by_subject = {e['subject']: e for e in body['recent_emails']}
        assert by_subject['My W-9']['id'] == str(email.pk)
        assert by_subject['My W-9']['form_ids'] == [str(form.pk)]
        assert by_subject['My W-9']['sender_authenticated'] is True
        assert by_subject['My W-9']['outcome'] == ''
        assert by_subject['Spam']['outcome'] == 'sender not allowed'
        assert by_subject['Spam']['status'] == 'rejected_sender'

    def test_another_users_emails_are_not_listed(self, client, auth, other_user):
        inbound(other_user)

        assert get(client, '/inbox', auth).json()['recent_emails'] == []

    def test_the_inbox_costs_a_fixed_number_of_queries(self, client, auth, funded_user, make_w9):
        get(client, '/inbox', auth)  # the account and the first code
        inbound(funded_user, forms=[make_w9()])
        with CaptureQueriesContext(connection) as small:
            get(client, '/inbox', auth)
        for _ in range(5):
            inbound(funded_user, forms=[make_w9()])
        with CaptureQueriesContext(connection) as large:
            assert len(get(client, '/inbox', auth).json()['recent_emails']) == 6

        assert len(large) == len(small)

    def test_patch_sets_the_senders_and_an_empty_list_accepts_anyone(self, client, auth):
        body = patch(
            client, '/inbox', auth, {'sender_allowlist': ['Billing@Acme.com', '*@Vendor.org']}
        ).json()
        assert body['sender_allowlist'] == ['billing@acme.com', '*@vendor.org']

        assert (
            patch(client, '/inbox', auth, {'sender_allowlist': []}).json()['sender_allowlist'] == []
        )

    def test_null_and_no_keys_change_and_spend_nothing(self, client, auth, funded_user, settings):
        patch(client, '/inbox', auth, {'sender_allowlist': ['a@acme.com']})
        limit_rule(settings, 'W9_EDIT_USER', 1)

        assert patch(client, '/inbox', auth, {}).json()['sender_allowlist'] == ['a@acme.com']
        assert patch(client, '/inbox', auth, {'sender_allowlist': None}).status_code == 200
        assert patch(client, '/inbox', auth, {'sender_allowlist': []}).status_code == 200

    def test_the_list_already_stored_changes_nothing_and_spends_nothing(
        self, client, auth, settings
    ):
        patch(client, '/inbox', auth, {'sender_allowlist': ['A@Acme.com', '*@vendor.org']})
        limit_rule(settings, 'W9_EDIT_USER', 1)

        same = patch(client, '/inbox', auth, {'sender_allowlist': ['a@acme.com', '*@Vendor.org']})
        assert same.status_code == 200 and same.json()['sender_allowlist'] == [
            'a@acme.com',
            '*@vendor.org',
        ]
        assert (
            patch(client, '/inbox', auth, {'sender_allowlist': ['b@acme.com']}).status_code == 200
        )
        assert patch(client, '/inbox', auth, {'sender_allowlist': []}).status_code == 429

    def test_a_taxpayer_id_in_a_subject_or_a_note_is_masked_never_stored_changed(
        self, client, auth, funded_user
    ):
        email = inbound(
            funded_user,
            subject='W-9 for EIN 12-3456789, SSN 123-45-6789',
            note='skipped w9 123456789.pdf',
            status=W9InboundEmailStatus.NO_ATTACHMENT,
        )

        body = get(client, '/inbox', auth).json()

        row = body['recent_emails'][0]
        assert row['subject'] == 'W-9 for EIN ••6789, SSN ••6789'
        assert row['note'] == 'skipped w9 ••6789.pdf'
        assert '3456789' not in str(body) and '45-6789' not in str(body)
        email.refresh_from_db()
        assert email.subject == 'W-9 for EIN 12-3456789, SSN 123-45-6789'  # as received

    def test_a_refused_list_is_a_400_that_spends_nothing(self, client, auth, settings):
        limit_rule(settings, 'W9_EDIT_USER', 1)

        refused = patch(client, '/inbox', auth, {'sender_allowlist': ['not an address']})

        assert refused.status_code == 400
        assert refused.json()['detail'].startswith('sender_allowlist:')
        assert (
            patch(client, '/inbox', auth, {'sender_allowlist': ['a@acme.com']}).status_code == 200
        )
        assert (
            patch(client, '/inbox', auth, {'sender_allowlist': ['b@acme.com']}).status_code == 429
        )

    def test_unknown_keys_are_a_422(self, client, auth):
        assert patch(client, '/inbox', auth, {'address': 'x'}).status_code == 422

    def test_regenerate_retires_the_address_and_is_limited(self, client, auth, settings):
        old = get(client, '/inbox', auth).json()['address']
        limit_rule(settings, 'W9_REGENERATE_USER', 1)

        new = post(client, '/inbox/regenerate', auth)

        assert new.status_code == 200 and new.json()['address'] != old
        assert get(client, '/inbox', auth).json()['address'] == new.json()['address']
        limited = post(client, '/inbox/regenerate', auth)
        assert limited.status_code == 429 and 'Retry-After' in limited


class TestSettings:
    def test_prices_limits_and_the_account(self, client, auth, make_w9, funded_user):
        make_w9()
        make_w9(deleted_at=timezone.now())
        make_w9(uploaded=False)

        body = get(client, '/settings', auth).json()

        assert body['reading_enabled'] is False and body['price_per_file'] == 1
        assert body['export_price_per_file'] == 3 and body['export_retention_days'] == 30
        assert body['share_days'] == 14 and body['request_days'] == 30 and body['trash_days'] == 30
        assert body['max_forms_per_share'] == 200 and body['max_recipients_per_share'] == 20
        assert body['max_contacts'] == 20 and body['max_open_requests'] == 100
        assert 'application/pdf' in body['allowed_types']
        assert body['storage_configured'] is True and body['frozen'] is False
        assert (body['form_count'], body['trashed_count']) == (1, 1)
        assert body['credits_balance'] == 100 and body['tax_year'] == current_tax_year(funded_user)
        assert body['stored_bytes'] > 0

    def test_it_follows_the_admins_settings_and_the_state_of_storage(
        self, client, auth, funded_user, unconfigured
    ):
        config = W9Settings.load()
        config.price_per_file = 7
        config.save()
        get_account(funded_user)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        body = get(client, '/settings', auth).json()

        assert body['price_per_file'] == 7
        assert body['storage_configured'] is False and body['frozen'] is True

    def test_asking_creates_no_account(self, client, auth, funded_user):
        assert get(client, '/settings', auth).status_code == 200
        assert not W9Account.objects.filter(user=funded_user).exists()

    def test_a_patch_is_not_allowed(self, client, auth):
        assert patch(client, '/settings', auth, {'price_per_file': 0}).status_code == 405
