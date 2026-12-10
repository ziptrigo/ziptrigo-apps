"""Shrinking a note's image to save storage, converting a HEIC, and undoing it (issue #407).

It is To-do's shrinking (`apps.todo.services.shrinking`, which has the long reasoning) for
`NoteImage`: the same engine (`apps.core.services.image_shrink`, run in a child process under a
resource budget), the same `receipts` worker, the same kept original billed while it is kept and
the same site-wide "Keep originals for" (`apps.core.services.retention`; `KEPT_ORIGINALS`
registers these in `apps.core.kept_originals`). The note's text never changes: `image:<id>` names
the row, and the row is switched to the new file.

**One difference: a HEIC is always converted to a WebP**, because a browser can't show it: whether
or not the "Shrink images" box was ticked, however small it is and even when the WebP is bigger
(the engine's `force`). Its original is kept like any other, and can be downloaded, but not put
back (`HEIC_UNDO_MESSAGE`): the note would show nothing. A HEIC the engine refuses (animated, too
many pixels, damaged) or whose conversion failed stays as it is: the note shows its alt text, it
still counts as storage, and its row says both (`describe`'s `unconverted_heic`).

**States** of `NoteImage.shrink`: none (never tried), `pending`, `shrunk`, `kept` (it would have
come out no smaller), `refused` (the engine won't), `failed` (try again) and `undone`.

**When.** Once an upload is verified (`images.complete_upload`) with the box ticked, or for any
HEIC (`wanted`); by hand with the **Shrink** button, for an image never tried, one that failed and
one whose shrink was undone. It runs whatever happened to the note since (it only changes the
file): only the buttons refuse a note that is read-only. Storage being paused does not stop a
shrink or an undo.

**Races.** The engine runs outside any transaction; the swap locks the user's `NotesAccount` row
first (it moves `stored_bytes`; the Notes order is account, note, then what hangs off it), then
the image's row, and finds the file again by the key it read: a row that was deleted, undone or
shrunk meanwhile is not touched, and the object just written is deleted again. Before the file is
decoded the row records that an attempt began, in a transaction of its own, so a file that kills
the worker is given up on after `MAX_ATTEMPTS`.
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
from apps.core.services import image_shrink, image_shrink_child
from apps.core.services.filenames import split_extension
from apps.core.services.queue import enqueue_after_commit
from apps.core.services.retention import locked_retention_days
from apps.core.services.storage import ObjectTooLargeError

from ..limits import IMAGE_FILENAME_MAX
from ..models import HEIC_TYPE, Note, NoteImage, NotesSettings
from .accounts import add_stored_bytes, lock_account
from .guards import require_writable
from .storage import delete_quietly, get_storage, image_key, is_configured, shrunk_key

logger = logging.getLogger(__name__)

# The states an image's `shrink` can be in (none: never tried).
PENDING = 'pending'
SHRUNK = 'shrunk'
KEPT = 'kept'
FAILED = 'failed'
UNDONE = 'undone'
REFUSED = 'refused'

#: States an image can be shrunk again from by hand: never tried, failed, or undone.
RETRYABLE = ('', FAILED, UNDONE)

NO_ORIGINAL_MESSAGE = 'The original of this image is no longer kept.'
NOT_SHRINKABLE_MESSAGE = 'Only a JPEG, PNG, WebP or HEIC image can be shrunk.'
ALREADY_SHRUNK_MESSAGE = 'This image is already shrunk.'
PENDING_MESSAGE = 'This image is already being shrunk.'
NOT_SMALLER_MESSAGE = 'This image is already as small as it gets.'
REFUSED_MESSAGE = 'This image cannot be shrunk.'
STILL_UPLOADING_MESSAGE = 'This image is still uploading.'
GONE_MESSAGE = 'This image no longer exists.'
HEIC_UNDO_MESSAGE = (
    "A browser can't show HEIC, so this image stays a WebP. Download the original instead."
)

#: Why the engine refused a file, in words for the page.
REFUSAL_TEXT = {
    image_shrink.ANIMATED: 'it is animated',
    image_shrink.TOO_MANY_PIXELS: 'it has too many pixels',
    image_shrink.UNSUPPORTED: 'this kind of image cannot be shrunk',
    image_shrink.UNREADABLE: 'it could not be read',
    image_shrink.UNSUPPORTED_MODE: 'its colour format is not supported',
    image_shrink.TOO_COMPLEX: 'it is too large or complex to shrink',
}

#: How many times a row asks again whether a pending shrink is done (every 3 seconds).
MAX_POLLS = 20

#: An image `pending` for this long lost its task. Long on purpose: the `receipts` queue is shared
#: with Receipts' readings and can be backed up.
STALE_PENDING = timedelta(minutes=30)
#: How many times a file is decoded before it is given up on.
MAX_ATTEMPTS = 2
#: Stale images `resume_stale_pending` handles in one run.
RESUME_BATCH = 500
GAVE_UP = 'gave_up'

_KEPT_COLUMNS = [
    'kept_file_key',
    'kept_filename',
    'kept_content_type',
    'kept_size_bytes',
    'kept_width',
    'kept_height',
    'kept_until',
]
_FILE_COLUMNS = ['file_key', 'filename', 'size_bytes', 'content_type', 'width', 'height']


# -- What can be shrunk ---------------------------------------------------------------------------


def _now() -> str:
    return timezone.now().isoformat()


def state_of(image: NoteImage) -> str:
    return (image.shrink or {}).get('state', '')


def wanted(requested: bool, content_type: str) -> bool:
    """Whether an image just stored is shrunk automatically: a HEIC always (it has to become a
    WebP), any other image the engine takes when the upload asked for it."""
    if content_type == HEIC_TYPE:
        return True
    return bool(requested) and image_shrink.is_supported(content_type)


def shrinkable(image: NoteImage) -> bool:
    """Whether the engine can be run on the file now: uploaded, a type it takes and no kept
    original (it is shrunk already)."""
    return (
        image.uploaded and image_shrink.is_supported(image.content_type) and not image.kept_file_key
    )


def can_shrink(image: NoteImage) -> bool:
    """Whether the **Shrink** button is offered: `shrinkable` and never tried, failed or undone."""
    return state_of(image) in RETRYABLE and shrinkable(image)


def check_shrink(image: NoteImage, note: Note) -> None:
    """The refusals of the Shrink button, with no write.

    Raises:
        ValidationError: the image is still uploading, shrunk or being shrunk, can't be made
            smaller or isn't one the engine takes; or the note is read-only (`NoteLockedError`,
            `NoteTakenDownError` for those two).
    """
    if not image.uploaded:
        raise ValidationError(STILL_UPLOADING_MESSAGE)
    require_writable(note)
    state = state_of(image)
    if image.kept_file_key or state == SHRUNK:
        raise ValidationError(ALREADY_SHRUNK_MESSAGE)
    if state == PENDING:
        raise ValidationError(PENDING_MESSAGE)
    if state == KEPT:
        raise ValidationError(NOT_SMALLER_MESSAGE)
    if state == REFUSED:
        raise ValidationError(REFUSED_MESSAGE)
    if not image_shrink.is_supported(image.content_type):
        raise ValidationError(NOT_SHRINKABLE_MESSAGE)


# -- Queueing -------------------------------------------------------------------------------------


@task(queue_name='receipts')
def shrink_note_image_task(image_id: str, file_key: str) -> None:
    run_and_settle(image_id, file_key)


def run_and_settle(image_id: object, file_key: str) -> str | None:
    """`shrink_note_image`, and never leave the image `pending` when nothing was done (it was
    deleted, undone or replaced before the worker got to it) or it raised."""
    try:
        result = shrink_note_image(image_id, file_key)
    except Exception:
        logger.exception('Note image %s: shrinking failed', image_id)
        result = None
    if result is None:
        _drop_pending(image_id, file_key)
    return result


def queue_pending(image_id: object, file_key: str) -> None:
    """Queue the shrink of the image whose file is `file_key`, after the surrounding transaction
    commits. The caller has marked the row `pending` (`pending_fields`)."""
    enqueue_after_commit(shrink_note_image_task, str(image_id), file_key)


def pending_state(attempts: int = 0) -> dict:
    return {'state': PENDING, 'at': _now(), 'attempts': attempts}


def pending_fields() -> dict:
    """The columns that make a row `pending` (for an `update()` or a constructor)."""
    return {'shrink': pending_state(), 'shrink_pending_at': timezone.now()}


def _attempts(shrink: dict | None) -> int:
    value = (shrink or {}).get('attempts', 0)
    return value if type(value) is int else 0


def _lock(image_id: object) -> NoteImage | None:
    """The uploaded image's row, locked. `of=('self',)`: the note is read, not locked."""
    return (
        NoteImage.objects.select_for_update(of=('self',))
        .select_related('note')
        .filter(pk=image_id, uploaded=True)
        .first()
    )


def request_shrink(image: NoteImage) -> None:
    """The Shrink button: mark the image `pending` and queue the shrink, after `check_shrink` made
    the refusals that need no write (decided again under the row's lock).

    Raises:
        ValidationError: the image changed or can't be shrunk any more.
    """
    with transaction.atomic():
        locked = _lock(image.pk)
        if locked is None:
            raise ValidationError(GONE_MESSAGE)
        check_shrink(locked, locked.note)
        locked.shrink = pending_state()
        locked.shrink_pending_at = timezone.now()
        locked.save(update_fields=['shrink', 'shrink_pending_at'])
        queue_pending(locked.pk, locked.object_key)


def resume_stale_pending(now: datetime | None = None) -> int:
    """The safety net of `pending` images (the `notes.resume_shrinks` job): queue the shrink again
    of the ones marked longer ago than `STALE_PENDING`, unless they have already begun
    `MAX_ATTEMPTS` times (those are marked `failed`). Returns how many were queued."""
    if not is_configured():
        return 0
    now = now or timezone.now()
    cutoff = now - STALE_PENDING
    resumed = 0
    stale = list(
        NoteImage.objects.filter(shrink_pending_at__lte=cutoff, uploaded=True)
        .order_by('shrink_pending_at')
        .values_list('pk', 'file_key', 'shrink', 'user_id')[:RESUME_BATCH]
    )
    for pk, file_key, shrink, user_id in stale:
        try:
            if _attempts(shrink) >= MAX_ATTEMPTS:
                _give_up(pk)
                continue
            # Restamp first, conditionally: a row settled or restamped meanwhile is skipped.
            restamped = NoteImage.objects.filter(
                pk=pk, shrink_pending_at__lte=cutoff, shrink__state=PENDING
            ).update(shrink_pending_at=now)
            if not restamped:
                continue
            queue_pending(pk, file_key or image_key(user_id, pk))
            resumed += 1
        except Exception:
            logger.exception('Could not resume the pending shrink of note image %s', pk)
    return resumed


def _failed_for_good(attempts: int) -> dict:
    return {'state': FAILED, 'error': GAVE_UP, 'attempts': attempts, 'at': _now()}


def _give_up(image_id: object) -> None:
    """Mark a pending image that has used up its attempts `failed`."""
    with transaction.atomic():
        locked = _lock(image_id)
        if locked is None or state_of(locked) != PENDING:
            return
        logger.error(
            'Note image %s: shrinking gave up after %d attempts',
            locked.pk,
            _attempts(locked.shrink),
        )
        locked.shrink = _failed_for_good(_attempts(locked.shrink))
        locked.shrink_pending_at = None
        locked.save(update_fields=['shrink', 'shrink_pending_at'])


# -- Shrinking ------------------------------------------------------------------------------------


def _drop_pending(image_id: object, file_key: str) -> None:
    """Take an image that turned out not to be shrinkable out of `pending` (back to no state)."""
    with transaction.atomic():
        locked = _lock(image_id)
        if locked is None or locked.object_key != file_key or state_of(locked) != PENDING:
            return
        locked.shrink = {}
        locked.shrink_pending_at = None
        locked.save(update_fields=['shrink', 'shrink_pending_at'])


def _record(image_id: object, file_key: str, state: dict) -> None:
    """Remember what came of shrinking the file at `file_key`, when the row still holds it and is
    still `pending`."""
    with transaction.atomic():
        locked = _lock(image_id)
        if locked is None or locked.object_key != file_key or state_of(locked) != PENDING:
            return
        locked.shrink = {**state, 'at': _now()}
        locked.shrink_pending_at = None
        locked.save(update_fields=['shrink', 'shrink_pending_at'])


def _begin_attempt(image_id: object, file_key: str) -> str | None:
    """Record, in a transaction of its own that commits **before** the file is decoded, that an
    attempt begins. Returns `'run'`, `FAILED` when it has already begun `MAX_ATTEMPTS` times, or
    `None` when the row is gone, holds another file or is not `pending` any more."""
    with transaction.atomic():
        locked = _lock(image_id)
        if locked is None or locked.object_key != file_key or state_of(locked) != PENDING:
            return None
        attempts = _attempts(locked.shrink)
        if attempts >= MAX_ATTEMPTS:
            locked.shrink = _failed_for_good(attempts)
            locked.shrink_pending_at = None
            locked.save(update_fields=['shrink', 'shrink_pending_at'])
            return FAILED
        locked.shrink = {**locked.shrink, 'attempts': attempts + 1, 'started_at': _now()}
        locked.shrink_pending_at = timezone.now()
        locked.save(update_fields=['shrink', 'shrink_pending_at'])
    return 'run'


def _new_name(name: str) -> str:
    """The shrunk file's name: its stem with the extension `.webp`."""
    stem, _ = split_extension(name)
    return f'{stem[: IMAGE_FILENAME_MAX - 5]}.webp'


def shrink_note_image(image_id: object, file_key: str) -> str | None:
    """Shrink (or convert) the image whose file is `file_key` and return the state it ends in
    (`shrunk`, `kept`, `refused` or `failed`), or `None` when nothing was done: the row is gone or
    holds another file now, it is not `pending` (a stale or duplicate task), or it can't be shrunk
    now. Never raises for a file that can't be shrunk."""
    image = NoteImage.objects.filter(pk=image_id, uploaded=True).first()
    if (
        image is None
        or image.object_key != file_key
        or state_of(image) != PENDING
        or not shrinkable(image)
    ):
        return None
    began = _begin_attempt(image.pk, file_key)
    if began != 'run':
        return began
    config = NotesSettings.load()
    try:
        data = get_storage().get_object_bytes(
            file_key, max_bytes=max(config.max_image_bytes, image.size_bytes)
        )
    except (ObjectTooLargeError, ClientError, BotoCoreError) as exc:
        logger.warning('Note image %s: could not read the file to shrink it', image.pk)
        _record(image.pk, file_key, {'state': FAILED, 'error': type(exc).__name__})
        return FAILED
    try:
        outcome = image_shrink_child.shrink_in_child(data, force=image.content_type == HEIC_TYPE)
    except image_shrink_child.ShrinkChildError:
        _record(image.pk, file_key, {'state': FAILED, 'error': 'child_failed'})
        return FAILED
    if outcome.state == image_shrink.REFUSED:
        _record(
            image.pk,
            file_key,
            {'state': REFUSED, 'reason': outcome.reason, 'from_bytes': len(data)},
        )
        return REFUSED
    if outcome.state == image_shrink.KEPT:
        _record(image.pk, file_key, {'state': KEPT, 'from_bytes': len(data), 'to_bytes': len(data)})
        return KEPT
    return _store(image, outcome)


def _store(image: NoteImage, outcome: image_shrink.Outcome) -> str | None:
    """Write the new file and switch the row to it (see the module docstring)."""
    file_key = image.object_key
    key = shrunk_key(image.user_id, image.pk)
    try:
        get_storage().put_object(key, outcome.data, content_type=outcome.content_type)
    except (ClientError, BotoCoreError) as exc:
        logger.warning('Note image %s: could not write the shrunk file', image.pk)
        delete_quietly(key)
        _record(image.pk, file_key, {'state': FAILED, 'error': type(exc).__name__})
        return FAILED
    switched = False
    retention = 0
    try:
        with transaction.atomic():
            lock_account(image.user_id)  # first, as the delete paths do
            locked = _lock(image.pk)
            if (
                locked is None
                or locked.object_key != file_key
                or state_of(locked) != PENDING
                or not shrinkable(locked)
            ):
                return None
            retention = locked_retention_days()
            now = timezone.now()
            converted = locked.content_type == HEIC_TYPE
            locked.kept_file_key = file_key
            locked.kept_filename = locked.filename
            locked.kept_content_type = locked.content_type
            locked.kept_size_bytes = locked.size_bytes
            locked.kept_width = locked.width
            locked.kept_height = locked.height
            locked.kept_until = now + timedelta(days=retention)
            locked.file_key = key
            locked.filename = _new_name(locked.filename)
            locked.size_bytes = len(outcome.data)
            locked.content_type = outcome.content_type
            locked.width = outcome.width
            locked.height = outcome.height
            locked.shrink = {
                'state': SHRUNK,
                'from_bytes': outcome.from_bytes,
                'to_bytes': len(outcome.data),
                'at': now.isoformat(),
                **({'converted': True} if converted else {}),
            }
            locked.shrink_pending_at = None
            locked.save(
                update_fields=[*_KEPT_COLUMNS, *_FILE_COLUMNS, 'shrink', 'shrink_pending_at']
            )
            # Both files are billed while the original is kept.
            add_stored_bytes(locked.user_id, len(outcome.data))
            switched = True
    finally:
        if not switched:
            delete_quietly(key)
    if retention == 0:
        # No undo: the original goes at once.
        delete_kept(image.pk, force=True)
    return SHRUNK


# -- Undoing --------------------------------------------------------------------------------------


def restored_name(current: str, kept: str) -> str:
    """The name the original gets back: the current file's with the original's extension."""
    if not current:
        return kept
    stem, _ = split_extension(current)
    _, extension = split_extension(kept)
    return f'{stem[: IMAGE_FILENAME_MAX - len(extension)]}{extension}'


def original_name(image: NoteImage) -> str:
    """The name the kept original is downloaded under."""
    return restored_name(image.filename, image.kept_filename) or 'image'


def check_undo(image: NoteImage, note: Note) -> None:
    """The refusals of Undo, with no write.

    Raises:
        ValidationError: the note is read-only, no original is kept, or the original is a HEIC.
    """
    require_writable(note)
    if not image.kept_file_key:
        raise ValidationError(NO_ORIGINAL_MESSAGE)
    if image.kept_content_type == HEIC_TYPE:
        raise ValidationError(HEIC_UNDO_MESSAGE)


def _clear_kept(row: NoteImage) -> None:
    row.kept_file_key = ''
    row.kept_filename = ''
    row.kept_content_type = ''
    row.kept_size_bytes = 0
    row.kept_width = None
    row.kept_height = None
    row.kept_until = None


def undo(image: NoteImage) -> NoteImage:
    """Put the kept original back as the file; returns the row.

    Raises:
        ValidationError: any refusal of `check_undo`, decided again under the lock, or the image
            is gone.
    """
    with transaction.atomic():
        lock_account(image.user_id)  # first: it moves `stored_bytes`
        locked = _lock(image.pk)
        if locked is None:
            raise ValidationError(GONE_MESSAGE)
        check_undo(locked, locked.note)
        shrunk, shrunk_size = locked.object_key, locked.size_bytes
        locked.filename = restored_name(locked.filename, locked.kept_filename)
        locked.file_key = locked.kept_file_key
        locked.size_bytes = locked.kept_size_bytes
        locked.content_type = locked.kept_content_type
        locked.width = locked.kept_width
        locked.height = locked.kept_height
        _clear_kept(locked)
        locked.shrink = {**(locked.shrink or {}), 'state': UNDONE, 'undone_at': _now()}
        locked.save(update_fields=[*_FILE_COLUMNS, *_KEPT_COLUMNS, 'shrink'])
        add_stored_bytes(locked.user_id, -shrunk_size)
        transaction.on_commit(lambda: delete_quietly(shrunk))
    return locked


# -- Deleting kept originals ----------------------------------------------------------------------


def delete_kept(image_id: object, *, force: bool = False) -> bool:
    """Delete the kept original of the image, when its `kept_until` has passed (or `force`:
    retention 0). The row forgets it and its bytes stop being billed in one transaction; the
    object is deleted after commit. Returns whether it was deleted."""
    user_id = NoteImage.objects.filter(pk=image_id).values_list('user_id', flat=True).first()
    if user_id is None:
        return False
    with transaction.atomic():
        lock_account(user_id)  # first: it moves `stored_bytes`
        locked = _lock(image_id)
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
    fails is logged and left for the next run. Does nothing while images aren't set up (the
    objects couldn't be deleted)."""
    if not is_configured():
        return 0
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
                logger.exception('Note image %s: could not delete a kept original', pk)
            after = (until, pk)
    return deleted


# -- What the pages show --------------------------------------------------------------------------


def describe(image: NoteImage, note: Note, *, frozen: bool = False, polls: int = 0) -> dict | None:
    """What an image's row says about shrinking, `None` for nothing to say."""
    shrink = image.shrink or {}
    state = state_of(image)
    writable = not note.is_read_only
    offered = writable and can_shrink(image)
    # A HEIC that is still one, with no conversion on its way: stored and billed, never shown.
    unconverted = image.content_type == HEIC_TYPE and state != PENDING
    if not state and not offered and not unconverted:
        return None
    kept = bool(image.kept_file_key)
    return {
        'state': state,
        'unconverted_heic': unconverted,
        'converted': bool(shrink.get('converted')),
        'from_bytes': shrink.get('from_bytes'),
        'to_bytes': shrink.get('to_bytes'),
        'kept_until': image.kept_until if kept else None,
        'can_undo': kept and writable and image.kept_content_type != HEIC_TYPE,
        'original_url': (
            reverse('notes:image-download', args=[note.pk, image.pk]) + '?original=1'
            if kept and not frozen
            else ''
        ),
        'can_shrink': offered,
        'reason': REFUSAL_TEXT.get(shrink.get('reason', ''), ''),
        'poll_url': (
            reverse('notes:image-row', args=[note.pk, image.pk]) + f'?polls={polls + 1}'
            if state == PENDING and polls < MAX_POLLS
            else ''
        ),
        'poll_gave_up': state == PENDING and polls >= MAX_POLLS,
    }


# -- The registry ---------------------------------------------------------------------------------


def _kept_originals():
    return NoteImage.objects.filter(kept_until__isnull=False).exclude(kept_file_key='')


def _count_kept() -> int:
    return _kept_originals().count()


def _count_expiring(cutoff: datetime) -> int:
    return _kept_originals().filter(kept_until__lte=cutoff).count()


def _shift(delta: timedelta) -> int:
    return _kept_originals().update(kept_until=F('kept_until') + delta)


#: Notes' kept originals, for `apps.core.services.retention` (registered by `NotesConfig`).
KEPT_ORIGINALS = KeptOriginals(
    label='notes',
    count_kept=_count_kept,
    count_expiring=_count_expiring,
    shift=_shift,
)
