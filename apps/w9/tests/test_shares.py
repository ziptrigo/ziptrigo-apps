"""Sending W-9s to accounting: the order of checks (all before the budget is charged), the budget
per email, the cooldown and its race, revoking, availability, and the email task."""

from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.core import ratelimit
from apps.w9.limits import MAX_FORMS_PER_SHARE, MAX_RECIPIENTS_PER_SHARE, RESEND_COOLDOWN
from apps.w9.models import W9Form, W9Settings, W9Share, W9ShareRecipient, W9Status
from apps.w9.services import shares
from apps.w9.services.errors import AccountFrozenError, StorageNotConfiguredError

from .share_support import Charge, make_share, reload, sent_mail  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def form(make_ready):
    return make_ready('Northwind Studio LLC', vendor='Northwind')


def refused(fn, *args, **kwargs) -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        fn(*args, **kwargs)
    return caught.value


def send(user, forms, addresses=('books@harbor-cpa.com',), message='', **kwargs):
    return shares.send_share(user, [f.pk for f in forms], list(addresses), message, **kwargs)


class TestCleaning:
    def test_addresses_are_deduplicated_ignoring_case_and_the_domain_lowercased(self):
        cleaned = shares.clean_addresses([' Ann@Example.COM ', 'ann@example.com', '', 'b@x.org'])

        assert cleaned == ['Ann@example.com', 'b@x.org']

    def test_split_reads_commas_semicolons_spaces_and_lines(self):
        assert shares.split_addresses('a@x.org, b@x.org;c@x.org\nd@x.org  e@x.org') == [
            'a@x.org',
            'b@x.org',
            'c@x.org',
            'd@x.org',
            'e@x.org',
        ]
        assert shares.split_addresses(None) == []

    def test_none_a_bad_one_and_too_many_are_refused_by_field(self):
        assert refused(shares.clean_addresses, ['', ' ']).message_dict == {
            'emails': [shares.NO_ADDRESS_MESSAGE]
        }
        (message,) = refused(shares.clean_addresses, ['ok@x.org', 'y' * 200 + '@@']).message_dict[
            'emails'
        ]
        assert message.endswith('is not a valid email address.') and len(message) < 130
        many = [f'p{i}@x.org' for i in range(MAX_RECIPIENTS_PER_SHARE + 1)]
        assert refused(shares.clean_addresses, many).message_dict == {
            'emails': [shares.CAP_MESSAGE]
        }
        assert len(shares.clean_addresses(many[:MAX_RECIPIENTS_PER_SHARE])) == 20

    def test_a_message_keeps_its_lines_and_drops_what_hides_text(self):
        assert shares.clean_share_message('Hi\r\nthere​  you\n\n\n\nBye‮') == ('Hi\nthere you\n\nBye')

    def test_a_long_message_and_a_whole_taxpayer_id_are_refused(self):
        assert refused(shares.clean_share_message, 'x' * 2001).message_dict == {
            'message': ['Keep the message to 2000 characters or fewer.']
        }
        for text in ('ssn 123-45-6789', 'ein 12‑3456789', 'it is 123456789'):
            assert refused(shares.clean_share_message, text).message_dict == {
                'message': [shares.TIN_IN_MESSAGE]
            }
        assert shares.clean_share_message('ZIP 78701-1234, call 512 555 0100') != ''

    def test_form_ids_are_unique_uuids_one_to_two_hundred(self, form):
        assert shares.clean_form_ids([form.pk, str(form.pk)]) == [form.pk]
        for bad in ([], ['nope']):
            assert 'forms' in refused(shares.clean_form_ids, bad).message_dict
        many = [f'00000000-0000-0000-0000-{i:012d}' for i in range(MAX_FORMS_PER_SHARE + 1)]
        assert refused(shares.clean_form_ids, many).message_dict == {
            'forms': [shares.TOO_MANY_FORMS_MESSAGE]
        }


class TestSending:
    def test_a_share_is_made_with_its_people_and_forms(
        self, funded_user, form, django_capture_on_commit_callbacks, sent_mail
    ):
        charge = Charge()

        with django_capture_on_commit_callbacks(execute=True):
            share = send(
                funded_user,
                [form],
                ['Books@Harbor-CPA.com', 'sam@x.org'],
                'New vendor for Q4.',
                charge=charge,
            )

        share = reload(share)
        assert charge.calls == [2]
        assert share.message == 'New vendor for Q4.'
        assert [f.pk for f in share.forms.all()] == [form.pk]
        assert sorted(r.email for r in share.recipients.all()) == [
            'Books@harbor-cpa.com',
            'sam@x.org',
        ]
        assert all(r.last_sent_at for r in share.recipients.all())
        days = W9Settings.load().share_days
        assert abs(share.expires_at - (timezone.now() + timedelta(days=days))) < timedelta(
            minutes=1
        )
        assert share.code and len(share.code) == 22
        assert sorted(mail['to'] for mail in sent_mail) == ['Books@harbor-cpa.com', 'sam@x.org']

    def test_the_form_is_stamped_as_sent_unless_it_already_was(self, funded_user, form, make_ready):
        already = make_ready('Other Studio LLC', vendor='Other')
        earlier = timezone.now() - timedelta(days=9)
        W9Form.objects.filter(pk=already.pk).update(sent_at=earlier, sent_note='by courier')

        send(funded_user, [form, already], ['a@x.org', 'b@x.org'])

        form.refresh_from_db()
        already.refresh_from_db()
        assert form.sent_at is not None
        assert form.sent_note == 'Shared with a@x.org, b@x.org'
        assert (already.sent_at, already.sent_note) == (earlier, 'by courier')

    def test_a_long_sent_note_is_cut_to_fit(self, funded_user, form):
        people = [f'someone-with-a-long-name-{i:02d}@accounting-firm.example.com' for i in range(9)]

        send(funded_user, [form], people)

        form.refresh_from_db()
        assert len(form.sent_note) == 255 and form.sent_note.endswith('…')

    def test_the_email_has_a_link_and_names_never_a_taxpayer_id_or_a_file(
        self, funded_user, form, django_capture_on_commit_callbacks, sent_mail
    ):
        with django_capture_on_commit_callbacks(execute=True):
            share = send(funded_user, [form], message='Please check <b>this</b>.')

        (mail,) = sent_mail
        assert mail['subject'] == 'W-9 forms were shared with you'
        for body in (mail['text_body'], mail['html_body']):
            assert shares.link_url(share) in body
            assert 'Northwind' in body
            # Not counting the link: its random code can spell either.
            rest = body.replace(shares.link_url(share), '')
            assert '4417' not in rest and 'EIN' not in rest
            assert 'a code' in body
        assert 'Please check <b>this</b>.' in mail['text_body']
        assert '&lt;b&gt;this&lt;/b&gt;' in mail['html_body']
        assert 'Northwind' not in mail['subject']
        assert 'attachments' not in mail

    def test_hostile_names_are_escaped_in_the_html(
        self, funded_user, make_ready, django_capture_on_commit_callbacks, sent_mail
    ):
        hostile = make_ready('<script>alert(1)</script> LLC', vendor='<img src=x>')

        with django_capture_on_commit_callbacks(execute=True):
            send(funded_user, [hostile])

        (mail,) = sent_mail
        assert '<script>' not in mail['html_body'] and '<img src=x>' not in mail['html_body']
        assert '&lt;script&gt;' in mail['html_body']

    def test_the_owner_is_named_by_account_name_never_by_email(
        self, funded_user, form, django_capture_on_commit_callbacks, sent_mail
    ):
        funded_user.name = 'Alice Owner'
        funded_user.save()
        with django_capture_on_commit_callbacks(execute=True):
            send(funded_user, [form])
        assert 'Alice Owner shared 1 W-9 form with you.' in sent_mail[0]['text_body']

        funded_user.name = ''
        funded_user.save()
        with django_capture_on_commit_callbacks(execute=True):
            send(funded_user, [form])
        assert 'Someone shared' in sent_mail[1]['text_body']
        assert funded_user.email not in sent_mail[1]['text_body']

    def test_the_share_days_setting_sets_the_expiry(self, funded_user, form):
        W9Settings.objects.update_or_create(pk=1, defaults={'share_days': 3})

        share = send(funded_user, [form])

        assert abs(share.expires_at - (timezone.now() + timedelta(days=3))) < timedelta(minutes=1)


class TestRefusalsSpendNothing:
    """Every refusal comes before `charge`, and nothing is created, queued or stamped."""

    def check(self, funded_user, make_ready, expect=ValidationError, **overrides):
        charge = Charge()
        ready = make_ready('Check Studio LLC', vendor='Check')
        args = {'forms': [ready.pk], 'addresses': ['a@x.org'], 'message': ''}
        args.update(overrides)
        with pytest.raises(expect) as caught:
            shares.send_share(
                funded_user, args['forms'], args['addresses'], args['message'], charge=charge
            )
        assert charge.calls == []
        assert not W9Share.objects.exists()
        assert not W9ShareRecipient.objects.exists()
        ready.refresh_from_db()
        assert ready.sent_at is None
        return caught.value

    def test_an_unconfirmed_owner(self, funded_user, make_ready):
        funded_user.email_confirmed = False
        funded_user.save()

        error = self.check(funded_user, make_ready)

        assert error.messages == [shares.UNCONFIRMED_MESSAGE]

    def test_storage_not_set_up(self, funded_user, make_ready, unconfigured):
        error = self.check(funded_user, make_ready, expect=StorageNotConfiguredError)

        assert error.messages == [StorageNotConfiguredError.MESSAGE]

    def test_a_paused_account(self, funded_user, make_ready):
        from apps.w9.services import get_account

        get_account(funded_user)
        type(get_account(funded_user)).objects.filter(pk=funded_user.pk).update(
            frozen_at=timezone.now()
        )

        self.check(funded_user, make_ready, expect=AccountFrozenError)

    def test_no_forms_and_too_many(self, funded_user, make_ready):
        assert 'forms' in self.check(funded_user, make_ready, forms=[]).message_dict
        many = [f'00000000-0000-0000-0000-{i:012d}' for i in range(MAX_FORMS_PER_SHARE + 1)]
        assert self.check(funded_user, make_ready, forms=many).message_dict == {
            'forms': [shares.TOO_MANY_FORMS_MESSAGE]
        }

    def test_forms_that_are_not_the_users_or_not_on_file(
        self, funded_user, make_ready, other_user, fake_storage
    ):
        from .conftest import create_w9

        foreign = create_w9(other_user, fake_storage, status=W9Status.READY, legal_name='X')
        trashed = make_ready('Trashed LLC', vendor='Trashed')
        W9Form.objects.filter(pk=trashed.pk).update(deleted_at=timezone.now())
        unfinished = make_ready('Unfinished LLC', vendor='Unfinished')
        W9Form.objects.filter(pk=unfinished.pk).update(uploaded=False)

        for bad in (foreign, trashed, unfinished):
            error = self.check(funded_user, make_ready, forms=[bad.pk])
            assert error.message_dict == {'forms': [shares.FORMS_GONE_MESSAGE]}
        assert self.check(funded_user, make_ready, forms=['not-an-id']).message_dict == {
            'forms': [shares.FORMS_GONE_MESSAGE]
        }

    def test_a_form_that_is_not_ready(self, funded_user, make_ready):
        raw = make_ready('Raw LLC', vendor='Raw', status=W9Status.NEEDS_REVIEW)

        error = self.check(funded_user, make_ready, forms=[raw.pk])

        assert error.message_dict == {'forms': [shares.NOT_READY_MESSAGE]}
        raw.refresh_from_db()
        assert raw.sent_at is None

    def test_addresses_and_message(self, funded_user, make_ready):
        assert 'emails' in self.check(funded_user, make_ready, addresses=[]).message_dict
        assert 'emails' in self.check(funded_user, make_ready, addresses=['nope']).message_dict
        many = [f'p{i}@x.org' for i in range(MAX_RECIPIENTS_PER_SHARE + 1)]
        assert 'emails' in self.check(funded_user, make_ready, addresses=many).message_dict
        assert 'message' in self.check(funded_user, make_ready, message='y' * 2001).message_dict
        assert 'message' in self.check(funded_user, make_ready, message='123-45-6789').message_dict

    def test_a_form_trashed_after_the_unlocked_check_is_refused_without_a_share(
        self, funded_user, form, monkeypatch
    ):
        real = shares.load_forms

        def trash_in_between(user, ids, *, lock=False):
            found = real(user, ids, lock=lock)
            if not lock:
                W9Form.objects.filter(pk=form.pk).update(deleted_at=timezone.now())
            return found

        monkeypatch.setattr(shares, 'load_forms', trash_in_between)
        charge = Charge()

        error = refused(send, funded_user, [form], charge=charge)

        assert error.message_dict == {'forms': [shares.FORMS_GONE_MESSAGE]}
        assert charge.calls == [1]  # only a race the lock decides can spend it
        assert not W9Share.objects.exists()


class TestBudget:
    @pytest.fixture(autouse=True)
    def _limits(self, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_SEND_USER': (3, 3600)}

    def test_one_hit_per_email_and_a_request_that_does_not_fit_emails_nobody(
        self, funded_user, form, django_capture_on_commit_callbacks, sent_mail
    ):
        charge = lambda n: shares.charge_share_emails(funded_user, n)  # noqa: E731

        with pytest.raises(ratelimit.RateLimitExceeded) as caught:
            send(funded_user, [form], ['a@x.org', 'b@x.org', 'c@x.org', 'd@x.org'], charge=charge)

        assert 'try again in' in caught.value.message
        assert not W9Share.objects.exists() and not sent_mail
        # Nothing was spent: all three still fit.
        with django_capture_on_commit_callbacks(execute=True):
            send(funded_user, [form], ['a@x.org', 'b@x.org', 'c@x.org'], charge=charge)
        assert len(sent_mail) == 3
        with pytest.raises(ratelimit.RateLimitExceeded):
            charge(1)


class TestResend:
    @pytest.fixture
    def share(self, funded_user, form):
        return send(funded_user, [form], ['a@x.org', 'b@x.org'], 'Hello')

    def person(self, share, email='a@x.org') -> W9ShareRecipient:
        return share.recipients.get(email=email)

    def age(self, person, minutes=11):
        W9ShareRecipient.objects.filter(pk=person.pk).update(
            last_sent_at=timezone.now() - timedelta(minutes=minutes)
        )
        person.refresh_from_db()

    def test_within_the_cooldown_is_refused_before_the_charge(self, share):
        charge = Charge()
        person = self.person(share)

        error = refused(shares.resend, person, charge=charge)

        assert 'was emailed recently; you can resend in' in error.messages[0]
        assert charge.calls == []

    def test_after_it_the_person_is_emailed_again_with_the_message(
        self, share, django_capture_on_commit_callbacks, sent_mail
    ):
        person = self.person(share)
        self.age(person)
        charge = Charge()

        with django_capture_on_commit_callbacks(execute=True):
            shares.resend(person, charge=charge)

        assert charge.calls == [1]
        (mail,) = sent_mail
        assert mail['to'] == 'a@x.org' and 'Hello' in mail['text_body']
        person.refresh_from_db()
        assert timezone.now() - person.last_sent_at < timedelta(minutes=1)

    def test_two_quick_clicks_email_the_person_once(
        self, share, django_capture_on_commit_callbacks, sent_mail
    ):
        person = self.person(share)
        self.age(person)
        stale = W9ShareRecipient.objects.get(pk=person.pk)  # a second request that read it too

        with django_capture_on_commit_callbacks(execute=True):
            shares.resend(person)
            error = refused(shares.resend, stale)

        assert 'recently' in error.messages[0]
        assert len(sent_mail) == 1

    def test_a_revoked_expired_or_unconfirmed_share_cannot_be_resent(self, share, funded_user):
        person = self.person(share)
        self.age(person)
        charge = Charge()
        funded_user.email_confirmed = False
        funded_user.save()
        assert refused(shares.resend, person, charge=charge).messages == [
            shares.UNCONFIRMED_MESSAGE
        ]
        funded_user.email_confirmed = True
        funded_user.save()
        W9Share.objects.filter(pk=share.pk).update(expires_at=timezone.now() - timedelta(hours=1))
        assert refused(shares.resend, person, charge=charge).messages == [
            shares.NOT_WORKING_MESSAGE
        ]
        assert charge.calls == []

    def test_a_person_removed_meanwhile_is_refused(self, share):
        person = self.person(share)
        self.age(person)
        stale = W9ShareRecipient.objects.get(pk=person.pk)
        W9ShareRecipient.objects.filter(pk=person.pk).delete()

        # The conditional claim matches nothing: told so, nothing queued.
        error = refused(shares.resend, stale)

        assert error.messages == [shares.NO_LONGER_MESSAGE]

    def test_the_cooldown_is_ten_minutes(self):
        assert RESEND_COOLDOWN == timedelta(minutes=10)


class TestRevoke:
    def test_revoking_is_final_idempotent_and_allowed_for_any_owner(self, funded_user, form):
        share = send(funded_user, [form])

        assert shares.revoke_share(share) is True
        first = reload(share).revoked_at
        assert shares.revoke_share(share) is False
        assert reload(share).revoked_at == first
        assert not shares.is_available(reload(share))
        funded_user.is_active = False
        funded_user.save()
        assert shares.revoke_share(share) is False  # still no error for an inactive owner

    def test_it_deletes_the_zip(self, funded_user, form, fake_storage):
        from apps.w9.services import share_zip

        share = send(funded_user, [form])
        key = share_zip.new_zip_key(share)
        fake_storage.seed(key, b'zip')
        W9Share.objects.filter(pk=share.pk).update(zip_status='ready', zip_key=key)

        shares.revoke_share(share)

        assert key not in fake_storage.objects
        assert reload(share).zip_status == 'none'


class TestAvailability:
    def test_get_available(self, funded_user, form):
        share = send(funded_user, [form])

        found = shares.get_available(share.code)
        assert found is not None and found.pk == share.pk
        for code in ('', 'nope', 'x' * 65, share.code[:-1]):
            assert shares.get_available(code) is None

    def test_a_revoked_expired_or_inactive_owner_share_is_not_available(self, funded_user, form):
        revoked = send(funded_user, [form])
        shares.revoke_share(revoked)
        expired = send(funded_user, [form])
        W9Share.objects.filter(pk=expired.pk).update(expires_at=timezone.now())
        assert shares.get_available(revoked.code) is None
        assert shares.get_available(expired.code) is None

        live = send(funded_user, [form])
        funded_user.status = type(funded_user).STATUS_INACTIVE
        funded_user.save()
        assert shares.get_available(live.code) is None
        funded_user.status = type(funded_user).STATUS_ACTIVE
        funded_user.is_active = False
        funded_user.save()
        assert shares.get_available(live.code) is None

    def test_the_state(self, funded_user, form):
        share = send(funded_user, [form])
        assert share.state == 'active'
        W9Share.objects.filter(pk=share.pk).update(expires_at=timezone.now())
        assert reload(share).state == 'expired'
        shares.revoke_share(share)
        assert reload(share).state == 'revoked'  # revoked wins


class TestTask:
    @pytest.fixture
    def share(self, funded_user, form):
        return send(funded_user, [form], ['a@x.org'], 'Hello')

    def run(self, share, email='a@x.org', claimed=None, **kwargs):
        person = share.recipients.filter(email__iexact=email).first()
        if claimed is None and person is not None:
            claimed = person.last_sent_at.isoformat()
        shares.send_share_email.call(str(share.pk), email, claimed or '', **kwargs)

    def test_it_sends_once_for_a_good_claim(self, share, sent_mail):
        self.run(share)

        assert len(sent_mail) == 1

    def test_a_claim_that_is_not_the_persons_any_more_sends_nothing(self, share, sent_mail):
        stale = share.recipients.get().last_sent_at.isoformat()
        W9ShareRecipient.objects.update(last_sent_at=timezone.now() + timedelta(minutes=1))

        self.run(share, claimed=stale)

        assert sent_mail == []

    def test_an_unreadable_claim_sends_nothing_and_an_empty_one_skips_the_check(
        self, share, sent_mail
    ):
        shares.send_share_email.call(str(share.pk), 'a@x.org', 'not a date')
        assert sent_mail == []
        shares.send_share_email.call(str(share.pk), 'a@x.org', '')
        assert len(sent_mail) == 1

    def test_the_address_is_matched_ignoring_case(self, share, sent_mail):
        shares.send_share_email.call(str(share.pk), 'A@X.ORG', '')

        assert [m['to'] for m in sent_mail] == ['a@x.org']

    @pytest.mark.parametrize(
        'change',
        ['revoke', 'expire', 'inactive', 'unconfirmed', 'person_gone', 'share_gone', 'forms_gone'],
    )
    def test_it_sends_nothing_when_something_changed(
        self, share, funded_user, form, sent_mail, change
    ):
        claimed = share.recipients.get().last_sent_at.isoformat()
        if change == 'revoke':
            shares.revoke_share(share)
        elif change == 'expire':
            W9Share.objects.filter(pk=share.pk).update(expires_at=timezone.now())
        elif change == 'inactive':
            funded_user.is_active = False
            funded_user.save()
        elif change == 'unconfirmed':
            funded_user.email_confirmed = False
            funded_user.save()
        elif change == 'person_gone':
            W9ShareRecipient.objects.all().delete()
        elif change == 'share_gone':
            W9Share.objects.all().delete()
        else:
            W9Form.objects.filter(pk=form.pk).update(deleted_at=timezone.now())

        shares.send_share_email.call(str(share.pk), 'a@x.org', claimed)

        assert sent_mail == []

    def test_a_form_trashed_meanwhile_is_left_out_of_the_list(
        self, funded_user, make_ready, sent_mail
    ):
        keep = make_ready('Keep LLC', vendor='Keep')
        drop = make_ready('Drop LLC', vendor='Drop')
        share = send(funded_user, [keep, drop], ['a@x.org'])
        W9Form.objects.filter(pk=drop.pk).update(deleted_at=timezone.now())

        shares.send_share_email.call(str(share.pk), 'a@x.org', '')

        (mail,) = sent_mail
        assert 'Keep' in mail['text_body'] and 'Drop' not in mail['text_body']
        assert 'shared 1 W-9 form with you' in mail['text_body']

    def test_a_long_list_is_cut_with_a_count_of_the_rest(
        self, funded_user, make_ready, sent_mail, monkeypatch
    ):
        monkeypatch.setattr(shares, 'EMAIL_LIST_MAX', 2)
        forms = [make_ready(f'Company {i} LLC', vendor=f'Company {i}') for i in range(4)]
        share = send(funded_user, forms, ['a@x.org'])

        shares.send_share_email.call(str(share.pk), 'a@x.org', '')

        assert '...and 2 more' in sent_mail[0]['text_body']


class TestReading:
    def test_list_shares_has_counts_in_a_constant_number_of_queries(
        self, funded_user, make_ready, django_assert_num_queries
    ):
        forms = [make_ready(f'C{i} LLC', vendor=f'C{i}') for i in range(3)]
        for index in range(5):
            send(funded_user, forms, [f'p{index}@x.org', f'q{index}@x.org'])

        with django_assert_num_queries(2):
            rows = shares.attach_recipient_emails(list(shares.list_shares(funded_user)))

        assert [
            (getattr(r, 'recipient_count'), getattr(r, 'form_count'), getattr(r, 'download_count'))
            for r in rows
        ] == [(2, 3, 0)] * 5
        assert all(len(getattr(r, 'recipient_emails')) == 2 for r in rows)

    def test_shares_of_a_form_newest_first_with_their_people(self, funded_user, form):
        old = send(funded_user, [form], ['old@x.org'])
        new = send(funded_user, [form], ['new@x.org', 'Zed@x.org'])
        W9Share.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=2))

        rows = shares.shares_of_form(form)

        assert [r.pk for r in rows] == [new.pk, old.pk]
        assert getattr(rows[0], 'recipient_emails') == ['new@x.org', 'Zed@x.org']
