"""Shrinking an image attachment (issue #403): `services.shrinking`, against the fake storage and
the real image engine. The races are made by changing the row while the engine "runs"."""

import base64
import hashlib
import io
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import QuerySet
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from PIL import Image

from apps.core import kept_originals
from apps.core.models import CoreSettings
from apps.core.services import image_shrink, image_shrink_child, retention

from ..models import Attachment, Task, TodoAccount
from ..services import (
    AccountFrozenError,
    add_comment,
    attachments,
    complete_upload,
    delete_attachment,
    delete_forever,
    get_account,
    purge_trash,
    shrinking,
    start_upload,
    trash_task,
)
from ..services.storage import attachment_key, user_prefix
from .factories import PNG_BYTES, make_attachment, make_task
from .shrink_support import big_attachment, big_png, noise_image, small_png

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture(autouse=True)
def commit_at_once(monkeypatch):
    """A test runs inside one transaction that never commits, so what the services leave for
    `on_commit` (deleting an object, queueing the shrink) would never run: run it at once, as if
    each `atomic()` block had committed."""
    monkeypatch.setattr(
        'django.db.transaction.on_commit', lambda func, using=None, robust=False: func()
    )


@pytest.fixture
def task(user):
    return make_task(user)


def stored(user) -> int:
    return get_account(user).stored_bytes


def key_of(attachment: Attachment) -> str:
    return attachment.object_key


def run_shrink(attachment_id, file_key):
    """What the queued task does, for a row marked `pending` first (as every real caller does):
    `shrink_attachment` only works on a `pending` file."""
    row = Attachment.objects.get(pk=attachment_id)
    if not shrinking.state_of(row):
        Attachment.objects.filter(pk=attachment_id).update(**shrinking.pending_fields())
    return shrinking.shrink_attachment(attachment_id, file_key)


def shrunk(task, fake_storage, **fields) -> Attachment:
    attachment = big_attachment(task, fake_storage, **fields)
    assert run_shrink(attachment.pk, key_of(attachment)) == shrinking.SHRUNK
    attachment.refresh_from_db()
    return attachment


def retention_days(days: int) -> None:
    CoreSettings.load()
    CoreSettings.objects.filter(pk=1).update(original_retention_days=days)


class TestShrinking:
    def test_the_test_image_is_one_the_engine_shrinks(self):
        assert image_shrink.shrink_image(big_png()).state == image_shrink.SHRUNK

    def test_the_image_is_replaced_by_a_smaller_webp_and_the_original_is_kept(
        self, task, user, fake_storage
    ):
        attachment = big_attachment(task, fake_storage, filename='whiteboard.png')
        original_key = key_of(attachment)
        original_size = attachment.size_bytes
        before = stored(user)

        state = run_shrink(attachment.pk, original_key)

        attachment.refresh_from_db()
        assert state == shrinking.SHRUNK
        assert attachment.filename == 'whiteboard.webp'
        assert attachment.inline_type == attachment.declared_type == 'image/webp'
        assert attachment.size_bytes < original_size * 0.9
        assert attachment.file_key.startswith(f'{attachment_key(user.pk, attachment.pk)}.s')
        assert attachment.object_key == attachment.file_key != original_key
        assert attachment.kept_file_key == original_key
        assert attachment.kept_filename == 'whiteboard.png'
        assert attachment.kept_inline_type == 'image/png'
        assert attachment.kept_size_bytes == original_size
        delta = attachment.kept_until - timezone.now()
        assert timedelta(days=29, hours=23) < delta <= timedelta(days=30)
        assert attachment.shrink['state'] == shrinking.SHRUNK
        assert attachment.shrink['from_bytes'] == original_size
        assert attachment.shrink['to_bytes'] == attachment.size_bytes
        # The checksum is the upload's, both objects exist, and both are billed.
        assert attachment.sha256 == base64.b64encode(hashlib.sha256(big_png()).digest()).decode()
        assert original_key in fake_storage.objects
        assert fake_storage.content_types[attachment.file_key] == 'image/webp'
        assert Image.open(io.BytesIO(fake_storage.objects[attachment.file_key])).format == 'WEBP'
        assert stored(user) == before + attachment.size_bytes
        assert stored(user) == original_size + attachment.size_bytes

    def test_the_thumbnail_address_changes_with_the_file_so_a_cached_redirect_is_not_reused(
        self, task, fake_storage
    ):
        attachment = big_attachment(task, fake_storage)
        first = attachment.cache_version
        assert len(first) == 8

        Attachment.objects.filter(pk=attachment.pk).update(**shrinking.pending_fields())
        shrinking.shrink_attachment(attachment.pk, key_of(attachment))
        attachment.refresh_from_db()
        second = attachment.cache_version
        shrinking.undo(attachment)
        attachment.refresh_from_db()

        assert len({first, second}) == 2
        assert attachment.cache_version == first  # the original's key again: a cached one is right

    def test_shrinking_and_undoing_are_not_in_the_activity_log(self, task, fake_storage):
        from ..models import TaskEvent

        attachment = big_attachment(task, fake_storage)
        before = TaskEvent.objects.count()

        run_shrink(attachment.pk, key_of(attachment))
        attachment.refresh_from_db()
        shrinking.undo(attachment)

        assert TaskEvent.objects.count() == before

    def test_a_thumbnail_is_offered_for_the_webp(self, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        assert attachment.has_thumbnail
        assert attachments.thumbnail_url(attachment)
        assert fake_storage.get_urls[-1]['key'] == attachment.file_key

    def test_with_no_days_the_original_goes_at_once(self, task, user, fake_storage):
        retention_days(0)
        attachment = big_attachment(task, fake_storage)
        original_key = key_of(attachment)

        run_shrink(attachment.pk, original_key)

        attachment.refresh_from_db()
        assert attachment.shrink['state'] == shrinking.SHRUNK
        assert attachment.kept_file_key == '' and attachment.kept_until is None
        assert original_key not in fake_storage.objects
        assert attachment.file_key in fake_storage.objects
        assert stored(user) == attachment.size_bytes
        with pytest.raises(ValidationError, match='no longer kept'):
            shrinking.undo(attachment)

    def test_a_small_image_is_kept_as_it_is(self, task, user, fake_storage):
        attachment = make_attachment(task, fake_storage, data=small_png())
        before = stored(user)

        state = run_shrink(attachment.pk, key_of(attachment))

        attachment.refresh_from_db()
        assert state == shrinking.KEPT
        assert attachment.shrink['state'] == shrinking.KEPT
        assert attachment.file_key == '' and attachment.kept_file_key == ''
        assert attachment.filename == 'photo.png'
        assert stored(user) == before
        assert not [key for key in fake_storage.objects if '.s' in key]

    def test_a_result_that_is_not_enough_smaller_is_kept_as_it_is(
        self, task, fake_storage, monkeypatch
    ):
        monkeypatch.setattr(image_shrink, 'MIN_GAIN', 0.999)
        attachment = big_attachment(task, fake_storage)

        assert run_shrink(attachment.pk, key_of(attachment)) == shrinking.KEPT

    def test_an_animated_image_is_refused_with_the_reason(self, task, fake_storage):
        frames = [noise_image(2100, 40), noise_image(2100, 40)]
        out = io.BytesIO()
        frames[0].save(out, 'WEBP', save_all=True, append_images=frames[1:], duration=50)
        attachment = make_attachment(
            task, fake_storage, data=out.getvalue(), filename='a.webp', inline_type='image/webp'
        )

        state = run_shrink(attachment.pk, key_of(attachment))

        attachment.refresh_from_db()
        assert state == shrinking.REFUSED
        assert attachment.shrink['state'] == shrinking.REFUSED
        assert attachment.shrink['reason'] == image_shrink.ANIMATED

    def test_a_missing_object_is_a_failure_that_is_remembered(self, task, fake_storage):
        attachment = big_attachment(task, fake_storage)
        del fake_storage.objects[key_of(attachment)]

        state = run_shrink(attachment.pk, key_of(attachment))

        attachment.refresh_from_db()
        assert state == shrinking.FAILED
        assert attachment.shrink['state'] == shrinking.FAILED
        assert attachment.file_key == ''

    def test_a_failed_write_leaves_the_file_as_it_was(self, task, user, fake_storage, monkeypatch):
        attachment = big_attachment(task, fake_storage)
        before = stored(user)
        monkeypatch.setattr(
            'apps.todo.services.shrinking.shrunk_key', lambda user_id, attachment_id: 'todo/x/y'
        )
        fake_storage.failing_puts.add('todo/x/y')

        state = run_shrink(attachment.pk, key_of(attachment))

        attachment.refresh_from_db()
        assert state == shrinking.FAILED
        assert attachment.file_key == '' and attachment.kept_file_key == ''
        assert stored(user) == before

    def test_the_type_is_decided_by_the_bytes(self, task, fake_storage):
        """A file that says it is a PNG but is text is refused by the engine."""
        attachment = make_attachment(
            task,
            fake_storage,
            data=b'just some text ' * 100,
            inline_type='image/png',
            filename='fake.png',
        )

        assert run_shrink(attachment.pk, key_of(attachment)) == shrinking.REFUSED

    @pytest.mark.parametrize('change', ['deleted', 'trashed', 'replaced', 'shrunk_already'])
    def test_a_row_changed_while_the_engine_ran_is_left_alone(
        self, change, task, user, fake_storage, monkeypatch
    ):
        attachment = big_attachment(task, fake_storage)
        original_key = key_of(attachment)
        real = image_shrink.shrink_image

        def meanwhile(data):
            outcome = real(data)
            if change == 'deleted':
                Attachment.objects.filter(pk=attachment.pk).delete()
            elif change == 'trashed':
                trash_task(task)
            elif change == 'replaced':
                Attachment.objects.filter(pk=attachment.pk).update(file_key='todo/other/key')
            else:
                Attachment.objects.filter(pk=attachment.pk).update(kept_file_key='todo/kept')
            return outcome

        monkeypatch.setattr(image_shrink, 'shrink_image', meanwhile)
        before = stored(user)
        objects_before = set(fake_storage.objects)

        assert run_shrink(attachment.pk, original_key) is None

        # The object it wrote is deleted again and nothing was counted.
        assert set(fake_storage.objects) == objects_before
        assert stored(user) == before
        if change != 'deleted':
            attachment.refresh_from_db()
            assert attachment.kept_size_bytes == 0
            assert attachment.shrink['state'] == shrinking.PENDING  # `run_and_settle` settles it

    def test_it_does_nothing_for_a_key_the_row_does_not_hold(self, task, fake_storage):
        attachment = big_attachment(task, fake_storage)
        original_key = key_of(attachment)

        assert run_shrink(attachment.pk, 'todo/not/its/key') is None
        assert run_shrink(attachment.pk, original_key) == 'shrunk'
        # Shrunk already: asking for the old key again changes nothing.
        assert run_shrink(attachment.pk, original_key) is None

    def test_a_pending_file_that_cannot_be_shrunk_is_taken_out_of_pending(self, task, fake_storage):
        attachment = big_attachment(task, fake_storage, shrink=shrinking.pending_state())
        trash_task(task)

        assert shrinking.run_and_settle(attachment.pk, key_of(attachment)) is None

        attachment.refresh_from_db()
        assert attachment.shrink == {}

    def test_a_task_that_raises_does_not_leave_the_file_pending(
        self, task, fake_storage, monkeypatch
    ):
        attachment = big_attachment(task, fake_storage, shrink=shrinking.pending_state())

        def boom(data):
            raise RuntimeError('boom')

        monkeypatch.setattr(image_shrink, 'shrink_image', boom)

        assert shrinking.run_and_settle(attachment.pk, key_of(attachment)) is None
        attachment.refresh_from_db()
        assert attachment.shrink == {}

    def test_it_runs_while_storage_is_paused(self, task, user, fake_storage):
        """A shrink only lowers what is stored."""
        TodoAccount.objects.filter(pk=user.pk).update(frozen_at=timezone.now())
        attachment = big_attachment(task, fake_storage)

        assert run_shrink(attachment.pk, key_of(attachment)) == 'shrunk'


class TestWhatCanBeShrunk:
    def test_the_rules(self, task, fake_storage):
        image = make_attachment(task, fake_storage, data=small_png())
        pdf = make_attachment(task, fake_storage, data=b'%PDF-1.7', inline_type='application/pdf')
        text = make_attachment(task, fake_storage, data=b'hello', inline_type='')
        pending = make_attachment(task, fake_storage, data=PNG_BYTES, uploaded=False)
        heic = make_attachment(task, fake_storage, data=b'x', inline_type='', filename='IMG_1.HEIC')
        heic_claimed = make_attachment(
            task, fake_storage, data=b'x', inline_type='', declared_type='image/heif'
        )

        assert shrinking.shrinkable(image)
        assert not shrinking.shrinkable(pdf)
        assert not shrinking.shrinkable(text)
        assert not shrinking.shrinkable(pending)
        assert shrinking.shrinkable(heic) and shrinking.shrinkable(heic_claimed)

    def test_not_on_a_trashed_task_and_not_once_shrunk(self, task, fake_storage):
        attachment = shrunk(task, fake_storage)
        assert not shrinking.shrinkable(attachment)
        other = make_attachment(make_task(task.user), fake_storage, data=small_png())
        trash_task(other.task)
        other.task.refresh_from_db()
        assert not shrinking.shrinkable(other, other.task)

    @pytest.mark.parametrize(
        ('state', 'offered'),
        [
            ({}, True),
            ({'state': 'failed'}, True),
            ({'state': 'undone'}, True),
            ({'state': 'pending'}, False),
            ({'state': 'kept'}, False),
            ({'state': 'refused'}, False),
            ({'state': 'shrunk'}, False),
        ],
    )
    def test_the_button_is_offered_for_a_file_never_tried_failed_or_undone(
        self, state, offered, task, fake_storage
    ):
        attachment = make_attachment(task, fake_storage, data=small_png(), shrink=state)

        assert shrinking.can_shrink(attachment) is offered

    @pytest.mark.parametrize(
        ('state', 'message'),
        [
            ({'state': 'pending'}, 'already being shrunk'),
            ({'state': 'kept'}, 'as small as it gets'),
            ({'state': 'refused'}, 'cannot be shrunk'),
            ({'state': 'shrunk'}, 'already shrunk'),
        ],
    )
    def test_the_refusals_say_why(self, state, message, task, fake_storage):
        attachment = make_attachment(task, fake_storage, data=small_png(), shrink=state)

        with pytest.raises(ValidationError, match=message):
            shrinking.check_shrink(attachment)

    def test_a_pdf_and_a_trashed_task_and_a_pending_upload_are_refused(self, task, fake_storage):
        pdf = make_attachment(task, fake_storage, data=b'%PDF-1.7', inline_type='application/pdf')
        pending = make_attachment(task, fake_storage, data=PNG_BYTES, uploaded=False)
        with pytest.raises(ValidationError, match='Only a JPEG'):
            shrinking.check_shrink(pdf)
        with pytest.raises(ValidationError, match='still uploading'):
            shrinking.check_shrink(pending)
        image = make_attachment(task, fake_storage, data=small_png())
        trash_task(task)
        task.refresh_from_db()
        with pytest.raises(ValidationError, match='Restore the task'):
            shrinking.check_shrink(image, task)


class TestByHand:
    def test_request_marks_it_pending_and_queues_the_shrink(self, task, fake_storage):
        attachment = big_attachment(task, fake_storage)

        shrinking.request_shrink(attachment)

        # The task ran (the test backend is immediate): the file is shrunk.
        attachment.refresh_from_db()
        assert attachment.shrink['state'] == shrinking.SHRUNK

    def test_request_refuses_again_under_the_lock(self, task, fake_storage):
        attachment = big_attachment(task, fake_storage)
        Attachment.objects.filter(pk=attachment.pk).update(shrink={'state': 'pending'})

        with pytest.raises(ValidationError, match='already being shrunk'):
            shrinking.request_shrink(attachment)

    def test_a_failed_one_can_be_tried_again(self, task, fake_storage):
        attachment = big_attachment(task, fake_storage, shrink={'state': 'failed'})

        shrinking.request_shrink(attachment)

        attachment.refresh_from_db()
        assert attachment.shrink['state'] == shrinking.SHRUNK


@pytest.mark.auto_shrink
class TestAutomatically:
    def upload(self, task, fake_storage, data, *, shrink=None, name='photo.png', **kwargs):
        ticket = start_upload(
            task,
            filename=name,
            size=len(data),
            declared_type='image/png',
            checksum_sha256=base64.b64encode(hashlib.sha256(data).digest()).decode(),
            shrink=shrink,
            **kwargs,
        )
        fake_storage.seed(attachment_key(task.user_id, ticket.attachment.pk), data)
        return ticket.attachment

    def test_an_upload_with_the_box_ticked_is_shrunk_once_completed(self, task, fake_storage):
        attachment = self.upload(task, fake_storage, big_png(), shrink=True)
        assert attachment.shrink_requested

        complete_upload(attachment)

        attachment.refresh_from_db()
        assert attachment.shrink['state'] == shrinking.SHRUNK
        assert attachment.filename == 'photo.webp'

    def test_unticked_it_is_left_as_it_is(self, task, fake_storage):
        attachment = self.upload(task, fake_storage, big_png(), shrink=False)

        complete_upload(attachment)

        attachment.refresh_from_db()
        assert attachment.shrink == {} and attachment.filename == 'photo.png'
        assert shrinking.can_shrink(attachment)  # still available by hand

    def test_left_out_the_choice_is_the_accounts(self, task, user, fake_storage):
        account = get_account(user)
        account.shrink_new_images = False
        account.save()
        off = self.upload(task, fake_storage, big_png())
        account.shrink_new_images = True
        account.save()
        on = self.upload(task, fake_storage, big_png())

        assert off.shrink_requested is False and on.shrink_requested is True

    def test_a_file_that_is_not_an_image_is_not_queued(self, task, fake_storage):
        data = b'%PDF-1.7 ' + b'x' * 100
        attachment = self.upload(task, fake_storage, data, shrink=True, name='a.pdf')

        complete_upload(attachment)

        attachment.refresh_from_db()
        assert attachment.shrink == {}

    def test_a_comment_draft_is_shrunk_too(self, task, fake_storage):
        attachment = self.upload(task, fake_storage, big_png(), shrink=True, for_comment=True)

        complete_upload(attachment)

        draft = Attachment.objects.get(pk=attachment.pk)
        assert draft.for_comment and draft.shrink['state'] == shrinking.SHRUNK

    def test_the_row_is_pending_until_the_task_has_run(self, task, fake_storage, monkeypatch):
        """Queued, not yet run: the row says so, which is what the list polls on."""
        attachment = self.upload(task, fake_storage, big_png(), shrink=True)
        queued = []
        monkeypatch.setattr(shrinking, 'queue_pending', lambda *args: queued.append(args))

        complete_upload(attachment)

        attachment.refresh_from_db()
        assert attachment.shrink['state'] == shrinking.PENDING
        assert queued == [(attachment.pk, attachment_key(task.user_id, attachment.pk))]


class TestUndo:
    def test_the_original_comes_back(self, task, user, fake_storage):
        attachment = shrunk(
            task, fake_storage, filename='whiteboard.png', declared_type='image/png'
        )
        shrunk_key = attachment.file_key
        shrunk_size = attachment.size_bytes
        original_key = attachment.kept_file_key
        before = stored(user)

        shrinking.undo(attachment)

        attachment.refresh_from_db()
        assert attachment.filename == 'whiteboard.png'
        assert attachment.object_key == original_key
        assert attachment.size_bytes == len(big_png())
        assert attachment.inline_type == 'image/png' and attachment.declared_type == 'image/png'
        assert attachment.kept_file_key == '' and attachment.kept_size_bytes == 0
        assert attachment.kept_until is None
        assert attachment.shrink['state'] == shrinking.UNDONE
        assert shrunk_key not in fake_storage.objects
        assert original_key in fake_storage.objects
        assert stored(user) == before - shrunk_size == len(big_png())

    def test_a_name_given_to_the_shrunk_file_is_kept_with_the_originals_extension(
        self, task, fake_storage
    ):
        attachment = shrunk(task, fake_storage)
        attachments.rename_attachment(attachment, 'Whiteboard notes')
        attachment.refresh_from_db()
        assert attachment.filename == 'Whiteboard notes.webp'

        shrinking.undo(attachment)

        attachment.refresh_from_db()
        assert attachment.filename == 'Whiteboard notes.png'

    def test_it_is_refused_with_no_original_or_on_a_trashed_task(self, task, fake_storage):
        plain = make_attachment(task, fake_storage, data=small_png())
        with pytest.raises(ValidationError, match='no longer kept'):
            shrinking.undo(plain)
        attachment = shrunk(task, fake_storage)
        trash_task(task)
        with pytest.raises(ValidationError, match='Restore the task'):
            shrinking.undo(attachment)

    def test_it_works_while_storage_is_paused(self, task, user, fake_storage):
        attachment = shrunk(task, fake_storage)
        TodoAccount.objects.filter(pk=user.pk).update(frozen_at=timezone.now())

        shrinking.undo(attachment)

        attachment.refresh_from_db()
        assert attachment.shrink['state'] == shrinking.UNDONE

    def test_an_undone_file_is_not_shrunk_by_itself_but_can_be_by_hand(self, task, fake_storage):
        attachment = shrunk(task, fake_storage)
        shrinking.undo(attachment)
        attachment.refresh_from_db()

        assert shrinking.state_of(attachment) == shrinking.UNDONE
        assert shrinking.can_shrink(attachment)
        shrinking.request_shrink(attachment)
        attachment.refresh_from_db()
        assert attachment.shrink['state'] == shrinking.SHRUNK


class TestDownloadingTheOriginal:
    def test_the_url_is_the_kept_object_under_its_restored_name(self, task, fake_storage):
        attachment = shrunk(task, fake_storage, filename='whiteboard.png')

        attachments.download_url(attachment, original=True)

        link = fake_storage.get_urls[-1]
        assert link['key'] == attachment.kept_file_key
        assert link['filename'] == 'whiteboard.png'
        assert link['disposition'] == 'attachment'
        assert link['content_type'] == 'image/png'

    def test_it_is_refused_once_the_original_is_gone(self, task, fake_storage):
        attachment = shrunk(task, fake_storage)
        shrinking.delete_kept(attachment.pk, force=True)
        attachment.refresh_from_db()

        with pytest.raises(ValidationError, match='no longer kept'):
            attachments.download_url(attachment, original=True)

    def test_it_is_refused_like_any_download_while_paused(self, task, user, fake_storage):
        attachment = shrunk(task, fake_storage)
        TodoAccount.objects.filter(pk=user.pk).update(frozen_at=timezone.now())

        with pytest.raises(AccountFrozenError):
            attachments.download_url(attachment, original=True)


class TestPurgingOriginals:
    def test_a_kept_original_goes_when_its_time_has_passed(self, task, user, fake_storage):
        attachment = shrunk(task, fake_storage)
        original_key = attachment.kept_file_key
        before = stored(user)
        Attachment.objects.filter(pk=attachment.pk).update(
            kept_until=timezone.now() - timedelta(minutes=1)
        )

        assert shrinking.purge_expired_originals() == 1

        attachment.refresh_from_db()
        assert attachment.kept_file_key == '' and attachment.kept_size_bytes == 0
        assert attachment.shrink['state'] == shrinking.SHRUNK
        assert original_key not in fake_storage.objects
        assert attachment.file_key in fake_storage.objects
        assert stored(user) == before - len(big_png())

    def test_one_not_due_is_left(self, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        assert shrinking.purge_expired_originals() == 0
        assert not shrinking.delete_kept(attachment.pk)
        attachment.refresh_from_db()
        assert attachment.kept_file_key in fake_storage.objects

    def test_the_job_runs_it(self, task, fake_storage):
        from .. import jobs

        attachment = shrunk(task, fake_storage)
        Attachment.objects.filter(pk=attachment.pk).update(
            kept_until=timezone.now() - timedelta(days=1)
        )

        jobs.purge_kept_originals()

        attachment.refresh_from_db()
        assert attachment.kept_file_key == ''

    def test_a_failed_object_delete_does_not_stop_the_rest(self, task, user, fake_storage):
        first = shrunk(task, fake_storage)
        second = shrunk(make_task(user), fake_storage)
        Attachment.objects.filter(pk__in=[first.pk, second.pk]).update(
            kept_until=timezone.now() - timedelta(days=1)
        )
        failing = first.kept_file_key
        fake_storage.failing_deletes.add(failing)

        # Both rows forget their original (an object left behind is an orphan, never a row
        # pointing at a file that is gone); the failure is logged.
        assert shrinking.purge_expired_originals() == 2

        for row in (first, second):
            row.refresh_from_db()
            assert row.kept_file_key == ''
        assert failing in fake_storage.objects
        assert second.kept_file_key not in fake_storage.objects


class TestEveryDeletePathDeletesTheKeptOriginal:
    def test_deleting_the_attachment(self, task, user, fake_storage):
        attachment = shrunk(task, fake_storage)
        keys = [attachment.file_key, attachment.kept_file_key]

        delete_attachment(attachment)

        assert not Attachment.objects.filter(pk=attachment.pk).exists()
        assert all(key not in fake_storage.objects for key in keys)
        assert stored(user) == 0

    def test_deleting_the_task_for_good(self, task, user, fake_storage):
        attachment = shrunk(task, fake_storage)
        other = make_attachment(task, fake_storage, data=small_png(), filename='b.png')
        keys = [attachment.file_key, attachment.kept_file_key, key_of(other)]
        trash_task(task)

        delete_forever(task)

        assert not Attachment.objects.exists()
        assert all(key not in fake_storage.objects for key in keys)
        assert stored(user) == 0

    def test_purging_the_trash(self, task, user, fake_storage):
        attachment = shrunk(task, fake_storage)
        keys = [attachment.file_key, attachment.kept_file_key]
        trash_task(task)
        Task.objects.filter(pk=task.pk).update(deleted_at=timezone.now() - timedelta(days=400))

        purge_trash()

        assert not Attachment.objects.exists()
        assert all(key not in fake_storage.objects for key in keys)
        assert stored(user) == 0

    def test_discarding_a_comment_draft(self, task, user, fake_storage):
        attachment = shrunk(task, fake_storage, for_comment=True)
        keys = [attachment.file_key, attachment.kept_file_key]

        attachments.discard_draft(attachment)

        assert all(key not in fake_storage.objects for key in keys)
        assert stored(user) == 0

    def test_removing_a_file_from_a_comment(self, task, user, fake_storage):
        attachment = shrunk(task, fake_storage, for_comment=True)
        comment = add_comment(task, user, 'with a picture', [str(attachment.pk)])
        keys = [attachment.file_key, attachment.kept_file_key]

        attachments.remove_from_comment(comment, [attachment.pk])

        assert all(key not in fake_storage.objects for key in keys)
        assert stored(user) == 0

    def test_a_file_unsaved_for_a_day(self, task, user, fake_storage):
        attachment = shrunk(task, fake_storage, for_comment=True)
        Attachment.objects.filter(pk=attachment.pk).update(
            created_at=timezone.now() - timedelta(days=2)
        )
        keys = [attachment.file_key, attachment.kept_file_key]

        assert attachments.abandon_comment_files() == 1

        assert all(key not in fake_storage.objects for key in keys)
        assert stored(user) == 0

    def test_a_shrink_landing_while_the_attachment_is_deleted_leaves_no_object(
        self, task, user, fake_storage
    ):
        """The delete read the row before the shrink swapped the file: the new object goes too."""
        attachment = big_attachment(task, fake_storage)
        original_key = key_of(attachment)
        real_delete = fake_storage.delete_object
        swapped = []

        def delete_and_shrink(key):
            if not swapped:  # the first object the delete touches: a shrink lands now
                swapped.append(run_shrink(attachment.pk, original_key))
            real_delete(key)

        fake_storage.delete_object = delete_and_shrink

        delete_attachment(attachment)

        assert swapped == [shrinking.SHRUNK]
        assert not Attachment.objects.filter(pk=attachment.pk).exists()
        assert not [key for key in fake_storage.objects if key.startswith(user_prefix(user.pk))]
        assert stored(user) == 0


def age_pending(attachment, minutes: int = 45) -> None:
    """Make a pending file look queued `minutes` ago."""
    Attachment.objects.filter(pk=attachment.pk).update(
        shrink_pending_at=timezone.now() - timedelta(minutes=minutes)
    )


class TestResumingLostShrinks:
    def test_a_file_pending_for_a_while_is_queued_again(self, task, fake_storage):
        stale = big_attachment(task, fake_storage, shrink=shrinking.pending_state())
        age_pending(stale)
        fresh = big_attachment(task, fake_storage, shrink=shrinking.pending_state())
        Attachment.objects.filter(pk=fresh.pk).update(shrink_pending_at=timezone.now())

        assert shrinking.resume_stale_pending() == 1

        stale.refresh_from_db()
        fresh.refresh_from_db()
        assert stale.shrink['state'] == shrinking.SHRUNK
        assert stale.shrink_pending_at is None
        assert fresh.shrink['state'] == shrinking.PENDING

    def test_the_window_is_half_an_hour(self, task, fake_storage):
        assert shrinking.STALE_PENDING == timedelta(minutes=30)
        almost = big_attachment(task, fake_storage, shrink=shrinking.pending_state())
        age_pending(almost, minutes=29)

        assert shrinking.resume_stale_pending() == 0

    def test_it_looks_in_sql_at_the_indexed_column_not_at_every_row(self, task, fake_storage):
        field = Attachment._meta.get_field('shrink_pending_at')  # ty: ignore[missing-attribute]
        assert field.db_index
        big_attachment(task, fake_storage)  # never pending: not even read
        old = big_attachment(task, fake_storage, shrink=shrinking.pending_state())
        age_pending(old)
        with CaptureQueriesContext(connection) as queries:
            shrinking.resume_stale_pending()

        first = queries.captured_queries[0]['sql']
        assert 'shrink_pending_at' in first and 'LIMIT' in first

    def test_the_job_runs_it(self, task, fake_storage):
        from .. import jobs

        stale = big_attachment(task, fake_storage, shrink=shrinking.pending_state())
        age_pending(stale, minutes=60)

        jobs.resume_shrinks()

        stale.refresh_from_db()
        assert stale.shrink['state'] == shrinking.SHRUNK

    def test_a_file_settled_meanwhile_is_not_queued(self, task, fake_storage):
        done = big_attachment(task, fake_storage, shrink={'state': 'kept'})
        age_pending(done)  # a stale stamp on a row that is no longer pending

        assert shrinking.resume_stale_pending() == 0


class Died(BaseException):
    """The worker is killed in the middle of the decode (nothing in the task catches it)."""


class TestAttempts:
    def test_the_attempt_is_recorded_and_committed_before_the_file_is_decoded(
        self, task, fake_storage, monkeypatch
    ):
        attachment = big_attachment(task, fake_storage, shrink=shrinking.pending_state())
        seen = {}

        def dies(data):
            row = Attachment.objects.get(pk=attachment.pk)
            seen.update(row.shrink)
            raise Died

        monkeypatch.setattr(image_shrink_child, 'shrink_in_child', dies)

        with pytest.raises(Died):
            shrinking.shrink_attachment(attachment.pk, key_of(attachment))

        assert seen['state'] == shrinking.PENDING
        assert seen['attempts'] == 1 and seen['started_at']
        attachment.refresh_from_db()
        assert attachment.shrink['attempts'] == 1  # still there: nothing rolled it back

    def test_a_file_that_keeps_killing_the_worker_is_tried_twice_and_then_given_up_on(
        self, task, fake_storage, monkeypatch
    ):
        attachment = big_attachment(task, fake_storage, shrink=shrinking.pending_state())
        decoded = []

        def dies(data):
            decoded.append(1)
            raise Died

        monkeypatch.setattr(image_shrink_child, 'shrink_in_child', dies)

        for expected in (1, 2):  # the task, killed; the job queues it again, killed again
            with pytest.raises(Died):
                shrinking.shrink_attachment(attachment.pk, key_of(attachment))
            attachment.refresh_from_db()
            assert attachment.shrink['attempts'] == expected
            age_pending(attachment)
            if expected == 1:
                # Queued again by the job (its task dies in the same way, here: the job logs it).
                assert shrinking.resume_stale_pending() == 1
                attachment.refresh_from_db()
                assert attachment.shrink['attempts'] == 2
                break

        age_pending(attachment)
        assert shrinking.resume_stale_pending() == 0  # given up, not queued

        attachment.refresh_from_db()
        assert attachment.shrink['state'] == shrinking.FAILED
        assert attachment.shrink['error'] == shrinking.GAVE_UP
        assert attachment.shrink_pending_at is None
        assert len(decoded) == 2  # the hostile file was decoded twice, never a third time
        assert shrinking.can_shrink(attachment)  # the button still offers a hand-made retry

    def test_a_task_that_finds_the_attempts_spent_does_not_decode(
        self, task, fake_storage, monkeypatch
    ):
        attachment = big_attachment(
            task, fake_storage, shrink=shrinking.pending_state(shrinking.MAX_ATTEMPTS)
        )

        def boom(data):
            raise AssertionError('the file was decoded')

        monkeypatch.setattr(image_shrink_child, 'shrink_in_child', boom)

        assert run_shrink(attachment.pk, key_of(attachment)) == shrinking.FAILED

        attachment.refresh_from_db()
        assert attachment.shrink['error'] == shrinking.GAVE_UP

    def test_a_hand_made_retry_starts_counting_again(self, task, fake_storage):
        attachment = big_attachment(
            task, fake_storage, shrink={'state': 'failed', 'error': shrinking.GAVE_UP}
        )

        shrinking.request_shrink(attachment)

        attachment.refresh_from_db()
        assert attachment.shrink['state'] == shrinking.SHRUNK  # the queued task ran at once

    def test_the_job_gives_up_without_a_task_for_a_pending_row_that_is_gone(
        self, task, fake_storage
    ):
        attachment = big_attachment(
            task, fake_storage, shrink=shrinking.pending_state(shrinking.MAX_ATTEMPTS)
        )
        age_pending(attachment)
        Attachment.objects.filter(pk=attachment.pk).update(uploaded=False)

        assert shrinking.resume_stale_pending() == 0  # not an uploaded file: left alone


class TestTheChildProcess:
    def test_the_engine_is_run_through_the_sandbox_runner(self, task, fake_storage, monkeypatch):
        attachment = big_attachment(task, fake_storage)
        calls = []
        real = image_shrink_child.shrink_in_child

        def spy(data):
            calls.append(len(data))
            return real(data)

        monkeypatch.setattr(image_shrink_child, 'shrink_in_child', spy)

        assert run_shrink(attachment.pk, key_of(attachment)) == shrinking.SHRUNK
        assert calls == [attachment.size_bytes]

    def test_a_file_over_the_childs_budget_is_refused_for_good(
        self, task, fake_storage, monkeypatch
    ):
        attachment = big_attachment(task, fake_storage)
        monkeypatch.setattr(
            image_shrink_child,
            'shrink_in_child',
            lambda data: image_shrink.Outcome(
                image_shrink.REFUSED, len(data), reason=image_shrink.TOO_COMPLEX
            ),
        )

        assert run_shrink(attachment.pk, key_of(attachment)) == shrinking.REFUSED

        attachment.refresh_from_db()
        assert attachment.shrink['reason'] == image_shrink.TOO_COMPLEX
        assert not shrinking.can_shrink(attachment)
        info = shrinking.describe(attachment, task_=task)
        assert info is not None and info['reason'] == 'it is too large or complex to shrink'

    def test_a_child_that_failed_is_a_failed_shrink_the_user_can_try_again(
        self, task, fake_storage, monkeypatch
    ):
        attachment = big_attachment(task, fake_storage)

        def broken(data):
            raise image_shrink_child.ShrinkChildError('no')

        monkeypatch.setattr(image_shrink_child, 'shrink_in_child', broken)

        assert run_shrink(attachment.pk, key_of(attachment)) == shrinking.FAILED

        attachment.refresh_from_db()
        assert attachment.shrink['state'] == shrinking.FAILED
        assert attachment.shrink['error'] == 'child_failed'
        assert attachment.shrink_pending_at is None
        assert shrinking.can_shrink(attachment)

    def test_a_colour_format_the_engine_will_not_guess_has_its_own_wording(
        self, task, fake_storage
    ):
        from PIL import Image

        out = io.BytesIO()
        Image.new('I;16', (2500, 100)).save(out, 'PNG')
        attachment = make_attachment(
            task, fake_storage, data=out.getvalue(), inline_type='image/png', filename='x.png'
        )

        assert run_shrink(attachment.pk, key_of(attachment)) == shrinking.REFUSED

        attachment.refresh_from_db()
        info = shrinking.describe(attachment, task_=task)
        assert attachment.shrink['reason'] == image_shrink.UNSUPPORTED_MODE
        assert info is not None and info['reason'] == 'its colour format is not supported'


class TestAStaleTaskDoesNothing:
    def test_a_second_task_after_undo_leaves_the_file_undone(self, task, user, fake_storage):
        """Queued twice (the job after a backed-up queue, or a redelivery): the first shrinks, the
        person undoes it, the second must not shrink the file again."""
        attachment = big_attachment(task, fake_storage, shrink=shrinking.pending_state())
        original_key = key_of(attachment)
        assert shrinking.run_and_settle(attachment.pk, original_key) == shrinking.SHRUNK
        attachment.refresh_from_db()
        shrinking.undo(attachment)
        objects = set(fake_storage.objects)
        before = stored(user)

        assert shrinking.run_and_settle(attachment.pk, original_key) is None

        attachment.refresh_from_db()
        assert attachment.shrink['state'] == shrinking.UNDONE
        assert attachment.object_key == original_key and attachment.kept_file_key == ''
        assert set(fake_storage.objects) == objects  # no new object
        assert stored(user) == before

    @pytest.mark.parametrize('state', ['kept', 'refused', 'failed'])
    def test_a_settled_file_is_not_read_or_decoded_again(
        self, state, task, fake_storage, monkeypatch
    ):
        attachment = big_attachment(task, fake_storage, shrink={'state': state})

        def boom(*args, **kwargs):
            raise AssertionError('the file was read')

        fake_storage.get_object_bytes = boom

        assert shrinking.run_and_settle(attachment.pk, key_of(attachment)) is None

        attachment.refresh_from_db()
        assert attachment.shrink['state'] == state  # left as it was, not taken out of anything

    def test_a_row_undone_while_the_engine_ran_is_not_swapped(
        self, task, fake_storage, monkeypatch
    ):
        """The state is checked again under the lock, not just on entry."""
        attachment = big_attachment(task, fake_storage, shrink=shrinking.pending_state())
        real = image_shrink_child.shrink_in_child

        def meanwhile(data):
            outcome = real(data)
            Attachment.objects.filter(pk=attachment.pk).update(shrink={'state': 'undone'})
            return outcome

        monkeypatch.setattr(image_shrink_child, 'shrink_in_child', meanwhile)
        objects = set(fake_storage.objects)

        assert shrinking.shrink_attachment(attachment.pk, key_of(attachment)) is None

        attachment.refresh_from_db()
        assert attachment.shrink == {'state': 'undone'} and attachment.file_key == ''
        assert set(fake_storage.objects) == objects

    def test_a_state_recorded_for_a_file_no_longer_pending_is_dropped(self, task, fake_storage):
        attachment = big_attachment(task, fake_storage, shrink={'state': 'undone'})

        shrinking._record(attachment.pk, key_of(attachment), {'state': shrinking.KEPT})

        attachment.refresh_from_db()
        assert attachment.shrink == {'state': 'undone'}


class TestLockOrder:
    """Every write that moves `stored_bytes` locks the user's `TodoAccount` row before the
    attachment's, as `delete_forever` (account, then the task's attachments) does; the other order
    could deadlock on PostgreSQL. SQLite has no row locks, so this records the order the locks are
    asked for (as `test_blocker_locking.TestLockOrder` does)."""

    @pytest.fixture
    def locks(self, monkeypatch) -> list[str]:
        recorded: list[str] = []
        real = QuerySet.select_for_update

        def recording(self, *args, **kwargs):
            recorded.append(self.model.__name__)
            return real(self, *args, **kwargs)

        monkeypatch.setattr(QuerySet, 'select_for_update', recording)
        return recorded

    @staticmethod
    def assert_account_first(locks: list[str]) -> None:
        assert 'TodoAccount' in locks and 'Attachment' in locks
        assert locks.index('TodoAccount') < locks.index('Attachment')

    def test_the_swap(self, task, fake_storage, locks):
        attachment = big_attachment(task, fake_storage, shrink=shrinking.pending_state())
        locks.clear()

        assert shrinking.shrink_attachment(attachment.pk, key_of(attachment)) == 'shrunk'

        # `_begin_attempt` locks only the attachment, in a transaction of its own; the swap's is
        # the last transaction, which takes the account first.
        swap = locks[locks.index('TodoAccount') :]
        self.assert_account_first(swap)

    def test_undo(self, task, fake_storage, locks):
        attachment = shrunk(task, fake_storage)
        locks.clear()

        shrinking.undo(attachment)

        assert locks[:2] == ['TodoAccount', 'Attachment']

    def test_deleting_the_kept_original(self, task, fake_storage, locks):
        attachment = shrunk(task, fake_storage)
        locks.clear()

        assert shrinking.delete_kept(attachment.pk, force=True)

        assert locks[:2] == ['TodoAccount', 'Attachment']

    def test_the_daily_purge(self, task, fake_storage, locks):
        attachment = shrunk(task, fake_storage)
        Attachment.objects.filter(pk=attachment.pk).update(
            kept_until=timezone.now() - timedelta(days=1)
        )
        locks.clear()

        assert shrinking.purge_expired_originals() == 1

        assert locks.index('TodoAccount') < locks.index('Attachment')

    def test_deleting_an_attachment(self, task, fake_storage, locks):
        attachment = shrunk(task, fake_storage)
        locks.clear()

        delete_attachment(attachment)

        assert locks[:2] == ['TodoAccount', 'Attachment']

    def test_deleting_a_task_for_good_already_did(self, task, fake_storage, locks):
        shrunk(task, fake_storage)
        trash_task(task)
        locks.clear()

        delete_forever(task)

        self.assert_account_first(locks)


class TestTheWebsiteFollowsTheSetting:
    def test_an_upload_started_by_the_website_follows_the_account_setting(self, task):
        ticket = start_upload(
            task,
            filename='a.png',
            size=10,
            declared_type='image/png',
            checksum_sha256='A' * 43 + '=',
        )

        assert ticket.attachment.shrink_requested is True


class TestTheSettingAcrossApps:
    def test_to_do_is_registered_with_core(self):
        assert 'todo' in [use.label for use in kept_originals.registered()]

    def test_changing_the_days_moves_the_date_of_the_originals_kept(self, task, fake_storage):
        attachment = shrunk(task, fake_storage)
        before = attachment.kept_until
        assert before is not None

        assert (retention.set_retention(10) or 0) >= 1

        attachment.refresh_from_db()
        assert attachment.kept_until == before - timedelta(days=20)

    def test_lowering_it_counts_what_would_expire(self, task, fake_storage):
        shrunk(task, fake_storage)

        assert retention.originals_expiring(0) >= 1
        assert retention.originals_expiring(60) == 0
        assert retention.kept_original_count() >= 1

    def test_the_column_defaults_exist_in_the_database(self, db):
        """The previous release's container keeps inserting while the migration runs (#102)."""
        for name in ('file_key', 'shrink', 'shrink_requested', 'kept_file_key', 'kept_size_bytes'):
            assert Attachment._meta.get_field(name).db_default is not None  # ty: ignore[missing-attribute]
        field = TodoAccount._meta.get_field('shrink_new_images')  # ty: ignore[missing-attribute]
        assert field.db_default is True and field.default is True
