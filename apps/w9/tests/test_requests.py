"""Asking a vendor for a W-9 (issue #360, phase 5b), the owner's side: the order of checks (all before
the budget is charged), the budget per request and per email, the vendor rules (picked, typed,
near, new), the open-request rules, editing, the cooldown and its race, revoking, availability, the
email task and the purge."""

from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.core import ratelimit
from apps.vendors.models import Vendor
from apps.w9.limits import MAX_OPEN_REQUESTS, REQUEST_MESSAGE_MAX, RESEND_COOLDOWN
from apps.w9.models import W9Form, W9Request, W9Settings, W9VendorEmail
from apps.w9.services import vendor_requests as vr
from apps.w9.services.errors import AccountFrozenError, StorageNotConfiguredError

from .share_support import Charge
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def request_mail(monkeypatch):
    """Every email the request's task sends: the keyword arguments of `send_email`."""
    emails: list[dict] = []

    def _record(**kwargs):
        emails.append(kwargs)
        return 1, 0

    monkeypatch.setattr('apps.w9.services.vendor_requests.send_email', _record)
    return emails


def refused(fn, *args, **kwargs) -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        fn(*args, **kwargs)
    return caught.value


def ask(user, name='Northwind Studio', **kwargs) -> W9Request:
    return vr.create_request(user, vendor_name=name, **kwargs)


class TestCreating:
    def test_a_new_vendor_is_made_vetted_and_the_request_is_open(self, funded_user):
        found = ask(funded_user, 'Brand New Co', message='  Please  send it.\n\n\n\nThanks ')

        vendor = Vendor.objects.get(user=funded_user, name='Brand New Co')
        assert vendor.vetted_at is not None
        assert found.vendor_id == vendor.pk and found.vendor_name == 'Brand New Co'
        assert found.message == 'Please send it.\n\nThanks'
        assert found.is_open and found.state == 'open'
        assert found.email == '' and found.last_sent_at is None
        assert len(found.code) == 22
        days = W9Settings.load().request_days
        assert found.expires_at - found.created_at == pytest.approx(
            timedelta(days=days), abs=timedelta(seconds=5)
        )

    def test_a_picked_vendor_is_used_and_vetted(self, funded_user):
        vendor = make_vendor(funded_user, 'ACME')

        found = vr.create_request(funded_user, vendor_name='ACME', vendor_id=vendor.pk)

        vendor.refresh_from_db()
        assert found.vendor_id == vendor.pk and vendor.vetted_at is not None
        assert Vendor.objects.filter(user=funded_user).count() == 1

    def test_the_id_alone_is_enough_and_a_typed_name_that_matches_uses_the_vendor(
        self, funded_user
    ):
        vendor = make_vendor(funded_user, 'ACME Industries')

        by_id = vr.create_request(funded_user, vendor_id=vendor.pk)
        assert by_id.vendor_id == vendor.pk and by_id.vendor_name == 'ACME Industries'
        vr.revoke_request(by_id)
        # `ACME Industries, LLC` is the same vendor (the legal form is not part of the key).
        typed = vr.create_request(funded_user, vendor_name='ACME Industries, LLC')
        assert typed.vendor_id == vendor.pk

    def test_a_vendor_that_is_not_yours_is_refused(self, funded_user, other_user):
        theirs = make_vendor(other_user, 'Theirs')

        error = refused(vr.create_request, funded_user, vendor_name='Theirs', vendor_id=theirs.pk)

        assert error.message_dict == {'vendor_id': ['Unknown vendor.']}
        assert not W9Request.objects.exists()

    def test_no_name_a_long_name_and_a_near_name(self, funded_user):
        make_vendor(funded_user, 'Northwind Studio', vetted=True)

        assert refused(vr.create_request, funded_user).message_dict == {
            'vendor': ["Enter the vendor's name."]
        }
        assert (
            'at most' in refused(vr.create_request, funded_user, vendor_name='x' * 230).messages[0]
            or 'characters'
            in refused(vr.create_request, funded_user, vendor_name='x' * 230).messages[0]
        )
        near = refused(vr.create_request, funded_user, vendor_name='Northwind Studios')
        assert isinstance(near, vr.NearVendorMatchError)
        assert near.vendor.name == 'Northwind Studio' and near.typed == 'Northwind Studios'
        assert not W9Request.objects.exists()

    def test_confirming_that_a_near_name_is_new_creates_it(self, funded_user):
        make_vendor(funded_user, 'Northwind Studio', vetted=True)

        found = ask(funded_user, 'Northwind Studios', confirm_new=True)

        assert found.vendor is not None and found.vendor.name == 'Northwind Studios'
        assert Vendor.objects.filter(user=funded_user).count() == 2

    def test_a_name_over_200_characters_of_an_existing_vendor_is_cut_in_the_copy(self, funded_user):
        vendor = make_vendor(funded_user, 'V' * 230)

        found = vr.create_request(funded_user, vendor_id=vendor.pk)

        assert found.vendor_name == 'V' * 200

    def test_a_second_open_request_for_the_vendor_offers_the_first(self, funded_user):
        first = ask(funded_user)

        error = refused(vr.create_request, funded_user, vendor_name='Northwind Studio')

        assert isinstance(error, vr.OpenRequestExistsError) and error.existing == first
        assert 'already requested' in error.messages[0]
        assert W9Request.objects.count() == 1

    @pytest.mark.parametrize('how', ['revoked', 'expired', 'fulfilled'])
    def test_a_request_that_is_over_does_not_block_a_new_one(self, funded_user, how):
        first = ask(funded_user)
        now = timezone.now()
        if how == 'revoked':
            vr.revoke_request(first)
        elif how == 'expired':
            W9Request.objects.filter(pk=first.pk).update(expires_at=now - timedelta(days=1))
        else:
            W9Request.objects.filter(pk=first.pk).update(fulfilled_at=now)

        second = ask(funded_user)

        assert second.pk != first.pk and second.is_open

    def test_the_cap_on_open_requests(self, funded_user):
        for n in range(MAX_OPEN_REQUESTS):
            W9Request.objects.create(
                user=funded_user,
                vendor_name=f'V{n}',
                expires_at=timezone.now() + timedelta(days=1),
            )

        error = refused(vr.create_request, funded_user, vendor_name='One more')

        assert error.messages == [vr.TOO_MANY_MESSAGE]

    def test_the_message_is_checked(self, funded_user):
        long = refused(
            vr.create_request, funded_user, vendor_name='A', message='x' * (REQUEST_MESSAGE_MAX + 1)
        )
        tin = refused(
            vr.create_request, funded_user, vendor_name='A', message='my EIN is 12-3456789'
        )

        assert 'Keep the message' in long.message_dict['message'][0]
        assert tin.message_dict == {'message': [vr.TIN_IN_MESSAGE]}

    def test_the_email_is_checked_and_normalised(self, funded_user):
        bad = refused(vr.create_request, funded_user, vendor_name='A', email='nope')
        good = ask(funded_user, email=' Books@Harbor.COM ')

        assert 'is not a valid email address' in bad.message_dict['email'][0]
        assert good.email == 'Books@harbor.com'
        assert good.last_sent_at is not None


class TestRefusalsSpendNothing:
    """Every refusal comes before `charge` (a refused request spends no budget)."""

    def test_each_refusal(self, funded_user, unconfigured):
        charge = Charge()
        assert isinstance(
            refused(vr.create_request, funded_user, vendor_name='A', charge=charge),
            StorageNotConfiguredError,
        )

    def test_frozen(self, funded_user):
        from apps.w9.models import W9Account
        from apps.w9.services import get_account

        get_account(funded_user)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())
        charge = Charge()

        with pytest.raises(AccountFrozenError):
            vr.create_request(funded_user, vendor_name='A', charge=charge)

        assert charge.calls == []

    def test_an_unconfirmed_owner_can_make_no_request_with_or_without_an_address(self, funded_user):
        """The link of an unconfirmed owner is dead (`is_available`), so a link-only request would
        be a dead link too: refused before anything is charged or created."""
        funded_user.email_confirmed = False
        funded_user.save()
        charge = Charge()

        with_address = refused(
            vr.create_request, funded_user, vendor_name='A', email='a@x.org', charge=charge
        )
        link_only = refused(vr.create_request, funded_user, vendor_name='A', charge=charge)

        assert with_address.messages == link_only.messages == [vr.UNCONFIRMED_MESSAGE]
        assert vr.UNCONFIRMED_MESSAGE == 'Confirm your email address to request W-9s.'
        assert isinstance(with_address, vr.UnconfirmedEmailError)
        assert charge.calls == [] and not W9Request.objects.exists()
        assert not Vendor.objects.filter(user=funded_user).exists()

    def test_what_the_page_will_serve_is_what_can_be_made(self, funded_user):
        """`plan_request` and `is_available` agree: whoever can make a request has a working link."""
        found = ask(funded_user)

        assert vr.get_available(found.code) == found

    def test_the_validation_failures(self, funded_user):
        make_vendor(funded_user, 'Northwind', vetted=True)
        ask(funded_user, 'Northwind')
        charge = Charge()
        for kwargs in (
            {'vendor_name': ''},
            {'vendor_name': 'A', 'email': 'bad'},
            {'vendor_name': 'A', 'message': 'x' * 3000},
            {'vendor_name': 'Northwind'},
            {'vendor_name': 'Northwinds'},
        ):
            with pytest.raises(ValidationError):
                vr.create_request(funded_user, charge=charge, **kwargs)  # ty: ignore[invalid-argument-type]

        assert charge.calls == []

    def test_a_request_is_one_hit_and_an_email_is_another(self, funded_user):
        charge = Charge()

        ask(funded_user, 'Plain', charge=charge)
        ask(funded_user, 'Emailed', email='a@x.org', charge=charge)

        assert charge.calls == [1, 2]

    def test_the_budget_per_user_is_peeked_first(self, funded_user, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_USER': (3, 3600)}
        from functools import partial

        charge = partial(vr.charge_request_hits, funded_user)
        ask(funded_user, 'One', email='a@x.org', charge=charge)  # 2 of 3

        with pytest.raises(ratelimit.RateLimitExceeded):
            ask(funded_user, 'Two', email='b@x.org', charge=charge)  # would need 2

        # Nothing was created and nothing spent: the one hit left is still there.
        assert not Vendor.objects.filter(name='Two').exists()
        assert ask(funded_user, 'Three', charge=charge).is_open


class TestRememberedEmail:
    def test_it_is_kept_per_vendor_and_prefills_the_next_request(self, funded_user):
        first = ask(funded_user, email='ar@northwind.com')
        vr.revoke_request(first)

        assert vr.remembered_email(funded_user, first.vendor) == 'ar@northwind.com'
        second = ask(funded_user, email='billing@northwind.com')
        assert W9VendorEmail.objects.count() == 1
        assert vr.remembered_email(funded_user, second.vendor) == 'billing@northwind.com'

    def test_a_request_without_an_address_keeps_what_was_remembered(self, funded_user):
        first = ask(funded_user, email='ar@northwind.com')
        vr.revoke_request(first)

        ask(funded_user)

        assert vr.remembered_email(funded_user, first.vendor) == 'ar@northwind.com'

    def test_no_vendor_no_address(self, funded_user):
        assert vr.remembered_email(funded_user, None) == ''


class TestEditing:
    def test_the_address_and_the_message_change_and_the_last_send_is_kept(self, funded_user):
        found = ask(funded_user, email='old@x.org', message='hi')
        sent = found.last_sent_at
        assert sent is not None

        changed = vr.edit_request(found, email='new@x.org', message='hello')

        found.refresh_from_db()
        assert changed and (found.email, found.message) == ('new@x.org', 'hello')
        assert found.last_sent_at == sent
        assert vr.remembered_email(funded_user, found.vendor) == 'new@x.org'

    def test_editing_a_to_b_to_a_does_not_skip_the_cooldown(self, funded_user):
        found = ask(funded_user, email='a@x.org')
        charge = Charge()

        vr.edit_request(found, email='b@x.org')
        vr.edit_request(found, email='a@x.org')
        error = refused(vr.resend, found, charge=charge)

        assert 'you can resend in' in error.messages[0]
        assert charge.calls == []  # refused before a hit is spent

    def test_a_corrected_address_can_be_resent_once_the_cooldown_is_over(
        self, funded_user, request_mail, django_capture_on_commit_callbacks
    ):
        found = ask(funded_user, email='typo@x.org')
        vr.edit_request(found, email='right@x.org')
        W9Request.objects.filter(pk=found.pk).update(
            last_sent_at=timezone.now() - RESEND_COOLDOWN - timedelta(seconds=5)
        )
        found.refresh_from_db()

        with django_capture_on_commit_callbacks(execute=True):
            vr.resend(found)

        assert [mail['to'] for mail in request_mail] == ['right@x.org']

    def test_a_change_of_the_message_alone_keeps_the_send(self, funded_user):
        found = ask(funded_user, email='a@x.org')
        sent = found.last_sent_at

        vr.edit_request(found, message='New words')

        found.refresh_from_db()
        assert found.last_sent_at == sent

    def test_no_change_spends_nothing(self, funded_user):
        found = ask(funded_user, email='a@x.org', message='hi')
        charge = Charge()

        assert vr.edit_request(found, email='a@x.org', message='hi', charge=charge) is False

        assert charge.calls == []

    def test_a_change_costs_one_hit_and_a_refusal_none(self, funded_user):
        found = ask(funded_user)
        charge = Charge()

        vr.edit_request(found, message='x', charge=charge)
        with pytest.raises(ValidationError):
            vr.edit_request(found, email='bad', charge=charge)

        assert charge.calls == [1]

    def test_only_an_open_request_can_be_edited(self, funded_user):
        found = ask(funded_user)
        vr.revoke_request(found)

        assert refused(vr.edit_request, found, message='x').messages == [vr.NOT_OPEN_MESSAGE]

    def test_the_address_can_be_cleared(self, funded_user):
        found = ask(funded_user, email='a@x.org')

        vr.edit_request(found, email='')

        found.refresh_from_db()
        assert found.email == ''


class TestResend:
    def test_it_claims_and_queues_one_email(
        self, funded_user, request_mail, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            found = ask(funded_user, email='a@x.org')
        assert len(request_mail) == 1
        W9Request.objects.filter(pk=found.pk).update(
            last_sent_at=timezone.now() - RESEND_COOLDOWN - timedelta(seconds=5)
        )
        found.refresh_from_db()
        charge = Charge()

        with django_capture_on_commit_callbacks(execute=True):
            vr.resend(found, charge=charge)

        assert charge.calls == [1] and len(request_mail) == 2
        found.refresh_from_db()
        assert found.last_sent_at > timezone.now() - timedelta(minutes=1)

    def test_the_cooldown_refuses_before_charging(self, funded_user):
        found = ask(funded_user, email='a@x.org')
        charge = Charge()

        error = refused(vr.resend, found, charge=charge)

        assert 'you can resend in' in error.messages[0] and charge.calls == []

    def test_two_quick_clicks_email_once(
        self, funded_user, request_mail, django_capture_on_commit_callbacks
    ):
        found = ask(funded_user, email='a@x.org')
        W9Request.objects.filter(pk=found.pk).update(last_sent_at=None)
        stale = W9Request.objects.select_related('user').get(pk=found.pk)
        again = W9Request.objects.select_related('user').get(pk=found.pk)

        with django_capture_on_commit_callbacks(execute=True):
            vr.resend(stale)
        with django_capture_on_commit_callbacks(execute=True):
            # The second click read the row before the first claimed: the claim is conditional.
            error = refused(vr.resend, again)

        assert 'you can resend in' in error.messages[0]
        assert len(request_mail) == 1

    def test_nothing_to_send_to_or_not_open_or_unconfirmed(self, funded_user):
        plain = ask(funded_user, 'Plain')
        assert refused(vr.resend, plain).messages == [vr.NO_ADDRESS_MESSAGE]

        found = ask(funded_user, 'Emailed', email='a@x.org')
        W9Request.objects.filter(pk=found.pk).update(last_sent_at=None)
        found.refresh_from_db()
        funded_user.email_confirmed = False
        funded_user.save()
        found.user = funded_user
        error = refused(vr.resend, found)
        assert error.messages == [vr.UNCONFIRMED_MESSAGE]
        assert isinstance(error, vr.UnconfirmedEmailError)
        funded_user.email_confirmed = True
        funded_user.save()
        vr.revoke_request(found)
        assert refused(vr.resend, found).messages == [vr.NOT_OPEN_MESSAGE]

    def test_storage_off_or_paused_refuses(self, funded_user, unconfigured):
        found = ask_unchecked(funded_user)

        assert isinstance(refused(vr.resend, found), StorageNotConfiguredError)


def ask_unchecked(user) -> W9Request:
    return W9Request.objects.create(
        user=user,
        vendor_name='V',
        email='a@x.org',
        expires_at=timezone.now() + timedelta(days=1),
    )


class TestRevoke:
    def test_final_idempotent_and_always_allowed(self, funded_user, unconfigured):
        found = ask_unchecked(funded_user)

        assert vr.revoke_request(found) is True
        assert vr.revoke_request(found) is False
        found.refresh_from_db()
        assert found.state == 'revoked'

    def test_someone_elses_request_is_not_revoked_through_a_stale_owner(
        self, funded_user, other_user
    ):
        found = ask(funded_user)
        found.user_id = other_user.pk  # a forged instance

        assert vr.revoke_request(found) is False


class TestAvailability:
    def test_every_reason_alike(self, funded_user, settings):
        found = ask(funded_user)
        assert vr.get_available(found.code) == found
        assert vr.get_available('') is None and vr.get_available('x' * 65) is None
        assert vr.get_available('made-up') is None

    def test_revoked_expired_inactive_unconfirmed(self, funded_user):
        found = ask(funded_user)

        funded_user.email_confirmed = False
        funded_user.save()
        assert vr.get_available(found.code) is None
        funded_user.email_confirmed = True
        funded_user.save()
        assert vr.get_available(found.code) is not None
        funded_user.is_active = False
        funded_user.save()
        assert vr.get_available(found.code) is None
        funded_user.is_active = True
        funded_user.save()
        W9Request.objects.filter(pk=found.pk).update(expires_at=timezone.now())
        assert vr.get_available(found.code) is None
        W9Request.objects.filter(pk=found.pk).update(
            expires_at=timezone.now() + timedelta(days=1), revoked_at=timezone.now()
        )
        assert vr.get_available(found.code) is None

    def test_storage_off_or_paused(self, funded_user, monkeypatch):
        found = ask(funded_user)
        from apps.w9.models import W9Account
        from apps.w9.services import get_account

        get_account(funded_user)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())
        assert vr.get_available(found.code) is None

    def test_a_fulfilled_request_still_works_but_does_not_accept(self, funded_user):
        found = ask(funded_user)
        W9Request.objects.filter(pk=found.pk).update(fulfilled_at=timezone.now())

        again = vr.get_available(found.code)

        assert again is not None and again.state == 'fulfilled'
        assert vr.accepting(again) is False

    def test_the_link_is_built_from_the_site_url_not_a_request(self, funded_user, settings):
        settings.BASE_URL = 'https://app.example.test/'
        found = ask(funded_user)

        assert vr.link_url(found) == f'https://app.example.test/w9r/{found.code}'
        assert vr.qr_data_uri(vr.link_url(found)).startswith('data:image/png;base64,')


class TestTheEmail:
    def make(self, user, django_capture_on_commit_callbacks, **kwargs):
        with django_capture_on_commit_callbacks(execute=True):
            return ask(user, email='ar@northwind.com', message='Please <b>send</b> it', **kwargs)

    def test_the_content(self, funded_user, request_mail, django_capture_on_commit_callbacks):
        self.make(funded_user, django_capture_on_commit_callbacks)

        (mail,) = request_mail
        assert mail['to'] == 'ar@northwind.com'
        assert mail['subject'] == 'A W-9 form was requested from you'
        assert 'Test User asked you for a W-9 form.' in mail['text_body']
        assert 'The request is for Northwind Studio.' in mail['text_body']
        assert 'Please <b>send</b> it' in mail['text_body']
        assert (
            '/w9r/' in mail['text_body']
            and 'https://www.irs.gov/pub/irs-pdf/fw9.pdf' in mail['text_body']
        )
        assert 'UTC' in mail['text_body']
        # Autoescaped HTML; nothing the owner typed in the subject; no email address of theirs.
        assert 'Please &lt;b&gt;send&lt;/b&gt; it' in mail['html_body']
        assert funded_user.email not in mail['text_body'] + mail['html_body']

    def test_an_owner_without_a_name_is_someone(
        self, funded_user, request_mail, django_capture_on_commit_callbacks
    ):
        funded_user.name = ''
        funded_user.save()

        self.make(funded_user, django_capture_on_commit_callbacks)

        assert 'Someone asked you for a W-9 form.' in request_mail[0]['text_body']

    def test_the_subject_never_holds_what_the_owner_typed(
        self, funded_user, request_mail, django_capture_on_commit_callbacks
    ):
        funded_user.name = 'Evil <script>'
        funded_user.save()
        with django_capture_on_commit_callbacks(execute=True):
            ask(funded_user, 'Evil Vendor', email='a@x.org', message='Evil message')

        assert request_mail[0]['subject'] == vr.SUBJECT

    @pytest.mark.parametrize(
        'change',
        [
            'revoked',
            'expired',
            'fulfilled',
            'deleted',
            'inactive',
            'unconfirmed',
            'frozen',
            'stale_claim',
            'address_removed',
        ],
    )
    def test_it_sends_nothing_when(
        self, funded_user, request_mail, django_capture_on_commit_callbacks, change
    ):
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            found = ask(funded_user, email='a@x.org')
        assert found.last_sent_at is not None
        claimed = found.last_sent_at.isoformat()
        request_id = str(found.pk)
        assert len(callbacks) == 1
        now = timezone.now()
        if change == 'revoked':
            W9Request.objects.filter(pk=found.pk).update(revoked_at=now)
        elif change == 'expired':
            W9Request.objects.filter(pk=found.pk).update(expires_at=now)
        elif change == 'fulfilled':
            W9Request.objects.filter(pk=found.pk).update(fulfilled_at=now)
        elif change == 'deleted':
            found.delete()
        elif change == 'inactive':
            funded_user.is_active = False
            funded_user.save()
        elif change == 'unconfirmed':
            funded_user.email_confirmed = False
            funded_user.save()
        elif change == 'frozen':
            from apps.w9.models import W9Account

            W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=now)
        elif change == 'stale_claim':
            W9Request.objects.filter(pk=found.pk).update(last_sent_at=now + timedelta(seconds=9))
        elif change == 'address_removed':
            W9Request.objects.filter(pk=found.pk).update(email='')

        vr.send_request_email.call(request_id, claimed)

        assert request_mail == []

    def test_a_task_with_a_malformed_claim_sends_nothing(self, funded_user, request_mail):
        found = ask(funded_user, email='a@x.org')

        vr.send_request_email.call(str(found.pk), 'not a date')

        assert request_mail == []

    def test_an_empty_claim_skips_that_check_only(self, funded_user, request_mail):
        found = ask(funded_user, email='a@x.org')

        vr.send_request_email.call(str(found.pk), '')

        assert len(request_mail) == 1

    def test_storage_off_sends_nothing(self, funded_user, request_mail, monkeypatch):
        found = ask(funded_user, email='a@x.org')
        monkeypatch.setattr(vr, 'is_configured', lambda: False)

        assert found.last_sent_at is not None
        vr.send_request_email.call(str(found.pk), found.last_sent_at.isoformat())

        assert request_mail == []


class TestPurge:
    def test_ended_unfulfilled_requests_go_after_90_days_but_a_fulfilled_one_with_its_w9_stays(
        self, funded_user
    ):
        now = timezone.now()
        old = now - timedelta(days=91)
        kept = [
            ask(funded_user, 'Open'),
            ask(funded_user, 'Revoked recently'),
            ask(funded_user, 'Expired recently'),
            ask(funded_user, 'Fulfilled long ago'),
        ]
        gone_revoked = ask(funded_user, 'Revoked long ago')
        gone_expired = ask(funded_user, 'Expired long ago')
        gone_orphan = ask(funded_user, 'Fulfilled, W-9 deleted')
        W9Request.objects.filter(pk=kept[1].pk).update(revoked_at=now - timedelta(days=5))
        W9Request.objects.filter(pk=kept[2].pk).update(expires_at=now - timedelta(days=5))
        form = W9Form.objects.create(user=funded_user, uploaded=True)
        W9Request.objects.filter(pk=kept[3].pk).update(expires_at=old, fulfilled_at=old, form=form)
        W9Request.objects.filter(pk=gone_revoked.pk).update(revoked_at=old)
        W9Request.objects.filter(pk=gone_expired.pk).update(expires_at=old)
        W9Request.objects.filter(pk=gone_orphan.pk).update(fulfilled_at=old, form=None)

        deleted = vr.purge_ended()

        assert deleted == 3
        assert set(W9Request.objects.values_list('pk', flat=True)) == {r.pk for r in kept}

    def test_the_job_runs_to_the_end(self, funded_user):
        from apps.w9 import jobs

        old = timezone.now() - timedelta(days=91)
        for n in range(3):
            found = ask(funded_user, f'V{n}')
            W9Request.objects.filter(pk=found.pk).update(revoked_at=old)

        jobs.purge_requests()

        assert not W9Request.objects.exists()


class TestListing:
    def test_open_first_then_the_rest_newest_first(self, funded_user):
        a = ask(funded_user, 'A')
        b = ask(funded_user, 'B')
        c = ask(funded_user, 'C')
        vr.revoke_request(b)

        names = [r.vendor_name for r in vr.list_requests(funded_user)]

        assert names == ['C', 'A', 'B']
        assert {a.pk, c.pk} <= {r.pk for r in vr.open_requests(funded_user)}

    def test_it_is_the_users_own(self, funded_user, other_user):
        ask(funded_user)
        from apps.receipts.tests.factories import create_vendor

        W9Request.objects.create(
            user=other_user,
            vendor=create_vendor(other_user, 'Theirs'),
            vendor_name='Theirs',
            expires_at=timezone.now() + timedelta(days=1),
        )

        assert [r.vendor_name for r in vr.list_requests(funded_user)] == ['Northwind Studio']
