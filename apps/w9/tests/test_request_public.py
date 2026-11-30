"""The page a vendor opens to send a W-9 (`/w9r/<code>`): every unavailable case is one identical
page, the headers, the budgets, the upload flow against the fake storage, the one-file rule, the
owner's daily cap, the reading charged to the owner, the notice and the CSRF check."""

import json
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.billing.services import get_balance
from apps.core.models import Notification
from apps.w9.models import FormSource, W9Account, W9Form, W9Request, W9Settings, W9Status
from apps.w9.services import get_account
from apps.w9.services import vendor_requests as vr

from . import samples
from .fakes import b64_sha256
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def make_request(user, name='Northwind Studio', **kwargs) -> W9Request:
    return vr.create_request(user, vendor_name=name, **kwargs)


def page_url(req) -> str:
    return f'/w9r/{req.code}'


def post_json(client, url, body):
    return client.post(url, json.dumps(body), content_type='application/json')


def start(client, req, data=None, **overrides):
    data = samples.pdf_bytes() if data is None else data
    body = {
        'name': 'w9.pdf',
        'size': len(data),
        'content_type': 'application/pdf',
        'checksum_sha256': b64_sha256(data),
        **overrides,
    }
    return post_json(client, f'{page_url(req)}/upload/start', body)


def complete(client, req, upload_id):
    return post_json(client, f'{page_url(req)}/upload/complete', {'upload_id': upload_id})


def send_w9(client, req, fake_storage, data=None, **overrides):
    """The whole upload: start, PUT (seed the bucket), complete. Returns the complete response."""
    data = samples.pdf_bytes() if data is None else data
    started = start(client, req, data, **overrides)
    assert started.status_code == 201, started.content
    upload_id = started.json()['upload_id']
    fake_storage.seed(W9Form.objects.get(pk=upload_id).file_key, data)
    return complete(client, req, upload_id)


@pytest.fixture
def anon():
    return Client()


@pytest.fixture
def reading(reader, settings):
    """Reading on (the AI configured, the fake reader installed)."""
    settings.OPENAI_API_KEY = 'sk-test'
    settings.OPENAI_W9_MODEL = 'a-model'
    return reader


@pytest.fixture
def req(funded_user):
    return make_request(funded_user, message='Please send your W-9 so we can pay you.')


def assert_private(response):
    assert response['Cache-Control'] == 'no-store, private'
    assert response['Referrer-Policy'] == 'strict-origin'
    assert response['X-Robots-Tag'] == 'noindex, nofollow'


class TestThePage:
    def test_it_asks_for_the_w9_and_nothing_else_about_the_owner(self, anon, req, funded_user):
        response = anon.get(page_url(req))

        content = response.content.decode()
        assert response.status_code == 200
        assert_private(response)
        assert 'Test User asked you for a W-9 for Northwind Studio' in content
        assert 'Please send your W-9 so we can pay you.' in content
        assert 'https://www.irs.gov/pub/irs-pdf/fw9.pdf' in content
        assert 'noindex' in content
        assert funded_user.email not in content
        assert f'/w9r/{req.code}/upload/start' in content
        assert 'csrftoken' in response.cookies  # the upload endpoints are CSRF protected

    def test_a_trailing_slash_works_too(self, anon, req):
        assert anon.get(page_url(req) + '/').status_code == 200

    def test_the_message_and_names_are_escaped(self, anon, funded_user):
        funded_user.name = 'Evil <b>Owner</b>'
        funded_user.save()
        found = make_request(funded_user, 'Vendor <i>x</i>', message='<script>alert(1)</script>')

        content = anon.get(page_url(found)).content.decode()

        assert '<script>alert(1)</script>' not in content
        assert '&lt;script&gt;alert(1)&lt;/script&gt;' in content
        assert (
            'Evil &lt;b&gt;Owner&lt;/b&gt;' in content and 'Vendor &lt;i&gt;x&lt;/i&gt;' in content
        )

    def test_a_fulfilled_request_says_thank_you_and_offers_no_upload(self, anon, req):
        W9Request.objects.filter(pk=req.pk).update(fulfilled_at=timezone.now())

        content = anon.get(page_url(req)).content.decode()

        assert 'data-request-thanks' in content
        assert 'Test User has your W-9.' in content
        assert 'upload-root' not in content and 'request-upload-root' not in content

    def test_a_post_is_refused(self, anon, req):
        assert anon.post(page_url(req)).status_code == 405

    def test_it_never_needs_a_login_or_a_terms_acceptance(self, anon, req):
        # Not redirected to the sign-in page.
        assert anon.get(page_url(req)).status_code == 200


class TestEveryUnavailableCaseIsTheSamePage:
    def reasons(self, funded_user, req):
        """Make `req` unusable in each way (and undo it), yielding the reason."""
        now = timezone.now()
        yield 'unknown', 'no-such-code'
        yield 'too long', 'x' * 80
        W9Request.objects.filter(pk=req.pk).update(revoked_at=now)
        yield 'revoked', req.code
        W9Request.objects.filter(pk=req.pk).update(revoked_at=None, expires_at=now)
        yield 'expired', req.code
        W9Request.objects.filter(pk=req.pk).update(expires_at=now + timedelta(days=3))
        funded_user.email_confirmed = False
        funded_user.save()
        yield 'unconfirmed owner', req.code
        funded_user.email_confirmed = True
        funded_user.is_active = False
        funded_user.save()
        yield 'inactive owner', req.code
        funded_user.is_active = True
        funded_user.save()
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=now)
        yield 'paused storage', req.code

    def test_byte_for_byte_the_same_404(self, anon, req, funded_user):
        get_account(funded_user)
        bodies = {}
        for reason, code in self.reasons(funded_user, req):
            response = anon.get(f'/w9r/{code}')
            bodies[reason] = response.content
            assert response.status_code == 404, reason
            assert_private(response)

        assert len(set(bodies.values())) == 1, sorted(bodies)
        content = next(iter(bodies.values())).decode()
        assert "This link isn't available" in content and 'noindex' in content
        # Standalone: nothing of the site's layout, so a made-up code costs no session query.
        assert 'csrfmiddlewaretoken' not in content

    def test_unconfigured_storage(self, anon, req, unconfigured):
        assert anon.get(page_url(req)).status_code == 404

    def test_a_made_up_code_makes_one_query(self, anon, django_assert_num_queries):
        with django_assert_num_queries(1):
            anon.get('/w9r/made-up-code')

    def test_the_endpoints_say_not_available_too(self, anon, req):
        W9Request.objects.filter(pk=req.pk).update(revoked_at=timezone.now())

        started = start(anon, req)

        assert started.status_code == 404
        assert started.json() == {'error': 'This link is not available.'}
        assert_private(started)


class TestRateLimits:
    def test_the_view_rule_is_charged_before_the_lookup(self, anon, req, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_VIEW_IP': (2, 60)}

        statuses = [anon.get('/w9r/made-up').status_code for _ in range(2)]
        blocked = anon.get(page_url(req))

        assert statuses == [404, 404]
        assert blocked.status_code == 429
        assert_private(blocked)

    def test_the_endpoints_share_it_and_answer_json(self, anon, req, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_VIEW_IP': (1, 60)}

        first = start(anon, req)
        second = start(anon, req)

        assert first.status_code == 201
        assert second.status_code == 429 and second['Retry-After']
        assert second.json()

    def test_the_upload_rule_counts_starts_after_the_file_passed_its_checks(
        self, anon, req, settings, ratelimit_clock
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_UPLOAD_IP': (2, 3600)}

        # Refused files (a bad type, an empty one, a bad checksum) spend none of it.
        for overrides in (
            {'size': 0},
            {'content_type': 'text/html', 'name': 'x.html'},
            {'checksum_sha256': 'junk'},
        ):
            assert start(anon, req, **overrides).status_code == 422
        statuses = [start(anon, req).status_code for _ in range(3)]

        assert statuses == [201, 201, 429]


class TestStarting:
    def test_it_registers_the_owners_w9_under_the_vendor(self, anon, req, funded_user):
        response = start(anon, req)

        assert response.status_code == 201
        body = response.json()
        form = W9Form.objects.get(pk=body['upload_id'])
        req.refresh_from_db()
        assert form.user_id == funded_user.pk and form.uploaded is False
        assert form.vendor_id == req.vendor_id
        assert form.source == FormSource.REQUEST
        assert req.form_id == form.pk and req.fulfilled_at is None
        assert body['url'].startswith('https://fake-s3.test/')
        assert body['headers'] == {'x-amz-checksum-sha256': form.upload_checksum_sha256}
        assert body['expires_in'] > 0

    def test_it_takes_a_daily_slot_but_not_an_email_one(self, anon, req, funded_user):
        start(anon, req)

        account = get_account(funded_user)
        assert (account.intake_count, account.email_intake_count) == (1, 0)

    @pytest.mark.parametrize(
        ('overrides', 'message'),
        [
            ({'size': 0}, 'empty'),
            ({'size': 15 * 1024**2 + 1}, 'too large'),
            ({'content_type': 'text/html', 'name': 'x.html'}, 'not supported'),
            ({'checksum_sha256': 'junk'}, 'base64'),
            ({'size': 'big'}, 'whole number of bytes'),
            ({'size': -5}, 'whole number of bytes'),
            ({'name': '  '}, 'needs a name'),
        ],
    )
    def test_a_refused_file_is_a_422_and_takes_nothing(
        self, anon, req, funded_user, overrides, message
    ):
        response = start(anon, req, **overrides)

        assert response.status_code == 422
        assert message in response.json()['error']
        assert not W9Form.objects.exists()
        assert get_account(funded_user).intake_count == 0

    def test_not_json_is_a_422_not_a_500(self, anon, req):
        response = anon.post(
            f'{page_url(req)}/upload/start', 'nope', content_type='application/json'
        )

        assert response.status_code == 422

    def test_the_owners_daily_cap_refuses_without_saying_why(self, anon, req, funded_user):
        config = W9Settings.load()
        config.max_files_per_user_per_day = 1
        config.save()
        get_account(funded_user)
        from apps.w9.services.accounts import take_intake_slot

        take_intake_slot(funded_user, 1)

        response = start(anon, req)

        assert response.status_code == 422
        assert response.json() == {'error': vr.CANT_ACCEPT_NOW_MESSAGE}
        assert 'day' not in response.json()['error'] and not W9Form.objects.exists()

    def test_the_email_subcap_does_not_apply(self, anon, req, funded_user):
        config = W9Settings.load()
        config.max_email_files_per_day = 1
        config.save()
        from apps.w9.services.accounts import take_intake_slot

        take_intake_slot(funded_user, 50, email_limit=1)  # email is used up

        assert start(anon, req).status_code == 201

    def test_a_second_start_replaces_the_unfinished_first_and_detaches_it(
        self, anon, req, fake_storage
    ):
        """The replaced upload keeps its row and its object (the hourly cleanup removes them):
        its presigned PUT may still land. See `test_review_372.TestReplacedUpload`."""
        first = start(anon, req).json()['upload_id']
        key = W9Form.objects.get(pk=first).file_key
        fake_storage.seed(key, samples.pdf_bytes())

        second = start(anon, req).json()['upload_id']

        assert first != second
        assert W9Form.objects.get(pk=first).uploaded is False
        assert key in fake_storage.objects
        req.refresh_from_db()
        assert req.form_id == W9Form.objects.get(pk=second).pk
        assert W9Form.objects.count() == 2

    def test_a_fulfilled_request_takes_no_second_file(self, anon, req, fake_storage):
        assert send_w9(anon, req, fake_storage).status_code == 200

        response = start(anon, req)

        assert response.status_code == 422
        assert response.json() == {'error': vr.ALREADY_FULFILLED_MESSAGE}
        assert W9Form.objects.count() == 1

    def test_storage_off_is_the_not_available_answer(self, anon, req, unconfigured):
        assert start(anon, req).status_code == 404

    def test_a_get_is_refused(self, anon, req):
        assert anon.get(f'{page_url(req)}/upload/start').status_code == 405
        assert anon.get(f'{page_url(req)}/upload/complete').status_code == 405


class TestCompleting:
    def test_end_to_end(
        self, anon, req, funded_user, fake_storage, django_capture_on_commit_callbacks
    ):
        data = samples.pdf_bytes()

        with django_capture_on_commit_callbacks(execute=True):
            response = send_w9(anon, req, fake_storage, data)

        assert response.status_code == 200 and response.json() == {'ok': True}
        req.refresh_from_db()
        form = W9Form.objects.get()
        assert req.fulfilled_at is not None and req.form_id == form.pk and req.state == 'fulfilled'
        assert form.uploaded and form.source == FormSource.REQUEST
        # Reading is off in these tests: the owner fills it in. Nothing was charged.
        assert form.status == W9Status.NEEDS_REVIEW
        assert get_account(funded_user).stored_bytes == len(data)
        assert get_balance(funded_user) == 100
        assert 'data-request-thanks' in anon.get(page_url(req)).content.decode()

    def test_it_is_read_automatically_and_charged_to_the_owner(
        self, anon, req, funded_user, fake_storage, reading, django_capture_on_commit_callbacks
    ):
        reader = reading
        with django_capture_on_commit_callbacks(execute=True):
            send_w9(
                anon,
                req,
                fake_storage,
                samples.jpeg_bytes(),
                name='w9.jpg',
                content_type='image/jpeg',
            )

        form = W9Form.objects.get()
        # The reading ran (inline in tests) and cost the owner the usual price.
        assert len(reader.calls) == 1
        assert form.legal_name == 'Northwind Studio LLC'
        assert form.vendor_id == req.vendor_id
        assert get_balance(funded_user) == 100 - W9Settings.load().price_per_file

    def test_with_no_credits_it_waits_for_them(
        self, anon, req, fake_storage, reading, django_capture_on_commit_callbacks
    ):
        reader = reading
        from apps.billing.services import spend_credits

        # `req`'s owner is `funded_user`: spend their whole balance.
        owner = req.user
        spend_credits(owner, get_balance(owner), description='x', source='test')

        with django_capture_on_commit_callbacks(execute=True):
            assert send_w9(anon, req, fake_storage).status_code == 200

        assert W9Form.objects.get().status == W9Status.WAITING_FOR_CREDITS
        assert reader.calls == []

    def test_the_owner_gets_one_notice(self, anon, req, funded_user, fake_storage):
        send_w9(anon, req, fake_storage)

        notice = Notification.objects.get(user=funded_user, source='w9')
        form = W9Form.objects.get()
        assert notice.title == 'Northwind Studio sent a W-9'
        assert notice.url == f'/w9/{form.pk}/'
        assert notice.key == f'w9_request_fulfilled:{req.pk}'

    def test_no_notice_for_an_owner_who_cannot_sign_in(self, req, funded_user):
        funded_user.is_active = False
        funded_user.save()
        form = W9Form.objects.create(user=funded_user, uploaded=True)

        vr._notify_fulfilled(W9Request.objects.select_related('user').get(pk=req.pk), form)

        assert not Notification.objects.exists()

    def test_completing_twice_is_fine(self, anon, req, fake_storage):
        upload_id = start(anon, req).json()['upload_id']
        fake_storage.seed(W9Form.objects.get(pk=upload_id).file_key, samples.pdf_bytes())

        first = complete(anon, req, upload_id)
        again = complete(anon, req, upload_id)

        assert first.status_code == again.status_code == 200
        assert Notification.objects.count() == 1

    def test_an_object_that_did_not_arrive_is_a_422_and_the_request_stays_open(self, anon, req):
        upload_id = start(anon, req).json()['upload_id']

        response = complete(anon, req, upload_id)

        assert response.status_code == 422
        req.refresh_from_db()
        assert req.fulfilled_at is None and req.is_open

    def test_a_wrong_file_is_deleted(self, anon, req, fake_storage):
        data = samples.pdf_bytes()
        upload_id = start(anon, req, data).json()['upload_id']
        key = W9Form.objects.get(pk=upload_id).file_key
        fake_storage.seed(key, b'<html>not a pdf, same length'.ljust(len(data), b'.'))

        response = complete(anon, req, upload_id)

        assert response.status_code == 422
        assert not W9Form.objects.exists()
        req.refresh_from_db()
        assert req.fulfilled_at is None and req.form_id is None

    @pytest.mark.parametrize('bad', ['', 'nope', None, 12, '00000000-0000-0000-0000-000000000000'])
    def test_an_id_that_is_not_the_requests_is_a_422(self, anon, req, bad):
        start(anon, req)

        response = complete(anon, req, bad)

        assert response.status_code == 422
        assert response.json() == {'error': vr.REPLACED_MESSAGE}

    def test_another_requests_upload_cannot_be_completed_through_this_one(
        self, anon, req, funded_user, fake_storage
    ):
        other = make_request(funded_user, 'Other Vendor')
        theirs = start(anon, other).json()['upload_id']
        fake_storage.seed(W9Form.objects.get(pk=theirs).file_key, samples.pdf_bytes())
        start(anon, req)

        response = complete(anon, req, theirs)

        assert response.status_code == 422
        other.refresh_from_db()
        assert other.fulfilled_at is None and W9Form.objects.get(pk=theirs).uploaded is False

    def test_a_forms_that_is_not_a_requests_cannot_be_completed(self, anon, req, make_w9):
        stray = make_w9(uploaded=False)

        assert complete(anon, req, str(stray.pk)).status_code == 422
        stray.refresh_from_db()
        assert stray.uploaded is False

    def test_a_replaced_upload_cannot_complete(self, anon, req, fake_storage):
        first = start(anon, req).json()['upload_id']
        fake_storage.seed(W9Form.objects.get(pk=first).file_key, samples.pdf_bytes())
        second = start(anon, req).json()['upload_id']
        fake_storage.seed(W9Form.objects.get(pk=second).file_key, samples.pdf_bytes())

        late = complete(anon, req, first)
        winner = complete(anon, req, second)

        assert late.status_code == 422 and late.json() == {'error': vr.REPLACED_MESSAGE}
        assert winner.status_code == 200
        assert W9Form.objects.get(uploaded=True).pk.hex == second.replace('-', '')
        assert W9Form.objects.get(pk=first).uploaded is False  # left for the cleanup

    def test_a_request_revoked_meanwhile_refuses_and_deletes_the_upload(
        self, anon, req, fake_storage
    ):
        upload_id = start(anon, req).json()['upload_id']
        key = W9Form.objects.get(pk=upload_id).file_key
        fake_storage.seed(key, samples.pdf_bytes())
        vr.revoke_request(req)

        response = complete(anon, req, upload_id)

        assert response.status_code == 422
        assert response.json() == {'error': vr.NOT_ACCEPTING_MESSAGE}
        assert not W9Form.objects.exists()
        req.refresh_from_db()
        assert req.fulfilled_at is None

    def test_a_request_expired_meanwhile_refuses(self, anon, req, fake_storage):
        upload_id = start(anon, req).json()['upload_id']
        fake_storage.seed(W9Form.objects.get(pk=upload_id).file_key, samples.pdf_bytes())
        W9Request.objects.filter(pk=req.pk).update(expires_at=timezone.now())

        assert complete(anon, req, upload_id).status_code == 422
        assert not W9Form.objects.exists()

    def test_the_race_to_fulfil_is_decided_by_the_locked_conditional_write(
        self, anon, req, fake_storage, monkeypatch
    ):
        """Another upload fulfilled the request between this one's checks and its write."""
        upload_id = start(anon, req).json()['upload_id']
        fake_storage.seed(W9Form.objects.get(pk=upload_id).file_key, samples.pdf_bytes())
        real = vr.uploads.verify_upload

        def verify_then_lose_the_race(form):
            verified = real(form)
            W9Request.objects.filter(pk=req.pk).update(fulfilled_at=timezone.now())
            return verified

        monkeypatch.setattr(vr.uploads, 'verify_upload', verify_then_lose_the_race)

        response = complete(anon, req, upload_id)

        assert response.status_code == 422
        assert response.json() == {'error': vr.ALREADY_FULFILLED_MESSAGE}
        assert not W9Form.objects.exists()

    def test_two_completions_of_the_same_upload_racing_leave_one_w9_and_keep_its_object(
        self, anon, req, fake_storage, funded_user, monkeypatch
    ):
        upload_id = start(anon, req).json()['upload_id']
        data = samples.pdf_bytes()
        key = W9Form.objects.get(pk=upload_id).file_key
        fake_storage.seed(key, data)
        real = vr.uploads.verify_upload
        raced = []

        def verify_while_another_completion_wins(form):
            verified = real(form)
            if not raced:
                raced.append(1)
                # The other tab's completion runs to the end between our check and our write.
                vr.complete_request_upload(
                    W9Request.objects.select_related('user', 'vendor').get(pk=req.pk), upload_id
                )
            return verified

        monkeypatch.setattr(vr.uploads, 'verify_upload', verify_while_another_completion_wins)

        response = complete(anon, req, upload_id)

        assert response.status_code == 200 and response.json() == {'ok': True}
        assert key in fake_storage.objects  # the winner's object was not deleted
        form = W9Form.objects.get()
        assert form.uploaded and get_account(funded_user).stored_bytes == len(data)
        assert Notification.objects.count() == 1

    def test_a_dead_link_answers_the_complete_like_an_unknown_one_unless_it_names_the_upload(
        self, anon, req
    ):
        vr.revoke_request(req)

        dead = complete(anon, req, 'whatever')
        unknown = post_json(anon, '/w9r/made-up/upload/complete', {'upload_id': 'whatever'})

        assert dead.status_code == unknown.status_code == 404
        assert dead.content == unknown.content

    def test_the_complete_for_an_unknown_code_is_not_available(self, anon):
        response = post_json(anon, '/w9r/made-up/upload/complete', {'upload_id': 'x'})

        assert response.status_code == 404
        assert response.json() == {'error': 'This link is not available.'}

    def test_a_deleted_w9_leaves_the_request_fulfilled(self, anon, req, fake_storage):
        send_w9(anon, req, fake_storage)

        W9Form.objects.all().delete()

        req.refresh_from_db()
        assert req.form_id is None and req.state == 'fulfilled'


class TestCsrf:
    def test_the_upload_endpoints_need_the_token(self, req):
        strict = Client(enforce_csrf_checks=True)

        started = start(strict, req)
        completed = complete(strict, req, 'x')

        assert started.status_code == 403 and completed.status_code == 403

    def test_the_page_hands_out_the_cookie_that_makes_them_work(self, req):
        strict = Client(enforce_csrf_checks=True)
        strict.get(page_url(req))
        token = strict.cookies['csrftoken'].value

        response = strict.post(
            f'{page_url(req)}/upload/start',
            json.dumps(
                {
                    'name': 'w9.pdf',
                    'size': len(samples.pdf_bytes()),
                    'content_type': 'application/pdf',
                    'checksum_sha256': b64_sha256(samples.pdf_bytes()),
                }
            ),
            content_type='application/json',
            headers={'X-CSRFToken': token},
        )

        assert response.status_code == 201


class TestRequestsOfOtherUsers:
    def test_a_vendor_without_a_vendor_row_still_works(self, anon, funded_user, fake_storage):
        found = W9Request.objects.create(
            user=funded_user,
            vendor_name='No Row',
            expires_at=timezone.now() + timedelta(days=3),
        )

        assert send_w9(anon, found, fake_storage).status_code == 200
        assert W9Form.objects.get().vendor_id is None

    def test_the_vendor_is_not_confirmed_by_a_vendors_upload(self, anon, funded_user, fake_storage):
        vendor = make_vendor(funded_user, 'ACME')
        found = vr.create_request(funded_user, vendor_name='ACME', vendor_id=vendor.pk)
        # `create_request` vetted it (the owner asked); the upload itself never changes that.
        before = vendor.__class__.objects.get(pk=vendor.pk).vetted_at

        send_w9(anon, found, fake_storage)

        assert vendor.__class__.objects.get(pk=vendor.pk).vetted_at == before
