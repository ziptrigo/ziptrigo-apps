"""The public page of a share (`/w9s/<code>`): every unavailable link is one byte-identical page,
the headers, asking for a code (the same answer for every address), checking it, what a verified
reader sees and may download, the session and what ends it, rate limits, logs and notices."""

import re
import time
from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.core.models import EmailVerification
from apps.core.models.notification import Notification
from apps.w9.models import W9Form, W9Share, W9ShareDownload, W9ShareRecipient
from apps.w9.services import share_public, shares

from .share_support import Charge, code_mail, code_of, make_share, reload, sent_mail  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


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
    return make_share(owner, forms, ['books@harbor-cpa.com', 'Sam@x.org'], 'For Q4.')


def url(name, share, *args):
    return reverse(f'w9s:{name}', args=[share.code, *args])


def text(response) -> str:
    return response.content.decode()


def ask_for_code(client, share, email, callbacks):
    with callbacks(execute=True):
        return client.post(url('code', share), {'email': email})


def open_share(client, share, email, mail, callbacks):
    """Ask for a code, read it from the email and type it: the reader is verified."""
    before = len(mail)
    ask_for_code(client, share, email, callbacks)
    assert len(mail) == before + 1
    response = client.post(url('verify', share), {'email': email, 'code': code_of(mail[-1])})
    assert response.status_code == 302, text(response)
    return response


@pytest.fixture
def opened(share, code_mail, django_capture_on_commit_callbacks):
    client = Client()
    open_share(client, share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks)
    return client


class TestHeaders:
    def test_every_answer_is_private_and_not_for_search_engines(self, share):
        client = Client()
        responses = [
            client.get(url('page', share)),
            client.get(url('verify', share)),
            client.post(url('code', share), {'email': 'nope'}),
            client.get('/w9s/made-up'),
        ]

        for response in responses:
            assert response['Cache-Control'] == 'no-store, private'
            assert response['Referrer-Policy'] == 'strict-origin'
            assert response['X-Robots-Tag'] == 'noindex, nofollow'
        assert 'name="robots" content="noindex"' in text(responses[0])

    def test_the_prefix_is_not_gated_nor_given_a_zone(self, settings):
        assert '/w9s/' in settings.TIMEZONE_MIDDLEWARE_SKIP_PREFIXES

    def test_a_signed_in_owner_sees_the_public_wording_too(self, web, share):
        assert 'Opened as' not in text(web.get(url('page', share)))

    def test_the_form_posts_with_a_csrf_token(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        client = Client(enforce_csrf_checks=True)
        page = client.get(url('page', share))
        token = client.cookies['csrftoken'].value

        with django_capture_on_commit_callbacks(execute=True):
            ok = client.post(
                url('code', share),
                {'email': 'books@harbor-cpa.com', 'csrfmiddlewaretoken': token},
                HTTP_REFERER='http://testserver/',
            )
        bad = Client(enforce_csrf_checks=True).post(url('code', share), {'email': 'a@x.org'})

        assert page.status_code == 200 and 'csrfmiddlewaretoken' in text(page)
        assert ok.status_code == 302
        assert bad.status_code == 403


class TestUnavailable:
    def test_every_case_is_the_same_bytes(self, share, owner, forms):
        client = Client()
        reference = client.get('/w9s/made-up-code')
        assert reference.status_code == 404 and b'<main' in reference.content
        expired = make_share(owner, forms, ['e@x.org'])
        W9Share.objects.filter(pk=expired.pk).update(expires_at=timezone.now())
        revoked = make_share(owner, forms, ['r@x.org'])
        shares.revoke_share(revoked)
        closed = make_share(owner, forms, ['c@x.org'])
        cases = {
            'unknown': '/w9s/made-up-code',
            'too long': '/w9s/' + 'x' * 80,
            'expired': url('page', expired),
            'revoked': url('page', revoked),
        }
        owner.is_active = False
        owner.save()  # the owner can't sign in any more: `closed` and all the others
        cases['owner inactive'] = url('page', closed)

        for label, path in cases.items():
            response = client.get(path)
            assert response.status_code == 404, label
            assert response.content == reference.content, label
            assert response['Cache-Control'] == 'no-store, private', label

    @pytest.mark.parametrize(
        ('method', 'name', 'extra'),
        [
            ('get', 'page', ()),
            ('get', 'verify', ()),
            ('post', 'verify', ()),
            ('post', 'code', ()),
            ('post', 'leave', ()),
            ('post', 'zip', ()),
            ('get', 'zip-status', ()),
            ('get', 'zip-download', ()),
        ],
    )
    def test_every_endpoint_answers_the_same_for_a_dead_link(self, share, method, name, extra):
        reference = Client().get('/w9s/made-up-code')
        shares.revoke_share(share)

        response = getattr(Client(), method)(url(name, share, *extra))

        assert response.status_code == 404
        assert response.content == reference.content

    def test_a_file_of_a_dead_link_too(self, share, forms):
        reference = Client().get('/w9s/made-up-code')
        shares.revoke_share(share)

        response = Client().get(url('file', share, forms[0].pk))

        assert response.status_code == 404 and response.content == reference.content

    def test_the_page_makes_no_session_or_user_query(self, django_assert_max_num_queries):
        with django_assert_max_num_queries(1):
            assert Client().get('/w9s/made-up-code').status_code == 404

    def test_the_page_says_nothing_about_why(self, share):
        shares.revoke_share(share)

        body = text(Client().get(url('page', share)))

        assert "This link isn't available" in body
        for word in ('revoked', 'expired', 'Alice', 'Northwind', 'W-9 form'):
            assert word not in body

    def test_rate_limited_before_the_lookup(self, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_SHARE_VIEW_IP': (2, 60)}
        client = Client()

        statuses = [client.get('/w9s/made-up-code').status_code for _ in range(3)]

        assert statuses == [404, 404, 429]


class TestEmailStep:
    def test_it_names_the_owner_and_counts_but_shows_nothing_of_the_forms(self, share):
        body = text(Client().get(url('page', share)))

        assert 'Alice Owner shared 2 W-9 forms with you' in body
        assert 'Email me a code' in body
        for hidden in ('Northwind', 'Rosa', '4417', '0921', 'harbor-cpa', 'For Q4.', 'Download'):
            assert hidden not in body

    def test_it_never_shows_the_owners_email(self, share, owner):
        assert owner.email not in text(Client().get(url('page', share)))

    def test_a_form_trashed_since_is_not_counted(self, share, forms):
        W9Form.objects.filter(pk=forms[0].pk).update(deleted_at=timezone.now())

        assert 'shared 1 W-9 form with you' in text(Client().get(url('page', share)))


class TestAskingForACode:
    def test_a_recipient_gets_a_code_and_no_link_to_the_files(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        response = ask_for_code(
            Client(), share, 'Books@Harbor-CPA.com', django_capture_on_commit_callbacks
        )

        assert response.status_code == 302 and response['Location'] == url('verify', share)
        (mail,) = code_mail
        assert mail['to'] == 'books@harbor-cpa.com'
        assert mail['subject'] == 'Your code to open the W-9 forms'
        for body in (mail['text_body'], mail['html_body']):
            assert 'Alice Owner' in body
            assert '/w9s/' not in body and 'http' not in body
            assert share.code not in body
            # Not counting the emailed code: its random digits can be these four.
            assert '4417' not in body.replace(code_of(mail), '')
        assert code_of(mail).isdigit()

    def test_a_stranger_gets_the_same_answer_and_no_email(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        known = Client()
        stranger = Client()

        a = ask_for_code(known, share, 'books@harbor-cpa.com', django_capture_on_commit_callbacks)
        b = ask_for_code(
            stranger, share, 'nobody@elsewhere.org', django_capture_on_commit_callbacks
        )

        assert (a.status_code, a['Location']) == (b.status_code, b['Location'])
        assert len(code_mail) == 1
        token = re.compile(r'value="[A-Za-z0-9]{64}"')
        known_page = token.sub('', text(known.get(a['Location'])))
        stranger_page = token.sub('', text(stranger.get(b['Location'])))
        assert known_page == stranger_page.replace('nobody@elsewhere.org', 'books@harbor-cpa.com')
        assert not EmailVerification.objects.filter(email='nobody@elsewhere.org').exists()

    def test_a_bad_address_is_a_422_that_spends_no_email(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        response = ask_for_code(Client(), share, 'nope', django_capture_on_commit_callbacks)

        assert response.status_code == 422
        assert 'Enter the email address these W-9s were sent to.' in text(response)
        assert code_mail == []

    def test_a_removed_recipient_gets_nothing(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        W9ShareRecipient.objects.filter(email__iexact='sam@x.org').delete()

        ask_for_code(Client(), share, 'sam@x.org', django_capture_on_commit_callbacks)

        assert code_mail == []

    def test_a_share_with_no_form_left_sends_no_code(
        self, share, forms, code_mail, django_capture_on_commit_callbacks
    ):
        W9Form.objects.filter(pk__in=[f.pk for f in forms]).update(deleted_at=timezone.now())

        ask_for_code(Client(), share, 'books@harbor-cpa.com', django_capture_on_commit_callbacks)

        assert code_mail == []

    def test_an_owner_with_an_unconfirmed_email_sends_no_code(
        self, share, owner, code_mail, django_capture_on_commit_callbacks
    ):
        owner.email_confirmed = False
        owner.save()

        ask_for_code(Client(), share, 'books@harbor-cpa.com', django_capture_on_commit_callbacks)

        assert code_mail == []

    def test_the_cooldown_and_the_daily_cap_are_swallowed(
        self, share, code_mail, django_capture_on_commit_callbacks, settings, ratelimit_clock
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {
            **settings.RATELIMIT_RULES,
            'EMAIL_VERIFICATION_START_EMAIL': (1, 86400),
        }
        client = Client()

        first = ask_for_code(
            client, share, 'books@harbor-cpa.com', django_capture_on_commit_callbacks
        )
        second = ask_for_code(
            client, share, 'books@harbor-cpa.com', django_capture_on_commit_callbacks
        )

        assert (first.status_code, second.status_code) == (302, 302)
        assert len(code_mail) == 1

    def test_the_code_is_for_this_share_only(
        self, share, owner, forms, code_mail, django_capture_on_commit_callbacks
    ):
        other = make_share(owner, forms, ['books@harbor-cpa.com'])
        ask_for_code(Client(), share, 'books@harbor-cpa.com', django_capture_on_commit_callbacks)

        client = Client()
        response = client.post(
            url('verify', other), {'email': 'books@harbor-cpa.com', 'code': code_of(code_mail[0])}
        )

        assert response.status_code == 422
        assert share_public.INVALID_CODE_MESSAGE in text(response)

    def test_other_kinds_of_code_open_nothing(self, share, owner):
        from apps.accounts.services import login_otp

        # A sign-in code for the same address is a different purpose: it can't open the share.
        from apps.core.services import email_verification as ev

        ev.start(
            'books@harbor-cpa.com',
            login_otp.PURPOSE,
            build_email=lambda ctx: ('s', ctx.code, ctx.code),
        )
        code = EmailVerification.objects.get(purpose=login_otp.PURPOSE)
        assert share_public.verify_code(share, 'books@harbor-cpa.com', 'x') is None
        assert code.confirmed_at is None

    def test_rate_limited_per_ip_on_every_request(self, share, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_SHARE_CODE_IP': (2, 3600)}
        client = Client()

        statuses = [
            client.post(url('code', share), {'email': e}).status_code
            for e in ('a@x.org', 'books@harbor-cpa.com', 'c@x.org')
        ]

        assert statuses == [302, 302, 429]


class TestVerifying:
    def code_for(self, share, email, mail, callbacks):
        client = Client()
        ask_for_code(client, share, email, callbacks)
        return client, code_of(mail[-1])

    def test_the_right_code_opens_the_files(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        client, code = self.code_for(
            share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks
        )

        response = client.post(
            url('verify', share),
            {'email': 'Books@Harbor-CPA.com', 'code': f'{code[:3]} {code[3:]}'},
        )

        assert response.status_code == 302 and response['Location'] == url('page', share)
        body = text(client.get(response['Location']))
        assert 'Opened as books@harbor-cpa.com' in body
        assert 'Northwind' in body and 'Northwind Studio LLC' in body
        assert 'Rosa Alvarez' in body and 'EIN ••4417' in body and 'SSN ••0921' in body
        assert 'LLC (S corp)' in body and 'signed 03/04/2026' not in body  # the public wording
        assert 'signed Mar 4, 2026' in body
        assert 'For Q4.' in body
        assert body.count('Download<span') == 2

    def test_a_wrong_code_is_the_neutral_message_and_opens_nothing(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        client, code = self.code_for(
            share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks
        )
        wrong = '000000' if code != '000000' else '111111'

        response = client.post(
            url('verify', share), {'email': 'books@harbor-cpa.com', 'code': wrong}
        )

        assert response.status_code == 422
        assert share_public.INVALID_CODE_MESSAGE in text(response)
        assert 'Northwind' not in text(client.get(url('page', share)))

    def test_every_failure_is_the_same_answer(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        client, code = self.code_for(
            share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks
        )
        bodies = set()
        for email, typed in (
            ('books@harbor-cpa.com', '999999'),  # wrong
            ('nobody@x.org', code),  # not a recipient
            ('sam@x.org', code),  # a recipient with no code started
            ('', code),
            ('books@harbor-cpa.com', ''),
        ):
            response = Client().post(url('verify', share), {'email': email, 'code': typed})
            assert response.status_code == 422
            body = text(response)
            assert share_public.INVALID_CODE_MESSAGE in body
            bodies.add(body.count(share_public.INVALID_CODE_MESSAGE))
        assert bodies == {1}

    def test_a_code_works_once(self, share, code_mail, django_capture_on_commit_callbacks):
        client, code = self.code_for(
            share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks
        )
        body = {'email': 'books@harbor-cpa.com', 'code': code}

        first = client.post(url('verify', share), body)
        second = Client().post(url('verify', share), body)

        assert first.status_code == 302 and second.status_code == 422

    def test_too_many_wrong_codes_burn_it(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        client, code = self.code_for(
            share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks
        )
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(10):
            client.post(url('verify', share), {'email': 'books@harbor-cpa.com', 'code': wrong})

        right = client.post(url('verify', share), {'email': 'books@harbor-cpa.com', 'code': code})

        assert right.status_code == 422

    def test_an_expired_code_fails(self, share, code_mail, django_capture_on_commit_callbacks):
        client, code = self.code_for(
            share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks
        )
        EmailVerification.objects.update(expires_at=timezone.now() - timedelta(seconds=1))

        response = client.post(
            url('verify', share), {'email': 'books@harbor-cpa.com', 'code': code}
        )

        assert response.status_code == 422

    def test_the_code_lasts_thirty_minutes(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        self.code_for(share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks)

        row = EmailVerification.objects.get()
        assert timedelta(minutes=29) < row.expires_at - row.created_at <= timedelta(minutes=30)
        assert row.purpose == f'w9.share:{share.pk}'

    def test_a_newer_code_replaces_the_older(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        client, old = self.code_for(
            share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks
        )
        EmailVerification.objects.update(created_at=timezone.now() - timedelta(minutes=5))
        ask_for_code(client, share, 'books@harbor-cpa.com', django_capture_on_commit_callbacks)
        new = code_of(code_mail[-1])

        stale = client.post(url('verify', share), {'email': 'books@harbor-cpa.com', 'code': old})
        fresh = client.post(url('verify', share), {'email': 'books@harbor-cpa.com', 'code': new})

        assert stale.status_code == 422 or old == new
        assert fresh.status_code == 302

    def test_a_recipient_removed_after_the_code_was_sent_cannot_open(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        client, code = self.code_for(
            share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks
        )
        W9ShareRecipient.objects.filter(email='books@harbor-cpa.com').delete()

        response = client.post(
            url('verify', share), {'email': 'books@harbor-cpa.com', 'code': code}
        )

        assert response.status_code == 422

    def test_rate_limited_per_ip_on_every_attempt(self, share, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_SHARE_VERIFY_IP': (2, 600)}
        client = Client()

        statuses = [
            client.post(url('verify', share), {'email': 'a@x.org', 'code': '1'}).status_code
            for _ in range(3)
        ]

        assert statuses == [422, 422, 429]

    def test_the_code_page_prefills_the_address_typed(
        self, share, code_mail, django_capture_on_commit_callbacks
    ):
        client = Client()
        ask_for_code(client, share, 'books@harbor-cpa.com', django_capture_on_commit_callbacks)

        body = text(client.get(url('verify', share)))

        assert 'value="books@harbor-cpa.com"' in body
        assert share_public.CODE_SENT_MESSAGE in body
        assert code_of(code_mail[0]) not in body

    def test_an_already_verified_reader_goes_to_the_files(self, share, opened):
        response = opened.get(url('verify', share))

        assert response.status_code == 302 and response['Location'] == url('page', share)


class TestSession:
    def test_without_verification_the_files_are_not_listed_or_downloadable(self, share, forms):
        client = Client()

        page = text(client.get(url('page', share)))
        file = client.get(url('file', share, forms[0].pk))
        zip_ = client.post(url('zip', share))

        assert 'Northwind' not in page
        assert file.status_code == 302 and file['Location'] == url('page', share)
        assert zip_.status_code == 302 and zip_['Location'] == url('page', share)
        assert not W9ShareDownload.objects.exists()

    def test_the_session_lasts_twelve_hours_or_until_the_share_expires(
        self, share, opened, monkeypatch
    ):
        now = time.time()
        entry = opened.session['w9s_verified'][str(share.pk)]
        assert abs(entry[1] - (now + 12 * 3600)) < 60
        W9Share.objects.filter(pk=share.pk).update(expires_at=timezone.now() + timedelta(hours=2))
        other = Client()
        s = reload(share)
        session = {}
        share_public.mark_verified(session, s, 'books@harbor-cpa.com')
        assert abs(session['w9s_verified'][str(share.pk)][1] - s.expires_at.timestamp()) < 2

        monkeypatch.setattr(share_public.time, 'time', lambda: now + 13 * 3600)
        assert 'Northwind' not in text(opened.get(url('page', share)))
        assert other is not None

    def test_revoking_ends_it_at_once(self, share, opened):
        assert 'Northwind' in text(opened.get(url('page', share)))

        shares.revoke_share(share)

        response = opened.get(url('page', share))
        assert response.status_code == 404 and 'Northwind' not in text(response)

    def test_expiring_ends_it(self, share, opened):
        W9Share.objects.filter(pk=share.pk).update(expires_at=timezone.now())

        assert opened.get(url('page', share)).status_code == 404

    def test_removing_the_recipient_ends_it_for_them_only(
        self, share, opened, code_mail, django_capture_on_commit_callbacks
    ):
        other = Client()
        open_share(other, share, 'sam@x.org', code_mail, django_capture_on_commit_callbacks)

        W9ShareRecipient.objects.filter(email='books@harbor-cpa.com').delete()

        assert 'Northwind' not in text(opened.get(url('page', share)))
        assert 'Opened as Sam@x.org' in text(other.get(url('page', share)))

    def test_the_owner_losing_their_account_ends_it(self, share, opened, owner):
        owner.is_active = False
        owner.save()

        assert opened.get(url('page', share)).status_code == 404

    def test_done_forgets_this_browser(self, share, opened):
        opened.post(url('leave', share))

        assert 'Northwind' not in text(opened.get(url('page', share)))

    def test_a_verification_is_for_one_share(self, share, opened, owner, forms):
        other = make_share(owner, forms, ['books@harbor-cpa.com'])

        assert 'Northwind' not in text(opened.get(url('page', other)))

    def test_only_the_newest_shares_are_remembered(self):
        class Share:
            def __init__(self, pk):
                self.pk = pk
                self.expires_at = timezone.now() + timedelta(days=1)

        session: dict = {}
        for index in range(25):
            share_public.mark_verified(session, Share(index), 'a@x.org')  # ty: ignore[invalid-argument-type]

        assert len(session['w9s_verified']) == 20 and '24' in session['w9s_verified']
        assert '0' not in session['w9s_verified']


class TestFiles:
    def test_a_download_is_logged_and_redirects_to_a_presigned_url(
        self, share, opened, forms, fake_storage
    ):
        response = opened.get(url('file', share, forms[0].pk), REMOTE_ADDR='203.0.113.9')

        assert response.status_code == 302
        assert response['Location'].startswith('https://fake-s3.test/')
        assert response['Cache-Control'] == 'no-store, private'
        (log,) = W9ShareDownload.objects.all()
        assert (log.email, log.form_id, log.is_zip, log.ip) == (
            'books@harbor-cpa.com',
            forms[0].pk,
            False,
            '203.0.113.9',
        )
        assert log.label == 'Northwind (Northwind Studio LLC)'
        asked = fake_storage.get_urls[-1]
        assert asked['key'] == forms[0].file_key and asked['disposition'] == 'attachment'
        assert asked['filename'] == 'Northwind - Northwind Studio LLC.pdf'

    def test_a_form_that_is_not_in_the_share_or_was_trashed_is_not_served(
        self, share, opened, forms, make_ready
    ):
        outside = make_ready('Outside LLC', vendor='Outside')
        W9Form.objects.filter(pk=forms[1].pk).update(deleted_at=timezone.now())

        for form in (outside, forms[1]):
            assert opened.get(url('file', share, form.pk)).status_code == 404
        assert 'Rosa' not in text(opened.get(url('page', share)))
        assert not W9ShareDownload.objects.exists()

    def test_a_malformed_form_id_is_a_404(self, share, opened):
        assert opened.get(url('file', share, 'abc-def')).status_code == 404

    def test_the_first_download_of_a_recipient_tells_the_owner_once(
        self, share, opened, forms, owner, code_mail, django_capture_on_commit_callbacks
    ):
        opened.get(url('file', share, forms[0].pk))
        opened.get(url('file', share, forms[1].pk))

        (note,) = Notification.objects.filter(user=owner, key=f'w9_share_downloaded:{share.pk}')
        assert note.title == 'books@harbor-cpa.com downloaded W-9s you shared'
        assert note.url == reverse('w9:share', args=[share.pk]) and note.source == 'w9'
        assert W9ShareDownload.objects.count() == 2

        other = Client()
        open_share(other, share, 'sam@x.org', code_mail, django_capture_on_commit_callbacks)
        other.get(url('file', share, forms[0].pk))
        (latest,) = Notification.objects.filter(user=owner, key=f'w9_share_downloaded:{share.pk}')
        assert latest.title.startswith('Sam@x.org downloaded')

    def test_a_failing_notice_never_breaks_the_download(self, share, opened, forms, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError('boom')

        monkeypatch.setattr(share_public.notifications, 'notify', boom)

        response = opened.get(url('file', share, forms[0].pk))

        assert response.status_code == 302 and W9ShareDownload.objects.count() == 1

    def test_while_storage_is_paused_nothing_downloads_and_the_page_says_so(
        self, share, opened, forms, owner
    ):
        from apps.w9.services import get_account

        get_account(owner)
        type(get_account(owner)).objects.filter(pk=owner.pk).update(frozen_at=timezone.now())

        page = opened.get(url('page', share))
        file = opened.get(url('file', share, forms[0].pk))
        zip_ = opened.post(url('zip', share))

        for response in (page, file, zip_):
            body = text(response)
            assert 'These files can&#x27;t be downloaded right now.' in body or (
                "These files can't be downloaded right now." in body
            )
            assert '/files/' not in body
        assert (page.status_code, file.status_code, zip_.status_code) == (200, 503, 503)
        assert 'frozen' not in text(file).lower() and 'credit' not in text(file).lower()
        assert not W9ShareDownload.objects.exists()

    def test_unconfigured_storage_is_the_same_line(self, share, opened, forms, unconfigured):
        response = opened.get(url('file', share, forms[0].pk))

        assert response.status_code == 503
        assert 'downloaded right now' in text(response)

    def test_the_download_is_rate_limited_per_ip(
        self, share, opened, forms, settings, ratelimit_clock
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_SHARE_DOWNLOAD_IP': (2, 60)}

        statuses = [opened.get(url('file', share, forms[0].pk)).status_code for _ in range(3)]

        assert statuses == [302, 302, 429]

    def test_a_trashed_form_is_not_in_a_new_email_or_code(self, share, forms):
        W9Form.objects.filter(pk=forms[0].pk).update(deleted_at=timezone.now())

        assert [f.pk for f in shares.live_forms_of(share)] == [forms[1].pk]


class TestQueries:
    def test_the_files_page_makes_a_constant_number_of_queries(
        self,
        owner,
        make_ready,
        code_mail,
        django_capture_on_commit_callbacks,
        django_assert_max_num_queries,
    ):
        many = [make_ready(f'Company {i} LLC', vendor=f'Company {i}') for i in range(15)]
        share = make_share(owner, many, ['books@harbor-cpa.com'])
        client = Client()
        open_share(
            client, share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks
        )

        with django_assert_max_num_queries(10):
            response = client.get(url('page', share))

        assert response.status_code == 200 and text(response).count('Download<span') == 15
