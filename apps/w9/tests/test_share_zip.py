"""The "download all" zip of a share: what is built, names, the claim and its lease, races with a
trash, a revoke or a failure, and the public endpoints around it."""

import io
import zipfile
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.w9.models import W9Account, W9Form, W9Share, W9ShareDownload, ZipStatus
from apps.w9.services import actions, share_public, share_zip, shares

from .share_support import code_mail, code_of, make_share, reload  # noqa: F401
from .test_share_public import open_share, text, url

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def forms(make_ready):
    return [
        make_ready('Northwind Studio LLC', vendor='Northwind'),
        make_ready('Rosa Alvarez', vendor='Rosa Design', tin_type='ssn', tin_last4='0921'),
    ]


@pytest.fixture
def share(funded_user, forms):
    return make_share(funded_user, forms, ['books@harbor-cpa.com'])


@pytest.fixture
def opened(share, code_mail, django_capture_on_commit_callbacks):
    client = Client()
    open_share(client, share, 'books@harbor-cpa.com', code_mail, django_capture_on_commit_callbacks)
    return client


def build(share, callbacks):
    with callbacks(execute=True):
        share_zip.ensure_build_started(reload(share))
    return reload(share)


def no_zip_objects(fake_storage, share) -> bool:
    """Nothing is stored under the share's zip prefix."""
    prefix = share_zip.zip_prefix(share)
    return not [key for key in fake_storage.objects if key.startswith(prefix)]


def entries(fake_storage, share) -> dict[str, bytes]:
    data = fake_storage.objects[reload(share).zip_key]
    archive = zipfile.ZipFile(io.BytesIO(data))
    return {name: archive.read(name) for name in archive.namelist()}


class TestBuilding:
    def test_the_zip_holds_each_form_under_its_vendor_and_legal_name(
        self, share, forms, fake_storage, django_capture_on_commit_callbacks, funded_user
    ):
        stored = W9Account.objects.get(pk=funded_user.pk).stored_bytes

        built = build(share, django_capture_on_commit_callbacks)

        assert built.zip_status == ZipStatus.READY
        prefix = f'w9/users/{funded_user.pk}/shares/{share.pk}/'
        assert built.zip_key.startswith(prefix) and built.zip_key.endswith('.zip')
        assert built.zip_size_bytes == len(fake_storage.objects[built.zip_key]) > 0
        assert sorted(entries(fake_storage, share)) == [
            'Northwind - Northwind Studio LLC.pdf',
            'Rosa Design - Rosa Alvarez.pdf',
        ]
        assert set(entries(fake_storage, share).values()) == {b'%PDF-1.4 w9'}
        assert W9Account.objects.get(pk=funded_user.pk).stored_bytes == stored  # not billed

    def test_the_extension_is_the_uploads_and_a_taxpayer_id_is_never_a_name(
        self, funded_user, make_ready, fake_storage, django_capture_on_commit_callbacks
    ):
        form = make_ready('Pat Doe', vendor='Pat', original_filename='scan.JPG')
        share = make_share(funded_user, [form])

        build(share, django_capture_on_commit_callbacks)

        assert list(entries(fake_storage, share)) == ['Pat - Pat Doe.JPG']
        assert not any(c.isdigit() for c in next(iter(entries(fake_storage, share))))

    def test_equal_names_are_numbered_and_unsafe_ones_flattened(
        self, funded_user, make_ready, fake_storage, django_capture_on_commit_callbacks
    ):
        a = make_ready('Same LLC', vendor='Same')
        b = make_ready('Same LLC', vendor='Same')
        evil = make_ready('../../etc/passwd', vendor='..\\Evil')
        share = make_share(funded_user, [a, b, evil])

        build(share, django_capture_on_commit_callbacks)

        names = sorted(entries(fake_storage, share))
        assert 'Same - Same LLC.pdf' in names and 'Same - Same LLC (1).pdf' in names
        assert all('/' not in n and '\\' not in n and not n.startswith('.') for n in names)
        assert len(names) == 3

    def test_a_form_trashed_before_the_build_is_left_out(
        self, share, forms, fake_storage, django_capture_on_commit_callbacks
    ):
        W9Form.objects.filter(pk=forms[1].pk).update(deleted_at=timezone.now())

        build(share, django_capture_on_commit_callbacks)

        assert list(entries(fake_storage, share)) == ['Northwind - Northwind Studio LLC.pdf']

    def test_a_share_with_no_form_left_builds_nothing(
        self, share, forms, fake_storage, django_capture_on_commit_callbacks
    ):
        W9Form.objects.update(deleted_at=timezone.now())

        built = build(share, django_capture_on_commit_callbacks)

        assert built.zip_status == ZipStatus.NONE and not fake_storage.objects.get(
            built.zip_key or 'x'
        )

    @pytest.mark.parametrize('why', ['revoked', 'expired', 'inactive', 'frozen', 'unconfigured'])
    def test_a_build_for_a_share_that_stopped_working_makes_no_zip(
        self, share, funded_user, fake_storage, django_capture_on_commit_callbacks, why, monkeypatch
    ):
        claimed = share_zip.try_claim_build(share)
        assert claimed
        if why == 'revoked':
            W9Share.objects.filter(pk=share.pk).update(revoked_at=timezone.now())
        elif why == 'expired':
            W9Share.objects.filter(pk=share.pk).update(expires_at=timezone.now())
        elif why == 'inactive':
            funded_user.is_active = False
            funded_user.save()
        elif why == 'frozen':
            from apps.w9.services import get_account

            get_account(funded_user)
            W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())
        else:
            monkeypatch.setattr(share_zip, 'is_configured', lambda: False)

        share_zip.build_share_zip.call(str(share.pk))

        assert reload(share).zip_status == ZipStatus.NONE
        assert no_zip_objects(fake_storage, share)

    def test_a_task_for_a_share_that_is_not_building_is_a_no_op(self, share, fake_storage):
        share_zip.build_share_zip.call(str(share.pk))
        share_zip.build_share_zip.call('00000000-0000-0000-0000-000000000000')

        assert fake_storage.uploads == {} and reload(share).zip_status == ZipStatus.NONE

    def test_a_failure_aborts_the_upload_and_can_be_asked_for_again(
        self, share, forms, fake_storage, django_capture_on_commit_callbacks
    ):
        fake_storage.failing_reads.add(forms[1].file_key)

        built = build(share, django_capture_on_commit_callbacks)

        assert built.zip_status == ZipStatus.FAILED
        assert fake_storage.aborted_uploads and no_zip_objects(fake_storage, share)
        fake_storage.failing_reads.clear()
        assert build(share, django_capture_on_commit_callbacks).zip_status == ZipStatus.READY


class TestClaim:
    def test_one_request_wins_and_a_fresh_build_is_not_taken_over(self, share):
        assert share_zip.try_claim_build(share) is True
        assert share_zip.try_claim_build(share) is False

    def test_a_failed_one_and_a_stale_building_one_can_be_claimed_again(self, share):
        W9Share.objects.filter(pk=share.pk).update(zip_status=ZipStatus.FAILED)
        assert share_zip.try_claim_build(share) is True
        W9Share.objects.filter(pk=share.pk).update(
            zip_build_started_at=timezone.now() - share_zip.BUILD_LEASE - timedelta(minutes=1)
        )
        assert share_zip.try_claim_build(share) is True

    def test_a_ready_zip_is_not_claimed(self, share):
        W9Share.objects.filter(pk=share.pk).update(zip_status=ZipStatus.READY)

        assert share_zip.try_claim_build(share) is False


class TestStaleness:
    def test_trashing_or_restoring_a_form_drops_a_ready_zip(
        self, share, forms, fake_storage, django_capture_on_commit_callbacks
    ):
        key = build(share, django_capture_on_commit_callbacks).zip_key

        assert actions.trash(W9Form.objects.get(pk=forms[0].pk))

        assert reload(share).zip_status == ZipStatus.NONE and key not in fake_storage.objects
        build(share, django_capture_on_commit_callbacks)
        assert list(entries(fake_storage, share)) == ['Rosa Design - Rosa Alvarez.pdf']

        assert actions.restore(W9Form.objects.get(pk=forms[0].pk))

        assert reload(share).zip_status == ZipStatus.NONE
        build(share, django_capture_on_commit_callbacks)
        assert len(entries(fake_storage, share)) == 2

    def test_a_form_in_no_share_changes_nothing(
        self, share, make_ready, django_capture_on_commit_callbacks
    ):
        build(share, django_capture_on_commit_callbacks)
        loose = make_ready('Loose LLC', vendor='Loose')

        actions.trash(loose)

        assert reload(share).zip_status == ZipStatus.READY

    def test_a_form_trashed_while_the_zip_is_being_built_is_caught_at_the_end(
        self, share, forms, fake_storage, monkeypatch
    ):
        real = share_zip.copy_stream
        calls = []

        def trash_during(src, dest):
            if not calls:  # the first file is being copied: the second one is trashed meanwhile
                W9Form.objects.filter(pk=forms[1].pk).update(deleted_at=timezone.now())
            calls.append(1)
            return real(src, dest)

        monkeypatch.setattr(share_zip, 'copy_stream', trash_during)
        assert share_zip.try_claim_build(share)

        share_zip.build_share_zip.call(str(share.pk))

        built = reload(share)
        assert built.zip_status == ZipStatus.NONE and built.zip_key == ''
        assert no_zip_objects(fake_storage, share)

    def test_a_revoke_during_the_build_leaves_no_object(self, share, fake_storage, monkeypatch):
        real = share_zip.copy_stream

        def revoke_during(src, dest):
            W9Share.objects.filter(pk=share.pk).update(revoked_at=timezone.now())
            return real(src, dest)

        monkeypatch.setattr(share_zip, 'copy_stream', revoke_during)
        share_zip.try_claim_build(share)

        share_zip.build_share_zip.call(str(share.pk))

        assert reload(share).zip_status == ZipStatus.NONE
        assert no_zip_objects(fake_storage, share)

    def test_a_storage_error_while_dropping_is_logged_not_raised(
        self, share, forms, fake_storage, django_capture_on_commit_callbacks, caplog
    ):
        key = build(share, django_capture_on_commit_callbacks).zip_key
        fake_storage.failing_deletes.add(key)

        assert actions.trash(W9Form.objects.get(pk=forms[0].pk))

        assert reload(share).zip_status == ZipStatus.NONE
        assert 'Could not delete the stale zip' in caplog.text


class TestEndpoints:
    def test_asking_for_it_starts_one_build_and_shows_it_building(
        self, share, opened, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            response = opened.post(url('zip', share), HTTP_HX_REQUEST='true')
            again = opened.post(url('zip', share), HTTP_HX_REQUEST='true')

        body = text(response)
        assert response.status_code == 200 and 'Preparing the zip' in body
        assert 'data-zip-state="building"' in body
        assert f'{url("zip-status", share)}?polls=1' in body
        assert len(callbacks) == 1  # the second request did not queue another build
        assert text(again).count('Preparing') == 1

    def test_without_htmx_it_redirects_to_the_page(self, share, opened):
        response = opened.post(url('zip', share))

        assert response.status_code == 302 and response['Location'] == url('page', share)

    def test_the_status_follows_the_build_and_gives_up_polling_after_a_while(
        self, share, opened, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            opened.post(url('zip', share), HTTP_HX_REQUEST='true')

        ready = text(opened.get(url('zip-status', share), HTTP_HX_REQUEST='true'))
        assert 'data-zip-state="ready"' in ready and url('zip-download', share) in ready
        assert 'hx-get' not in ready

        W9Share.objects.filter(pk=share.pk).update(
            zip_status=ZipStatus.BUILDING, zip_build_started_at=timezone.now()
        )
        building = text(
            opened.get(url('zip-status', share), {'polls': '5'}, HTTP_HX_REQUEST='true')
        )
        assert 'polls=6' in building
        gave_up = text(
            opened.get(url('zip-status', share), {'polls': '999'}, HTTP_HX_REQUEST='true')
        )
        assert 'hx-get' not in gave_up and 'taking longer than expected' in gave_up

        W9Share.objects.filter(pk=share.pk).update(zip_status=ZipStatus.FAILED)
        failed = text(opened.get(url('zip-status', share), HTTP_HX_REQUEST='true'))
        assert 'could not be prepared' in failed and 'Try again' in failed

    def test_the_status_opened_without_htmx_or_unverified_goes_to_the_page(self, share, opened):
        assert opened.get(url('zip-status', share)).status_code == 302
        assert Client().get(url('zip-status', share), HTTP_HX_REQUEST='true').status_code == 302

    def test_the_download_is_logged_once_and_redirects_to_a_named_url(
        self, share, opened, fake_storage, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            opened.post(url('zip', share), HTTP_HX_REQUEST='true')

        response = opened.get(url('zip-download', share), REMOTE_ADDR='203.0.113.5')

        assert response.status_code == 302 and response['Location'].startswith(
            'https://fake-s3.test/'
        )
        asked = fake_storage.get_urls[-1]
        assert asked['key'] == reload(share).zip_key and asked['filename'] == 'W-9 forms.zip'
        (log,) = W9ShareDownload.objects.all()
        assert (log.is_zip, log.form_id, log.email, log.ip) == (
            True,
            None,
            'books@harbor-cpa.com',
            '203.0.113.5',
        )
        assert log.label == 'All W-9s (zip)'

    def test_downloading_a_zip_that_is_not_ready_goes_back_to_the_page(self, share, opened):
        response = opened.get(url('zip-download', share))

        assert response.status_code == 302 and response['Location'] == url('page', share)
        assert not W9ShareDownload.objects.exists()

    def test_unverified_readers_cannot_ask_for_or_download_it(self, share):
        W9Share.objects.filter(pk=share.pk).update(zip_status=ZipStatus.READY, zip_key='k')
        client = Client()

        assert client.post(url('zip', share)).status_code == 302
        assert client.get(url('zip-download', share)).status_code == 302
        assert not W9ShareDownload.objects.exists()

    def test_the_page_offers_the_zip_in_each_state(self, share, opened):
        assert 'Download all as a zip' in text(opened.get(url('page', share)))
        W9Share.objects.filter(pk=share.pk).update(zip_status=ZipStatus.READY, zip_key='k')
        assert url('zip-download', share) in text(opened.get(url('page', share)))

    def test_the_polling_is_rate_limited_per_ip(self, share, opened, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_SHARE_ZIP_IP': (2, 60)}

        statuses = [
            opened.get(url('zip-status', share), HTTP_HX_REQUEST='true').status_code
            for _ in range(3)
        ]

        assert statuses == [200, 200, 429]

    def test_the_helper_names(self, forms):
        assert share_zip.entry_name(forms[0]) == 'Northwind - Northwind Studio LLC.pdf'
        assert share_public.file_name(forms[0]) == share_zip.entry_name(forms[0])
        assert shares.form_label(forms[1]) == 'Rosa Design (Rosa Alvarez)'
