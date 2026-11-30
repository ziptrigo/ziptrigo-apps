"""Receive W-9s by email (issue #360, phase 5a) outside the ingest itself: the settings page and its
endpoints, the address functions, `w9_ingest_eml`, the jobs, the admin and the settings."""

import re
from datetime import timedelta
from html import unescape
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from apps.core.scheduler.registry import get_jobs
from apps.receipts.tests.emails import Ses, build_email, pdf
from apps.receipts.tests.factories import make_user

from ..models import (
    W9Account,
    W9Form,
    W9InboundEmail,
    W9InboundEmailStatus,
    W9InboundMessage,
    W9InboundMessageStatus,
    W9InboxCode,
    W9Settings,
)
from ..services import get_account, inbound
from ..services.inbox import (
    active_inbox_code,
    inbox_address_for,
    recent_emails,
    regenerate_inbox_code,
    update_inbox_settings,
)
from ..services.storage import FAILED_PREFIX, INBOUND_PREFIX

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


def text(response) -> str:
    return unescape(response.content.decode())


def plain(response) -> str:
    """The page's words: no tags, white space collapsed."""
    return ' '.join(re.sub(r'<[^>]+>', '', text(response)).split())


def make_email(user, message=None, **fields) -> W9InboundEmail:
    message = message or W9InboundMessage.objects.create(
        s3_key=f'{INBOUND_PREFIX}m-{W9InboundMessage.objects.count()}'
    )
    fields.setdefault('recipient', f'r{W9InboundEmail.objects.count()}')
    return W9InboundEmail.objects.create(user=user, message=message, **fields)


class TestAddress:
    def test_it_is_w9_plus_the_code_at_the_configured_domain(self, funded_user):
        address = inbox_address_for(funded_user)
        code = W9InboxCode.objects.get(account__user=funded_user, active=True).code

        assert address == f'w9+{code}@ziptrigo.com'
        assert len(code) == 8

    def test_it_follows_the_setting(self, funded_user, settings):
        settings.W9_INBOUND_ADDRESS = 'w9-staging@ziptrigo.com'

        assert inbox_address_for(funded_user).startswith('w9-staging+')
        assert inbox_address_for(funded_user).endswith('@ziptrigo.com')

    def test_an_account_without_a_code_gets_one_on_first_use(self, funded_user):
        get_account(funded_user)
        assert not W9InboxCode.objects.exists()

        inbox_address_for(funded_user)
        inbox_address_for(funded_user)

        assert W9InboxCode.objects.filter(active=True).count() == 1

    def test_regenerating_retires_the_old_code_for_good(self, funded_user):
        old = inbox_address_for(funded_user)

        new = regenerate_inbox_code(funded_user)

        retired = W9InboxCode.objects.get(code=old.split('+')[1].split('@')[0])
        assert retired.active is False and retired.retired_at is not None
        assert new.active and new.code != retired.code
        assert W9InboxCode.objects.filter(account__user=funded_user, active=True).count() == 1

    def test_a_retired_code_is_never_reissued(self, funded_user, monkeypatch):
        old = inbox_address_for(funded_user).split('+')[1].split('@')[0]
        codes = iter([old, 'fresh222'])
        monkeypatch.setattr('apps.w9.models.inbox.generate_code', lambda: next(codes))

        new = regenerate_inbox_code(funded_user)

        assert new.code == 'fresh222'

    def test_a_lost_race_on_the_first_code_returns_the_winners(self, funded_user, monkeypatch):
        account = get_account(funded_user)
        winner = W9InboxCode.objects.create(account=account, code='winner22')
        real = W9InboxCode.objects.filter
        lookups = iter([W9InboxCode.objects.none()])  # the first look finds nothing

        def look(*args, **kwargs):
            return next(lookups, None) or real(*args, **kwargs)

        def lose(account):
            raise IntegrityError('w9_one_active_inbox_code_per_account')

        monkeypatch.setattr(W9InboxCode.objects, 'filter', look)
        monkeypatch.setattr(W9InboxCode, 'issue', staticmethod(lose))

        assert active_inbox_code(account) == winner

    def test_an_integrity_error_with_no_code_to_read_is_not_swallowed(
        self, funded_user, monkeypatch
    ):
        account = get_account(funded_user)

        def lose(account):
            raise IntegrityError('something else')

        monkeypatch.setattr(W9InboxCode, 'issue', staticmethod(lose))

        with pytest.raises(IntegrityError):
            active_inbox_code(account)

    def test_a_lost_race_when_regenerating_returns_the_active_code(self, funded_user, monkeypatch):
        inbox_address_for(funded_user)
        current = W9InboxCode.objects.get(account__user=funded_user, active=True)

        def lose(account):
            raise IntegrityError('w9_one_active_inbox_code_per_account')

        monkeypatch.setattr(W9InboxCode, 'issue', staticmethod(lose))

        result = regenerate_inbox_code(funded_user)

        assert result == current and result.active and result.retired_at is None  # rolled back

    def test_codes_use_the_alphabet_without_look_alikes(self, funded_user):
        for _ in range(20):
            code = regenerate_inbox_code(funded_user).code
            assert not set(code) & set('il0o1')

    def test_the_allowlist_is_normalized(self, funded_user):
        saved = update_inbox_settings(
            funded_user, sender_allowlist='Me+x@Example.com, *@Acme.test; me@example.com'
        )

        assert saved == ['me@example.com', '*@acme.test']
        assert get_account(funded_user).sender_allowlist == saved

    def test_an_invalid_allowlist_is_a_keyed_error(self, funded_user):
        with pytest.raises(ValidationError) as caught:
            update_inbox_settings(funded_user, sender_allowlist='not an address')

        assert 'sender_allowlist' in caught.value.message_dict

    def test_an_empty_allowlist_accepts_anyone(self, funded_user):
        update_inbox_settings(funded_user, sender_allowlist='a@b.com')

        assert update_inbox_settings(funded_user, sender_allowlist='') == []

    def test_a_new_account_defaults(self, funded_user):
        account = get_account(funded_user)

        assert account.sender_allowlist == [] and account.intake_count == 0


class TestSettingsPage:
    def test_it_shows_the_address_the_senders_and_the_recent_emails(
        self, web, funded_user, make_w9
    ):
        address = inbox_address_for(funded_user)
        accepted = make_email(
            funded_user, recipient=address, from_address='vendor@work.test', subject='My W-9'
        )
        form = make_w9(legal_name='Northwind Studio LLC', inbound_email=accepted, source='email')
        make_email(
            funded_user,
            recipient=address + '.x',
            from_address='spam@bad.test',
            subject='Win',
            status=W9InboundEmailStatus.REJECTED_SENDER,
            note='The sender is not on the accepted list.',
        )

        page = text(web.get(reverse('w9:settings')))

        assert 'Receive W-9s by email' in page and address in page
        assert 'Northwind Studio LLC' in page and reverse('w9:detail', args=[form.pk]) in page
        assert 'vendor@work.test' in page and '“My W-9”' in page
        assert 'sender not allowed' in page
        assert 'The sender is not on the accepted list.' in page
        assert reverse('w9:inbox-regenerate') in page and reverse('w9:inbox-update') in page

    def test_it_says_what_anyone_means_for_reading_and_what_the_caps_are(
        self, web, reader, funded_user
    ):
        page = plain(web.get(reverse('w9:settings')))

        assert (
            'With Anyone, emailed W-9s are kept for you to check and are not read automatically; '
            'add senders to have them read (1 credit each).'
        ) in page
        assert 'W-9s from these senders are read automatically.' in page
        assert 'email can take at most 20 of them' in page and 'Up to 50 W-9s a day' in page

    def test_the_reading_text_follows_the_price_and_the_caps_follow_the_settings(self, web, reader):
        W9Settings.objects.update_or_create(
            pk=1,
            defaults={
                'price_per_file': 3,
                'max_files_per_user_per_day': 9,
                'max_email_files_per_day': 4,
            },
        )

        page = plain(web.get(reverse('w9:settings')))

        assert 'add senders to have them read (3 credits each)' in page
        assert 'Up to 9 W-9s a day' in page and 'at most 4 of them' in page

    def test_with_reading_off_it_does_not_promise_reading(self, web):
        page = text(web.get(reverse('w9:settings')))

        assert 'Reading W-9s is switched off on this site' in page
        assert 'are not read automatically' not in page

    def test_an_unproven_sender_is_a_claim_and_a_proven_one_is_not(self, web, funded_user):
        make_email(funded_user, from_address='proven@work.test', sender_authenticated=True)
        make_email(funded_user, from_address='forged@bank.test', sender_authenticated=False)

        page = plain(web.get(reverse('w9:settings')))

        assert page.count('claiming to be from') == 1
        assert 'claiming to be from forged@bank.test' in page

    def test_an_accepted_email_that_stored_nothing_is_not_called_received(self, web, funded_user):
        make_email(
            funded_user,
            from_address='v@x.test',
            status=W9InboundEmailStatus.ACCEPTED,
            note='files skipped: storage is paused',
        )

        page = text(web.get(reverse('w9:settings')))

        assert 'nothing stored' in page and 'W-9 received' not in page

    def test_the_contacts_are_still_there(self, web):
        page = text(web.get(reverse('w9:settings')))

        assert 'Accounting contacts' in page

    def test_no_emails_yet(self, web):
        assert 'No emails yet.' in text(web.get(reverse('w9:settings')))

    def test_only_the_last_20_are_shown_and_only_the_users_own(self, web, funded_user, other_user):
        message = W9InboundMessage.objects.create(s3_key=f'{INBOUND_PREFIX}m2')
        make_email(other_user, message, recipient='o@x', from_address='other@else.test')
        for i in range(25):
            make_email(funded_user, message, recipient=f'r{i}', subject=f'subject {i:02}')

        page = text(web.get(reverse('w9:settings')))

        assert len(re.findall(r'subject \d\d', page)) == 20
        assert 'other@else.test' not in page

    def test_a_subject_is_escaped(self, web, funded_user):
        make_email(funded_user, subject='<script>alert(1)</script>')

        raw = web.get(reverse('w9:settings')).content.decode()

        assert '<script>alert(1)</script>' not in raw

    def test_many_w9s_in_one_email_are_linked_up_to_five(self, web, funded_user, make_w9):
        email = make_email(funded_user, from_address='v@x.test')
        for index in range(7):
            make_w9(legal_name=f'Vendor {index}', inbound_email=email, source='email')

        page = text(web.get(reverse('w9:settings')))

        assert len(re.findall(r'Vendor \d', page)) == 5 and 'and 2 more' in page

    def test_a_deleted_w9_leaves_the_line(self, web, funded_user, make_w9):
        email = make_email(funded_user, from_address='v@x.test')
        form = make_w9(inbound_email=email, source='email')
        W9Form.objects.filter(pk=form.pk).delete()

        page = text(web.get(reverse('w9:settings')))

        assert 'v@x.test' in page and 'W-9 received' in page

    def test_the_page_makes_a_constant_number_of_queries(
        self, web, funded_user, make_w9, django_assert_max_num_queries
    ):
        inbox_address_for(funded_user)
        for i in range(15):
            email = make_email(funded_user, subject=f's{i}')
            make_w9(legal_name=f'V{i}', inbound_email=email, source='email')

        with django_assert_max_num_queries(22):
            assert web.get(reverse('w9:settings')).status_code == 200

    def test_recent_emails_is_two_queries(self, funded_user, make_w9, django_assert_num_queries):
        for i in range(5):
            email = make_email(funded_user)
            make_w9(inbound_email=email, source='email')

        with django_assert_num_queries(2):
            rows = recent_emails(funded_user)
            assert all(len(getattr(row, 'linked_forms')) == 1 for row in rows)

    def test_an_unconfigured_site_says_mail_is_not_read(self, web, unconfigured):
        page = text(web.get(reverse('w9:settings')))

        assert 'mail sent to this address is not read' in page

    def test_anonymous_visitors_are_sent_to_login(self, client):
        for name in ('w9:inbox-update', 'w9:inbox-regenerate'):
            assert client.post(reverse(name)).status_code == 302


class TestDetailPage:
    def test_a_trashed_emailed_w9_still_says_where_it_came_from(self, web, make_w9):
        form = make_w9(
            source='email',
            email_from='vendor@work.test',
            email_from_authenticated=True,
            deleted_at=timezone.now(),
        )

        assert 'Received by email from vendor@work.test' in text(web.get(f'/w9/{form.pk}/'))

    def test_an_emailed_w9_with_no_sender_just_says_so(self, web, make_w9):
        form = make_w9(source='email')

        assert 'Received by email' in text(web.get(f'/w9/{form.pk}/'))

    def test_the_sender_is_escaped(self, web, make_w9):
        form = make_w9(source='email', email_from='<b>x</b>@y.test', email_from_authenticated=True)

        assert '<b>x</b>' not in web.get(f'/w9/{form.pk}/').content.decode()


class TestUpdateSenders:
    def test_only_these(self, web, funded_user):
        response = web.post(
            reverse('w9:inbox-update'),
            {'sender_mode': 'only', 'sender_allowlist': 'a@b.com\n*@acme.test'},
            **HTMX,
        )

        assert response.status_code == 200 and 'Saved' in text(response)
        assert get_account(funded_user).sender_allowlist == ['a@b.com', '*@acme.test']
        assert 'a@b.com, *@acme.test' in text(response)

    def test_anyone_clears_the_list(self, web, funded_user):
        update_inbox_settings(funded_user, sender_allowlist='a@b.com')

        web.post(reverse('w9:inbox-update'), {'sender_mode': 'any'}, **HTMX)

        assert get_account(funded_user).sender_allowlist == []

    def test_a_typo_is_a_422_into_its_own_slot_and_saves_nothing(self, web, funded_user):
        response = web.post(
            reverse('w9:inbox-update'),
            {'sender_mode': 'only', 'sender_allowlist': 'not an address'},
            **HTMX,
        )

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#inbox-settings-msg'
        assert 'Use email addresses' in text(response)
        assert get_account(funded_user).sender_allowlist == []

    def test_only_these_with_nothing_typed_is_refused(self, web):
        response = web.post(
            reverse('w9:inbox-update'), {'sender_mode': 'only', 'sender_allowlist': ' '}, **HTMX
        )

        assert response.status_code == 422 and 'Enter at least one address' in text(response)

    def test_a_bad_mode_is_refused(self, web):
        response = web.post(reverse('w9:inbox-update'), {'sender_mode': 'nobody'}, **HTMX)

        assert response.status_code == 422

    def test_a_refused_form_spends_no_budget(self, web, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_EDIT_USER': (1, 3600)}

        for _ in range(2):
            response = web.post(reverse('w9:inbox-update'), {'sender_mode': 'nobody'}, **HTMX)
            assert response.status_code == 422
        assert (
            web.post(reverse('w9:inbox-update'), {'sender_mode': 'any'}, **HTMX).status_code == 200
        )

    def test_without_htmx_it_redirects_with_a_message(self, web):
        response = web.post(
            reverse('w9:inbox-update'),
            {'sender_mode': 'only', 'sender_allowlist': 'a@b.com'},
            follow=True,
        )

        assert response.redirect_chain[-1][0] == reverse('w9:settings')
        assert 'Saved.' in text(response)

    def test_without_htmx_a_refusal_is_a_message_too(self, web, funded_user):
        response = web.post(
            reverse('w9:inbox-update'),
            {'sender_mode': 'only', 'sender_allowlist': 'nope'},
            follow=True,
        )

        assert 'Use email addresses' in text(response)
        assert get_account(funded_user).sender_allowlist == []

    def test_get_is_not_allowed(self, web):
        assert web.get(reverse('w9:inbox-update')).status_code == 405
        assert web.get(reverse('w9:inbox-regenerate')).status_code == 405

    def test_it_is_rate_limited(self, web, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_EDIT_USER': (1, 3600)}
        data = {'sender_mode': 'any'}

        assert web.post(reverse('w9:inbox-update'), data, **HTMX).status_code == 200
        assert web.post(reverse('w9:inbox-update'), data, **HTMX).status_code == 429

    def test_another_user_is_not_affected(self, web, funded_user, other_user):
        web.post(
            reverse('w9:inbox-update'),
            {'sender_mode': 'only', 'sender_allowlist': 'a@b.com'},
            **HTMX,
        )

        assert get_account(other_user).sender_allowlist == []


class TestRegenerate:
    def test_it_issues_a_new_address_and_redirects_with_a_message(self, web, funded_user):
        old = inbox_address_for(funded_user)

        response = web.post(reverse('w9:inbox-regenerate'), follow=True)

        assert response.redirect_chain[-1][0] == reverse('w9:settings')
        assert 'Your new address is ready' in text(response)
        assert inbox_address_for(funded_user) != old
        assert inbox_address_for(funded_user) in text(response)

    def test_with_htmx_it_redirects_by_header(self, web):
        response = web.post(reverse('w9:inbox-regenerate'), **HTMX)

        assert response['HX-Redirect'] == reverse('w9:settings')

    def test_the_sixth_in_an_hour_is_refused(self, web, funded_user, settings):
        settings.RATELIMIT_ENABLE = True
        old = inbox_address_for(funded_user)

        codes = [web.post(reverse('w9:inbox-regenerate')).status_code for _ in range(6)]

        assert codes == [302] * 5 + [429]
        assert inbox_address_for(funded_user) != old
        assert W9InboxCode.objects.filter(account__user=funded_user).count() == 6

    def test_the_old_address_stops_delivering(self, web, funded_user, fake_storage):
        old = inbox_address_for(funded_user)
        web.post(reverse('w9:inbox-regenerate'))
        key = f'{INBOUND_PREFIX}old'
        fake_storage.seed(key, build_email(attachments=[pdf()], ses=Ses(recipient=old)))
        message = W9InboundMessage.objects.create(s3_key=key)

        inbound.ingest(message.pk)

        assert not W9Form.objects.exists()


class TestIngestCommand:
    def run(self, *args: str) -> str:
        out = StringIO()
        call_command('w9_ingest_eml', *args, stdout=out)
        return out.getvalue()

    def test_to_replaces_the_recipient_in_the_file(
        self, tmp_path, funded_user, fake_storage, django_capture_on_commit_callbacks
    ):
        path = tmp_path / 'w9.eml'
        path.write_bytes(
            build_email(
                subject='From a file',
                attachments=[pdf('file.pdf')],
                ses=Ses(recipient='w9+zzzz2222@ziptrigo.com'),
            )
        )
        address = inbox_address_for(funded_user)

        with django_capture_on_commit_callbacks(execute=True):
            output = self.run(str(path), '--to', address)

        assert f'{address}: accepted, 1 W-9(s)' in output
        message = W9InboundMessage.objects.get()
        assert message.s3_key.startswith(f'{INBOUND_PREFIX}local-')
        assert message.status == W9InboundMessageStatus.DONE
        assert message.s3_key not in fake_storage.objects
        assert W9Form.objects.get().original_filename == 'file.pdf'

    def test_without_to_the_headers_decide(self, tmp_path, funded_user):
        path = tmp_path / 'w9.eml'
        path.write_bytes(
            build_email(attachments=[pdf()], ses=Ses(recipient=inbox_address_for(funded_user)))
        )

        output = self.run(str(path))

        assert 'accepted' in output and W9Form.objects.count() == 1

    def test_no_matching_recipient_is_said(self, tmp_path, funded_user):
        path = tmp_path / 'w9.eml'
        path.write_bytes(build_email(ses=Ses(recipient='w9+zzzz2222@ziptrigo.com')))

        assert 'No recipient matched' in self.run(str(path))

    def test_a_missing_file(self, tmp_path):
        with pytest.raises(CommandError, match='not a file'):
            self.run(str(tmp_path / 'nope.eml'))

    def test_a_message_that_cannot_be_ingested_exits_with_an_error(
        self, tmp_path, fake_storage, monkeypatch
    ):
        path = tmp_path / 'bad.eml'
        path.write_bytes(b'x')
        monkeypatch.setattr(
            inbound.mime, 'parse_message', lambda raw: (_ for _ in ()).throw(ValueError('bad'))
        )

        with pytest.raises(CommandError, match='failed after 1 attempt'):
            self.run(str(path))

    def test_a_file_over_the_ses_limit_is_refused(self, tmp_path, monkeypatch):
        path = tmp_path / 'big.eml'
        path.write_bytes(b'x' * 20)
        monkeypatch.setattr(inbound, 'MAX_RAW_BYTES', 10)

        with pytest.raises(CommandError, match='40 MB'):
            self.run(str(path))

    def test_it_refuses_while_storage_is_not_set_up(self, tmp_path, unconfigured):
        path = tmp_path / 'w9.eml'
        path.write_bytes(b'x')

        with pytest.raises(CommandError, match='storage is not set up'):
            self.run(str(path))


class TestJobs:
    def test_they_are_registered(self):
        from django.apps import apps

        # Re-run the registration: other tests clear the registry.
        apps.get_app_config('w9')._register_jobs()
        jobs = {spec.name: spec for spec in get_jobs()}

        poll = jobs['w9.poll_inbound']
        assert poll.interval.total_seconds() == 60 and poll.lease.total_seconds() == 120
        assert poll.description
        purge = jobs['w9.purge_inbound_messages']
        assert purge.interval.total_seconds() == 24 * 3600 and purge.description

    def test_the_poll_job_runs_the_poll(self, fake_storage, funded_user):
        from .. import jobs

        key = f'{INBOUND_PREFIX}job'
        fake_storage.seed(key, build_email(ses=Ses(recipient=inbox_address_for(funded_user))))

        jobs.poll_inbound()

        assert W9InboundMessage.objects.filter(s3_key=key).exists()

    def test_the_purge_job_runs_the_purge(self, fake_storage):
        from .. import jobs

        fake_storage.seed(f'{INBOUND_PREFIX}old', b'x')
        W9InboundMessage.objects.create(
            s3_key=f'{INBOUND_PREFIX}old',
            status=W9InboundMessageStatus.DONE,
            processed_at=timezone.now() - timedelta(days=40),
        )

        jobs.purge_inbound_messages()

        assert not W9InboundMessage.objects.exists()

    def test_the_purge_job_also_purges_old_failed_messages(self, fake_storage):
        from .. import jobs

        parked = f'{FAILED_PREFIX}old'
        fake_storage.seed(parked, b'raw')
        W9InboundMessage.objects.create(
            s3_key=f'{INBOUND_PREFIX}old',
            status=W9InboundMessageStatus.FAILED,
            failed_key=parked,
            processed_at=timezone.now() - timedelta(days=40),
        )

        jobs.purge_inbound_messages()

        assert not W9InboundMessage.objects.exists() and parked not in fake_storage.objects

    def test_one_purge_failing_does_not_starve_the_other_and_the_error_is_raised(
        self, fake_storage, monkeypatch
    ):
        from .. import jobs

        W9InboundMessage.objects.create(
            s3_key=f'{INBOUND_PREFIX}done',
            status=W9InboundMessageStatus.DONE,
            processed_at=timezone.now() - timedelta(days=40),
        )
        monkeypatch.setattr(
            inbound,
            'purge_done_messages',
            lambda: (_ for _ in ()).throw(RuntimeError('S3 is down')),
        )
        parked = f'{FAILED_PREFIX}old'
        fake_storage.seed(parked, b'raw')
        W9InboundMessage.objects.create(
            s3_key=f'{INBOUND_PREFIX}failed',
            status=W9InboundMessageStatus.FAILED,
            failed_key=parked,
            processed_at=timezone.now() - timedelta(days=40),
        )

        with pytest.raises(RuntimeError, match='S3 is down'):
            jobs.purge_inbound_messages()

        assert parked not in fake_storage.objects  # the failed purge still ran

    def test_both_do_nothing_while_storage_is_not_set_up(self, unconfigured, funded_user):
        from .. import jobs

        old = W9InboundMessage.objects.create(
            s3_key=f'{INBOUND_PREFIX}old',
            status=W9InboundMessageStatus.DONE,
            processed_at=timezone.now() - timedelta(days=40),
        )

        jobs.poll_inbound()
        jobs.purge_inbound_messages()

        assert W9InboundMessage.objects.filter(pk=old.pk).exists()


class TestAdmin:
    @pytest.fixture
    def staff(self, client, db):
        user = make_user(is_staff=True, is_superuser=True)
        client.force_login(user)
        return client

    def test_the_pages_open(self, staff, funded_user, make_w9):
        inbox_address_for(funded_user)
        message = W9InboundMessage.objects.create(s3_key=f'{INBOUND_PREFIX}a', status='failed')
        email = make_email(funded_user, message)
        form = make_w9(source='email', inbound_email=email)
        account = W9Account.objects.get(pk=funded_user.pk)

        for url in (
            '/admin/w9/w9inboundmessage/',
            f'/admin/w9/w9inboundmessage/{message.pk}/change/',
            '/admin/w9/w9inboundemail/',
            f'/admin/w9/w9account/{account.pk}/change/',
            f'/admin/w9/w9form/{form.pk}/change/',
        ):
            assert staff.get(url).status_code == 200, url
        code = inbox_address_for(funded_user).split('+')[1].split('@')[0]
        assert code in text(staff.get(f'/admin/w9/w9account/{account.pk}/change/'))

    def test_a_w9_files_key_is_never_shown(self, staff, make_w9):
        form = make_w9(source='email')

        page = text(staff.get(f'/admin/w9/w9form/{form.pk}/change/'))

        assert form.file_key not in page

    def test_the_message_keys_are_never_shown(self, staff, fake_storage):
        message = W9InboundMessage.objects.create(
            s3_key=f'{INBOUND_PREFIX}secretkey-1',
            status='failed',
            failed_key=f'{FAILED_PREFIX}secretkey-1',
            last_error='boom',
        )

        for url in (
            '/admin/w9/w9inboundmessage/',
            f'/admin/w9/w9inboundmessage/{message.pk}/change/',
        ):
            page = text(staff.get(url))
            assert 'secretkey' not in page and INBOUND_PREFIX not in page, url
            assert 'w9/failed' not in page, url
        assert 'boom' in text(staff.get('/admin/w9/w9inboundmessage/'))
        # Nor is it searchable: the key's text finds nothing.
        found = text(staff.get('/admin/w9/w9inboundmessage/?q=secretkey'))
        assert f'Message {message.pk}' not in found

    def test_the_keys_cannot_be_probed_by_a_query_string_lookup(self, staff):
        W9InboundMessage.objects.create(s3_key=f'{INBOUND_PREFIX}abc', status='failed')

        for lookup in ('s3_key__startswith=w9/inbound/a', 'failed_key__startswith=w9', 's3_key=x'):
            assert staff.get(f'/admin/w9/w9inboundmessage/?{lookup}').status_code in (302, 400), (
                lookup
            )

    def test_retry_resets_a_failed_message(self, staff, fake_storage):
        message = W9InboundMessage.objects.create(
            s3_key=f'{INBOUND_PREFIX}retry', status='failed', attempts=3
        )
        fake_storage.seed(message.s3_key, b'x')

        staff.post(
            '/admin/w9/w9inboundmessage/',
            {'action': 'retry_action', '_selected_action': [message.pk]},
        )

        message.refresh_from_db()
        assert message.status != 'failed' and message.attempts <= 1

    def test_staff_without_the_change_permission_cannot_retry(self, client, db):
        from django.contrib.auth.models import Permission

        staff = make_user(is_staff=True)
        staff.user_permissions.add(  # ty: ignore[missing-attribute]
            Permission.objects.get(codename='view_w9inboundmessage', content_type__app_label='w9')
        )
        message = W9InboundMessage.objects.create(s3_key=f'{INBOUND_PREFIX}x', status='failed')
        client.force_login(staff)

        client.post(
            '/admin/w9/w9inboundmessage/',
            {'action': 'retry_action', '_selected_action': [message.pk]},
        )

        message.refresh_from_db()
        assert message.status == 'failed'

    def test_staff_with_the_change_permission_can_retry(self, client, db, fake_storage):
        from django.contrib.auth.models import Permission

        staff = make_user(is_staff=True)
        staff.user_permissions.add(  # ty: ignore[missing-attribute]
            Permission.objects.get(codename='view_w9inboundmessage', content_type__app_label='w9'),
            Permission.objects.get(
                codename='change_w9inboundmessage', content_type__app_label='w9'
            ),
        )
        message = W9InboundMessage.objects.create(s3_key=f'{INBOUND_PREFIX}y', status='failed')
        fake_storage.seed(message.s3_key, b'x')
        client.force_login(staff)

        client.post(
            '/admin/w9/w9inboundmessage/',
            {'action': 'retry_action', '_selected_action': [message.pk]},
        )

        message.refresh_from_db()
        assert message.status != 'failed'

    def test_the_settings_page_has_the_new_knobs(self, staff):
        response = staff.get('/admin/w9/w9settings/', follow=True)

        page = text(response)
        assert response.status_code == 200
        assert 'max_inbound_rows_per_day' in page and 'max_files_per_user_per_day' in page
        assert 'max_email_files_per_day' in page


def test_the_settings_defaults():
    config = W9Settings.load()

    assert config.max_files_per_user_per_day == 50 and config.max_inbound_rows_per_day == 500
    assert config.max_email_files_per_day == 20


def test_the_email_cap_must_be_positive():
    config = W9Settings.load()
    config.max_email_files_per_day = 0

    with pytest.raises(ValidationError):
        config.full_clean()


class TestPrivacyPolicy:
    """The policy says what the email intake really does."""

    @pytest.fixture
    def policy(self, client) -> str:
        return text(client.get(reverse('core:privacy')))

    def test_it_names_the_envelope_sender_and_who_sends_the_emails(self, policy):
        assert 'the envelope sender address' in policy
        assert 'anyone you give it to (a vendor, say) can email you a W-9' in policy

    def test_failed_emails_are_kept_a_bounded_time_not_forever(self, policy):
        assert 'An email we could not process is kept, as received, for up to 30 days' in policy
        assert (
            'a W-9 Tracker email we could not process is kept for up to 30 days, then deleted'
            in policy
        )
        assert 'deleted from our intake storage once it has been processed.' in policy

    def test_the_retention_line_no_longer_says_you_send_them(self, policy):
        assert 'Emails you send to your' not in policy

    def test_the_documents_version_is_unchanged_by_this(self):
        from apps.core import legal

        assert legal.TERMS_VERSION == '2026-11-30'
        assert legal.EFFECTIVE_DATE.isoformat() == '2026-11-30'


def test_the_default_inbound_address_setting():
    from django.conf import settings

    assert settings.W9_INBOUND_ADDRESS.startswith('w9')
    assert settings.RATELIMIT_RULES['W9_REGENERATE_USER'] == (5, 3600)
