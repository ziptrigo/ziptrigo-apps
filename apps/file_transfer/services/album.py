"""Photo albums (issue #491): a send whose photos get a thumbnail and a low-res copy, made as they
finish uploading.

**What exists.** `Transfer.is_album` (set on the draft, `set_album`), `TransferFile.photo_type` (read
from the file's first bytes when its upload completes) and one `AlbumPhoto` per photo of an album,
with `low.webp` and `thumb.webp` at `transfers/<transfer id>/album/<file id>/`. `album_render` does
the decoding, in the sandboxed child `renditions.run_sandboxed` starts; ordinary previews
(`preview_type`, `renditions`) are untouched. Unlike a preview, **the copies are billed**
(`Transfer.derived_bytes`, part of `billed_bytes`) and kept as long as the files.

**When they are made.** A row is added, and its build queued, when a photo's upload completes on an
album draft (`photo_uploaded`) and when the box is ticked (`set_album`). Unticking stops the waiting
ones (a build refuses a transfer that is not an album) and keeps what is made; sending without the
box deletes it (`drop_album`). **The send fixes the photos** (`add_for_sending`): under the lock it
holds, the files it counts in `size_bytes` get their rows, and no row is added afterwards.

**The queue.** `build_album_photo` is on the `photos` queue at priority `PRIORITY` (below 0): the
`receipts` queue's worker serves both, so a receipt, a W-9 or an image shrink waiting there always
goes first, and waits for at most the one photo being made. One task is one photo.

**State** (`AlbumPhotoStatus`): `pending` -> `building` -> `ready` | `unavailable` (a verdict about
the file, kept) | `failed` (nothing says the file is at fault: tried again after each of
`RETRY_DELAYS`, `MAX_ATTEMPTS` builds in all; ticking the box again on a draft starts over). Ending
the transfer makes every row but an `unavailable` one `deleted`, for good. A claim is one build: it
adds to `attempts`, which then also names it, so a build that outlived its `BUILD_LEASE` can't write
over the one that replaced it. `resume` (`file_transfer.resume_album_photos`) finds what was lost or
got stuck: a photo is queued again only when the queue holds no task for it.

**Locking.** Every write to an `AlbumPhoto` row or to `Transfer.derived_bytes` is made while holding
the transfer's row lock (`lock_transfer`), and rows are locked in one order: **`Transfer`, then
`TransferFile`, then `AlbumPhoto`**. Decoding and storage calls happen outside it (except deleting
copies nothing may write again while it is held). `derived_bytes` is never added to or subtracted
from: `refresh_derived_bytes` sets it to the sum of the ready photos in the transaction that changes
one, so a retry or a duplicate task can't count twice and it can't go negative.

**Memory** (`FILE_TRANSFER_ALBUM_MEMORY_MB`, 768; the rest of the child's budget is the previews'):
see `album_render.MAX_PIXELS` for the measurements the per-format pixel limits come from.
"""

import base64
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Max, Q, QuerySet, Sum
from django.tasks import TaskResultStatus, task
from django.utils import timezone
from django_tasks_db.models import DBTaskResult

from apps.core.services.queue import enqueue_after_commit
from apps.core.services.storage import ObjectTooLargeError

from ..models import (
    AlbumPhoto,
    AlbumPhotoStatus,
    AlbumQuality,
    AlbumSort,
    FileTransferSettings,
    Transfer,
    TransferFile,
    TransferKind,
    TransferStatus,
)
from . import album_render, renditions
from .storage import S3Storage, get_storage, transfer_prefix

logger = logging.getLogger(__name__)

#: A photo over this is never read (it becomes `unavailable` without a worker).
MAX_SOURCE_BYTES = 50 * 1024 * 1024
#: The image types (`sniff_image_type`) an album shows.
PHOTO_TYPES = frozenset({'image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/heic'})

#: How long after the start of a failed build the next one may start: after the first, the second
#: and the third. Long enough in all to outlast an S3 or memory problem of a couple of hours.
RETRY_DELAYS = (timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2))
#: Builds of one photo in all, the first included.
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
#: How long a build may sit `building` before another may claim it (a worker that died).
BUILD_LEASE = timedelta(minutes=10)
#: A photo queued this recently is taken to be on its way, whatever the queue shows: the task is
#: only inserted once the transaction that queued it has committed.
REQUEUE_GRACE = timedelta(minutes=5)

#: The queue of `build_album_photo`, and its priority there (lower than the default 0).
QUEUE_NAME = 'photos'
PRIORITY = -10

CONTENT_TYPE = 'image/webp'
#: The most a copy may weigh: a sanity bound on the child's untrusted answer.
_MAX_LOW_BYTES = 20 * 1024 * 1024
_MAX_THUMB_BYTES = 5 * 1024 * 1024

#: The statuses of a transfer whose copies are still made: its draft, and while it can be used.
_LIVE_STATUSES = (
    TransferStatus.DRAFT,
    TransferStatus.ACTIVE,
    TransferStatus.DISABLED,
    TransferStatus.SUSPENDED,
)

NOT_AVAILABLE_MESSAGE = 'Photo albums are not available.'
ALREADY_SENT_MESSAGE = 'This transfer has already been sent.'
NOT_ALBUM_MESSAGE = 'This transfer cannot be a photo album.'


@dataclass(frozen=True, slots=True)
class RenderedPhoto:
    """What the child made of one photo, checked."""

    low: bytes
    thumb: bytes
    width: int
    height: int
    taken_at: str
    info: dict
    has_location: bool


@dataclass(frozen=True, slots=True)
class _Claim:
    photo_id: int
    attempt: int
    transfer_id: UUID
    file_id: UUID
    storage_key: str


# -- Keys ----------------------------------------------------------------------------------------


def album_prefix(transfer_id: object) -> str:
    """The key prefix of every copy of one album (under the transfer's own prefix, so ending the
    transfer deletes them with its files)."""
    return f'{transfer_prefix(transfer_id)}album/'


def photo_prefix(transfer_id: object, file_id: object) -> str:
    return f'{album_prefix(transfer_id)}{file_id}/'


def low_key(transfer_id: object, file_id: object) -> str:
    return f'{photo_prefix(transfer_id, file_id)}low.webp'


def thumb_key(transfer_id: object, file_id: object) -> str:
    return f'{photo_prefix(transfer_id, file_id)}thumb.webp'


def is_photo(file: TransferFile) -> bool:
    """Whether an album shows this file: what its first bytes say, never its name."""
    return file.photo_type in PHOTO_TYPES


# -- Rows and billing (the caller holds the transfer's row lock) ----------------------------------


def lock_transfer(transfer_id: object) -> Transfer | None:
    """The transfer's row, locked until the caller's transaction ends (`None` if it is gone). The
    first lock of the order in the module docstring."""
    return Transfer.objects.select_for_update().filter(pk=transfer_id).first()


def makes_copies(transfer: Transfer) -> bool:
    """Whether this transfer's photos are (still) processed: an album someone signed in sends,
    with its files."""
    return (
        transfer.is_album
        and transfer.kind == TransferKind.SEND
        and transfer.owner_id is not None
        and transfer.status in _LIVE_STATUSES
        and transfer.files_deleted_at is None
    )


def _ended(transfer: Transfer) -> bool:
    """Whether the transfer is over (or its files are gone), so nothing is built for it again."""
    return transfer.status not in _LIVE_STATUSES or transfer.files_deleted_at is not None


def refresh_derived_bytes(transfer_id: object) -> int:
    """Set `derived_bytes` to the size of the ready copies, and return it."""
    total = (
        AlbumPhoto.objects.filter(
            file__transfer_id=transfer_id, status=AlbumPhotoStatus.READY
        ).aggregate(total=Sum(F('thumb_bytes') + F('low_bytes')))['total']
        or 0
    )
    Transfer.objects.filter(pk=transfer_id).update(derived_bytes=total)
    return total


def forget_photo(transfer_id: object, file_id: object) -> bool:
    """Drop the row of a file being removed and stop billing its copies. Returns whether there was
    one: the caller then deletes its objects (`delete_copies`) after committing."""
    deleted, _ = AlbumPhoto.objects.filter(file_id=file_id).delete()
    if deleted:
        refresh_derived_bytes(transfer_id)
    return bool(deleted)


def reset_photos(transfer_id: object) -> None:
    """The transfer's objects are gone: no row has copies any more, and none will again
    (`deleted`). What was read from the photos stays with the transfer's record, and so does a
    verdict (`unavailable`). The caller sets `derived_bytes` to 0 in the same transaction."""
    AlbumPhoto.objects.filter(file__transfer_id=transfer_id).exclude(
        status=AlbumPhotoStatus.UNAVAILABLE
    ).update(status=AlbumPhotoStatus.DELETED, thumb_bytes=0, low_bytes=0, queued_at=None)


def drop_album(locked: Transfer) -> None:
    """A transfer being sent without the Photo album box: delete the rows made while it was ticked
    and, after the commit, the copies. `locked` is changed for the caller to save."""
    locked.derived_bytes = 0
    locked.cover_file_id = None
    deleted, _ = AlbumPhoto.objects.filter(file__transfer_id=locked.pk).delete()
    if deleted:
        transfer_id = locked.pk
        transaction.on_commit(lambda: delete_copies(transfer_id))


def delete_copies(
    transfer_id: object, file_id: object | None = None, *, storage: S3Storage | None = None
) -> None:
    """Delete one photo's copies, or the whole album's. Best effort: a failure is logged, and what
    is left (unbilled) goes with the transfer's prefix when it ends."""
    prefix = album_prefix(transfer_id) if file_id is None else photo_prefix(transfer_id, file_id)
    try:
        (storage or get_storage()).delete_prefix(prefix)
    except Exception:
        logger.exception('Could not delete the album copies under %s', prefix)


def _waiting_for_rows() -> Q:
    """Uploaded photos of a draft that have no row: a filter on `TransferFile`. A sent transfer has
    none to add: `add_for_sending` fixed its photos."""
    return Q(
        uploaded=True,
        photo_type__in=PHOTO_TYPES,
        album_photo__isnull=True,
        transfer__status=TransferStatus.DRAFT,
    )


def _add_rows(transfer: Transfer, only: Q | None = None) -> None:
    """A row for every photo of this album that lacks one (or those `only` selects), after the
    existing ones in upload order. Not queued here."""
    files = TransferFile.objects.filter(_waiting_for_rows(), transfer=transfer)
    if only is not None:
        files = files.filter(only)
    files = list(files.order_by('created_at', 'id'))
    if not files:
        return
    last = AlbumPhoto.objects.filter(file__transfer=transfer).aggregate(last=Max('position'))
    position = -1 if last['last'] is None else last['last']
    AlbumPhoto.objects.bulk_create(
        AlbumPhoto(
            file=file,
            position=position + number,
            status=AlbumPhotoStatus.UNAVAILABLE
            if file.size > MAX_SOURCE_BYTES
            else AlbumPhotoStatus.PENDING,
        )
        for number, file in enumerate(files, start=1)
    )


def _queue(photos: QuerySet, now: datetime) -> None:
    """Queue a build for each of `photos`, once the caller's transaction commits."""
    queued: Iterable[tuple[int, UUID]] = list(photos.values_list('pk', 'file_id'))
    if not queued:
        return
    AlbumPhoto.objects.filter(pk__in=[pk for pk, _ in queued]).update(queued_at=now)
    for _, file_id in queued:
        enqueue_after_commit(build_album_photo, str(file_id))


def add_for_sending(locked: Transfer, files: list[TransferFile]) -> None:
    """The album of a draft being sent: a row, queued, for each photo among `files` (the ones the
    send counts in `size_bytes`) that lacks one. Called while `locked` is still a draft in the
    database; a photo whose upload completed just before the send took the lock is waiting for it
    and would find the transfer sent."""
    _add_rows(locked, Q(pk__in=[file.pk for file in files]))
    _queue(
        AlbumPhoto.objects.filter(
            file__transfer=locked, status=AlbumPhotoStatus.PENDING, queued_at__isnull=True
        ),
        timezone.now(),
    )


# -- Turning it on, and new uploads ----------------------------------------------------------------


def set_album(transfer: Transfer, on: bool) -> None:
    """Tick or untick Photo album on a draft. Ticking queues every photo already uploaded that has
    no copies yet; ticking a box that was unticked also gives the `failed` ones their attempts back.

    Raises:
        ValidationError: albums are switched off (turning one on), the transfer is no longer a
            draft, or it is one that can't be an album (anonymous, or a file request).
    """
    if on and not FileTransferSettings.load().albums_enabled:
        raise ValidationError(NOT_AVAILABLE_MESSAGE)
    now = timezone.now()
    with transaction.atomic():
        locked = lock_transfer(transfer.pk)
        if locked is None or locked.status != TransferStatus.DRAFT:
            raise ValidationError(ALREADY_SENT_MESSAGE)
        if on and (locked.owner_id is None or locked.is_request):
            raise ValidationError(NOT_ALBUM_MESSAGE)
        Transfer.objects.filter(pk=locked.pk).update(is_album=on, last_activity_at=now)
        if on:
            if not locked.is_album:
                # Only on a change, so a repeated request can't keep retrying a file for ever.
                AlbumPhoto.objects.filter(
                    file__transfer=locked, status=AlbumPhotoStatus.FAILED
                ).update(status=AlbumPhotoStatus.PENDING, attempts=0, started_at=None)
            locked.is_album = True
            _add_rows(locked)
            _queue(
                AlbumPhoto.objects.filter(
                    file__transfer=locked,
                    status=AlbumPhotoStatus.PENDING,
                    queued_at__isnull=True,
                ),
                now,
            )
    transfer.is_album = on


def forget_choices(draft: Transfer) -> None:
    """An empty draft being handed out again starts as a new one: not an album. Otherwise an API
    client could get, and send, a box somebody ticked on the send page and walked away from."""
    fresh = {
        'is_album': False,
        'album_quality': AlbumQuality.BOTH,
        'album_sort': AlbumSort.TAKEN,
        'cover_file_id': None,
    }
    if all(getattr(draft, name) == value for name, value in fresh.items()):
        return
    Transfer.objects.filter(pk=draft.pk, status=TransferStatus.DRAFT).update(**fresh)
    for name, value in fresh.items():
        setattr(draft, name, value)


def photo_uploaded(file: TransferFile) -> None:
    """A send's upload completed: on an album draft, queue the photo's copies. Never raises -- the
    upload is done, and the recovery job finds a photo left without a row."""
    if file.photo_type not in PHOTO_TYPES:
        return
    try:
        with transaction.atomic():
            # Locked before `is_album` is read, so this can't slip between `set_album` marking the
            # draft and it listing the uploaded photos.
            transfer = lock_transfer(file.transfer_id)
            if (
                transfer is None
                or transfer.status != TransferStatus.DRAFT
                or not makes_copies(transfer)
            ):
                return
            _add_rows(transfer, Q(pk=file.pk))
            _queue(
                # Unqueued only: `set_album` may have added and queued it a moment ago.
                AlbumPhoto.objects.filter(
                    file_id=file.pk, status=AlbumPhotoStatus.PENDING, queued_at__isnull=True
                ),
                timezone.now(),
            )
    except Exception:
        logger.exception('Could not queue the album copies of file %s', file.pk)


# -- Building ------------------------------------------------------------------------------------


@task(queue_name=QUEUE_NAME, priority=PRIORITY)
def build_album_photo(file_id: str) -> None:
    """Make one photo's thumbnail and low-res copy. A redelivered or duplicate task, or one for a
    photo that no longer needs it, does nothing."""
    run_build(file_id)


#: How `build_album_photo` is named in the queue's rows.
_BUILD_TASK_PATH = build_album_photo.module_path


def _retry_delay(attempts: int) -> timedelta:
    """How long after the start of its `attempts`th build a failed photo may be built again."""
    return RETRY_DELAYS[min(max(attempts, 1), len(RETRY_DELAYS)) - 1]


def _claimable(photo: AlbumPhoto, now: datetime) -> bool:
    if photo.attempts >= MAX_ATTEMPTS:
        return False
    if photo.status == AlbumPhotoStatus.PENDING:
        return True
    if photo.status == AlbumPhotoStatus.FAILED:
        return photo.started_at is None or photo.started_at <= now - _retry_delay(photo.attempts)
    if photo.status == AlbumPhotoStatus.BUILDING:
        return photo.started_at is None or photo.started_at <= now - BUILD_LEASE
    return False


def _claim(file_id: object) -> _Claim | None:
    """Take the photo of this file for one build, or `None` when there is nothing to build."""
    transfer_id = (
        TransferFile.objects.filter(pk=file_id).values_list('transfer_id', flat=True).first()
    )
    if transfer_id is None:
        return None
    now = timezone.now()
    with transaction.atomic():
        transfer = lock_transfer(transfer_id)
        photo = AlbumPhoto.objects.select_related('file').filter(file_id=file_id).first()
        if transfer is None or photo is None:
            return None
        file = photo.file
        row = AlbumPhoto.objects.filter(pk=photo.pk, status=photo.status, attempts=photo.attempts)
        if not (makes_copies(transfer) and file.uploaded and _claimable(photo, now)):
            # This task is spent: nothing is queued for the photo any more.
            if photo.status != AlbumPhotoStatus.BUILDING:
                row.update(queued_at=None)
            return None
        if file.size > MAX_SOURCE_BYTES:
            row.update(status=AlbumPhotoStatus.UNAVAILABLE, queued_at=None)
            return None
        attempt = photo.attempts + 1
        if not row.update(
            status=AlbumPhotoStatus.BUILDING, started_at=now, attempts=attempt, queued_at=None
        ):
            return None
    return _Claim(photo.pk, attempt, transfer_id, file.pk, file.storage_key)


def run_build(file_id: object, *, storage: S3Storage | None = None) -> None:
    claim = _claim(file_id)
    if claim is None:
        return
    storage = storage or get_storage()
    written: list[str] = []
    rendered = None
    status = AlbumPhotoStatus.READY
    try:
        data = storage.get_object_bytes(claim.storage_key, max_bytes=MAX_SOURCE_BYTES)
        rendered = render_photo(data)
        del data
        for key, body in (
            (thumb_key(claim.transfer_id, claim.file_id), rendered.thumb),
            (low_key(claim.transfer_id, claim.file_id), rendered.low),
        ):
            written.append(key)
            storage.put_object(key, body, content_type=CONTENT_TYPE)
    except renditions.RenditionUnavailable, ObjectTooLargeError:
        status = AlbumPhotoStatus.UNAVAILABLE
    except Exception as exc:
        # `RenditionFailed`, an S3 error, anything unforeseen: nothing says the file is at fault.
        if isinstance(exc, renditions.RenditionFailed):
            logger.warning('Could not make the album copies of file %s: %s', claim.file_id, exc)
        else:
            logger.exception('Could not make the album copies of file %s', claim.file_id)
        status = AlbumPhotoStatus.FAILED
    _finish(claim, status, rendered, written, storage)


def _delete_written(storage: S3Storage, keys: list[str]) -> None:
    if not keys:
        return
    try:
        storage.delete_objects(keys)
    except Exception:
        logger.exception('Could not delete %d album copies', len(keys))


def _finish(
    claim: _Claim,
    status: str,
    rendered: RenderedPhoto | None,
    written: list[str],
    storage: S3Storage,
) -> None:
    """Record how a build ended, after checking again that it is still wanted. The lock is held
    while anything it wrote is deleted, so no other build can have written those keys since."""
    with transaction.atomic():
        transfer = lock_transfer(claim.transfer_id)
        photo = AlbumPhoto.objects.filter(pk=claim.photo_id).first()
        if photo is None:  # the file was removed, or the transfer was sent without the album
            _delete_written(storage, written)
            return
        if photo.status != AlbumPhotoStatus.BUILDING or photo.attempts != claim.attempt:
            # The row has moved on. A finished or running build of it owns these very keys.
            if photo.status not in (AlbumPhotoStatus.READY, AlbumPhotoStatus.BUILDING):
                _delete_written(storage, written)
            return
        row = AlbumPhoto.objects.filter(
            pk=photo.pk, status=AlbumPhotoStatus.BUILDING, attempts=claim.attempt
        )
        if transfer is None or not makes_copies(transfer):
            # Ended, or unticked, while this ran.
            if status == AlbumPhotoStatus.UNAVAILABLE:
                row.update(status=status)
            elif transfer is None or _ended(transfer):
                row.update(status=AlbumPhotoStatus.DELETED)
            else:  # unticked: ticking the box again builds it
                row.update(status=AlbumPhotoStatus.PENDING, attempts=0, started_at=None)
            _delete_written(storage, written)
            return
        if status != AlbumPhotoStatus.READY or rendered is None:
            row.update(status=status)
            _delete_written(storage, written)
            return
        if row.update(
            status=AlbumPhotoStatus.READY,
            width=rendered.width,
            height=rendered.height,
            thumb_bytes=len(rendered.thumb),
            low_bytes=len(rendered.low),
            taken_at=rendered.taken_at,
            info=rendered.info,
            has_location=rendered.has_location,
        ):
            refresh_derived_bytes(claim.transfer_id)


# -- Rendering (the child process) ----------------------------------------------------------------


def render_photo(data: bytes) -> RenderedPhoto:
    """The copies and facts of the photo `data`, made in a child process under a budget (in this
    one when `FILE_TRANSFER_PREVIEW_SANDBOX` is off, as under pytest). Raises
    `renditions.RenditionUnavailable` or `renditions.RenditionFailed`."""
    if not renditions.sandbox_is_on():
        return _checked(renditions.run_in_process(lambda: album_render.render(data)))
    budget = renditions.sandbox_budget()
    budget['memory_mb'] = getattr(settings, 'FILE_TRANSFER_ALBUM_MEMORY_MB', 768)
    ok = renditions.run_sandboxed(
        data,
        {},
        script=album_render.__file__,
        what='photo',
        ok_is_valid=_is_photo_reply,
        **budget,
    )
    try:
        copies = {key: base64.b64decode(ok[key], validate=True) for key in ('low', 'thumb')}
    except ValueError as exc:  # invalid base64 (`binascii.Error` is one)
        logger.error('The album child sent undecodable data')
        raise renditions.RenditionFailed('Reducing the file failed.') from exc
    return _checked(ok | copies)


def _is_photo_reply(ok: object) -> bool:
    return (
        isinstance(ok, dict)
        and all(isinstance(ok.get(key), str) for key in ('low', 'thumb', 'taken_at'))
        and all(type(ok.get(key)) is int for key in ('width', 'height'))
        and isinstance(ok.get('info'), dict)
        and isinstance(ok.get('has_location'), bool)
    )


def _checked(result: dict) -> RenderedPhoto:
    """The child's answer is untrusted (it has just decoded a stranger's file): the sizes are
    bounded, the copies must be WebP and the text goes through the child's own cleaning again."""
    width, height = result['width'], result['height']
    valid = width > 0 and height > 0 and width * height <= album_render.MAX_IMAGE_PIXELS
    for key, limit in (('low', _MAX_LOW_BYTES), ('thumb', _MAX_THUMB_BYTES)):
        body = result[key]
        valid = valid and len(body) <= limit and body[:4] == b'RIFF' and body[8:12] == b'WEBP'
    if not valid:
        logger.error('The album child sent an unusable answer')
        raise renditions.RenditionFailed('Reducing the file failed.')
    return RenderedPhoto(
        low=result['low'],
        thumb=result['thumb'],
        width=width,
        height=height,
        taken_at=album_render.clean_taken_at(result['taken_at']),
        info=album_render.clean_info(result['info']),
        has_location=result['has_location'],
    )


# -- Recovery ------------------------------------------------------------------------------------


def _due(now: datetime) -> Q:
    """The rows the recovery job has something to do with: a filter on `AlbumPhoto` (the job also
    leaves out those the queue still holds a task for). When a row may be built again is
    `_claimable`'s rule; a test keeps the two in step."""
    cooled = Q(started_at__isnull=True)
    for attempts in range(MAX_ATTEMPTS):
        cooled |= Q(attempts=attempts, started_at__lte=now - _retry_delay(attempts))
    lapsed = Q(started_at__isnull=True) | Q(started_at__lte=now - BUILD_LEASE)
    spent = Q(attempts__gte=MAX_ATTEMPTS)
    pending = Q(status=AlbumPhotoStatus.PENDING)
    building = Q(status=AlbumPhotoStatus.BUILDING) & lapsed
    failed = Q(status=AlbumPhotoStatus.FAILED) & cooled & ~spent

    unqueued = Q(queued_at__isnull=True) | Q(queued_at__lte=now - REQUEUE_GRACE)
    return ((pending | building | failed) & unqueued) | (building & spent)


def _files_waiting_in_queue() -> set[str]:
    """The files whose build is waiting its turn, from the database queue's own rows. A task a
    worker has taken up is not counted: it claims the photo at once, and the row of one whose worker
    died says `RUNNING` for ever."""
    waiting = DBTaskResult.objects.filter(
        status=TaskResultStatus.READY, task_path=_BUILD_TASK_PATH
    ).values_list('args_kwargs', flat=True)
    return {call['args'][0] for call in waiting.iterator()}


def resume(*, now: datetime | None = None, storage: S3Storage | None = None) -> None:
    """Queue the photos that were never queued, lost their task or are due a retry, add the rows
    an album draft is missing, and fail the builds whose attempts are spent. A photo whose task is
    still in the queue is left alone, however long the queue is. A transfer that fails is logged and
    skipped."""
    now = now or timezone.now()
    due = _due(now) & ~Q(file_id__in=_files_waiting_in_queue())
    missing = TransferFile.objects.filter(
        _waiting_for_rows(),
        transfer__is_album=True,
        transfer__files_deleted_at__isnull=True,
    )
    unfinished = AlbumPhoto.objects.filter(
        due,
        status__in=[AlbumPhotoStatus.PENDING, AlbumPhotoStatus.BUILDING, AlbumPhotoStatus.FAILED],
        file__transfer__is_album=True,
        file__transfer__status__in=_LIVE_STATUSES,
        file__transfer__files_deleted_at__isnull=True,
    )
    transfer_ids = set(missing.values_list('transfer_id', flat=True))
    transfer_ids |= set(unfinished.values_list('file__transfer_id', flat=True))

    for transfer_id in transfer_ids:
        try:
            _resume_transfer(transfer_id, due, now, storage)
        except Exception:
            logger.exception('Could not resume the album photos of transfer %s', transfer_id)


def _resume_transfer(transfer_id: object, due: Q, now: datetime, storage: S3Storage | None) -> None:
    with transaction.atomic():
        transfer = lock_transfer(transfer_id)
        if transfer is None or not makes_copies(transfer):
            return
        _add_rows(transfer)
        rows = AlbumPhoto.objects.filter(due, file__transfer=transfer)
        spent = rows.filter(attempts__gte=MAX_ATTEMPTS)
        for file_id in list(spent.values_list('file_id', flat=True)):
            AlbumPhoto.objects.filter(file_id=file_id).update(
                status=AlbumPhotoStatus.FAILED, queued_at=None
            )
            # Whatever a dead worker had written.
            delete_copies(transfer.pk, file_id, storage=storage)
        _queue(rows.filter(attempts__lt=MAX_ATTEMPTS), now)
