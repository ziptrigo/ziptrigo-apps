import json

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from ..models import W9Account, W9Form, W9Status
from ..services import get_account
from . import samples
from .fakes import b64_sha256
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def start(web, data=None, **overrides):
    data = samples.pdf_bytes() if data is None else data
    body = {
        'name': 'w9.pdf',
        'size': len(data),
        'content_type': 'application/pdf',
        'checksum_sha256': b64_sha256(data),
        **overrides,
    }
    return web.post(reverse('w9:upload-start'), json.dumps(body), content_type='application/json')


def complete(web, w9_id):
    return web.post(reverse('w9:upload-complete', args=[w9_id]))


class TestUploadPage:
    def test_renders_with_what_the_script_needs(self, web):
        response = web.get(reverse('w9:upload'))

        content = response.content.decode()
        assert response.status_code == 200
        assert 'data-start-url="/w9/upload/start/"' in content
        assert 'data-max-bytes="15728640"' in content
        assert (
            'PDF, JPG, PNG, HEIC, WebP' in content
            or 'PDF, JPG, PNG, HEIC, WebP'.replace(', ', ', ') in content
        )
        assert 'data-frozen="false"' in content

    def test_a_vendor_preselects_it(self, web, funded_user):
        vendor = make_vendor(funded_user, 'Northwind Design')

        response = web.get(reverse('w9:upload'), {'vendor': vendor.pk})

        content = response.content.decode()
        assert f'data-vendor-id="{vendor.pk}"' in content
        assert 'This W-9 is for' in content and 'Northwind Design' in content

    @pytest.mark.parametrize('value', ['999999', 'abc', '-1', ''])
    def test_a_vendor_that_is_not_yours_or_not_there_is_ignored(self, web, other_user, value):
        theirs = make_vendor(other_user, 'Theirs')

        for param in (value, str(theirs.pk)):
            response = web.get(reverse('w9:upload'), {'vendor': param})

            assert response.status_code == 200
            assert 'data-w9-for-vendor' not in response.content.decode()
            assert 'Theirs' not in response.content.decode()

    def test_unconfigured_storage_disables_the_picker_and_says_why(self, web, unconfigured):
        content = web.get(reverse('w9:upload')).content.decode()

        assert "W-9 uploads aren't set up on this site yet." in content
        assert 'data-frozen="true"' in content
        assert 'disabled' in content

    def test_a_frozen_account_says_so(self, web, funded_user):
        get_account(funded_user)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        content = web.get(reverse('w9:upload')).content.decode()

        assert 'Uploads are paused until you add credits.' in content
        assert 'data-frozen="true"' in content


class TestStart:
    def test_201_with_the_ticket(self, web, funded_user, fake_storage):
        response = start(web)

        assert response.status_code == 201
        body = response.json()
        form = W9Form.objects.get(pk=body['w9_id'])
        assert form.user_id == funded_user.pk and form.uploaded is False
        assert body['url'].startswith('https://fake-s3.test/')
        assert body['headers'] == {'x-amz-checksum-sha256': form.upload_checksum_sha256}
        assert body['expires_in'] > 0

    def test_for_a_vendor(self, web, funded_user):
        vendor = make_vendor(funded_user, 'ACME')

        response = start(web, vendor_id=vendor.pk)

        assert W9Form.objects.get(pk=response.json()['w9_id']).vendor_id == vendor.pk

    def test_for_a_vendor_sent_as_text_or_empty(self, web, funded_user):
        vendor = make_vendor(funded_user, 'ACME')

        as_text = start(web, vendor_id=str(vendor.pk))
        empty = start(web, vendor_id='')

        assert W9Form.objects.get(pk=as_text.json()['w9_id']).vendor_id == vendor.pk
        assert W9Form.objects.get(pk=empty.json()['w9_id']).vendor_id is None

    @pytest.mark.parametrize('value', ['x', 99999, 1.5, True])
    def test_a_vendor_that_is_not_yours_is_a_422(self, web, other_user, value):
        theirs = make_vendor(other_user, 'Theirs')

        for sent in (value, theirs.pk):
            response = start(web, vendor_id=sent)

            assert response.status_code == 422
            assert response.json() == {'error': 'Unknown vendor.'}
        assert not W9Form.objects.exists()

    @pytest.mark.parametrize(
        ('overrides', 'message'),
        [
            ({'size': 0}, 'empty'),
            ({'size': 15 * 1024**2 + 1}, 'too large'),
            ({'content_type': 'text/html', 'name': 'x.html'}, 'not supported'),
            ({'checksum_sha256': 'junk'}, 'base64'),
            ({'size': 'big'}, 'whole number of bytes'),
            ({'size': 1e400}, 'whole number of bytes'),
            ({'size': -5}, 'whole number of bytes'),
            ({'name': '  '}, 'needs a name'),
        ],
    )
    def test_refusals_are_422(self, web, overrides, message):
        response = start(web, **overrides)

        assert response.status_code == 422
        assert message in response.json()['error']
        assert not W9Form.objects.exists()

    def test_a_body_that_is_not_json_is_a_422_not_a_500(self, web):
        response = web.post(reverse('w9:upload-start'), 'not json', content_type='application/json')

        assert response.status_code == 422

    def test_frozen_is_402_with_a_top_up_link(self, web, funded_user):
        get_account(funded_user)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        response = start(web)

        assert response.status_code == 402
        assert response.json()['frozen'] is True
        assert response.json()['top_up_url'].startswith('/billing/credits/')

    def test_unconfigured_storage_is_503(self, web, unconfigured):
        response = start(web)

        assert response.status_code == 503
        assert response.json() == {
            'error': "W-9 uploads aren't set up on this site yet.",
            'unavailable': True,
        }
        assert not W9Form.objects.exists()

    def test_needs_a_login_and_post(self, web):
        assert Client().post(reverse('w9:upload-start')).status_code == 302
        assert web.get(reverse('w9:upload-start')).status_code == 405

    def test_rate_limited_per_user(self, web, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_UPLOAD_USER': (2, 3600)}

        statuses = [start(web).status_code for _ in range(3)]

        assert statuses == [201, 201, 429]
        retry = start(web)
        assert retry['Retry-After']


class TestComplete:
    def test_end_to_end(self, web, funded_user, fake_storage):
        data = samples.pdf_bytes()
        w9_id = start(web, data).json()['w9_id']
        fake_storage.seed(W9Form.objects.get(pk=w9_id).file_key, data)

        response = complete(web, w9_id)

        assert response.status_code == 200
        assert response.json() == {'ok': True, 'w9_id': w9_id, 'url': f'/w9/{w9_id}/'}
        form = W9Form.objects.get(pk=w9_id)
        assert form.uploaded and form.status == W9Status.NEEDS_REVIEW
        assert get_account(funded_user).stored_bytes == len(data)

    def test_an_object_that_did_not_arrive_is_a_422(self, web):
        w9_id = start(web).json()['w9_id']

        response = complete(web, w9_id)

        assert response.status_code == 422
        assert 'has not been uploaded' in response.json()['error']

    def test_a_bad_file_is_a_422_and_gone(self, web, fake_storage):
        data = b'MZ not a document'
        w9_id = start(web, data, name='w9.pdf').json()['w9_id']
        fake_storage.seed(W9Form.objects.get(pk=w9_id).file_key, data)

        response = complete(web, w9_id)

        assert response.status_code == 422
        assert not W9Form.objects.filter(pk=w9_id).exists()

    def test_another_users_upload_is_a_404(self, web, other_user, fake_storage):
        from .conftest import create_w9

        theirs = create_w9(other_user, fake_storage, uploaded=False)

        assert complete(web, theirs.pk).status_code == 404

    @pytest.mark.parametrize('source', ['request', 'email'])
    def test_a_vendors_or_an_emails_upload_is_a_404_for_the_owner(
        self, web, make_w9, source, fake_storage
    ):
        """The vendor finishes their own upload (through the request, which fulfils it): the owner
        completing it here would mark it uploaded behind the request's back."""
        form = make_w9(uploaded=False, status=W9Status.RECEIVED, source=source)

        assert complete(web, form.pk).status_code == 404
        form.refresh_from_db()
        assert form.uploaded is False

    def test_an_unknown_id_is_a_404(self, web):
        assert complete(web, '00000000-0000-0000-0000-000000000000').status_code == 404

    def test_unconfigured_storage_is_503(self, web, funded_user, unconfigured):
        form = W9Form.objects.create(user=funded_user, uploaded=False, size_bytes=5)

        response = complete(web, form.pk)

        assert response.status_code == 503

    def test_rate_limited_before_anything_is_looked_up(self, web, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_UPLOAD_COMPLETE_USER': (1, 60)}

        first = complete(web, '00000000-0000-0000-0000-000000000000')
        second = complete(web, '00000000-0000-0000-0000-000000000000')

        assert (first.status_code, second.status_code) == (404, 429)

    def test_needs_a_login_and_post(self, web, make_w9):
        form = make_w9()

        assert Client().post(reverse('w9:upload-complete', args=[form.pk])).status_code == 302
        assert web.get(reverse('w9:upload-complete', args=[form.pk])).status_code == 405
