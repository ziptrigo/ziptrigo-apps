"""The review of PR #370 (phase 4, sending W-9s to accounting): the failures-only caps on checking
a code, the per-share budget of codes, the zip generation and per-build keys, a share that cannot
email a code, short-lived uncached download URLs, the session key, no stranger's address in task
arguments, removing a recipient, the admin's revoke action and the owner's page."""

import re
from datetime import timedelta

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.core.models import EmailVerification
from apps.w9.limits import SHARE_DOWNLOAD_URL_SECONDS
from apps.w9.models import W9Form, W9Share, W9ShareDownload, W9ShareRecipient, ZipStatus
from apps.w9.services import actions, lifecycle, share_public, share_zip, shares

from .share_support import code_mail, code_of, make_share, reload  # noqa: F401
from .test_share_public import ask_for_code, open_share, text, url

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

BOOKS = 'books@harbor-cpa.com'


@pytest.fixture
def owner(funded_user):
    funded_user.name = 'Alice Owner'
    funded_user.save()
    return funded_user


@pytest.fixture
def forms(make_ready):
    return [
        make_ready('Northwind Studio LLC', vendor='Northwind'),
        make_ready('Rosa Alvarez', vendor='Rosa Design', tin_type='ssn', tin_last4='0921'),
    ]


@pytest.fixture
def share(owner, forms):
    return make_share(owner, forms, [BOOKS, 'Sam@x.org'], 'For Q4.')


def limit_rules(settings, **rules):
    settings.RATELIMIT_ENABLE = True
    settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, **rules}


def wrong_code(real: str) -> str:
    return '999999' if real != '999999' else '000001'


def no_token(body: str) -> str:
    return re.sub(r'value="[A-Za-z0-9]{64}"', '', body)


def stored_keys(fake_storage, share) -> list[str]:
    prefix = share_zip.zip_prefix(share)
    return [key for key in fake_storage.objects if key.startswith(prefix)]


# -- 1. Brute force of the code -------------------------------------------------------------------


class TestVerifyFailureCaps:
    @pytest.fixture
    def asked(self, share, code_mail, django_capture_on_commit_callbacks):
        client = Client()
        ask_for_code(client, share, BOOKS, django_capture_on_commit_callbacks)
        return client, code_of(code_mail[-1])

    def post(self, client, share, email, code):
        return client.post(url('verify', share), {'email': email, 'code': code})

    def test_the_rules_are_failures_per_share_and_per_share_address_a_day(self, settings):
        rules = settings.RATELIMIT_RULES
        assert rules['W9_SHARE_VERIFY_SHARE_EMAIL_DAY'] == (20, 24 * 60 * 60)
        assert rules['W9_SHARE_VERIFY_SHARE_DAY'] == (100, 24 * 60 * 60)

    def test_over_the_address_cap_even_the_right_code_is_not_checked(
        self, share, asked, settings, ratelimit_clock
    ):
        limit_rules(
            settings,
            W9_SHARE_VERIFY_SHARE_EMAIL_DAY=(2, 86400),
            W9_SHARE_VERIFY_SHARE_DAY=(50, 86400),
        )
        client, code = asked
        wrong = self.post(client, share, BOOKS, wrong_code(code))
        for _ in range(1):
            self.post(client, share, BOOKS, wrong_code(code))

        blocked = self.post(client, share, BOOKS, code)

        assert blocked.status_code == 422
        assert share_public.INVALID_CODE_MESSAGE in text(blocked)
        assert no_token(text(blocked)) == no_token(text(wrong))  # the same as a wrong code
        assert EmailVerification.objects.get().confirmed_at is None  # never even checked
        ratelimit_clock.advance(86400)  # the next day's window
        assert self.post(client, share, BOOKS, code).status_code == 302

    def test_over_the_share_cap_any_address_is_refused_the_same_way(
        self, share, asked, settings, ratelimit_clock
    ):
        limit_rules(
            settings,
            W9_SHARE_VERIFY_SHARE_EMAIL_DAY=(5, 86400),
            W9_SHARE_VERIFY_SHARE_DAY=(3, 86400),
        )
        client, code = asked
        bodies = [
            text(self.post(Client(), share, f'stranger{i}@x.org', '123456')) for i in range(3)
        ]

        blocked = self.post(client, share, BOOKS, code)  # a recipient, with the right code

        assert blocked.status_code == 422
        assert no_token(text(blocked)).count(share_public.INVALID_CODE_MESSAGE) == 1
        assert share_public.INVALID_CODE_MESSAGE in bodies[0]
        assert EmailVerification.objects.get().confirmed_at is None

    def test_a_strangers_failures_count_like_a_recipients(self, share, settings, ratelimit_clock):
        limit_rules(settings, W9_SHARE_VERIFY_SHARE_DAY=(3, 86400))

        for _ in range(3):
            self.post(Client(), share, 'nobody@elsewhere.org', '123456')

        assert share_public.failures_blocked(share, BOOKS) is True

    def test_a_right_code_spends_nothing(self, share, asked, settings, ratelimit_clock):
        limit_rules(
            settings,
            W9_SHARE_VERIFY_SHARE_EMAIL_DAY=(2, 86400),
            W9_SHARE_VERIFY_SHARE_DAY=(2, 86400),
        )
        client, code = asked
        self.post(client, share, BOOKS, wrong_code(code))  # one failure of the two allowed

        assert self.post(client, share, BOOKS, code).status_code == 302

        assert share_public.failures_blocked(share, BOOKS) is False

    def test_a_refused_form_spends_nothing(self, share, settings, ratelimit_clock):
        limit_rules(settings, W9_SHARE_VERIFY_SHARE_DAY=(2, 86400))

        for _ in range(5):
            assert self.post(Client(), share, 'not an address', '123456').status_code == 422

        assert share_public.failures_blocked(share, BOOKS) is False

    def test_the_budget_is_per_share(
        self,
        share,
        owner,
        forms,
        code_mail,
        settings,
        ratelimit_clock,
        django_capture_on_commit_callbacks,
    ):
        limit_rules(
            settings,
            W9_SHARE_VERIFY_SHARE_EMAIL_DAY=(1, 86400),
            W9_SHARE_VERIFY_SHARE_DAY=(1, 86400),
        )
        other = make_share(owner, forms, [BOOKS])
        self.post(Client(), share, BOOKS, '123456')

        assert share_public.failures_blocked(share, BOOKS) is True
        assert share_public.failures_blocked(other, BOOKS) is False
        client = Client()
        open_share(client, other, BOOKS, code_mail, django_capture_on_commit_callbacks)

    def test_the_address_is_counted_lower_cased(self, share, settings, ratelimit_clock):
        limit_rules(settings, W9_SHARE_VERIFY_SHARE_EMAIL_DAY=(2, 86400))
        self.post(Client(), share, 'Books@Harbor-CPA.com', '123456')
        self.post(Client(), share, ' books@harbor-cpa.com', '123456')

        assert share_public.failures_blocked(share, 'BOOKS@harbor-cpa.com') is True


# -- 2. The budget of codes is per share ----------------------------------------------------------


class TestCodeBudgetPerShare:
    def test_one_shares_budget_does_not_block_the_same_address_on_another_owners_share(
        self,
        share,
        forms,
        other_user,
        code_mail,
        settings,
        ratelimit_clock,
        django_capture_on_commit_callbacks,
        make_ready,
    ):
        from .conftest import create_w9

        limit_rules(settings, EMAIL_VERIFICATION_START_EMAIL=(1, 86400))
        from apps.w9.services.storage import _storage

        theirs_form = create_w9(other_user, _storage, status='ready', legal_name='Other LLC')
        theirs = make_share(other_user, [theirs_form], [BOOKS])
        ask_for_code(Client(), share, BOOKS, django_capture_on_commit_callbacks)
        assert len(code_mail) == 1

        # The cap of this address on the first share is spent ...
        W9ShareRecipient.objects.filter(share=share).update(last_sent_at=None)
        EmailVerification.objects.update(created_at=timezone.now() - timedelta(hours=1))
        ask_for_code(Client(), share, BOOKS, django_capture_on_commit_callbacks)
        assert len(code_mail) == 1
        # ... and another share's codes for the same address are untouched.
        ask_for_code(Client(), theirs, BOOKS, django_capture_on_commit_callbacks)

        assert len(code_mail) == 2
        assert {v.purpose for v in EmailVerification.objects.all()} == {
            f'w9.share:{share.pk}',
            f'w9.share:{theirs.pk}',
        }

    def test_the_group_is_the_purpose(self, share, monkeypatch, django_capture_on_commit_callbacks):
        seen = {}
        real = share_public.start

        def spy(email, purpose, **kwargs):
            seen.update(group=kwargs['rate_limit_group'], purpose=purpose)
            return real(email, purpose, **kwargs)

        monkeypatch.setattr(share_public, 'start', spy)
        ask_for_code(Client(), share, BOOKS, django_capture_on_commit_callbacks)

        assert seen == {'group': f'w9.share:{share.pk}', 'purpose': f'w9.share:{share.pk}'}


# -- 3. The zip generation and a build's own key --------------------------------------------------


class TestZipGeneration:
    def claim(self, share):
        assert share_zip.try_claim_build(share)

    def test_a_trash_raises_the_generation_of_the_shares_that_hold_the_form_only(
        self, share, forms, owner, make_ready
    ):
        loose = make_share(owner, [make_ready('Loose LLC', vendor='Loose')], ['z@x.org'])
        W9Share.objects.filter(pk=share.pk).update(zip_status=ZipStatus.BUILDING)

        assert actions.trash(W9Form.objects.get(pk=forms[0].pk))

        assert reload(share).zip_generation == 1  # also while it is building
        assert reload(loose).zip_generation == 0
        assert actions.restore(W9Form.objects.get(pk=forms[0].pk))
        assert reload(share).zip_generation == 2

    def test_a_form_deleted_for_good_and_a_revoke_raise_it_too(self, share, forms, fake_storage):
        W9Form.objects.filter(pk=forms[0].pk).update(deleted_at=timezone.now())
        before = reload(share).zip_generation

        assert lifecycle.purge_form(W9Form.objects.get(pk=forms[0].pk))
        assert reload(share).zip_generation == before + 1

        shares.revoke_share(share)
        assert reload(share).zip_generation == before + 2

    def test_a_trash_during_the_build_means_no_ready_zip_and_no_object(
        self, share, forms, fake_storage, monkeypatch
    ):
        real = share_zip.copy_stream
        calls = []

        def trash_during(src, dest):
            if not calls:
                assert actions.trash(W9Form.objects.get(pk=forms[1].pk))
            calls.append(1)
            return real(src, dest)

        monkeypatch.setattr(share_zip, 'copy_stream', trash_during)
        self.claim(share)

        share_zip.build_share_zip.call(str(share.pk))

        built = reload(share)
        assert (built.zip_status, built.zip_key, built.zip_generation) == (ZipStatus.NONE, '', 1)
        assert stored_keys(fake_storage, share) == []

    def test_only_the_generation_decides_the_flip(self, share, fake_storage, monkeypatch):
        """Nothing else changed (the same W-9s are on file): a bump alone stops the flip."""
        real = share_zip.copy_stream

        def bump(src, dest):
            W9Share.objects.filter(pk=share.pk).update(zip_generation=7)
            return real(src, dest)

        monkeypatch.setattr(share_zip, 'copy_stream', bump)
        self.claim(share)

        share_zip.build_share_zip.call(str(share.pk))

        assert reload(share).zip_status == ZipStatus.NONE
        assert stored_keys(fake_storage, share) == []

    def test_a_trash_between_the_recheck_and_the_flip_is_caught_by_the_generation(
        self, share, forms, fake_storage, monkeypatch
    ):
        """The build's own re-read of the W-9s sees nothing wrong, and the trash commits just
        before the flip: the flip's `zip_generation` condition is what refuses it."""
        real = share_zip.live_forms_of
        calls = []

        def trash_after_the_second_read(target):
            result = real(target)
            calls.append(1)
            if len(calls) == 2:  # the build's re-check: evaluate it, then trash
                evaluated = list(result)
                actions.trash(W9Form.objects.get(pk=forms[1].pk))
                return evaluated
            return result

        monkeypatch.setattr(share_zip, 'live_forms_of', trash_after_the_second_read)
        self.claim(share)

        share_zip.build_share_zip.call(str(share.pk))

        assert reload(share).zip_status == ZipStatus.NONE
        assert stored_keys(fake_storage, share) == []

    def test_a_revoke_during_the_build_leaves_nothing(self, share, fake_storage, monkeypatch):
        real = share_zip.copy_stream

        def revoke(src, dest):
            shares.revoke_share(share)
            return real(src, dest)

        monkeypatch.setattr(share_zip, 'copy_stream', revoke)
        self.claim(share)

        share_zip.build_share_zip.call(str(share.pk))

        assert reload(share).zip_status == ZipStatus.NONE
        assert stored_keys(fake_storage, share) == []

    def test_an_unchanged_generation_still_gives_a_ready_zip(
        self, share, fake_storage, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            share_zip.ensure_build_started(reload(share))

        built = reload(share)
        assert built.zip_status == ZipStatus.READY and built.zip_key in fake_storage.objects

    def test_a_ready_zip_is_dropped_in_the_same_transaction_as_the_trash(
        self, share, forms, fake_storage, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            share_zip.ensure_build_started(reload(share))
        key = reload(share).zip_key

        actions.trash(W9Form.objects.get(pk=forms[0].pk))

        assert reload(share).zip_status == ZipStatus.NONE and key not in fake_storage.objects


class TestPerBuildKeys:
    def test_every_build_has_its_own_key_under_the_shares_prefix(
        self, share, forms, funded_user, django_capture_on_commit_callbacks
    ):
        keys = []
        for _ in range(2):
            with django_capture_on_commit_callbacks(execute=True):
                share_zip.ensure_build_started(reload(share))
            keys.append(reload(share).zip_key)
            actions.trash(W9Form.objects.get(pk=forms[0].pk))
            actions.restore(W9Form.objects.get(pk=forms[0].pk))

        prefix = f'w9/users/{funded_user.pk}/shares/{share.pk}/'
        assert keys[0] != keys[1]
        assert all(k.startswith(prefix) and k.endswith('.zip') for k in keys)

    def test_a_replaced_build_neither_flips_nor_deletes_the_new_ones_object(
        self, share, fake_storage, monkeypatch
    ):
        """Build A is still running when its lease runs out and a new request claims the share
        (key B). A finds it was replaced: it deletes only its own object and leaves B's row."""
        real = share_zip.copy_stream
        keys = {}

        def replaced(src, dest):
            if 'a' not in keys:
                keys['a'] = reload(share).zip_key
                W9Share.objects.filter(pk=share.pk).update(
                    zip_build_started_at=timezone.now() - share_zip.BUILD_LEASE - timedelta(1)
                )
                assert share_zip.try_claim_build(share)
                keys['b'] = reload(share).zip_key
            return real(src, dest)

        monkeypatch.setattr(share_zip, 'copy_stream', replaced)
        assert share_zip.try_claim_build(share)

        share_zip.build_share_zip.call(str(share.pk))

        row = reload(share)
        assert keys['a'] != keys['b']
        assert (row.zip_status, row.zip_key) == (ZipStatus.BUILDING, keys['b'])
        assert keys['a'] not in fake_storage.objects
        monkeypatch.setattr(share_zip, 'copy_stream', real)
        share_zip.build_share_zip.call(str(share.pk))  # B's own build
        assert (reload(share).zip_status, reload(share).zip_key) == (ZipStatus.READY, keys['b'])
        assert keys['b'] in fake_storage.objects

    def test_claiming_over_a_stale_build_deletes_the_object_it_may_have_written(
        self, share, fake_storage
    ):
        assert share_zip.try_claim_build(share)
        old = reload(share).zip_key
        fake_storage.seed(old, b'half')
        W9Share.objects.filter(pk=share.pk).update(
            zip_build_started_at=timezone.now() - share_zip.BUILD_LEASE - timedelta(minutes=1)
        )

        assert share_zip.try_claim_build(share)

        assert reload(share).zip_key != old and old not in fake_storage.objects

    def test_revoking_deletes_everything_under_the_prefix(self, share, fake_storage):
        prefix = share_zip.zip_prefix(share)
        fake_storage.seed(f'{prefix}one.zip', b'x')
        fake_storage.seed(f'{prefix}orphan.zip', b'y')
        W9Share.objects.filter(pk=share.pk).update(
            zip_status=ZipStatus.READY, zip_key=f'{prefix}one.zip'
        )

        shares.revoke_share(share)

        assert stored_keys(fake_storage, share) == []
        assert reload(share).zip_status == ZipStatus.NONE

    def test_the_ended_share_job_deletes_the_orphans_too(self, share, fake_storage):
        from apps.w9 import jobs

        orphan = f'{share_zip.zip_prefix(share)}orphan.zip'
        fake_storage.seed(orphan, b'y')
        W9Share.objects.filter(pk=share.pk).update(
            expires_at=timezone.now() - timedelta(days=91), zip_status=ZipStatus.NONE
        )

        jobs.purge_shares()

        assert orphan not in fake_storage.objects and not W9Share.objects.exists()


# -- 4. A share that cannot email a code ----------------------------------------------------------


class TestNothingToSend:
    def test_an_unconfirmed_owner_makes_the_link_read_as_unavailable(self, share, owner):
        reference = Client().get('/w9s/made-up-code')
        owner.email_confirmed = False
        owner.save()

        assert shares.is_available(reload(share)) is False
        assert shares.get_available(share.code) is None
        response = Client().get(url('page', share))
        assert response.status_code == 404 and response.content == reference.content

    def test_resending_still_tells_an_unconfirmed_owner_to_confirm(self, share, owner):
        owner.email_confirmed = False
        owner.save()
        person = share.recipients.first()

        with pytest.raises(Exception, match='Confirm your email address'):
            shares.resend(person)

    def test_with_no_w9_left_step_one_says_so_and_asks_for_no_address(self, share, forms):
        W9Form.objects.filter(pk__in=[f.pk for f in forms]).update(deleted_at=timezone.now())

        body = text(Client().get(url('page', share)))

        assert 'There are no W-9s left to download from this link.' in body
        assert 'name="email"' not in body and 'Email me a code' not in body
        assert 'Northwind' not in body

    def test_asking_for_a_code_then_queues_nothing_and_says_the_same(
        self, share, forms, code_mail, monkeypatch, django_capture_on_commit_callbacks
    ):
        W9Form.objects.filter(pk__in=[f.pk for f in forms]).update(deleted_at=timezone.now())
        queued = []
        monkeypatch.setattr(share_public, 'enqueue_after_commit', lambda *a: queued.append(a))

        response = ask_for_code(Client(), share, BOOKS, django_capture_on_commit_callbacks)

        assert response.status_code == 200
        assert 'There are no W-9s left to download from this link.' in text(response)
        assert queued == [] and code_mail == []
        verify = Client().get(url('verify', share))
        assert 'There are no W-9s left to download from this link.' in text(verify)

    def test_the_form_is_back_while_a_form_is_still_on_file(self, share, forms):
        W9Form.objects.filter(pk=forms[0].pk).update(deleted_at=timezone.now())

        body = text(Client().get(url('page', share)))

        assert 'Email me a code' in body and 'no W-9s left' not in body


# -- Suggestions ----------------------------------------------------------------------------------


class TestDownloadUrls:
    def test_a_file_and_the_zip_get_short_unrecorded_urls(
        self, share, forms, code_mail, fake_storage, django_capture_on_commit_callbacks
    ):
        client = Client()
        open_share(client, share, BOOKS, code_mail, django_capture_on_commit_callbacks)
        with django_capture_on_commit_callbacks(execute=True):
            client.post(url('zip', share), HTTP_HX_REQUEST='true')

        client.get(url('file', share, forms[0].pk))
        file_url = fake_storage.get_urls[-1]
        client.get(url('zip-download', share))
        zip_url = fake_storage.get_urls[-1]

        assert SHARE_DOWNLOAD_URL_SECONDS == 120
        for asked in (file_url, zip_url):
            assert asked['expires_in'] == 120
            assert asked['cache_control'] == 'no-store, private'
            assert asked['disposition'] == 'attachment'
        assert zip_url['key'] == reload(share).zip_key


class TestSessionKey:
    def test_the_key_changes_when_a_code_is_verified(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        client = Client()
        ask_for_code(client, share, BOOKS, django_capture_on_commit_callbacks)
        before = client.session.session_key
        assert before

        response = client.post(
            url('verify', share), {'email': BOOKS, 'code': code_of(code_mail[-1])}
        )

        assert response.status_code == 302
        after = client.session.session_key
        assert after and after != before
        assert 'Opened as' in text(client.get(url('page', share)))  # and it still opens the files

    def test_a_wrong_code_keeps_the_key(self, share, code_mail, django_capture_on_commit_callbacks):
        client = Client()
        ask_for_code(client, share, BOOKS, django_capture_on_commit_callbacks)
        before = client.session.session_key

        client.post(url('verify', share), {'email': BOOKS, 'code': '123456'})

        assert client.session.session_key == before


class TestTaskArguments:
    def test_only_ids_are_queued_and_a_strangers_address_never(
        self, share, monkeypatch, django_capture_on_commit_callbacks
    ):
        queued = []
        monkeypatch.setattr(share_public, 'enqueue_after_commit', lambda *a: queued.append(a))
        person = share.recipients.get(email=BOOKS)

        share_public.request_code(share, 'BOOKS@harbor-cpa.com')
        share_public.request_code(share, 'stranger@elsewhere.org')

        assert queued == [
            (share_public.send_share_code_email, str(share.pk), str(person.pk)),
            (share_public.send_share_code_email, str(share.pk), None),
        ]
        assert 'stranger@elsewhere.org' not in repr(queued)

    def test_a_task_without_a_recipient_or_with_another_shares_does_nothing(
        self, share, owner, forms, code_mail
    ):
        other = make_share(owner, forms, ['o@x.org'])
        theirs = other.recipients.get()

        share_public.send_share_code_email.call(str(share.pk), None)
        share_public.send_share_code_email.call(str(share.pk), str(theirs.pk))
        share_public.send_share_code_email.call(str(share.pk), 'not-a-uuid')
        share_public.send_share_code_email.call('not-a-uuid', str(theirs.pk))

        assert code_mail == [] and not EmailVerification.objects.exists()

    def test_the_code_is_started_and_checked_for_the_stored_address(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        client = Client()
        ask_for_code(client, share, 'BOOKS@Harbor-CPA.com', django_capture_on_commit_callbacks)

        assert EmailVerification.objects.get().email == BOOKS
        typed_differently = client.post(
            url('verify', share), {'email': 'Books@HARBOR-cpa.com', 'code': code_of(code_mail[-1])}
        )
        assert typed_differently.status_code == 302
        assert 'Opened as books@harbor-cpa.com' in text(client.get(url('page', share)))


# -- Removing a recipient -------------------------------------------------------------------------


class TestRemovingARecipient:
    def remove(self, web, share, person):
        return web.post(reverse('w9:share-recipient-remove', args=[share.pk, person.pk]))

    def test_the_service_is_a_conditional_delete(self, share):
        person = share.recipients.get(email__iexact='sam@x.org')

        assert shares.remove_recipient(person) is True
        assert shares.remove_recipient(person) is False
        assert [p.email for p in share.recipients.all()] == [BOOKS]

    def test_it_retires_a_pending_code_and_keeps_the_download_log(
        self, share, forms, code_mail, django_capture_on_commit_callbacks
    ):
        ask_for_code(Client(), share, 'sam@x.org', django_capture_on_commit_callbacks)
        W9ShareDownload.objects.create(share=share, form=forms[0], email='sam@x.org', label='x')
        person = share.recipients.get(email__iexact='sam@x.org')

        shares.remove_recipient(person)

        assert EmailVerification.objects.get().invalidated_at is not None
        assert W9ShareDownload.objects.get().email == 'sam@x.org'

    def test_the_page_flashes_and_the_person_is_gone(self, web, share):
        person = share.recipients.get(email__iexact='sam@x.org')

        response = self.remove(web, share, person)

        assert response.status_code == 302
        body = text(web.get(response['Location']))
        assert 'Removed Sam@x.org' in body
        assert 'data-remove-recipient' in body  # the other person still has the button
        assert not W9ShareRecipient.objects.filter(pk=person.pk).exists()

    def test_removing_again_is_a_quiet_404_or_nothing(self, web, share):
        person = share.recipients.get(email__iexact='sam@x.org')
        self.remove(web, share, person)

        assert self.remove(web, share, person).status_code == 404

    def test_a_reader_already_verified_is_sent_back_on_the_next_request(
        self, web, share, forms, code_mail, django_capture_on_commit_callbacks
    ):
        reader = Client()
        open_share(reader, share, BOOKS, code_mail, django_capture_on_commit_callbacks)
        assert reader.get(url('file', share, forms[0].pk)).status_code == 302
        assert W9ShareDownload.objects.count() == 1

        self.remove(web, share, share.recipients.get(email=BOOKS))

        page = reader.get(url('page', share))
        assert 'Opened as' not in text(page) and 'Email me a code' in text(page)
        after = reader.get(url('file', share, forms[0].pk))
        assert after.status_code == 302 and after['Location'] == url('page', share)
        assert W9ShareDownload.objects.count() == 1
        assert W9ShareDownload.objects.get().email == BOOKS  # the log keeps who

    def test_no_code_can_be_asked_for_or_used_afterwards(
        self, web, share, code_mail, django_capture_on_commit_callbacks
    ):
        client = Client()
        ask_for_code(client, share, BOOKS, django_capture_on_commit_callbacks)
        code = code_of(code_mail[-1])
        self.remove(web, share, share.recipients.get(email=BOOKS))

        ask_for_code(Client(), share, BOOKS, django_capture_on_commit_callbacks)
        used = client.post(url('verify', share), {'email': BOOKS, 'code': code})

        assert len(code_mail) == 1
        assert used.status_code == 422 and share_public.INVALID_CODE_MESSAGE in text(used)

    def test_another_users_share_or_a_foreign_recipient_is_a_404(
        self, web, share, owner, forms, other_user, make_ready
    ):
        other = make_share(owner, forms, ['z@x.org'])
        foreign = other.recipients.get()
        assert self.remove(web, share, foreign).status_code == 404

        web2 = Client()
        web2.force_login(other_user)
        assert self.remove(web2, share, share.recipients.first()).status_code == 404
        assert share.recipients.count() == 2

    def test_a_get_is_refused_and_a_login_is_needed(self, web, share):
        person = share.recipients.first()
        path = reverse('w9:share-recipient-remove', args=[share.pk, person.pk])

        assert web.get(path).status_code == 405
        anonymous = Client().post(path)
        assert anonymous.status_code == 302 and 'login' in anonymous['Location']

    def test_it_is_never_rate_limited(self, web, share, settings, ratelimit_clock):
        limit_rules(settings, W9_EDIT_USER=(0, 60), W9_SEND_USER=(0, 3600))
        person = share.recipients.first()

        assert self.remove(web, share, person).status_code == 302
        assert not W9ShareRecipient.objects.filter(pk=person.pk).exists()

    def test_the_button_is_on_an_active_share_only(self, web, share):
        page = reverse('w9:share', args=[share.pk])
        assert text(web.get(page)).count('data-remove-recipient') == 2
        assert 'Remove this person?' in text(web.get(page))

        shares.revoke_share(share)

        assert 'data-remove-recipient' not in text(web.get(page))


# -- The admin's revoke action --------------------------------------------------------------------


class TestAdminRevoke:
    def staff(self, client, *codenames, superuser=False):
        from apps.receipts.tests.factories import make_user

        user = make_user(is_staff=True, is_superuser=superuser)
        for codename in codenames:
            user.user_permissions.add(  # ty: ignore[missing-attribute]
                Permission.objects.get(codename=codename)
            )
        client.force_login(user)
        return user

    def post(self, client, *shares_):
        return client.post(
            reverse('admin:w9_w9share_changelist'),
            {
                'action': 'revoke_action',
                '_selected_action': [str(s.pk) for s in shares_],
                'index': 0,
            },
            follow=True,
        )

    def test_the_permission_exists(self):
        assert Permission.objects.filter(
            content_type__app_label='w9', codename='revoke_share'
        ).exists()

    def test_a_superuser_revokes_deletes_the_zip_and_it_is_logged(
        self, client, share, owner, forms, fake_storage
    ):
        other = make_share(owner, forms, ['o@x.org'])
        shares.revoke_share(other)
        key = share_zip.new_zip_key(share)
        fake_storage.seed(key, b'zip')
        W9Share.objects.filter(pk=share.pk).update(zip_status=ZipStatus.READY, zip_key=key)
        user = self.staff(client, superuser=True)

        response = self.post(client, share, other)

        assert 'Revoked 1 share(s). 1 had already been revoked.' in text(response)
        assert reload(share).revoked_at is not None and key not in fake_storage.objects
        (entry,) = LogEntry.objects.filter(object_id=str(share.pk), user=user)
        assert 'Revoked the share' in entry.change_message
        assert not LogEntry.objects.filter(object_id=str(other.pk)).exists()

    def test_staff_with_the_permission_can(self, client, share):
        self.staff(client, 'view_w9share', 'revoke_share')

        self.post(client, share)

        assert reload(share).revoked_at is not None

    def test_staff_who_can_only_view_cannot_even_by_posting(self, client, share):
        self.staff(client, 'view_w9share')

        response = client.get(reverse('admin:w9_w9share_changelist'))
        assert 'Revoke selected shares' not in text(response)
        self.post(client, share)

        assert reload(share).revoked_at is None
        assert not LogEntry.objects.filter(object_id=str(share.pk)).exists()

    def test_the_explicit_check_also_refuses(self, client, share, rf=None):
        from django.contrib import messages
        from django.contrib.admin.sites import site  # noqa: F401
        from django.test import RequestFactory

        from apps.core.admin_site import custom_admin_site

        model_admin = custom_admin_site._registry[W9Share]
        request = RequestFactory().post('/')
        request.user = self.staff(client, 'view_w9share')
        request.session = {}
        request._messages = messages.storage.default_storage(request)

        model_admin.revoke_action(request, W9Share.objects.filter(pk=share.pk))

        assert reload(share).revoked_at is None


# -- The owner's page -----------------------------------------------------------------------------


class TestOwnersPage:
    def test_a_trashed_form_is_marked_and_a_deleted_one_disappears(self, web, share, forms):
        page = reverse('w9:share', args=[share.pk])
        W9Form.objects.filter(pk=forms[0].pk).update(deleted_at=timezone.now())

        body = text(web.get(page))
        assert 'In the Trash: not shown to recipients' in body
        assert body.count('data-in-trash') == 1

        W9Form.objects.filter(pk=forms[0].pk).update(deleted_at=timezone.now() - timedelta(days=40))
        assert lifecycle.purge_form(W9Form.objects.get(pk=forms[0].pk))
        body = text(web.get(page))
        assert 'data-in-trash' not in body and 'Northwind Studio LLC' not in body
        assert 'Rosa Alvarez' in body


# -- The Privacy Policy ---------------------------------------------------------------------------


class TestPrivacyPolicy:
    def test_it_says_what_the_emails_and_the_page_show(self, client):
        body = client.get(reverse('core:privacy')).content.decode()

        for phrase in (
            'lists the vendor and legal name of each W-9',
            'the name of your account and the number of W-9s',
            'the code goes only to the addresses the W-9s were sent to',
            'remove a person from a share',
        ):
            assert phrase in body

    def test_the_version_is_the_one_this_pr_already_bumped(self):
        from apps.core.legal import TERMS_VERSION

        assert TERMS_VERSION == '2026-11-30'
