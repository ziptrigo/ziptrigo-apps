from datetime import timedelta

import pytest
from django.utils import timezone

from apps.vendors.models import Vendor

from .. import jobs
from ..models import W9Form, W9Settings
from ..services import get_account, lifecycle, purge_form, purge_trash
from ..services.storage import user_prefix
from .conftest import create_w9
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def days_ago(days):
    return timezone.now() - timedelta(days=days)


class TestPurgeForm:
    def test_deletes_the_file_the_row_and_the_bytes(self, funded_user, make_w9, fake_storage):
        form = make_w9(deleted_at=timezone.now())
        key, size = form.file_key, form.size_bytes
        assert get_account(funded_user).stored_bytes == size

        assert purge_form(form) is True

        assert not W9Form.objects.filter(pk=form.pk).exists()
        assert key not in fake_storage.objects
        assert get_account(funded_user).stored_bytes == 0

    def test_a_w9_that_is_not_trashed_is_left_alone(self, make_w9, fake_storage):
        form = make_w9()

        assert purge_form(form) is False
        assert W9Form.objects.filter(pk=form.pk).exists()
        assert form.file_key in fake_storage.objects

    def test_a_stale_instance_of_a_restored_w9_is_left_alone(self, make_w9):
        form = make_w9(deleted_at=days_ago(40))
        stale = W9Form.objects.get(pk=form.pk)
        W9Form.objects.filter(pk=form.pk).update(deleted_at=None)  # restored meanwhile

        assert purge_form(stale, trashed_before=timezone.now()) is False
        assert W9Form.objects.filter(pk=form.pk).exists()

    def test_the_cutoff_is_checked_on_the_current_row(self, make_w9):
        form = make_w9(deleted_at=days_ago(1))

        assert purge_form(form, trashed_before=days_ago(30)) is False
        assert purge_form(form, trashed_before=timezone.now()) is True

    def test_a_storage_failure_leaves_everything_for_the_next_run(
        self, funded_user, make_w9, fake_storage
    ):
        form = make_w9(deleted_at=timezone.now())
        fake_storage.failing_deletes.add(form.file_key)

        with pytest.raises(Exception, match='InternalError'):
            purge_form(form)

        assert W9Form.objects.filter(pk=form.pk).exists()
        assert get_account(funded_user).stored_bytes == form.size_bytes

    def test_the_vendor_goes_only_when_unvetted_and_unused(self, funded_user, make_w9):
        orphan = make_vendor(funded_user, 'Orphan')
        vetted = make_vendor(funded_user, 'Vetted', vetted=True)
        shared = make_vendor(funded_user, 'Shared')
        make_w9(vendor=shared)
        for vendor in (orphan, vetted, shared):
            purge_form(make_w9(vendor=vendor, deleted_at=timezone.now()))

        assert set(Vendor.objects.values_list('name', flat=True)) == {'Vetted', 'Shared'}

    def test_an_unfinished_upload_frees_no_bytes(self, funded_user, make_w9):
        form = make_w9(uploaded=False, deleted_at=timezone.now())
        before = get_account(funded_user).stored_bytes

        purge_form(form)

        assert get_account(funded_user).stored_bytes == before


class TestPurgeTrash:
    def test_deletes_only_what_is_past_the_trash_days(self, make_w9):
        W9Settings.objects.update_or_create(pk=1, defaults={'trash_days': 30})
        old = make_w9(deleted_at=days_ago(31))
        recent = make_w9(deleted_at=days_ago(29))
        live = make_w9()

        assert purge_trash() == 1

        assert not W9Form.objects.filter(pk=old.pk).exists()
        assert W9Form.objects.filter(pk__in=[recent.pk, live.pk]).count() == 2

    def test_the_setting_is_read_each_time(self, make_w9):
        form = make_w9(deleted_at=days_ago(8))
        W9Settings.objects.update_or_create(pk=1, defaults={'trash_days': 7})

        assert purge_trash() == 1
        assert not W9Form.objects.filter(pk=form.pk).exists()

    def test_it_covers_every_users_trash(self, make_w9, other_user, fake_storage):
        create_w9(other_user, fake_storage, deleted_at=days_ago(60))
        make_w9(deleted_at=days_ago(60))

        assert purge_trash() == 2

    def test_a_failing_one_is_skipped_and_the_rest_go(self, make_w9, fake_storage):
        bad = make_w9(deleted_at=days_ago(60))
        good = make_w9(deleted_at=days_ago(60))
        fake_storage.failing_deletes.add(bad.file_key)

        assert purge_trash() == 1

        assert W9Form.objects.filter(pk=bad.pk).exists()
        assert not W9Form.objects.filter(pk=good.pk).exists()

    def test_it_pages_through_a_big_trash(self, make_w9):
        for _ in range(5):
            make_w9(deleted_at=days_ago(60))

        assert purge_trash(batch=2) == 5

    def test_the_job_does_nothing_without_storage(self, make_w9, unconfigured):
        form = make_w9(deleted_at=days_ago(60))

        jobs.purge_trash()

        assert W9Form.objects.filter(pk=form.pk).exists()


class TestCleanupUploads:
    def test_removes_uploads_not_completed_within_a_day(self, make_w9, fake_storage):
        stale = make_w9(uploaded=False)
        W9Form.objects.filter(pk=stale.pk).update(created_at=days_ago(2))
        fresh = make_w9(uploaded=False)
        done = make_w9()
        W9Form.objects.filter(pk=done.pk).update(created_at=days_ago(2))

        jobs.cleanup_uploads()

        assert not W9Form.objects.filter(pk=stale.pk).exists()
        assert stale.file_key not in fake_storage.objects
        assert W9Form.objects.filter(pk__in=[fresh.pk, done.pk]).count() == 2

    def test_a_failure_does_not_stop_the_rest(self, make_w9, fake_storage):
        first, second = make_w9(uploaded=False), make_w9(uploaded=False)
        W9Form.objects.update(created_at=days_ago(2))
        fake_storage.failing_deletes.add(first.file_key)

        jobs.cleanup_uploads()

        assert W9Form.objects.filter(pk=first.pk).exists()
        assert not W9Form.objects.filter(pk=second.pk).exists()

    def test_nothing_without_storage(self, make_w9, unconfigured):
        form = make_w9(uploaded=False)
        W9Form.objects.update(created_at=days_ago(2))

        jobs.cleanup_uploads()

        assert W9Form.objects.filter(pk=form.pk).exists()


class Flaky:
    """Make the fake's `delete_prefix` fail `failures` times (a per-key S3 error), then work."""

    def __init__(self, fake_storage, monkeypatch, failures):
        self.calls = 0
        self.failures = failures
        self.real = fake_storage.delete_prefix
        monkeypatch.setattr(fake_storage, 'delete_prefix', self)

    def __call__(self, prefix):
        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError('S3 could not delete 1 object(s): k: AccessDenied')
        return self.real(prefix)


class TestUserDeletion:
    def test_deleting_a_user_deletes_the_rows_and_queues_the_files_deletion(
        self, funded_user, make_w9, fake_storage, django_capture_on_commit_callbacks
    ):
        vendor = make_vendor(funded_user, 'ACME', vetted=True)
        form = make_w9(vendor=vendor)
        prefix = user_prefix(funded_user.pk)
        assert form.file_key.startswith(prefix)

        with django_capture_on_commit_callbacks(execute=True):
            funded_user.delete()

        assert not W9Form.objects.exists()
        assert not Vendor.objects.exists()
        assert not [key for key in fake_storage.objects if key.startswith(prefix)]

    def test_another_users_files_are_not_touched(
        self, funded_user, other_user, make_w9, fake_storage, django_capture_on_commit_callbacks
    ):
        make_w9()
        theirs = create_w9(other_user, fake_storage)

        with django_capture_on_commit_callbacks(execute=True):
            funded_user.delete()

        assert theirs.file_key in fake_storage.objects

    def test_a_failed_cleanup_is_tried_again(
        self, funded_user, make_w9, fake_storage, monkeypatch, caplog
    ):
        """`delete_prefix` raises on a per-key S3 error, the queue never retries a failed task and
        the user row is gone, so the task queues itself again rather than leaking the objects."""
        form = make_w9()
        flaky = Flaky(fake_storage, monkeypatch, failures=2)

        lifecycle.delete_user_storage.call(str(funded_user.pk))

        assert flaky.calls == 3
        assert form.file_key not in fake_storage.objects
        assert 'retrying' in caplog.text

    def test_it_gives_up_after_the_last_retry_and_says_where_the_objects_are(
        self, funded_user, make_w9, fake_storage, monkeypatch, caplog
    ):
        form = make_w9()
        flaky = Flaky(fake_storage, monkeypatch, failures=100)

        lifecycle.delete_user_storage.call(str(funded_user.pk))

        assert flaky.calls == len(lifecycle.USER_STORAGE_RETRY_DELAYS) + 1
        assert form.file_key in fake_storage.objects
        assert 'Giving up' in caplog.text
        assert user_prefix(funded_user.pk) in caplog.text

    def test_the_task_deletes_the_prefix(self, funded_user, make_w9, fake_storage):
        make_w9()

        lifecycle.delete_user_storage.call(str(funded_user.pk))

        assert not fake_storage.objects

    def test_nothing_to_do_without_storage(self, funded_user, unconfigured):
        lifecycle.delete_user_storage.call(str(funded_user.pk))  # does not raise
