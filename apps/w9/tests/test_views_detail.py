from datetime import date

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.vendors.models import Vendor, VendorAlias

from ..models import W9Account, W9Form, W9Settings, W9Status
from ..services import get_account
from .conftest import create_w9
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}

FIELDS = {
    'vendor': 'Northwind Design',
    'vendor_id': '',
    'legal_name': 'Northwind Design LLC',
    'business_name': 'Northwind Studio',
    'tax_classification': 'llc',
    'llc_tax_class': 's',
    'tin_type': 'ein',
    'tin_last4': '4417',
    'signed_on': '2026-11-18',
    'form_revision': 'March 2024',
    'address': '410 Harbor St\nPortland, OR',
    'notes': 'Sent by Ana',
}


def url(form, name='w9:detail'):
    return reverse(name, args=[form.pk])


class TestAccess:
    @pytest.mark.parametrize(
        'name',
        [
            'w9:detail',
            'w9:download',
            'w9:mark-sent',
            'w9:mark-unsent',
            'w9:trash-form',
            'w9:restore',
            'w9:delete',
        ],
    )
    def test_everything_needs_a_login(self, web, make_w9, name):
        form = make_w9()

        assert Client().get(url(form, name)).status_code in (302, 405)
        assert Client().post(url(form, name)).status_code == 302

    @pytest.mark.parametrize(
        ('method', 'name'),
        [
            ('get', 'w9:detail'),
            ('post', 'w9:detail'),
            ('get', 'w9:download'),
            ('post', 'w9:mark-sent'),
            ('post', 'w9:mark-unsent'),
            ('post', 'w9:trash-form'),
            ('post', 'w9:restore'),
            ('post', 'w9:delete'),
        ],
    )
    def test_another_users_w9_is_a_404(self, web, other_user, fake_storage, method, name):
        theirs = create_w9(other_user, fake_storage, deleted_at=timezone.now())

        response = getattr(web, method)(url(theirs, name))

        assert response.status_code == 404

    def test_an_unfinished_upload_is_a_404(self, web, make_w9):
        assert web.get(url(make_w9(uploaded=False))).status_code == 404

    def test_an_unknown_id_is_a_404(self, web):
        assert web.get('/w9/00000000-0000-0000-0000-000000000000/').status_code == 404

    def test_the_wrong_verb_is_a_405(self, web, make_w9):
        form = make_w9()

        assert web.get(url(form, 'w9:trash-form')).status_code == 405
        assert web.post(url(form, 'w9:download')).status_code == 405


class TestPage:
    def test_shows_the_file_and_the_form(self, web, make_w9, fake_storage):
        form = make_w9(legal_name='ACME Inc', tin_type='ssn', tin_last4='0921')

        response = web.get(url(form))

        content = response.content.decode()
        assert response.status_code == 200
        assert '<iframe src="https://fake-s3.test/' in content  # a PDF is shown inline
        assert 'name="legal_name"' in content and 'value="ACME Inc"' in content
        assert 'value="0921"' in content
        assert 'Only the last 4 digits' in content or 'Type only the last 4 digits' in content
        assert fake_storage.get_urls[-1]['disposition'] == 'inline'
        assert fake_storage.get_urls[-1]['content_type'] == 'application/pdf'
        assert reverse('w9:download', args=[form.pk]) in content

    def test_an_image_is_shown_as_an_image(self, web, make_w9):
        form = make_w9(content_type='image/png', original_filename='w9.png')

        assert '<img src="https://fake-s3.test/' in web.get(url(form)).content.decode()

    def test_a_heic_file_has_no_preview_but_a_download(self, web, make_w9):
        form = make_w9(content_type='image/heic', original_filename='w9.heic')

        content = web.get(url(form)).content.decode()

        assert 'There is no preview for this kind of file' in content
        assert reverse('w9:download', args=[form.pk]) in content

    def test_a_frozen_account_gets_no_preview_or_download(self, web, funded_user, make_w9):
        form = make_w9()
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        content = web.get(url(form)).content.decode()

        assert 'Previews and downloads are paused' in content
        assert reverse('w9:download', args=[form.pk]) not in content
        assert '<iframe' not in content

    def test_unconfigured_storage_still_shows_the_form(self, web, make_w9, unconfigured):
        form = make_w9(legal_name='ACME Inc')

        response = web.get(url(form))

        content = response.content.decode()
        assert response.status_code == 200
        assert "can't be shown until the site's storage is set up" in content
        assert 'value="ACME Inc"' in content
        assert reverse('w9:download', args=[form.pk]) not in content

    def test_a_missing_required_field_is_marked(self, web, make_w9):
        content = web.get(url(make_w9())).content.decode()

        assert 'Choose the vendor this W-9 is from' in content
        assert 'Copy the name from line 1 of the form.' in content

    def test_a_ready_w9_is_not_marked(self, web, funded_user, make_w9):
        form = make_w9(
            vendor=make_vendor(funded_user, 'ACME', vetted=True),
            legal_name='ACME',
            status=W9Status.READY,
        )

        content = web.get(url(form)).content.decode()

        assert 'Copy the name from line 1' not in content
        assert 'Choose the vendor this W-9 is from' not in content

    def test_the_vendor_is_shown_with_its_chip_and_a_link(self, web, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        form = make_w9(vendor=vendor)

        content = web.get(url(form)).content.decode()

        assert 'value="ACME"' in content
        assert f'/vendors/{vendor.pk}/?from=w9' in content
        assert 'New vendor' in content

    def test_the_names_on_the_form_suggest_an_existing_vendor_without_filing_anything(
        self, web, funded_user, make_w9
    ):
        vendor = make_vendor(funded_user, 'Northwind Studio', vetted=True)
        form = make_w9(legal_name='Northwind Design LLC', business_name='Northwind Studio')
        before = (Vendor.objects.count(), VendorAlias.objects.count())

        response = web.get(url(form))

        content = response.content.decode()
        assert response.context['vendor_suggestion'] == vendor
        assert 'data-vendor-suggestion' in content
        assert 'value="Northwind Studio"' in content  # prefilled in the vendor field
        assert f'name="vendor_id" value="{vendor.pk}"' in content
        assert (Vendor.objects.count(), VendorAlias.objects.count()) == before
        assert W9Form.objects.get(pk=form.pk).vendor_id is None

    def test_the_business_name_is_tried_before_the_legal_name(self, web, funded_user, make_w9):
        by_legal = make_vendor(funded_user, 'Legal Co', vetted=True)
        by_business = make_vendor(funded_user, 'Business Co', vetted=True)
        form = make_w9(legal_name='Legal Co', business_name='Business Co')

        assert web.get(url(form)).context['vendor_suggestion'] == by_business
        assert by_legal.pk

    def test_no_suggestion_when_nothing_matches_or_a_vendor_is_set(self, web, funded_user, make_w9):
        none = make_w9(legal_name='Nobody Matches Inc')
        filed = make_w9(vendor=make_vendor(funded_user, 'ACME'), legal_name='ACME')

        assert web.get(url(none)).context['vendor_suggestion'] is None
        assert web.get(url(filed)).context['vendor_suggestion'] is None

    def test_earlier_w9s_of_the_vendor_are_listed(self, web, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        old = make_w9(
            vendor=vendor,
            signed_on=date(2023, 2, 3),
            form_revision='Oct 2018',
            sent_at=timezone.now(),
        )
        new = make_w9(vendor=vendor, signed_on=date(2026, 2, 3))

        response = web.get(url(new))

        assert [f.pk for f in response.context['earlier']] == [old.pk]
        assert 'Rev. Oct 2018' in response.content.decode()

    def test_a_trashed_w9_opens_read_only_with_restore(self, web, make_w9):
        form = make_w9(deleted_at=timezone.now())

        content = web.get(url(form)).content.decode()

        assert 'This W-9 is in the Trash' in content
        assert url(form, 'w9:restore') in content
        assert '<fieldset disabled' in content
        assert url(form, 'w9:trash-form') not in content

    def test_the_accounting_box_says_whether_it_was_sent(self, web, make_w9):
        unsent = make_w9()
        sent = make_w9(sent_at=timezone.now(), sent_note='emailed to Sam')

        assert 'Not sent yet.' in web.get(url(unsent)).content.decode()
        content = web.get(url(sent)).content.decode()
        assert 'Sent to accounting' in content and 'emailed to Sam' in content

    def test_the_decision_for_this_year_is_in_the_box_when_there_is_a_vendor(
        self, web, funded_user, make_w9
    ):
        with_vendor = make_w9(vendor=make_vendor(funded_user, 'ACME'))
        without = make_w9()

        assert 'name="decision"' in web.get(url(with_vendor)).content.decode()
        content = web.get(url(without)).content.decode()
        assert 'name="decision"' not in content
        assert 'Choose a vendor and save to record the 1099 decision' in content


class TestSave:
    def test_saves_the_fields_files_it_under_a_vendor_and_makes_it_ready(
        self, web, funded_user, make_w9
    ):
        form = make_w9()

        response = web.post(url(form), FIELDS, **HTMX)

        assert response.status_code == 200
        assert response['HX-Redirect'] == url(form)
        form.refresh_from_db()
        assert form.status == W9Status.READY
        assert form.vendor.name == 'Northwind Design' and form.vendor.vetted
        assert (form.legal_name, form.tax_classification, form.llc_tax_class) == (
            'Northwind Design LLC',
            'llc',
            's',
        )
        assert (form.tin_type, form.tin_last4) == ('ein', '4417')
        assert form.signed_on == date(2026, 11, 18)
        assert form.address == '410 Harbor St\nPortland, OR'
        assert VendorAlias.objects.filter(vendor=form.vendor, key='northwind studio').exists()

    def test_a_flash_message_says_saved(self, web, make_w9):
        form = make_w9()

        response = web.post(url(form), FIELDS, follow=True)

        assert 'Saved.' in response.content.decode()

    def test_a_vendor_typed_as_a_different_spelling_says_where_it_was_filed(
        self, web, funded_user, make_w9
    ):
        vendor = make_vendor(funded_user, 'Staples', vetted=True)
        form = make_w9()

        response = web.post(url(form), {**FIELDS, 'vendor': 'STAPLES INC'}, follow=True)

        assert 'Filed under your vendor Staples' in response.content.decode()
        form.refresh_from_db()
        assert form.vendor_id == vendor.pk

    def test_a_picked_vendor(self, web, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'Staples', vetted=True)
        form = make_w9()

        web.post(url(form), {**FIELDS, 'vendor': 'Staples', 'vendor_id': str(vendor.pk)})

        form.refresh_from_db()
        assert form.vendor_id == vendor.pk

    def test_an_empty_vendor_takes_it_off(self, web, funded_user, make_w9):
        form = make_w9(vendor=make_vendor(funded_user, 'ACME', vetted=True))

        web.post(url(form), {**FIELDS, 'vendor': '', 'vendor_id': ''})

        form.refresh_from_db()
        assert form.vendor_id is None
        assert form.status == W9Status.NEEDS_REVIEW

    @pytest.mark.parametrize('typed', ['12-3454417', '123456789', '12345'])
    def test_a_longer_taxpayer_number_is_refused_and_not_kept(self, web, make_w9, typed):
        form = make_w9()

        response = web.post(url(form), {**FIELDS, 'tin_last4': typed}, **HTMX)

        assert response.status_code == 422
        content = response.content.decode()
        assert 'Last 4 digits: Only the last 4 digits are kept.' in content
        assert typed not in content
        assert 'data-field-error="tin_last4"' in content
        form.refresh_from_db()
        assert form.tin_last4 == '' and form.vendor_id is None
        assert response['HX-Retarget'] == '#w9-form-msg'

    @pytest.mark.parametrize(
        ('overrides', 'field'),
        [
            ({'tax_classification': 'wizard'}, 'Tax classification'),
            ({'tin_type': 'itin'}, 'Taxpayer ID type'),
            ({'signed_on': '11/18/2026'}, 'Signed on'),
            ({'signed_on': 'tomorrow'}, 'Signed on'),
            ({'legal_name': 'x' * 300}, 'Legal name'),
            ({'address': 'x' * 501}, 'Address'),
            ({'notes': 'x' * 5001}, 'Notes'),
            ({'vendor': 'x' * 300}, 'Vendor'),
        ],
    )
    def test_refusals_name_the_field_and_save_nothing(self, web, make_w9, overrides, field):
        form = make_w9()

        response = web.post(url(form), {**FIELDS, **overrides}, **HTMX)

        assert response.status_code == 422
        assert f'{field}:' in response.content.decode()
        form.refresh_from_db()
        assert form.legal_name == '' and form.vendor_id is None
        assert not Vendor.objects.exists()

    def test_a_foreign_vendor_id_is_refused(self, web, other_user, make_w9):
        theirs = make_vendor(other_user, 'Theirs', vetted=True)
        form = make_w9()

        response = web.post(
            url(form), {**FIELDS, 'vendor': 'Theirs', 'vendor_id': str(theirs.pk)}, **HTMX
        )

        assert response.status_code == 422
        assert 'Unknown vendor.' in response.content.decode()

    def test_without_htmx_a_flash_and_a_redirect_back(self, web, make_w9):
        form = make_w9()

        response = web.post(url(form), {**FIELDS, 'tin_last4': '123456789'}, follow=True)

        assert response.redirect_chain[-1][0] == url(form)
        assert 'Only the last 4 digits are kept.' in response.content.decode()

    def test_a_trashed_w9_cannot_be_saved(self, web, make_w9):
        form = make_w9(deleted_at=timezone.now())

        response = web.post(url(form), FIELDS, **HTMX)

        assert response.status_code == 422
        assert 'Restore the W-9' in response.content.decode()

    def test_saving_does_not_charge_credits_or_spend_a_rate_limit(
        self, web, funded_user, make_w9, settings
    ):
        from apps.billing.services import get_balance

        before = get_balance(funded_user)
        form = make_w9()

        for _ in range(5):
            assert web.post(url(form), FIELDS, **HTMX).status_code == 200

        assert get_balance(funded_user) == before


class TestSentAndTrash:
    def test_mark_as_sent_with_a_note(self, web, make_w9):
        form = make_w9(status=W9Status.READY)

        response = web.post(url(form, 'w9:mark-sent'), {'sent_note': 'emailed to Sam'})

        assert response.status_code == 302
        form.refresh_from_db()
        assert form.sent_at is not None and form.sent_note == 'emailed to Sam'

    def test_mark_as_sent_flash(self, web, make_w9):
        form = make_w9(status=W9Status.READY)

        response = web.post(url(form, 'w9:mark-sent'), follow=True)

        assert 'Marked as sent.' in response.content.decode()

    def test_a_note_that_is_too_long_is_a_422_for_htmx(self, web, make_w9):
        form = make_w9()

        response = web.post(url(form, 'w9:mark-sent'), {'sent_note': 'x' * 300}, **HTMX)

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#w9-sent-msg'

    def test_mark_as_not_sent(self, web, make_w9):
        form = make_w9(sent_at=timezone.now(), sent_note='x')

        web.post(url(form, 'w9:mark-unsent'))

        form.refresh_from_db()
        assert form.sent_at is None and form.sent_note == ''

    def test_a_trashed_w9_cannot_be_marked(self, web, make_w9):
        form = make_w9(deleted_at=timezone.now())

        assert web.post(url(form, 'w9:mark-sent'), **HTMX).status_code == 422
        assert web.post(url(form, 'w9:mark-unsent'), **HTMX).status_code == 422

    def test_move_to_trash(self, web, make_w9):
        form = make_w9()

        response = web.post(url(form, 'w9:trash-form'), follow=True)

        assert response.redirect_chain[-1][0] == reverse('w9:dashboard')
        assert 'Moved to the trash' in response.content.decode()
        form.refresh_from_db()
        assert form.deleted_at is not None

    def test_the_trash_message_names_the_days_from_the_settings(self, web, make_w9):
        W9Settings.objects.update_or_create(pk=1, defaults={'trash_days': 7})
        form = make_w9()

        response = web.post(url(form, 'w9:trash-form'), follow=True)

        assert 'for 7 days' in response.content.decode()


class TestDownload:
    def test_redirects_to_a_fresh_attachment_url(self, web, make_w9, fake_storage):
        form = make_w9(original_filename='w9-northwind.pdf')

        response = web.get(url(form, 'w9:download'))

        assert response.status_code == 302
        assert response['Location'].startswith('https://fake-s3.test/')
        assert response['Cache-Control'] == 'private, no-store'
        assert fake_storage.get_urls[-1]['filename'] == 'w9-northwind.pdf'
        assert fake_storage.get_urls[-1]['disposition'] == 'attachment'

    def test_a_trashed_w9_can_still_be_downloaded(self, web, make_w9):
        assert web.get(url(make_w9(deleted_at=timezone.now()), 'w9:download')).status_code == 302

    def test_a_frozen_account_is_sent_back_with_a_message(self, web, funded_user, make_w9):
        form = make_w9()
        get_account(funded_user)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        response = web.get(url(form, 'w9:download'), follow=True)

        assert response.redirect_chain[-1][0] == url(form)
        assert 'paused until you add credits' in response.content.decode()

    def test_unconfigured_storage_is_sent_back_with_a_message(self, web, make_w9, unconfigured):
        form = make_w9()

        response = web.get(url(form, 'w9:download'), follow=True)

        assert response.redirect_chain[-1][0] == url(form)
        assert "aren't set up" in response.content.decode()

    def test_rate_limited_per_user(self, web, make_w9, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_DOWNLOAD_USER': (2, 60)}
        form = make_w9()

        statuses = [web.get(url(form, 'w9:download')).status_code for _ in range(3)]

        assert statuses == [302, 302, 429]
