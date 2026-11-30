"""Sending W-9s to accounting from the owner's side: the dialog, the send, the list and a share's
page, resending and revoking, and the buttons on the dashboard and a W-9's page."""

from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.w9.models import W9Form, W9Share, W9ShareDownload, W9ShareRecipient, W9Status
from apps.w9.services import contacts, get_account, shares

from .share_support import make_share, sent_mail  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


@pytest.fixture
def form(make_ready):
    return make_ready('Northwind Studio LLC', vendor='Northwind')


def dialog(web, *forms, **extra):
    return web.get(reverse('w9:share-new'), {'ids': [str(f.pk) for f in forms]}, **HTMX, **extra)


def post_send(web, forms, **fields):
    body = {'ids': [str(f.pk) for f in forms], **fields}
    return web.post(reverse('w9:share-new'), body, **HTMX)


class TestDialog:
    def test_it_lists_the_ready_forms_and_the_contacts_ticked(self, web, funded_user, form):
        contacts.create_contact(funded_user, 'Sam Rivera', 'sam@harbor-cpa.com')

        response = dialog(web, form)

        text = response.content.decode()
        assert response.status_code == 200
        assert 'Send 1 W-9 to accounting' in text
        assert 'Northwind Studio LLC' in text and 'EIN ••4417' in text
        assert 'Sam Rivera' in text and 'sam@harbor-cpa.com' in text
        assert 'name="contacts"' in text and ' checked' in text
        assert 'a link to the files, not the files themselves' in text
        assert f'value="{form.pk}"' in text
        assert '14 days' in text

    def test_without_contacts_it_says_where_to_add_them(self, web, form):
        text = dialog(web, form).content.decode()

        assert 'No accounting contacts yet' in text and reverse('w9:settings') in text

    def test_forms_that_cannot_be_sent_are_left_out_and_counted(
        self, web, form, make_ready, other_user, fake_storage
    ):
        from .conftest import create_w9

        raw = make_ready('Raw LLC', vendor='Raw', status=W9Status.NEEDS_REVIEW)
        foreign = create_w9(
            other_user, fake_storage, status=W9Status.READY, legal_name='Foreign Inc'
        )

        text = dialog(web, form, raw, foreign).content.decode()

        assert 'Send 1 W-9 to accounting' in text
        assert 'Raw LLC' not in text and 'Foreign Inc' not in text
        assert '2 W-9s left out' in text

    def test_with_nothing_to_send_it_says_so(self, web, make_ready):
        raw = make_ready('Raw LLC', vendor='Raw', status=W9Status.NEEDS_REVIEW)

        text = dialog(web, raw).content.decode()

        assert 'data-share-empty' in text and 'name="emails"' not in text

    def test_bad_ids_are_ignored(self, web, form):
        response = web.get(reverse('w9:share-new'), {'ids': ['nope', str(form.pk)]}, **HTMX)

        assert 'Send 1 W-9 to accounting' in response.content.decode()

    def test_an_unconfirmed_account_is_told_why_and_gets_no_form(self, web, funded_user, form):
        funded_user.email_confirmed = False
        funded_user.save()

        text = dialog(web, form).content.decode()

        assert 'Confirm your email address to send W-9s.' in text
        assert 'data-share-blocked' in text and 'name="emails"' not in text

    def test_paused_and_unconfigured_storage_get_no_form(self, web, funded_user, form):
        get_account(funded_user)
        type(get_account(funded_user)).objects.filter(pk=funded_user.pk).update(
            frozen_at=timezone.now()
        )

        assert 'data-share-blocked' in dialog(web, form).content.decode()

    def test_unconfigured(self, web, form, unconfigured):
        assert 'data-share-blocked' in dialog(web, form).content.decode()

    def test_opened_without_htmx_it_goes_to_the_dashboard(self, web, form):
        response = web.get(reverse('w9:share-new'), {'ids': [str(form.pk)]})

        assert response.status_code == 302 and response['Location'] == reverse('w9:dashboard')

    def test_it_needs_a_login(self, form):
        assert Client().get(reverse('w9:share-new')).status_code == 302
        assert Client().post(reverse('w9:share-new')).status_code == 302


class TestSend:
    def test_contacts_and_typed_addresses_are_emailed_once_each(
        self, web, funded_user, form, django_capture_on_commit_callbacks, sent_mail
    ):
        sam = contacts.create_contact(funded_user, 'Sam', 'sam@harbor-cpa.com')

        with django_capture_on_commit_callbacks(execute=True):
            response = post_send(
                web,
                [form],
                contacts=[str(sam.pk)],
                emails='SAM@harbor-cpa.com, other@x.org;third@x.org',
                message='Q4 vendors.',
            )

        share = W9Share.objects.get()
        assert response.status_code == 200
        assert response['HX-Redirect'] == reverse('w9:share', args=[share.pk])
        assert sorted(m['to'] for m in sent_mail) == [
            'other@x.org',
            'sam@harbor-cpa.com',
            'third@x.org',
        ]
        assert share.message == 'Q4 vendors.'
        page = web.get(response['HX-Redirect']).content.decode()
        assert 'Sent 1 W-9 to 3 people.' in page

    def test_without_htmx_a_success_redirects(self, web, form):
        response = web.post(reverse('w9:share-new'), {'ids': [str(form.pk)], 'emails': 'a@x.org'})

        share = W9Share.objects.get()
        assert response.status_code == 302
        assert response['Location'] == reverse('w9:share', args=[share.pk])

    def test_a_refusal_is_a_422_into_the_slot_and_creates_nothing(self, web, form):
        response = post_send(web, [form], emails='not-an-address')

        text = response.content.decode()
        assert response.status_code == 422
        assert response['HX-Retarget'] == '#w9-share-msg'
        assert 'Email addresses: ' in text and 'is not a valid email address.' in text
        assert 'data-field-error="emails"' in text
        assert not W9Share.objects.exists()

    def test_no_addresses_and_a_foreign_contact_are_refused(self, web, other_user, form):
        stranger = contacts.create_contact(other_user, 'Pat', 'pat@x.org')

        none = post_send(web, [form])
        foreign = post_send(web, [form], contacts=[str(stranger.pk)])

        assert (
            none.status_code == 422 and 'Add at least one email address.' in none.content.decode()
        )
        assert foreign.status_code == 422
        assert 'Choose your own contacts.' in foreign.content.decode()
        assert not W9Share.objects.exists()

    def test_forms_that_are_not_ready_or_not_the_users_are_refused(
        self, web, make_ready, other_user, fake_storage
    ):
        from .conftest import create_w9

        raw = make_ready('Raw LLC', vendor='Raw', status=W9Status.NEEDS_REVIEW)
        foreign = create_w9(other_user, fake_storage, status=W9Status.READY, legal_name='F')

        for bad in (raw, foreign):
            response = post_send(web, [bad], emails='a@x.org')
            assert response.status_code == 422
            assert 'W-9s: ' in response.content.decode()
        assert not W9Share.objects.exists()

    def test_an_unconfirmed_account_and_a_paused_one_are_refused(self, web, funded_user, form):
        funded_user.email_confirmed = False
        funded_user.save()
        unconfirmed = post_send(web, [form], emails='a@x.org')
        funded_user.email_confirmed = True
        funded_user.save()
        get_account(funded_user)
        type(get_account(funded_user)).objects.filter(pk=funded_user.pk).update(
            frozen_at=timezone.now()
        )
        paused = post_send(web, [form], emails='a@x.org')

        assert 'Confirm your email address to send W-9s.' in unconfirmed.content.decode()
        assert paused.status_code == 422 and 'Top up your credits' in paused.content.decode()
        assert not W9Share.objects.exists()

    def test_refusals_spend_no_budget_and_the_budget_is_per_email(
        self, web, form, settings, ratelimit_clock, sent_mail, django_capture_on_commit_callbacks
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_SEND_USER': (2, 3600)}

        for _ in range(4):  # refused: nothing is spent
            assert post_send(web, [form], emails='nope').status_code == 422
        with django_capture_on_commit_callbacks(execute=True):
            ok = post_send(web, [form], emails='a@x.org, b@x.org')
        over = post_send(web, [form], emails='c@x.org')

        assert ok.status_code == 200
        assert over.status_code == 429
        assert 'try again in' in over.content.decode() and over['Retry-After']
        assert W9Share.objects.count() == 1 and len(sent_mail) == 2

    def test_a_request_that_does_not_fit_emails_nobody(self, web, form, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_SEND_USER': (2, 3600)}

        response = post_send(web, [form], emails='a@x.org, b@x.org, c@x.org')

        assert response.status_code == 429 and not W9Share.objects.exists()


class TestLists:
    def test_the_list_shows_the_users_shares_only(self, web, funded_user, other_user, form):
        make_share(funded_user, [form], ['a@x.org', 'b@x.org'])
        from .conftest import create_w9

        other_form = create_w9(
            other_user,
            __import__('apps.w9.services.storage', fromlist=['x'])._storage,
            status=W9Status.READY,
            legal_name='Theirs',
        )
        make_share(other_user, [other_form], ['secret@x.org'])

        text = web.get(reverse('w9:shares')).content.decode()

        assert '1 W-9 to a@x.org, b@x.org' in text
        assert 'secret@x.org' not in text and 'Active' in text

    def test_an_empty_list(self, web):
        assert 'Nothing sent yet' in web.get(reverse('w9:shares')).content.decode()

    def test_query_count_does_not_grow_with_the_shares(
        self, web, funded_user, make_ready, django_assert_max_num_queries
    ):
        forms = [make_ready(f'C{i} LLC', vendor=f'C{i}') for i in range(2)]
        for index in range(12):
            make_share(funded_user, forms, [f'p{index}@x.org'])

        with django_assert_max_num_queries(14):
            assert web.get(reverse('w9:shares')).status_code == 200

    def test_the_pager(self, web, funded_user, form):
        for index in range(27):
            make_share(funded_user, [form], [f'p{index}@x.org'])

        assert 'Page 1 of 2' in web.get(reverse('w9:shares')).content.decode()
        assert web.get(reverse('w9:shares'), {'page': 2}).status_code == 200

    def test_login_required(self):
        assert Client().get(reverse('w9:shares')).status_code == 302


class TestPage:
    @pytest.fixture
    def share(self, funded_user, form):
        return make_share(funded_user, [form], ['a@x.org', 'b@x.org'], 'Hello team')

    def test_it_shows_the_link_people_forms_and_downloads(self, web, share, form):
        W9ShareDownload.objects.create(
            share=share, form=form, label='Northwind (Northwind Studio LLC)', email='a@x.org'
        )

        response = web.get(reverse('w9:share', args=[share.pk]))

        text = response.content.decode()
        assert response.status_code == 200
        assert shares.link_url(share) in text
        assert 'a@x.org' in text and 'b@x.org' in text and 'Hello team' in text
        assert 'Northwind Studio LLC' in text and 'EIN ••4417' in text
        assert 'Downloads' in text and 'Northwind (Northwind Studio LLC)' in text
        assert 'Revoke' in text and 'Active' in text
        # Never the visitor's IP.
        W9ShareDownload.objects.update(ip='203.0.113.9')
        assert '203.0.113.9' not in web.get(reverse('w9:share', args=[share.pk])).content.decode()

    def test_a_trashed_form_is_marked(self, web, share, form):
        W9Form.objects.filter(pk=form.pk).update(deleted_at=timezone.now())

        text = web.get(reverse('w9:share', args=[share.pk])).content.decode()

        assert 'In the Trash: not shown to recipients' in text

    def test_another_users_share_is_a_404_for_everything(self, web, other_user, make_ready):
        from apps.w9.services.storage import _storage

        from .conftest import create_w9

        theirs_form = create_w9(other_user, _storage, status=W9Status.READY, legal_name='T')
        theirs = make_share(other_user, [theirs_form], ['t@x.org'])
        person = theirs.recipients.get()

        assert web.get(reverse('w9:share', args=[theirs.pk])).status_code == 404
        assert web.post(reverse('w9:share-revoke', args=[theirs.pk])).status_code == 404
        resend = reverse('w9:share-resend', args=[theirs.pk, person.pk])
        assert web.post(resend).status_code == 404
        assert W9Share.objects.get(pk=theirs.pk).revoked_at is None

    def test_a_recipient_of_another_share_is_a_404_under_my_share(
        self, web, funded_user, form, share
    ):
        other = make_share(funded_user, [form], ['z@x.org'])
        person = other.recipients.get()

        response = web.post(reverse('w9:share-resend', args=[share.pk, person.pk]))

        assert response.status_code == 404

    def test_resend_within_the_cooldown_flashes_the_refusal(self, web, share):
        person = share.recipients.get(email='a@x.org')

        response = web.post(reverse('w9:share-resend', args=[share.pk, person.pk]))

        assert response.status_code == 302
        assert 'was emailed recently' in web.get(response['Location']).content.decode()

    def test_resend_after_the_cooldown(
        self, web, share, django_capture_on_commit_callbacks, sent_mail
    ):
        person = share.recipients.get(email='a@x.org')
        W9ShareRecipient.objects.filter(pk=person.pk).update(
            last_sent_at=timezone.now() - timedelta(minutes=11)
        )

        with django_capture_on_commit_callbacks(execute=True):
            response = web.post(reverse('w9:share-resend', args=[share.pk, person.pk]))

        assert 'Sent the email to a@x.org again.' in web.get(response['Location']).content.decode()
        assert [m['to'] for m in sent_mail] == ['a@x.org']

    def test_resend_over_the_budget_flashes_the_wait(self, web, share, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_SEND_USER': (1, 3600)}
        person = share.recipients.get(email='a@x.org')
        shares.charge_share_emails(share.user, 1)
        W9ShareRecipient.objects.filter(pk=person.pk).update(
            last_sent_at=timezone.now() - timedelta(minutes=11)
        )

        response = web.post(reverse('w9:share-resend', args=[share.pk, person.pk]))

        assert 'try again in' in web.get(response['Location']).content.decode()

    def test_revoke_flashes_and_is_idempotent(self, web, share):
        url = reverse('w9:share-revoke', args=[share.pk])

        first = web.post(url)
        second = web.post(url)

        assert 'Link revoked.' in web.get(first['Location']).content.decode()
        assert second.status_code == 302
        page = web.get(reverse('w9:share', args=[share.pk])).content.decode()
        assert 'Revoked' in page and '/resend/' not in page

    def test_revoking_is_never_rate_limited(
        self, web, funded_user, form, settings, ratelimit_clock
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {
            **settings.RATELIMIT_RULES,
            'W9_SEND_USER': (1, 3600),
            'W9_EDIT_USER': (1, 3600),
        }
        made = [make_share(funded_user, [form], [f'p{i}@x.org']) for i in range(3)]

        statuses = [web.post(reverse('w9:share-revoke', args=[s.pk])).status_code for s in made]

        assert statuses == [302, 302, 302]
        assert W9Share.objects.filter(revoked_at__isnull=False).count() == 3

    def test_an_expired_share_has_no_resend_or_revoke(self, web, share):
        W9Share.objects.filter(pk=share.pk).update(expires_at=timezone.now())

        page = web.get(reverse('w9:share', args=[share.pk])).content.decode()

        assert 'Expired' in page
        assert '/resend/' not in page and '/revoke/' not in page

    def test_an_unconfirmed_owner_is_told_to_confirm_before_resending(
        self, web, funded_user, share
    ):
        funded_user.email_confirmed = False
        funded_user.save()

        page = web.get(reverse('w9:share', args=[share.pk])).content.decode()

        assert 'Confirm your email address to email this link again.' in page
        assert '/resend/' not in page

    def test_login_required(self, share):
        client = Client()
        assert client.get(reverse('w9:share', args=[share.pk])).status_code == 302
        assert client.post(reverse('w9:share-revoke', args=[share.pk])).status_code == 302


class TestButtons:
    def test_the_dashboard_has_the_bulk_button_and_the_header_links(self, web, form):
        text = web.get(reverse('w9:dashboard')).content.decode()

        assert 'Send to accounting' in text
        assert f'hx-get="{reverse("w9:share-new")}"' in text
        assert 'id="w9-share-modal"' in text
        assert reverse('w9:settings') in text and reverse('w9:shares') in text

    def test_the_w9_page_has_the_button_for_a_ready_form_and_lists_its_shares(
        self, web, funded_user, form
    ):
        make_share(funded_user, [form], ['a@x.org'])

        text = web.get(reverse('w9:detail', args=[form.pk])).content.decode()

        assert 'id="w9-send-to-accounting"' in text
        assert f'ids={form.pk}' in text
        assert 'data-form-share=' in text and 'a@x.org' in text
        assert 'id="w9-share-modal"' in text

    def test_a_form_that_is_not_ready_has_no_button(self, web, make_ready):
        raw = make_ready('Raw LLC', vendor='Raw', status=W9Status.NEEDS_REVIEW)

        text = web.get(reverse('w9:detail', args=[raw.pk])).content.decode()

        assert 'id="w9-send-to-accounting"' not in text
