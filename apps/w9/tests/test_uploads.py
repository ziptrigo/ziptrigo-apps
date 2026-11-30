import pytest
from django.core.exceptions import ValidationError

from apps.vendors.models import Vendor

from ..models import W9Account, W9Form, W9Settings, W9Status
from ..services import AccountFrozenError, StorageNotConfiguredError, uploads
from ..services.accounts import get_account
from ..services.storage import file_key
from . import samples
from .fakes import b64_sha256

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def start(user, data=None, *, filename='w9.pdf', content_type='application/pdf', **kwargs):
    data = samples.pdf_bytes() if data is None else data
    return uploads.start_upload(
        user, filename, len(data), content_type, kwargs.pop('checksum', b64_sha256(data)), **kwargs
    )


class TestStartUpload:
    def test_creates_a_pending_form_and_presigns_a_put(self, funded_user, fake_storage):
        data = samples.pdf_bytes()

        ticket = start(funded_user, data)

        form = ticket.form
        assert form.uploaded is False
        assert form.status == W9Status.RECEIVED
        assert form.user_id == funded_user.pk
        assert form.size_bytes == len(data)
        assert form.content_type == 'application/pdf'
        assert form.file_key == file_key(funded_user.pk, form.pk)
        assert form.file_key == f'w9/users/{funded_user.pk}/files/{form.pk}'
        assert W9Form.objects.get(pk=form.pk).file_key == form.file_key
        assert fake_storage.put_urls == [
            {
                'key': form.file_key,
                'content_length': len(data),
                'checksum_sha256': b64_sha256(data),
                'content_type': None,
            }
        ]
        assert ticket.headers == {'x-amz-checksum-sha256': b64_sha256(data)}
        assert ticket.expires_in > 0

    def test_nothing_is_billed_until_it_completes(self, funded_user):
        start(funded_user)

        assert get_account(funded_user).stored_bytes == 0

    def test_files_it_under_the_vendor_it_is_for(self, funded_user):
        vendor = Vendor.objects.create(user=funded_user, name='ACME')

        form = start(funded_user, vendor=vendor).form

        assert form.vendor_id == vendor.pk

    def test_refuses_another_users_vendor(self, funded_user, other_user):
        vendor = Vendor.objects.create(user=other_user, name='ACME')

        with pytest.raises(ValidationError, match='Unknown vendor'):
            start(funded_user, vendor=vendor)

        assert W9Form.objects.count() == 0

    def test_an_empty_file(self, funded_user):
        with pytest.raises(ValidationError, match='empty'):
            uploads.start_upload(funded_user, 'w9.pdf', 0, 'application/pdf', b64_sha256(b''))

    def test_a_file_over_the_limit(self, funded_user):
        W9Settings.objects.update_or_create(pk=1, defaults={'max_file_bytes': 10})

        with pytest.raises(ValidationError, match='too large'):
            start(funded_user, b'%PDF-' + b'x' * 20)

    @pytest.mark.parametrize(
        ('filename', 'declared', 'expected'),
        [
            ('w9.jpg', 'image/jpg', 'image/jpeg'),
            ('w9.heic', '', 'image/heic'),
            ('w9.heif', 'image/heif', 'image/heic'),
            ('w9.PDF', 'application/octet-stream', 'application/pdf'),
            ('w9.png', 'image/png; charset=x', 'image/png'),
        ],
    )
    def test_the_claimed_type_is_normalised(self, funded_user, filename, declared, expected):
        ticket = start(funded_user, filename=filename, content_type=declared)

        assert ticket.form.content_type == expected

    def test_a_type_that_is_not_allowed(self, funded_user):
        with pytest.raises(ValidationError, match='not supported. Use PDF, JPG, PNG, HEIC or WebP'):
            start(funded_user, filename='w9.docx', content_type='application/msword')

    def test_a_malformed_checksum(self, funded_user):
        with pytest.raises(ValidationError, match='base64'):
            start(funded_user, checksum='nope')

    def test_a_filename_is_cleaned(self, funded_user):
        ticket = start(funded_user, filename='../../etc/pass\x00wd.pdf')

        assert ticket.form.original_filename == 'passwd.pdf'

    def test_frozen_account(self, funded_user):
        from django.utils import timezone

        get_account(funded_user)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        with pytest.raises(AccountFrozenError):
            start(funded_user)

    def test_unconfigured_storage(self, funded_user, unconfigured):
        with pytest.raises(StorageNotConfiguredError, match="aren't set up"):
            start(funded_user)

        assert W9Form.objects.count() == 0


class TestCompleteUpload:
    def uploaded(self, user, fake_storage, data=None, **kwargs):
        data = samples.pdf_bytes() if data is None else data
        ticket = start(user, data, **kwargs)
        fake_storage.seed(ticket.form.file_key, data)
        return ticket.form

    def test_verifies_counts_the_bytes_and_leaves_it_to_fill_in(self, funded_user, fake_storage):
        data = samples.pdf_bytes()
        form = self.uploaded(funded_user, fake_storage, data)

        done = uploads.complete_upload(form)

        assert done.uploaded is True
        assert done.status == W9Status.NEEDS_REVIEW
        assert done.content_type == 'application/pdf'
        assert done.size_bytes == len(data)
        assert len(done.sha256) == 64
        assert get_account(funded_user).stored_bytes == len(data)

    def test_is_idempotent(self, funded_user, fake_storage):
        form = self.uploaded(funded_user, fake_storage)
        uploads.complete_upload(form)

        uploads.complete_upload(form)

        assert get_account(funded_user).stored_bytes == form.size_bytes

    def test_an_object_that_never_arrived(self, funded_user):
        form = start(funded_user).form

        with pytest.raises(ValidationError, match='has not been uploaded'):
            uploads.complete_upload(form)

        assert W9Form.objects.filter(pk=form.pk, uploaded=False).exists()  # it can be tried again

    def test_the_wrong_size_is_rejected_and_deleted(self, funded_user, fake_storage):
        form = start(funded_user, samples.pdf_bytes()).form
        fake_storage.seed(form.file_key, samples.pdf_bytes(b'more bytes than declared'))

        with pytest.raises(ValidationError, match='not the size declared'):
            uploads.complete_upload(form)

        assert not W9Form.objects.filter(pk=form.pk).exists()
        assert form.file_key not in fake_storage.objects
        assert get_account(funded_user).stored_bytes == 0

    def test_a_changed_body_of_the_same_size_is_corrupted(self, funded_user, fake_storage):
        declared = samples.pdf_bytes(b'a' * 10)
        form = start(funded_user, declared).form
        fake_storage.seed(form.file_key, samples.pdf_bytes(b'b' * 10))

        with pytest.raises(ValidationError, match='corrupted'):
            uploads.complete_upload(form)

        assert not W9Form.objects.filter(pk=form.pk).exists()

    def test_contents_that_are_not_an_allowed_type(self, funded_user, fake_storage):
        data = b'MZ not a document at all'
        form = start(funded_user, data).form
        fake_storage.seed(form.file_key, data)

        with pytest.raises(ValidationError, match='not a supported type'):
            uploads.complete_upload(form)

        assert not W9Form.objects.filter(pk=form.pk).exists()
        assert form.file_key not in fake_storage.objects

    def test_contents_that_do_not_match_the_claimed_type(self, funded_user, fake_storage):
        data = samples.png_bytes()
        form = start(funded_user, data, filename='w9.pdf', content_type='application/pdf').form
        fake_storage.seed(form.file_key, data)

        with pytest.raises(ValidationError, match='do not match its type'):
            uploads.complete_upload(form)

        assert not W9Form.objects.filter(pk=form.pk).exists()

    def test_a_file_that_grew_over_the_limit_is_too_large(self, funded_user, fake_storage):
        data = samples.pdf_bytes(b'x' * 100)
        form = start(funded_user, data).form
        fake_storage.seed(form.file_key, data)
        W9Settings.objects.update_or_create(pk=1, defaults={'max_file_bytes': 10})

        with pytest.raises(ValidationError, match='too large'):
            uploads.complete_upload(form)

        assert not W9Form.objects.filter(pk=form.pk).exists()

    def test_unconfigured_storage(self, funded_user, fake_storage, monkeypatch, settings):
        from ..services import storage

        form = self.uploaded(funded_user, fake_storage)
        monkeypatch.setattr(storage, '_storage', None)
        settings.W9_S3_BUCKET = ''

        with pytest.raises(StorageNotConfiguredError):
            uploads.complete_upload(form)

    @pytest.mark.parametrize('data', [samples.jpeg_bytes(), samples.png_bytes()])
    def test_images_are_accepted(self, funded_user, fake_storage, data):
        from ..services.sniff import sniff_content_type

        content_type = sniff_content_type(data)
        form = start(funded_user, data, filename='w9.img', content_type=content_type).form
        fake_storage.seed(form.file_key, data)

        assert uploads.complete_upload(form).content_type == content_type


class TestAbandonUpload:
    def test_removes_the_object_and_the_row(self, funded_user, fake_storage):
        form = start(funded_user).form
        fake_storage.seed(form.file_key, b'%PDF-')

        uploads.abandon_upload(form)

        assert not W9Form.objects.filter(pk=form.pk).exists()
        assert form.file_key not in fake_storage.objects

    def test_leaves_a_completed_one_alone(self, funded_user, make_w9):
        form = make_w9()

        uploads.abandon_upload(form)

        assert W9Form.objects.filter(pk=form.pk).exists()
