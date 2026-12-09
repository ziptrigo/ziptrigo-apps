"""Housekeeping and support for shares: the daily jobs, deleting forms and users that shares
refer to, and the read-only admin (a code is never shown in full nor reachable by a lookup)."""

import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.w9 import jobs
from apps.w9.models import (
    W9Contact,
    W9Form,
    W9Share,
    W9ShareDownload,
    W9ShareRecipient,
    ZipStatus,
)
from apps.w9.services import lifecycle, share_zip, shares

from .share_support import make_share

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def form(make_ready):
    return make_ready('Northwind Studio LLC', vendor='Northwind')


@pytest.fixture
def share(funded_user, form):
    return make_share(funded_user, [form], ['a@x.org'])


def with_zip(share, fake_storage, status=ZipStatus.READY):
    key = share_zip.new_zip_key(share)
    fake_storage.seed(key, b'zip')
    W9Share.objects.filter(pk=share.pk).update(zip_status=status, zip_key=key, zip_size_bytes=3)
    return key


UUID_PATTERN = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
CSRF_PATTERN = re.compile(r'(name="csrfmiddlewaretoken" value=")[^"]*')


def without_random_text(page: str, share: W9Share) -> str:
    """An admin page of `share` without what differs on every run (ids, the CSRF token, the start
    of the code), any of which can hold four given digits by chance."""
    page = CSRF_PATTERN.sub(r'\1', UUID_PATTERN.sub('', page))
    return page.replace(share.code_preview, '')


class TestPurgeShares:
    def test_the_zip_of_an_expired_or_revoked_share_is_deleted(
        self, funded_user, form, share, fake_storage
    ):
        revoked = make_share(funded_user, [form], ['b@x.org'])
        live = make_share(funded_user, [form], ['c@x.org'])
        keys = {s.pk: with_zip(s, fake_storage) for s in (share, revoked, live)}
        W9Share.objects.filter(pk=share.pk).update(expires_at=timezone.now() - timedelta(days=1))
        W9Share.objects.filter(pk=revoked.pk).update(revoked_at=timezone.now())

        jobs.purge_shares()

        assert keys[share.pk] not in fake_storage.objects
        assert keys[revoked.pk] not in fake_storage.objects
        assert keys[live.pk] in fake_storage.objects
        assert W9Share.objects.get(pk=share.pk).zip_status == ZipStatus.NONE
        assert W9Share.objects.get(pk=live.pk).zip_status == ZipStatus.READY

    def test_a_share_expired_for_ninety_days_goes_with_its_log(
        self, funded_user, form, share, fake_storage
    ):
        key = with_zip(share, fake_storage)
        W9ShareDownload.objects.create(share=share, form=form, email='a@x.org')
        young = make_share(funded_user, [form], ['b@x.org'])
        W9Share.objects.filter(pk=share.pk).update(expires_at=timezone.now() - timedelta(days=91))
        W9Share.objects.filter(pk=young.pk).update(expires_at=timezone.now() - timedelta(days=89))

        jobs.purge_shares()

        assert not W9Share.objects.filter(pk=share.pk).exists()
        assert not W9ShareDownload.objects.exists()
        assert not W9ShareRecipient.objects.filter(share_id=share.pk).exists()
        assert key not in fake_storage.objects
        assert W9Share.objects.filter(pk=young.pk).exists()
        assert W9Form.objects.filter(pk=form.pk).exists()  # the W-9 itself is untouched

    def test_a_storage_error_is_logged_and_the_rest_goes_on(
        self, funded_user, form, share, fake_storage, caplog
    ):
        other = make_share(funded_user, [form], ['b@x.org'])
        bad, good = with_zip(share, fake_storage), with_zip(other, fake_storage)
        W9Share.objects.update(revoked_at=timezone.now())
        fake_storage.failing_deletes.add(bad)

        jobs.purge_shares()

        assert good not in fake_storage.objects and bad in fake_storage.objects
        assert W9Share.objects.get(pk=share.pk).zip_status == ZipStatus.READY  # for tomorrow
        assert 'Could not delete the zip' in caplog.text

    def test_a_stuck_build_of_a_finished_share_is_forgotten(self, share, fake_storage):
        W9Share.objects.filter(pk=share.pk).update(
            revoked_at=timezone.now(),
            zip_status=ZipStatus.BUILDING,
            zip_build_started_at=timezone.now() - share_zip.BUILD_LEASE - timedelta(minutes=1),
        )

        jobs.purge_shares()

        assert W9Share.objects.get(pk=share.pk).zip_status == ZipStatus.NONE

    def test_it_is_idempotent_and_does_nothing_without_storage(
        self, share, fake_storage, unconfigured
    ):
        W9Share.objects.update(revoked_at=timezone.now(), zip_status=ZipStatus.READY, zip_key='k')

        jobs.purge_shares()
        jobs.purge_shares()

        assert W9Share.objects.get().zip_status == ZipStatus.READY


class TestPurgeIps:
    def test_ips_older_than_ninety_days_are_forgotten_and_the_row_stays(self, share, form):
        old = W9ShareDownload.objects.create(share=share, form=form, email='a@x.org', ip='1.2.3.4')
        new = W9ShareDownload.objects.create(share=share, form=form, email='a@x.org', ip='5.6.7.8')
        W9ShareDownload.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=91)
        )

        jobs.purge_share_ips()
        jobs.purge_share_ips()

        old.refresh_from_db()
        new.refresh_from_db()
        assert (old.ip, new.ip) == (None, '5.6.7.8')
        assert old.email == 'a@x.org'


class TestDeleting:
    def test_a_form_deleted_for_good_leaves_the_share(self, funded_user, form, make_ready, share):
        keep = make_ready('Keep LLC', vendor='Keep')
        both = make_share(funded_user, [form, keep], ['a@x.org'])
        W9Form.objects.filter(pk=form.pk).update(deleted_at=timezone.now() - timedelta(days=40))

        assert lifecycle.purge_form(W9Form.objects.get(pk=form.pk))

        assert [f.pk for f in shares.live_forms_of(both)] == [keep.pk]
        assert W9Share.objects.filter(pk=share.pk).exists()
        assert both.forms.count() == 1

    def test_a_download_log_keeps_its_label_when_the_form_goes(self, share, form):
        W9ShareDownload.objects.create(share=share, form=form, label='Northwind', email='a@x.org')
        W9Form.objects.filter(pk=form.pk).update(deleted_at=timezone.now())

        lifecycle.purge_form(W9Form.objects.get(pk=form.pk))

        log = W9ShareDownload.objects.get()
        assert log.form_id is None and log.label == 'Northwind' and log.is_zip is False

    def test_deleting_the_user_takes_everything_and_the_zip_prefix(
        self, funded_user, form, share, fake_storage, django_capture_on_commit_callbacks
    ):
        from apps.w9.models import W9Contact

        key = with_zip(share, fake_storage)
        W9ShareDownload.objects.create(share=share, form=form, email='a@x.org')
        W9Contact.objects.create(user=funded_user, name='Sam', email='sam@x.org')

        with django_capture_on_commit_callbacks(execute=True):
            funded_user.delete()

        assert not W9Share.objects.exists() and not W9ShareDownload.objects.exists()
        assert not W9ShareRecipient.objects.exists() and not W9Contact.objects.exists()
        assert key not in fake_storage.objects


class TestAdmin:
    @pytest.fixture
    def staff(self, client, db):
        from apps.receipts.tests.factories import make_user

        # A fixed address: it is on every admin page, and a random one holds digits.
        user = make_user(email='staff@example.com', is_staff=True, is_superuser=True)
        client.force_login(user)
        return user

    def test_the_list_shows_six_characters_of_the_code_never_the_whole_one(
        self, client, staff, share
    ):
        response = client.get(reverse('admin:w9_w9share_changelist'))

        body = response.content.decode()
        assert response.status_code == 200
        assert f'{share.code[:6]}...' in body
        assert share.code not in body

    def test_the_page_has_people_forms_and_the_log_with_the_ip_but_no_code_or_key(
        self, client, staff, share, form, fake_storage
    ):
        with_zip(share, fake_storage)
        W9ShareDownload.objects.create(
            share=share, form=form, label='Northwind', email='a@x.org', ip='203.0.113.7'
        )

        response = client.get(reverse('admin:w9_w9share_change', args=[share.pk]))

        body = response.content.decode()
        assert response.status_code == 200
        assert 'a@x.org' in body and '203.0.113.7' in body
        assert share.code not in body
        assert W9Share.objects.get(pk=share.pk).zip_key not in body
        assert form.file_key not in body
        # The masked form is fine; the taxpayer ID's digits on their own are not.
        assert '4417' not in without_random_text(body, share).replace('••4417', '')

    @pytest.mark.parametrize(
        'query',
        [
            'code__startswith=Ab',
            'code=x',
            'code__contains=a',
            'recipients__share__code__startswith=a',
        ],
    )
    def test_no_lookup_reaches_a_code(self, client, staff, share, query):
        response = client.get(f'{reverse("admin:w9_w9share_changelist")}?{query}')

        assert response.status_code == 400  # Django's "disallowed lookup", never a filter
        control = client.get(f'{reverse("admin:w9_w9share_changelist")}?revoked_at__isnull=True')
        assert control.status_code == 200

    def test_nor_through_the_w9_list(self, client, staff, share):
        response = client.get(f'{reverse("admin:w9_w9form_changelist")}?shares__code__startswith=a')

        assert response.status_code == 400

    def test_everything_is_read_only(self, client, staff, share):
        assert client.get(reverse('admin:w9_w9share_add')).status_code == 403
        assert client.post(reverse('admin:w9_w9share_delete', args=[share.pk])).status_code == 403
        assert (
            client.post(reverse('admin:w9_w9share_change', args=[share.pk]), {}).status_code == 403
        )

    def test_contacts_are_listed_read_only(self, client, staff, funded_user):
        W9Contact.objects.create(user=funded_user, name='Sam Rivera', email='sam@x.org')

        response = client.get(reverse('admin:w9_w9contact_changelist'))

        assert 'Sam Rivera' in response.content.decode()
        assert client.get(reverse('admin:w9_w9contact_add')).status_code == 403

    def test_the_share_list_makes_a_constant_number_of_queries(
        self, client, staff, funded_user, form, django_assert_max_num_queries
    ):
        for index in range(8):
            make_share(funded_user, [form], [f'p{index}@x.org'])

        with django_assert_max_num_queries(15):
            assert client.get(reverse('admin:w9_w9share_changelist')).status_code == 200
