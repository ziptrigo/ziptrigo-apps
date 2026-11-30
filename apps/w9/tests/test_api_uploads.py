"""The upload endpoints of the API (`/api/w9/uploads`): start, PUT, complete."""

import pytest
from django.utils import timezone

from apps.receipts.tests.factories import create_vendor

from ..models import FormSource, W9Account, W9Form, W9Settings, W9Status
from . import samples
from .api_support import auth, get, limit_rule, other_auth, post  # noqa: F401
from .fakes import b64_sha256

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def body(data: bytes | None = None, **overrides) -> dict:
    data = samples.pdf_bytes() if data is None else data
    payload = {
        'filename': 'w9.pdf',
        'size': len(data),
        'content_type': 'application/pdf',
        'checksum_sha256': b64_sha256(data),
    }
    payload.update(overrides)
    return payload


def start(client, auth, data=None, **overrides):
    return post(client, '/uploads', auth, body(data, **overrides))


class TestStart:
    def test_answers_a_ticket_and_creates_a_pending_w9_with_source_api(
        self, client, auth, fake_storage
    ):
        data = samples.pdf_bytes()

        response = start(client, auth, data)

        assert response.status_code == 201
        ticket = response.json()
        assert set(ticket) == {'form_id', 'url', 'headers', 'expires_in'}
        assert ticket['headers'] == {'x-amz-checksum-sha256': b64_sha256(data)}
        assert ticket['expires_in'] > 0
        form = W9Form.objects.get(pk=ticket['form_id'])
        assert form.uploaded is False and form.source == FormSource.API
        assert fake_storage.put_urls[0]['content_length'] == len(data)
        # Nothing of it is visible until it completes.
        assert get(client, f'/forms/{form.pk}', auth).status_code == 404

    def test_files_it_under_a_vendor_of_the_callers(self, client, auth, funded_user):
        vendor = create_vendor(funded_user, 'Northwind')

        ticket = start(client, auth, vendor_id=vendor.pk).json()

        assert W9Form.objects.get(pk=ticket['form_id']).vendor_id == vendor.pk

    def test_another_users_vendor_is_a_400(self, client, auth, other_user):
        theirs = create_vendor(other_user, 'Theirs')

        response = start(client, auth, vendor_id=theirs.pk)

        assert response.status_code == 400
        assert response.json() == {'detail': 'vendor_id: Unknown vendor.'}
        assert W9Form.objects.count() == 0

    @pytest.mark.parametrize(
        ('overrides', 'text'),
        [
            ({'filename': '  '}, 'The file needs a name.'),
            ({'size': 0}, 'The file is empty.'),
            ({'size': 10**9}, 'The file is too large'),
            (
                {'content_type': 'application/zip', 'filename': 'x.zip'},
                'This file type is not supported',
            ),
            (
                {'checksum_sha256': 'nonsense'},
                'The file checksum must be a base64-encoded SHA-256.',
            ),
        ],
    )
    def test_refusals_are_400s_that_create_nothing(self, client, auth, overrides, text):
        response = start(client, auth, **overrides)

        assert response.status_code == 400
        assert text in response.json()['detail']
        assert W9Form.objects.count() == 0

    def test_unknown_keys_are_a_422(self, client, auth):
        assert start(client, auth, status='ready').status_code == 422

    def test_a_frozen_account_is_a_402(self, client, auth, funded_user, fake_storage, monkeypatch):
        W9Account.objects.update_or_create(user=funded_user, defaults={'frozen_at': timezone.now()})
        frozen = start(client, auth)
        assert frozen.status_code == 402 and 'paused' in frozen.json()['detail']
        assert W9Form.objects.count() == 0

    def test_storage_not_set_up_is_a_503(self, client, auth, unconfigured):
        response = start(client, auth)

        assert response.status_code == 503
        assert response.json() == {'detail': "W-9 uploads aren't set up on this site yet."}

    def test_the_daily_cap_is_a_400(self, client, auth):
        config = W9Settings.load()
        config.max_files_per_user_per_day = 1
        config.save()

        assert start(client, auth).status_code == 201
        response = start(client, auth)

        assert response.status_code == 400
        assert response.json() == {'detail': 'You can add up to 1 W-9s per day.'}

    def test_a_refused_request_spends_none_of_the_budget(
        self, client, auth, settings, funded_user, other_user
    ):
        limit_rule(settings, 'W9_UPLOAD_USER', 1)
        theirs = create_vendor(other_user, 'Theirs')

        assert start(client, auth, checksum_sha256='x').status_code == 400
        assert start(client, auth, vendor_id=theirs.pk).status_code == 400
        assert start(client, auth, size=0).status_code == 400
        assert start(client, auth).status_code == 201
        limited = start(client, auth)

        assert limited.status_code == 429 and 'Retry-After' in limited


class TestComplete:
    def test_verifies_the_object_and_the_w9_appears_ready_to_fill_in(
        self, client, auth, fake_storage
    ):
        data = samples.pdf_bytes()
        ticket = start(client, auth, data).json()
        key = W9Form.objects.get(pk=ticket['form_id']).file_key
        fake_storage.seed(key, data)

        response = post(client, f'/uploads/{ticket["form_id"]}/complete', auth)

        assert response.status_code == 200
        form = response.json()
        assert form['status'] == 'needs_review' and form['source'] == 'api'
        assert form['content_type'] == 'application/pdf' and form['size_bytes'] == len(data)
        assert get(client, '/forms', auth).json()['count'] == 1
        # Idempotent.
        assert post(client, f'/uploads/{ticket["form_id"]}/complete', auth).status_code == 200
        assert W9Account.objects.get().stored_bytes == len(data)

    def test_with_reading_on_it_is_queued_to_be_read(self, client, auth, fake_storage, reader):
        data = samples.pdf_bytes()
        ticket = start(client, auth, data).json()
        fake_storage.seed(W9Form.objects.get(pk=ticket['form_id']).file_key, data)

        form = post(client, f'/uploads/{ticket["form_id"]}/complete', auth).json()

        assert form['status'] in ('received', 'processing', 'ready', 'needs_review')

    def test_an_object_that_is_not_there_yet_is_a_400_and_can_be_retried(
        self, client, auth, fake_storage
    ):
        data = samples.pdf_bytes()
        ticket = start(client, auth, data).json()

        early = post(client, f'/uploads/{ticket["form_id"]}/complete', auth)
        assert early.status_code == 400
        assert early.json() == {'detail': 'The file has not been uploaded.'}
        fake_storage.seed(W9Form.objects.get(pk=ticket['form_id']).file_key, data)
        assert post(client, f'/uploads/{ticket["form_id"]}/complete', auth).status_code == 200

    def test_contents_that_are_not_an_allowed_type_are_rejected_and_deleted(
        self, client, auth, fake_storage
    ):
        data = samples.pdf_bytes()
        ticket = start(client, auth, data).json()
        key = W9Form.objects.get(pk=ticket['form_id']).file_key
        fake_storage.seed(key, b'x' * len(data))

        response = post(client, f'/uploads/{ticket["form_id"]}/complete', auth)

        assert response.status_code == 400
        assert not W9Form.objects.filter(pk=ticket['form_id']).exists()
        assert key in fake_storage.deleted

    def test_a_wrong_size_is_rejected(self, client, auth, fake_storage):
        data = samples.pdf_bytes()
        ticket = start(client, auth, data).json()
        fake_storage.seed(W9Form.objects.get(pk=ticket['form_id']).file_key, data + b'more')

        response = post(client, f'/uploads/{ticket["form_id"]}/complete', auth)

        assert response.status_code == 400
        assert response.json() == {'detail': 'The uploaded file is not the size declared.'}

    def test_another_users_upload_is_a_404(self, client, auth, other_auth):
        ticket = start(client, auth).json()

        assert post(client, f'/uploads/{ticket["form_id"]}/complete', other_auth).status_code == 404
        assert post(client, '/uploads/not-a-uuid/complete', auth).status_code == 422

    @pytest.mark.parametrize('source', [FormSource.REQUEST, FormSource.EMAIL])
    def test_the_owner_cannot_finish_an_upload_that_is_not_theirs_to_finish(
        self, client, auth, make_w9, fake_storage, source
    ):
        """A vendor's upload through a request link completes through the request (which fulfils
        it and tells the owner), an email's through the intake: the owner's `complete` is a 404
        and changes nothing, so the request is never left open behind a finished file."""
        data = samples.pdf_bytes()
        form = make_w9(uploaded=False, status=W9Status.RECEIVED, source=source, data=data)
        fake_storage.seed(form.file_key, data)

        response = post(client, f'/uploads/{form.pk}/complete', auth)

        assert response.status_code == 404
        form.refresh_from_db()
        assert form.uploaded is False and form.status == W9Status.RECEIVED

    def test_an_upload_through_the_api_and_one_from_the_page_can_be_finished(
        self, client, auth, make_w9, fake_storage
    ):
        for source in (FormSource.API, FormSource.UPLOAD):
            data = samples.pdf_bytes()
            form = make_w9(uploaded=False, status=W9Status.RECEIVED, source=source, data=data)

            assert post(client, f'/uploads/{form.pk}/complete', auth).status_code == 200

    def test_storage_not_set_up_is_a_503(self, client, auth, make_w9, unconfigured):
        form = make_w9(uploaded=False, status=W9Status.RECEIVED)

        response = post(client, f'/uploads/{form.pk}/complete', auth)

        assert response.status_code == 503

    def test_complete_is_charged_first_like_the_website(self, client, auth, settings, fake_storage):
        limit_rule(settings, 'W9_UPLOAD_COMPLETE_USER', 1)
        ticket = start(client, auth).json()

        assert post(client, f'/uploads/{ticket["form_id"]}/complete', auth).status_code == 400
        limited = post(client, f'/uploads/{ticket["form_id"]}/complete', auth)

        assert limited.status_code == 429 and 'Retry-After' in limited
