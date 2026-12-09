"""Shrinking an attachment's image to save storage, and undoing it (issue #403).

**What happens.** A sniffed JPEG, PNG, WebP or HEIC attachment is read from storage and handed to
`apps.core.services.image_shrink`, in this process (the worker of the `receipts` queue, the queue
for slow document work; a hostile file is bounded by the engine's 50 megapixel limit and the size
cap of the upload, not by a child process). A result at least 10% smaller is a **WebP** written
under a new key (`storage.shrunk_key`) and the row is switched to it in one transaction: the
columns of the file it replaces move to the `kept_*` columns and the name's extension becomes
`.webp`. The original is **kept** for the site's `CoreSettings.original_retention_days` (core's
setting, 0 to 365, 0 = deleted at once, no undo; `apps.core.services.retention.set_retention`
moves the originals kept, in every app, when it changes: `KEPT_ORIGINALS` registers these in
`apps.core.kept_originals`) and **billed** while it is: `stored_bytes` counts both files until
`delete_kept` removes the original (the daily `todo.purge_kept_originals` job, or at once for 0).
Shrinking itself is free. A shrink is housekeeping of a file, not a change to the task, so it is
**not** in the task's activity log.

**Never bigger, never lost.** A file that is small already, or does not come out 10% smaller, an
animated one, one of too many pixels or one that can't be read is left as it is and the row says
why (`shrink`: state `kept`, `refused`, `failed`), never retried by itself. A kept original is
forgotten (its columns cleared) in the same transaction that stops billing it, and its object is
deleted after commit: an object left behind by a failed delete is an orphan, never a row pointing
at a file that is gone.

**When.** Automatically once an upload is verified (`attachments.complete_upload`) or an emailed
file is stored (`inbound`), when the file was uploaded with the "Shrink images" box ticked
(`Attachment.shrink_requested`, the account's `shrink_new_images` unless the upload said
otherwise): `wanted` is that one decision. By hand with the **Shrink** button, for a file never
tried, one that failed and one whose shrink was undone (`request_shrink`). Files uploaded before
this feature are never shrunk by themselves. A file is `pending` from the moment it is queued
until the task has run; tasks name the file **by its key**, so a row that changed meanwhile is
left alone. `resume_stale_pending` queues again the ones whose task was lost.

**Undo** (`undo`) puts the original back while it is kept: the state becomes `undone` (never
shrunk by itself again). A name given to the shrunk file is kept, with the original's extension.

**Races.** The engine runs outside any transaction; the swap locks the attachment's row (the task
is read, not locked, as `attachments.rename_attachment` does) and finds the file again by the key
it read: a row that was deleted, undone, shrunk or whose task went to the Trash meanwhile is not
touched, and the object just written is deleted again. Storage being frozen does not stop a shrink
or an undo (they only lower what is stored); downloading the original is refused like any
download.
"""

import logging
import time
from datetime import datetime, timedelta

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.tasks import task
from django.urls import reverse
from django.utils import timezone

from apps.core.kept_originals import KeptOriginals
from apps.core.services import image_shrink
from apps.core.services.filenames import split_extension
from apps.core.services.queue import enqueue_after_commit
from apps.core.services.retention import locked_retention_days
from apps.core.services.storage import ObjectTooLargeError

from ..models import Attachment, Task, TodoSettings
from .accounts import add_stored_bytes
from .storage import attachment_key, get_storage, shrunk_key

logger = logging.getLogger(__name__)

# The states an attachment's `shrink` can be in (none: never tried).
PENDING = 'pending'
SHRUNK = 'shrunk'
KEPT = 'kept'
FAILED = 'failed'
UNDONE = 'undone'
REFUSED = 'refused'

#: States a file can be shrunk again from by hand: never tried, failed, or its shrink was undone.
RETRYABLE = ('', FAILED, UNDONE)

NO_ORIGINAL_MESSAGE = 'The original of this file is no longer kept.'
TRASHED_MESSAGE = 'Restore the task before changing it.'
NOT_IMAGE_MESSAGE = 'Only a JPEG, PNG, WebP or HEIC image can be shrunk.'
ALREADY_SHRUNK_MESSAGE = 'This file is already shrunk.'
PENDING_MESSAGE = 'This file is already being shrunk.'
NOT_SMALLER_MESSAGE = 'This file is already as small as it gets.'
REFUSED_MESSAGE = 'This file cannot be shrunk.'
STILL_UPLOADING_MESSAGE = 'This file is still uploading.'

#: Why the engine refused a file, in words for the row.
REFUSAL_TEXT = {
    image_shrink.ANIMATED: 'it is animated',
    image_shrink.TOO_MANY_PIXELS: 'it has too many pixels',
    image_shrink.UNSUPPORTED: 'this kind of image cannot be shrunk',
    image_shrink.UNREADABLE: 'it could not be read',
}

#: How many times a row asks again whether a pending shrink is done (every 3 seconds).
MAX_POLLS = 20

_HEIC_TYPES = frozenset({'image/heic', 'image/heif', 'image/heic-sequence', 'image/heif-sequence'})
_PLAIN_IMAGE_TYPES = frozenset({'image/jpeg', 'image/png', 'image/webp'})

_KEPT_COLUMNS = [
    'kept_file_key',
    'kept_filename',
    'kept_declared_type',
    'kept_inline_type',
    'kept_size_bytes',
    'kept_until',
]
_FILE_COLUMNS = ['file_key', 'filename', 'size_bytes', 'declared_type', 'inline_type']


# -- What can be shrunk ---------------------------------------------------------------------------


def _now() -> str:
    return timezone.now().isoformat()


def state_of(attachment: Attachment) -> str:
    return (attachment.shrink or {}).get('state', '')


def could_be_image(attachment: Attachment) -> bool:
    """Whether the row looks like an image the engine takes, without reading the file: the type
    sniffed at upload (a JPEG, PNG or WebP) or, for a HEIC (which upload does not record), what
    the browser claimed or the extension. Only a hint for the Shrink button: the engine decides on
    the bytes."""
    if attachment.inline_type in _PLAIN_IMAGE_TYPES:
        return True
    if attachment.inline_type:
        return False
    _, extension = split_extension(attachment.filename)
    return attachment.declared_type in _HEIC_TYPES or extension.lower() in ('.heic', '.heif')


def wanted(requested: bool, image_type: str | None) -> bool:
    """Whether a file just stored is shrunk automatically: the upload asked for it and the bytes
    are an image the engine takes. The one decision of the automatic shrink."""
    return bool(requested) and image_shrink.is_supported(image_type)


def shrinkable(attachment: Attachment, task_: Task | None = None) -> bool:
    """Whether `attachment` can be shrunk now: uploaded, on a task that is not in the Trash, looks
    like an image the engine takes and holds no kept original (it is shrunk already)."""
    task_ = task_ or attachment.task
    return (
        attachment.uploaded
        and not task_.is_trashed
        and not attachment.kept_file_key
        and could_be_image(attachment)
    )


def can_shrink(attachment: Attachment, task_: Task | None = None) -> bool:
    """Whether the **Shrink** button is offered: `shrinkable` and never tried, failed or undone
    (a file that came out no smaller, or that the engine refused, would come out the same; a
    shrunk one would only be re-encoded)."""
    return state_of(attachment) in RETRYABLE and shrinkable(attachment, task_)


def check_shrink(attachment: Attachment, task_: Task | None = None) -> None:
    """The refusals of the Shrink button, with no write.

    Raises:
        ValidationError: the file is still uploading, its task is in the Trash, it is shrunk or
            being shrunk, it can't be made smaller, or it is not an image the engine takes.
    """
    task_ = task_ or attachment.task
    if not attachment.uploaded:
        raise ValidationError(STILL_UPLOADING_MESSAGE)
    if task_.is_trashed:
        raise ValidationError(TRASHED_MESSAGE)
    state = state_of(attachment)
    if attachment.kept_file_key or state == SHRUNK:
        raise ValidationError(ALREADY_SHRUNK_MESSAGE)
    if state == PENDING:
        raise ValidationError(PENDING_MESSAGE)
    if state == KEPT:
        raise ValidationError(NOT_SMALLER_MESSAGE)
    if state == REFUSED:
        raise ValidationError(REFUSED_MESSAGE)
    if not could_be_image(attachment):
        raise ValidationError(NOT_IMAGE_MESSAGE)


# -- Queueing -------------------------------------------------------------------------------------


@task(queue_name='receipts')
def shrink_attachment_task(attachment_id: str, file_key: str) -> None:
    run_and_settle(attachment_id, file_key)


def run_and_settle(attachment_id: object, file_key: str) -> str | None:
    """`shrink_attachment`, and never leave the file `pending` when nothing was done (it was
    deleted, undone, trashed or replaced before the worker got to it) or it raised. What every
    queued shrink runs."""
    try:
        result = shrink_attachment(attachment_id, file_key)
    except Exception:
        logger.exception('Attachment %s: shrinking failed', attachment_id)
        result = None
    if result is None:
        _drop_pending(attachment_id, file_key)
    return result


def queue_pending(attachment_id: object, file_key: str) -> None:
    """Queue the shrink of the attachment whose file is `file_key`, after the surrounding
    transaction commits. The caller has marked the row `pending` (`pending_state`)."""
    enqueue_after_commit(shrink_attachment_task, str(attachment_id), file_key)


def pending_state() -> dict:
    return {'state': PENDING, 'at': _now()}


def request_shrink(attachment: Attachment) -> None:
    """The Shrink button: mark the file `pending` and queue the shrink, after `check_shrink` made
    the refusals that need no write (decided again under the row's lock).

    Raises:
        ValidationError: the file changed or can't be shrunk any more.
    """
    with transaction.atomic():
        locked = _lock(attachment.pk)
        if locked is None:
            raise ValidationError('This file no longer exists.')
        check_shrink(locked)
        locked.shrink = pending_state()
        locked.save(update_fields=['shrink'])
        queue_pending(locked.pk, locked.object_key)


#: A file `pending` for this long lost its task (a queueing failure, a worker that died).
STALE_PENDING = timedelta(minutes=15)


def resume_stale_pending(now: datetime | None = None) -> int:
    """The safety net of `pending` files (the `todo.resume_shrinks` job): queue the shrink again
    of the ones marked longer ago than `STALE_PENDING`, restamping them so they are not queued
    again at the next run; returns how many. A file that can't be shrunk any more is taken out of
    `pending` when its task runs."""
    cutoff = (now or timezone.now()) - STALE_PENDING
    resumed = 0
    stale = Attachment.objects.filter(shrink__state=PENDING, uploaded=True).values_list(
        'pk', 'file_key', 'shrink', 'user_id'
    )
    for pk, file_key, shrink, user_id in stale:
        try:
            at = shrink.get('at')
            if isinstance(at, str) and datetime.fromisoformat(at) > cutoff:
                continue
            Attachment.objects.filter(pk=pk, shrink__state=PENDING).update(shrink=pending_state())
            queue_pending(pk, file_key or attachment_key(user_id, pk))
            resumed += 1
        except Exception:
            logger.exception('Could not resume the pending shrink of attachment %s', pk)
    return resumed


# -- Shrinking ------------------------------------------------------------------------------------


def _lock(attachment_id: object) -> Attachment | None:
    """The uploaded attachment's row, locked. `of=('self',)`: the task is read, not locked (the
    To-do lock order is account, task, then what hangs off it)."""
    return (
        Attachment.objects.select_for_update(of=('self',))
        .select_related('task')
        .filter(pk=attachment_id, uploaded=True)
        .first()
    )


def _drop_pending(attachment_id: object, file_key: str) -> None:
    """Take a file that turned out not to be shrinkable out of `pending` (back to no state)."""
    with transaction.atomic():
        locked = _lock(attachment_id)
        if locked is None or locked.object_key != file_key or state_of(locked) != PENDING:
            return
        locked.shrink = {}
        locked.save(update_fields=['shrink'])


def _record(attachment_id: object, file_key: str, state: dict) -> None:
    """Remember what came of shrinking the file at `file_key` (when the row still holds it)."""
    with transaction.atomic():
        locked = _lock(attachment_id)
        if locked is None or locked.object_key != file_key:
            return
        locked.shrink = {**state, 'at': _now()}
        locked.save(update_fields=['shrink'])


def _new_name(name: str) -> str:
    """The shrunk file's name: its stem with the extension `.webp` (kept within 255)."""
    stem, _ = split_extension(name)
    return f'{stem[: 255 - 5]}.webp'


def shrink_attachment(attachment_id: object, file_key: str) -> str | None:
    """Shrink the attachment whose file is `file_key` and return the state it ends in (`shrunk`,
    `kept`, `refused` or `failed`), or `None` when nothing was done: the row is gone or holds
    another file now, or it can't be shrunk now. Never raises for a file that can't be shrunk."""
    attachment = (
        Attachment.objects.select_related('task').filter(pk=attachment_id, uploaded=True).first()
    )
    if attachment is None or attachment.object_key != file_key or not shrinkable(attachment):
        return None
    config = TodoSettings.load()
    try:
        data = get_storage().get_object_bytes(
            file_key, max_bytes=max(config.max_attachment_bytes, attachment.size_bytes)
        )
    except (ObjectTooLargeError, ClientError, BotoCoreError) as exc:
        logger.warning('Attachment %s: could not read the file to shrink it', attachment.pk)
        _record(attachment.pk, file_key, {'state': FAILED, 'error': type(exc).__name__})
        return FAILED
    outcome = image_shrink.shrink_image(data)
    if outcome.state == image_shrink.REFUSED:
        _record(
            attachment.pk,
            file_key,
            {'state': REFUSED, 'reason': outcome.reason, 'from_bytes': len(data)},
        )
        return REFUSED
    if outcome.state == image_shrink.KEPT:
        _record(
            attachment.pk,
            file_key,
            {'state': KEPT, 'from_bytes': len(data), 'to_bytes': len(data)},
        )
        return KEPT
    return _store(attachment, outcome)


def _store(attachment: Attachment, outcome: image_shrink.Outcome) -> str | None:
    """Write the shrunk file and switch the row to it (see the module docstring)."""
    file_key = attachment.object_key
    key = shrunk_key(attachment.user_id, attachment.pk)
    try:
        get_storage().put_object(key, outcome.data, content_type=outcome.content_type)
    except (ClientError, BotoCoreError) as exc:
        logger.warning('Attachment %s: could not write the shrunk file', attachment.pk)
        delete_quietly(key)
        _record(attachment.pk, file_key, {'state': FAILED, 'error': type(exc).__name__})
        return FAILED
    switched = False
    retention = 0
    try:
        with transaction.atomic():
            locked = _lock(attachment.pk)
            if locked is None or locked.object_key != file_key or not shrinkable(locked):
                return None
            retention = locked_retention_days()
            now = timezone.now()
            locked.kept_file_key = file_key
            locked.kept_filename = locked.filename
            locked.kept_declared_type = locked.declared_type
            locked.kept_inline_type = locked.inline_type
            locked.kept_size_bytes = locked.size_bytes
            locked.kept_until = now + timedelta(days=retention)
            locked.file_key = key
            locked.filename = _new_name(locked.filename)
            locked.size_bytes = len(outcome.data)
            locked.declared_type = outcome.content_type
            locked.inline_type = outcome.content_type
            locked.shrink = {
                'state': SHRUNK,
                'from_bytes': outcome.from_bytes,
                'to_bytes': len(outcome.data),
                'at': now.isoformat(),
            }
            locked.save(update_fields=[*_KEPT_COLUMNS, *_FILE_COLUMNS, 'shrink'])
            # Both files are billed while the original is kept.
            add_stored_bytes(locked.user_id, len(outcome.data))
            switched = True
    finally:
        if not switched:
            delete_quietly(key)
    if retention == 0:
        # No undo: the original goes at once.
        delete_kept(attachment.pk, force=True)
    return SHRUNK


def delete_quietly(*keys: str) -> None:
    for key in keys:
        if not key:
            continue
        try:
            get_storage().delete_object(key)
        except Exception:
            logger.exception('Could not delete the object %s', key)


# -- Undoing --------------------------------------------------------------------------------------


def restored_name(current: str, kept: str) -> str:
    """The name the original gets back: the shrunk file's (it may have been renamed) with the
    original's extension; the original's own when the shrunk file has none."""
    if not current:
        return kept
    stem, _ = split_extension(current)
    _, extension = split_extension(kept)
    return f'{stem[: 255 - len(extension)]}{extension}'


def check_undo(attachment: Attachment, task_: Task | None = None) -> None:
    """The refusals of Undo, with no write.

    Raises:
        ValidationError: the task is in the Trash, or no original is kept.
    """
    task_ = task_ or attachment.task
    if task_.is_trashed:
        raise ValidationError(TRASHED_MESSAGE)
    if not attachment.kept_file_key:
        raise ValidationError(NO_ORIGINAL_MESSAGE)


def undo(attachment: Attachment) -> Attachment:
    """Put the kept original back as the file (see the module docstring); returns the row.

    Raises:
        ValidationError: any refusal of `check_undo`, decided again under the lock, or the file
            is gone.
    """
    with transaction.atomic():
        locked = _lock(attachment.pk)
        if locked is None:
            raise ValidationError('This file no longer exists.')
        check_undo(locked)
        shrunk, shrunk_size = locked.object_key, locked.size_bytes
        locked.filename = restored_name(locked.filename, locked.kept_filename)
        locked.file_key = locked.kept_file_key
        locked.size_bytes = locked.kept_size_bytes
        locked.declared_type = locked.kept_declared_type
        locked.inline_type = locked.kept_inline_type
        _clear_kept(locked)
        locked.shrink = {**(locked.shrink or {}), 'state': UNDONE, 'undone_at': _now()}
        locked.save(update_fields=[*_FILE_COLUMNS, *_KEPT_COLUMNS, 'shrink'])
        add_stored_bytes(locked.user_id, -shrunk_size)
        transaction.on_commit(lambda: delete_quietly(shrunk))
    return locked


def _clear_kept(row: Attachment) -> None:
    row.kept_file_key = ''
    row.kept_filename = ''
    row.kept_declared_type = ''
    row.kept_inline_type = ''
    row.kept_size_bytes = 0
    row.kept_until = None


# -- Deleting kept originals ----------------------------------------------------------------------


def delete_kept(attachment_id: object, *, force: bool = False) -> bool:
    """Delete the kept original of the attachment, when its `kept_until` has passed (or `force`:
    retention 0). The row forgets it and its bytes stop being billed in one transaction; the
    object is deleted after commit. Returns whether it was deleted."""
    with transaction.atomic():
        locked = _lock(attachment_id)
        if locked is None or not locked.kept_file_key:
            return False
        if not force and (locked.kept_until is None or locked.kept_until > timezone.now()):
            return False
        key, freed = locked.kept_file_key, locked.kept_size_bytes
        _clear_kept(locked)
        locked.save(update_fields=_KEPT_COLUMNS)
        add_stored_bytes(locked.user_id, -freed)
        transaction.on_commit(lambda: delete_quietly(key))
    return True


#: Rows read per query of the job, and how long one run may go on.
PURGE_BATCH = 500
PURGE_TIME_BUDGET_SECONDS = 600


def purge_expired_originals(now: datetime | None = None) -> int:
    """Delete the kept originals whose `kept_until` has passed (the daily job), oldest first, in
    batches until none is due or `PURGE_TIME_BUDGET_SECONDS` have gone; returns how many. One that
    fails is logged and left for the next run."""
    now = now or timezone.now()
    started = time.monotonic()
    deleted = 0
    after: tuple[datetime, object] | None = None
    while time.monotonic() - started < PURGE_TIME_BUDGET_SECONDS:
        due = _kept_originals().filter(kept_until__lte=now)
        if after is not None:
            until, pk = after
            due = due.filter(kept_until__gte=until).exclude(kept_until=until, pk__lte=pk)
        batch = list(due.order_by('kept_until', 'pk').values_list('pk', 'kept_until')[:PURGE_BATCH])
        if not batch:
            break
        for pk, until in batch:
            try:
                deleted += delete_kept(pk)
            except Exception:
                logger.exception('Attachment %s: could not delete a kept original', pk)
            after = (until, pk)
    return deleted


# -- What the pages show --------------------------------------------------------------------------


def describe(
    attachment: Attachment, *, task_: Task, frozen: bool = False, polls: int = 0
) -> dict | None:
    """What a file's row says about shrinking, `None` for nothing to say: the sizes of a shrunk
    file and until when its original is kept (with Download original and Undo), that it is being
    shrunk (polling, up to `MAX_POLLS` times), why it was left as it is, and the **Shrink**
    button where it is offered."""
    shrink = attachment.shrink or {}
    state = state_of(attachment)
    offered = can_shrink(attachment, task_)
    if not state and not offered:
        return None
    kept = bool(attachment.kept_file_key)
    return {
        'state': state,
        'from_bytes': shrink.get('from_bytes'),
        'to_bytes': shrink.get('to_bytes'),
        'kept_until': attachment.kept_until if kept else None,
        'can_undo': kept and not task_.is_trashed,
        'original_url': (
            reverse('todo:attachment-download', args=[attachment.pk]) + '?original=1'
            if kept and not frozen
            else ''
        ),
        'can_shrink': offered,
        'reason': REFUSAL_TEXT.get(shrink.get('reason', ''), ''),
        'poll_url': (
            reverse('todo:attachment-row', args=[attachment.pk]) + f'?polls={polls + 1}'
            if state == PENDING and polls < MAX_POLLS
            else ''
        ),
        'poll_gave_up': state == PENDING and polls >= MAX_POLLS,
    }


# -- Settings -------------------------------------------------------------------------------------


def _kept_originals():
    return Attachment.objects.filter(kept_until__isnull=False).exclude(kept_file_key='')


def _count_kept() -> int:
    return _kept_originals().count()


def _count_expiring(cutoff: datetime) -> int:
    return _kept_originals().filter(kept_until__lte=cutoff).count()


def _shift(delta: timedelta) -> int:
    return _kept_originals().update(kept_until=F('kept_until') + delta)


#: To-do's kept originals, for `apps.core.services.retention` (registered by `TodoConfig`).
KEPT_ORIGINALS = KeptOriginals(
    label='todo',
    count_kept=_count_kept,
    count_expiring=_count_expiring,
    shift=_shift,
)
