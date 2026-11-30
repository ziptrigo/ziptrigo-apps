"""Asking a vendor for a W-9 from the owner's side: the dialog, making the request (every refusal, the
budget), the list and a request's page, editing, resending and revoking, the buttons on the
dashboard, the Missing W-9 list, a vendor's page and a W-9's page."""

import html
from datetime import date, timedelta

import pytest
from django.contrib.messages import get_messages
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.vendors.models import Vendor
from apps.w9.limits import RESEND_COOLDOWN
from apps.w9.models import W9Account, W9Request
from apps.w9.services import current_tax_year, get_account
from apps.w9.services import vendor_requests as vr

from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}
NEW = 'w9:request-new'


@pytest.fixture
def request_mail(monkeypatch):
    emails: list[dict] = []

    def _record(**kwargs):
        emails.append(kwargs)
        return 1, 0

    monkeypatch.setattr('apps.w9.services.vendor_requests.send_email', _record)
    return emails


def dialog(web, **params):
    return web.get(reverse(NEW), params, **HTMX)


def post_new(web, **fields):
    fields.setdefault('vendor', 'Northwind Studio')
    return web.post(reverse(NEW), fields, **HTMX)


def make(user, name='Northwind Studio', **kwargs) -> W9Request:
    return vr.create_request(user, vendor_name=name, **kwargs)


def flashes(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request)]


class TestDialog:
    def test_with_a_vendor_it_names_it_and_prefills_the_remembered_address(self, web, funded_user):
        old = make(funded_user, email='ar@northwind.com')
        vr.revoke_request(old)

        response = dialog(web, vendor=old.vendor_id)

        text = response.content.decode()
        assert response.status_code == 200
        assert 'Request a W-9 from Northwind Studio' in text
        assert f'name="vendor_id" value="{old.vendor_id}"' in text
        assert 'value="ar@northwind.com"' in text
        assert 'x-data="vendorCombobox"' not in text
        assert 'https://www.irs.gov' not in text  # the vendor's page has it; the dialog says so
        assert '30 days' in text

    def test_without_a_vendor_it_has_the_vendor_box(self, web):
        text = dialog(web).content.decode()

        assert 'x-data="vendorCombobox"' in text and 'name="vendor"' in text
        assert 'id="w9-request-confirm-new"' in text

    def test_a_vendor_that_is_not_yours_is_ignored(self, web, other_user):
        theirs = make_vendor(other_user, 'Theirs')

        text = dialog(web, vendor=theirs.pk).content.decode()

        assert 'Theirs' not in text and 'x-data="vendorCombobox"' in text

    def test_a_vendor_with_an_open_request_gets_a_link_to_it_instead_of_a_form(
        self, web, funded_user
    ):
        existing = make(funded_user)

        text = dialog(web, vendor=existing.vendor_id).content.decode()

        assert 'data-request-existing' in text and reverse('w9:request', args=[existing.pk]) in text
        assert '<form' not in text

    def test_storage_off_or_paused_says_so(self, web, funded_user, unconfigured):
        text = html.unescape(dialog(web).content.decode())

        assert "W-9 uploads aren't set up on this site yet." in text and '<form' not in text

    def test_frozen(self, web, funded_user):
        get_account(funded_user)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        text = dialog(web).content.decode()

        assert 'paused until you add credits' in text and '<form' not in text

    def test_an_unconfirmed_owner_is_told_to_confirm_and_gets_no_form(self, web, funded_user):
        funded_user.email_confirmed = False
        funded_user.save()

        text = dialog(web).content.decode()

        assert 'Confirm your email address to request W-9s.' in text
        assert reverse('accounts:resend-confirmation') in text and '<form' not in text
        assert 'data-request-blocked' in text

    def test_a_confirmed_owner_sees_the_form_and_no_confirmation_link(self, web):
        text = dialog(web).content.decode()

        assert '<form' in text and 'Resend the confirmation email' not in text

    def test_not_htmx_goes_to_the_dashboard_and_login_is_needed(self, web):
        assert web.get(reverse(NEW)).status_code == 302
        # An htmx request with no session is told to go to the sign-in page.
        signed_out = Client().get(reverse(NEW), **HTMX)
        assert 'HX-Redirect' in signed_out and '/login' in signed_out['HX-Redirect']
        assert Client().get(reverse(NEW)).status_code == 302


class TestMaking:
    def test_with_an_address_it_emails_and_redirects_to_the_request(
        self, web, funded_user, request_mail, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = post_new(web, email='ar@northwind.com', message='Please send it')

        found = W9Request.objects.get()
        assert response.status_code == 200
        assert response['HX-Redirect'] == reverse('w9:request', args=[found.pk])
        assert found.email == 'ar@northwind.com' and found.vendor.name == 'Northwind Studio'
        assert len(request_mail) == 1 and request_mail[0]['to'] == 'ar@northwind.com'
        follow = web.get(response['HX-Redirect'])
        assert 'Asked Northwind Studio for a W-9 and emailed ar@northwind.com.' in [
            m.message for m in follow.context['messages']
        ]

    def test_without_an_address_it_says_to_copy_the_link(self, web, request_mail):
        response = post_new(web)

        assert response.status_code == 200 and request_mail == []
        follow = web.get(response['HX-Redirect'])
        assert any('Copy the link below' in m.message for m in follow.context['messages'])

    def test_not_htmx_redirects_plainly(self, web):
        response = web.post(reverse(NEW), {'vendor': 'Northwind Studio'})

        found = W9Request.objects.get()
        assert response.status_code == 302 and response['Location'] == reverse(
            'w9:request', args=[found.pk]
        )

    def test_a_picked_vendor_by_id(self, web, funded_user):
        vendor = make_vendor(funded_user, 'ACME')

        post_new(web, vendor='ACME', vendor_id=str(vendor.pk))

        assert W9Request.objects.get().vendor_id == vendor.pk

    @pytest.mark.parametrize(
        ('fields', 'text', 'field'),
        [
            ({'vendor': ''}, "Enter the vendor's name.", 'vendor'),
            ({'email': 'nope'}, 'is not a valid email address', 'email'),
            ({'message': 'x' * 2500}, 'Keep the message to 2000', 'message'),
            ({'message': 'ein 12-3456789'}, "Don't put a taxpayer ID", 'message'),
            ({'vendor_id': '99999'}, 'Vendor: Unknown vendor.', 'vendor'),
        ],
    )
    def test_a_refusal_is_a_422_in_the_slot_with_the_field_data(self, web, fields, text, field):
        response = post_new(web, **fields)

        content = html.unescape(response.content.decode())
        assert response.status_code == 422
        assert response['HX-Retarget'] == '#w9-request-msg'
        assert text in content
        assert f'data-field-error="{field}"' in content
        assert not W9Request.objects.exists()

    def test_an_open_request_for_the_vendor_is_offered(self, web, funded_user):
        first = make(funded_user)

        response = post_new(web)

        content = response.content.decode()
        assert response.status_code == 422
        assert 'already requested' in content
        assert reverse('w9:request', args=[first.pk]) in content and 'Open that request' in content

    def test_a_near_name_offers_the_vendor_and_a_box_for_a_new_one(self, web, funded_user):
        make_vendor(funded_user, 'Northwind Studio', vetted=True)

        response = post_new(web, vendor='Northwind Studios')

        content = html.unescape(response.content.decode())
        assert response.status_code == 422
        assert 'looks like your vendor "Northwind Studio"' in content
        assert 'id="w9-request-confirm-new"' in content and 'hx-swap-oob="true"' in content
        assert 'name="confirm_new"' in content
        assert not W9Request.objects.exists()

        again = post_new(web, vendor='Northwind Studios', confirm_new='1')

        assert again.status_code == 200
        assert Vendor.objects.filter(user=funded_user, name='Northwind Studios').exists()

    def test_the_owner_must_be_confirmed_with_or_without_an_address(self, web, funded_user):
        funded_user.email_confirmed = False
        funded_user.save()

        with_address = post_new(web, email='a@x.org')
        link_only = post_new(web)

        for refused in (with_address, link_only):
            content = refused.content.decode()
            assert refused.status_code == 422
            assert 'Confirm your email address to request W-9s.' in content
            assert reverse('accounts:resend-confirmation') in content
        assert not W9Request.objects.exists() and not Vendor.objects.exists()

    def test_frozen_is_a_422_with_a_top_up_link(self, web, funded_user):
        get_account(funded_user)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        response = post_new(web)

        assert response.status_code == 422 and 'Top up your credits' in response.content.decode()

    def test_storage_off(self, web, unconfigured):
        response = post_new(web)

        assert response.status_code == 422
        assert "W-9 uploads aren't set up" in html.unescape(response.content.decode())

    def test_the_budget_is_one_hit_for_the_request_and_one_per_email(
        self, web, settings, ratelimit_clock, funded_user
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_USER': (3, 3600)}

        first = post_new(web, vendor='One', email='a@x.org')  # 2 hits
        second = post_new(web, vendor='Two', email='b@x.org')  # needs 2, has 1
        third = post_new(web, vendor='Three')  # 1 hit

        assert (first.status_code, second.status_code, third.status_code) == (200, 429, 200)
        assert second['Retry-After']
        assert not Vendor.objects.filter(name='Two').exists()

    def test_a_refusal_spends_none_of_it(self, web, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_USER': (1, 3600)}

        for _ in range(3):
            assert post_new(web, vendor='').status_code == 422

        assert post_new(web).status_code == 200

    def test_needs_a_login(self):
        assert Client().post(reverse(NEW), {'vendor': 'X'}).status_code == 302

    def test_get_and_post_only(self, web):
        assert web.put(reverse(NEW)).status_code == 405


class TestListPage:
    def test_open_first_with_state_and_links(self, web, funded_user):
        make(funded_user, 'Old One')
        newer = make(funded_user, 'Newer', email='a@x.org')
        vr.revoke_request(newer)

        response = web.get(reverse('w9:requests'))

        content = response.content.decode()
        assert response.status_code == 200
        assert content.index('Old One') < content.index('Newer')
        assert 'Waiting' in content and 'Revoked' in content
        assert 'emailed to a@x.org' in content and 'link not emailed' in content
        assert reverse(NEW) in content and 'id="w9-request-modal"' in content

    def test_a_fulfilled_one_links_to_its_w9(self, web, funded_user, make_w9):
        found = make(funded_user)
        form = make_w9(vendor=found.vendor)
        W9Request.objects.filter(pk=found.pk).update(fulfilled_at=timezone.now(), form=form)

        content = web.get(reverse('w9:requests')).content.decode()

        assert 'Received' in content and reverse('w9:detail', args=[form.pk]) in content

    def test_only_your_own(self, web, other_user):
        W9Request.objects.create(
            user=other_user, vendor_name='Theirs', expires_at=timezone.now() + timedelta(days=3)
        )

        assert 'Theirs' not in web.get(reverse('w9:requests')).content.decode()

    def test_a_few_queries_whatever_the_number(self, web, funded_user):
        for n in range(12):
            make(funded_user, f'{chr(97 + n) * 3} Industries', email=f'v{n}@x.org')

        with CaptureQueriesContext(connection) as queries:
            assert web.get(reverse('w9:requests')).status_code == 200

        baseline = len(queries)
        for n in range(12, 24):
            make(funded_user, f'{chr(97 + n) * 3} Industries', email=f'v{n}@x.org')
        with CaptureQueriesContext(connection) as queries:
            web.get(reverse('w9:requests'))
        assert len(queries) == baseline

    def test_needs_a_login(self):
        assert Client().get(reverse('w9:requests')).status_code == 302


class TestDetailPage:
    def page(self, web, found):
        return web.get(reverse('w9:request', args=[found.pk]))

    def test_an_open_one(self, web, funded_user):
        found = make(funded_user, email='ar@northwind.com', message='Please send')

        response = self.page(web, found)

        content = response.content.decode()
        assert response.status_code == 200
        assert vr.link_url(found) in content and 'Copy link' in content
        assert 'data-qr-image' in content and 'data:image/png;base64' in content
        assert 'Revoke' in content and 'Resend to ar@northwind.com' not in content  # cooldown
        assert 'data-request-resend-blocked' in content and 'you can resend in' in content
        assert 'name="email"' in content and 'Please send' in content

    def test_resend_is_offered_once_the_cooldown_is_over(self, web, funded_user):
        found = make(funded_user, email='ar@northwind.com')
        W9Request.objects.filter(pk=found.pk).update(
            last_sent_at=timezone.now() - RESEND_COOLDOWN - timedelta(seconds=3)
        )

        assert 'Resend to ar@northwind.com' in self.page(web, found).content.decode()

    def test_one_with_no_address_has_no_resend(self, web, funded_user):
        found = make(funded_user)

        content = self.page(web, found).content.decode()

        assert 'data-request-resend' not in content and 'Nobody: you copy the link' in content

    def test_a_revoked_one_has_no_actions_and_no_qr(self, web, funded_user):
        found = make(funded_user, email='a@x.org')
        vr.revoke_request(found)

        content = self.page(web, found).content.decode()

        assert 'Revoked' in content and 'Copy link' not in content and 'name="email"' not in content
        assert 'data-qr-image' not in content and 'data-url="/w9/requests' not in content

    def test_a_fulfilled_one_links_the_w9(self, web, funded_user, make_w9):
        found = make(funded_user)
        form = make_w9(vendor=found.vendor)
        W9Request.objects.filter(pk=found.pk).update(fulfilled_at=timezone.now(), form=form)

        content = self.page(web, found).content.decode()

        assert (
            'data-request-fulfilled' in content and reverse('w9:detail', args=[form.pk]) in content
        )

    def test_a_fulfilled_one_whose_w9_was_deleted_says_so(self, web, funded_user, make_w9):
        found = make(funded_user)
        W9Request.objects.filter(pk=found.pk).update(fulfilled_at=timezone.now())

        assert 'It has since been deleted.' in self.page(web, found).content.decode()

    def test_another_users_request_is_a_404(self, web, other_user):
        theirs = W9Request.objects.create(
            user=other_user, vendor_name='Theirs', expires_at=timezone.now() + timedelta(days=3)
        )

        for name, method in (
            ('w9:request', 'get'),
            ('w9:request-edit', 'post'),
            ('w9:request-resend', 'post'),
            ('w9:request-revoke', 'post'),
        ):
            assert getattr(web, method)(reverse(name, args=[theirs.pk])).status_code == 404
        theirs.refresh_from_db()
        assert theirs.revoked_at is None

    def test_a_vendor_name_with_markup_is_escaped(self, web, funded_user):
        found = make(funded_user, '<script>x</script> Inc', message='<img src=x onerror=y>')

        content = self.page(web, found).content.decode()

        assert '<script>x</script>' not in content and '<img src=x' not in content


class TestEditing:
    def url(self, found):
        return reverse('w9:request-edit', args=[found.pk])

    def test_it_saves_and_says_resend_to_email(self, web, funded_user):
        found = make(funded_user, email='old@x.org')

        response = web.post(self.url(found), {'email': 'new@x.org', 'message': 'Hi'}, **HTMX)

        found.refresh_from_db()
        assert response.status_code == 200 and response['HX-Redirect'] == reverse(
            'w9:request', args=[found.pk]
        )
        assert (found.email, found.message) == ('new@x.org', 'Hi')

    def test_a_refusal_is_a_422_in_the_slot(self, web, funded_user):
        found = make(funded_user)

        response = web.post(self.url(found), {'email': 'nope', 'message': ''}, **HTMX)

        assert response.status_code == 422 and response['HX-Retarget'] == '#w9-request-edit-msg'
        assert 'data-field-error="email"' in response.content.decode()

    def test_a_request_that_is_over_is_refused(self, web, funded_user):
        found = make(funded_user)
        vr.revoke_request(found)

        response = web.post(self.url(found), {'email': 'a@x.org', 'message': ''}, **HTMX)

        assert response.status_code == 422 and 'no longer open' in response.content.decode()

    def test_no_change_spends_nothing(self, web, funded_user, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_USER': (3, 3600)}
        found = make(funded_user, email='a@x.org', message='hi')  # not charged: no `charge` here

        for _ in range(5):
            assert (
                web.post(self.url(found), {'email': 'a@x.org', 'message': 'hi'}).status_code == 302
            )
        assert (
            web.post(self.url(found), {'email': 'a@x.org', 'message': 'changed'}).status_code == 302
        )

    def test_over_the_budget_it_is_a_429(self, web, funded_user, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_USER': (1, 3600)}
        found = make(funded_user)

        first = web.post(self.url(found), {'email': '', 'message': 'one'}, **HTMX)
        second = web.post(self.url(found), {'email': '', 'message': 'two'}, **HTMX)

        assert (first.status_code, second.status_code) == (200, 429)


class TestResendView:
    def test_it_emails_again_after_the_cooldown(
        self, web, funded_user, request_mail, django_capture_on_commit_callbacks
    ):
        found = make(funded_user, email='a@x.org')
        W9Request.objects.filter(pk=found.pk).update(
            last_sent_at=timezone.now() - RESEND_COOLDOWN - timedelta(seconds=3)
        )

        with django_capture_on_commit_callbacks(execute=True):
            response = web.post(reverse('w9:request-resend', args=[found.pk]))

        assert response.status_code == 302 and len(request_mail) == 1
        assert 'Sent the email to a@x.org again.' in flashes(response)

    def test_the_cooldown_is_a_flash_and_sends_nothing(self, web, funded_user, request_mail):
        found = make(funded_user, email='a@x.org')

        response = web.post(reverse('w9:request-resend', args=[found.pk]))

        assert any('you can resend in' in m for m in flashes(response)) and request_mail == []

    def test_storage_paused_is_a_flash(self, web, funded_user):
        found = make(funded_user, email='a@x.org')
        W9Request.objects.filter(pk=found.pk).update(last_sent_at=None)
        get_account(funded_user)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        response = web.post(reverse('w9:request-resend', args=[found.pk]))

        assert any('paused' in m for m in flashes(response))

    def test_over_the_budget(self, web, funded_user, settings, ratelimit_clock):
        found = make(funded_user, email='a@x.org')
        W9Request.objects.filter(pk=found.pk).update(last_sent_at=None)
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_USER': (0, 3600)}

        response = web.post(reverse('w9:request-resend', args=[found.pk]))

        assert any('Too many requests' in m for m in flashes(response))

    def test_post_only(self, web, funded_user):
        found = make(funded_user)

        assert web.get(reverse('w9:request-resend', args=[found.pk])).status_code == 405


class TestRevokeView:
    def test_it_revokes_and_the_page_then_says_so(self, web, funded_user):
        found = make(funded_user)

        response = web.post(reverse('w9:request-revoke', args=[found.pk]))

        found.refresh_from_db()
        assert response.status_code == 302 and found.state == 'revoked'
        assert 'Link revoked.' in ' '.join(flashes(response))
        assert Client().get(f'/w9r/{found.code}').status_code == 404

    def test_it_is_idempotent_and_never_rate_limited(
        self, web, funded_user, settings, ratelimit_clock
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_USER': (0, 3600)}
        made = [make(funded_user, f'{chr(97 + n) * 3} Industries') for n in range(3)]

        for found in made:
            assert web.post(reverse('w9:request-revoke', args=[found.pk])).status_code == 302
        web.get(reverse('w9:requests'))  # shows (and so clears) the three "revoked" flashes
        again = web.post(reverse('w9:request-revoke', args=[made[0].pk]))

        assert again.status_code == 302
        assert flashes(again) == []  # nothing more to say

    def test_it_works_when_storage_is_off_or_the_account_is_paused(
        self, web, funded_user, unconfigured
    ):
        found = W9Request.objects.create(
            user=funded_user, vendor_name='V', expires_at=timezone.now() + timedelta(days=3)
        )

        web.post(reverse('w9:request-revoke', args=[found.pk]))

        found.refresh_from_db()
        assert found.revoked_at is not None


class TestOnTheDashboard:
    def test_the_header_has_the_button_the_link_and_the_modal_host(self, web):
        content = web.get(reverse('w9:dashboard')).content.decode()

        assert 'id="w9-request-open"' in content and reverse(NEW) in content
        assert reverse('w9:requests') in content and 'id="w9-request-modal"' in content
        assert 'vendors/js/vendor_combobox.js' in content

    def test_a_missing_row_offers_a_request_or_links_to_the_open_one(
        self, web, funded_user, make_receipt
    ):
        year = current_tax_year(funded_user)
        plain = make_vendor(funded_user, 'Plain Co', vetted=True)
        asked = make_vendor(funded_user, 'Asked Co', vetted=True)
        make_receipt(plain, day=date(year, 2, 1))
        make_receipt(asked, day=date(year, 2, 1))
        found = vr.create_request(funded_user, vendor_name='Asked Co', vendor_id=asked.pk)

        content = web.get(reverse('w9:dashboard'), {'status': 'missing'}).content.decode()

        assert f'data-request-vendor="{plain.pk}"' in content
        assert f'?vendor={plain.pk}"' in content
        assert f'data-open-request="{found.pk}"' in content
        assert f'data-request-vendor="{asked.pk}"' not in content

    def test_the_list_partial_has_it_too(self, web, funded_user, make_receipt):
        year = current_tax_year(funded_user)
        vendor = make_vendor(funded_user, 'Plain Co', vetted=True)
        make_receipt(vendor, day=date(year, 2, 1))

        content = web.get(reverse('w9:list'), {'status': 'missing'}, **HTMX).content.decode()

        assert f'data-request-vendor="{vendor.pk}"' in content


class TestOnTheVendorPage:
    def test_the_card_has_a_button_and_then_a_link_to_the_open_request(self, web, funded_user):
        vendor = make_vendor(funded_user, 'ACME', vetted=True)

        before = web.get(reverse('vendors:detail', args=[vendor.pk])).content.decode()
        found = vr.create_request(funded_user, vendor_name='ACME', vendor_id=vendor.pk)
        after = web.get(reverse('vendors:detail', args=[vendor.pk])).content.decode()

        assert f'{reverse(NEW)}?vendor={vendor.pk}' in before and 'Request a W-9' in before
        assert 'data-w9-request-line' in after and reverse('w9:request', args=[found.pk]) in after
        assert 'hx-target="#vendor-modal"' in before

    def test_the_dialog_posted_from_there_goes_to_the_request(self, web, funded_user):
        vendor = make_vendor(funded_user, 'ACME', vetted=True)

        response = web.post(
            reverse(NEW),
            {'vendor': 'ACME', 'vendor_id': str(vendor.pk), 'email': 'a@x.org'},
            **HTMX,
        )

        assert response.status_code == 200 and W9Request.objects.get().vendor_id == vendor.pk


class TestOnAW9Page:
    def test_a_w9_that_came_through_a_request_says_so(self, web, funded_user, make_w9):
        found = make(funded_user)
        form = make_w9(vendor=found.vendor, source='request')
        W9Request.objects.filter(pk=found.pk).update(form=form, fulfilled_at=timezone.now())

        content = web.get(reverse('w9:detail', args=[form.pk])).content.decode()

        assert 'id="w9-from-request"' in content
        assert reverse('w9:request', args=[found.pk]) in content

    def test_an_uploaded_one_does_not(self, web, make_w9):
        form = make_w9()

        assert (
            'w9-from-request' not in web.get(reverse('w9:detail', args=[form.pk])).content.decode()
        )
