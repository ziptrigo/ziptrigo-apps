"""Shrinking a receipt's stored files to save storage, and undoing it (issue #391).

**What happens.** A page (an image or a PDF; `shrinkable`) is read from storage and handed to the
sandboxed document child (`documents.prepare_input(..., shrink=True)`, the work is
`shrink_engine`'s), **with its crop and rotation**: an image's edit is baked into the shrunk file.
When the result is at least `shrink_engine.MIN_GAIN` smaller, it is written under a new key
(`storage.shrunk_key`) and the page's file columns are switched to it in one transaction; the
columns of the file it replaces move to the page's `kept_*` columns (`models.kept`) together with
the edit, which becomes `{}` (it is in the file now). The original is **kept** for the site's
`ReceiptsSettings.original_retention_days` (set in the admin, 0 to 365, default 30; 0 = deleted at
once, no undo; `set_retention` moves the originals kept when it changes) and **billed**
while it is: `stored_bytes` counts both files until `delete_kept` removes it (the daily
`receipts.purge_shrunk_originals` job, or at once for 0). Shrinking itself is free.

**Never bigger, never lost.** A result that does not save enough, or any failure (a file that
can't be read or written, the child's budget), leaves the file as it is and is remembered on the
page (`shrink`: state `kept` / `failed`), never retried automatically. A kept original is
forgotten (its columns cleared) *before* its objects are deleted, after commit: an object left
behind by a failed delete is an orphan, never a page pointing at a file that is gone.

**When.** Automatically once a receipt has been read (`queue_after_reading`, called by
`processing` after the result is saved and the automatic merge has had its go), for a receipt that
came in while its account had `shrink_new_files` on (`Receipt.shrink_requested`, recorded at
intake like `auto_crop_requested`: receipts stored before, or re-read later, are not shrunk by
themselves), for pages never shrunk (no `shrink` state). By hand from a page (`queue_page`, also for
files stored before the feature). A page re-cropped on its kept original is `pending`: shrunk again
at once, or, if the receipt is being read then, when that reading settles. Tasks name a page **by
its file key**, so a page that moved (reordering, merging) is still the one shrunk. The AI reads the
kept original while there is one (`pages.PageFile.for_reading`).

**Undo** (`undo`) puts the original back, with its crop, while it is kept; the page's state
becomes `undone` (never shrunk by itself again). A name given to the shrunk file is kept (with the
original's extension). **Cropping a shrunk page again** while the original is kept edits the
original: `image_edit.save_edit` puts it back with the new edit (`restore_locked`) and the page is
shrunk again from it.

**Races.** The child runs outside any transaction; the swap locks the receipt's row (what merge,
split, reordering and `image_edit.save_edit` lock first) and finds the page again by the key it
read: a page that moved, was re-cropped, put back or trashed meanwhile is not touched, and the
object just written is deleted again. A kept original is not deleted while its receipt is being
read (the reading may be using it); the next run of the job does it.
"""

import hmac
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.http import Http404
from django.tasks import task
from django.utils import timezone

from apps.core.services.filenames import split_extension
from apps.core.services.queue import enqueue_after_commit
from apps.core.services.storage import ObjectTooLargeError

from ..models import (
    IN_PROGRESS_STATUSES,
    MAX_RETENTION_DAYS,
    Receipt,
    ReceiptPage,
    ReceiptsAccount,
    ReceiptsSettings,
)
from . import documents, image_edit, shrink_engine
from .accounts import add_stored_bytes, get_account
from .pages import UNREADABLE_REASONS, PageFile, list_pages, own_file, page_file, row_file
from .storage import get_storage, shrunk_key

logger = logging.getLogger(__name__)

# The states a page's `shrink` can be in. `pending` (re-cropped, to shrink again) is the only one
# the automatic shrink acts on besides no state at all.
SHRUNK = 'shrunk'
KEPT = 'kept'
FAILED = 'failed'
UNDONE = 'undone'
PENDING = 'pending'

SHRINKABLE_TYPES = documents.IMAGE_TYPES | {documents.PDF}

#: The extension a shrunk file's name gets, by its new type.
_EXTENSIONS = {
    shrink_engine.PNG: '.png',
    shrink_engine.JPEG: '.jpg',
    shrink_engine.PDF: '.pdf',
}

NO_ORIGINAL_MESSAGE = 'The original of this file is no longer kept.'
TRASHED_MESSAGE = 'Restore the receipt before changing it.'
BEING_READ_MESSAGE = 'This receipt is being read. Try again in a moment.'
NOT_SHRINKABLE_MESSAGE = 'Only an image or a PDF can be shrunk.'
ALREADY_SHRUNK_MESSAGE = 'This file is already shrunk.'
PENDING_MESSAGE = 'This file is already being shrunk.'
RETENTION_MESSAGE = f'Keep originals for 0 to {MAX_RETENTION_DAYS} days.'

_KEPT_COLUMNS = [
    'kept_file_key',
    'kept_filename',
    'kept_content_type',
    'kept_size_bytes',
    'kept_preview_key',
    'kept_preview_size_bytes',
    'kept_image_edit',
    'kept_until',
]
_FILE_COLUMNS = [
    'file_key',
    'original_filename',
    'content_type',
    'size_bytes',
    'preview_key',
    'preview_size_bytes',
    'image_edit',
]


@dataclass(frozen=True, slots=True)
class Swap:
    """A shrink the child produced, about to replace a page's file."""

    data: bytes
    content_type: str
    kind: str
    from_bytes: int


# -- What can be shrunk ---------------------------------------------------------------------------


def shrinkable(receipt: Receipt, page: PageFile) -> bool:
    """Whether `page` of `receipt` can be shrunk now: an image or a PDF of its own (not an email
    body), not already holding a kept original, of a receipt that is finished, out of the Trash and
    not being read, and not a file that could never be read (`unsupported_type`, `too_large`)."""
    if not receipt.uploaded or receipt.deleted_at is not None:
        return False
    if receipt.status in IN_PROGRESS_STATUSES:
        return False
    if not page.file_key or page.kept_file_key or page.content_type not in SHRINKABLE_TYPES:
        return False
    if page.number == 1 and (
        receipt.failure_reason in UNREADABLE_REASONS
        or (receipt.first_page_origin or {}).get('failure_reason') in UNREADABLE_REASONS
    ):
        return False
    return True


def check_shrink(receipt: Receipt, page: PageFile) -> None:
    """The refusals of the page's Shrink button, with no write.

    Raises:
        ValidationError: the receipt is in the Trash or being read, the page is already shrunk or
            is not an image or a PDF.
    """
    if receipt.deleted_at is not None:
        raise ValidationError(TRASHED_MESSAGE)
    if receipt.status in IN_PROGRESS_STATUSES:
        raise ValidationError(BEING_READ_MESSAGE)
    state = (page.shrink or {}).get('state')
    # A shrunk file whose original is gone has no kept file, but shrinking it again would only
    # re-encode the shrunk copy and lose the record of what it was.
    if page.kept_file_key or state == SHRUNK:
        raise ValidationError(ALREADY_SHRUNK_MESSAGE)
    if state == PENDING:
        raise ValidationError(PENDING_MESSAGE)
    if not shrinkable(receipt, page):
        raise ValidationError(NOT_SHRINKABLE_MESSAGE)


def _wanted_automatically(receipt: Receipt, page: PageFile) -> bool:
    """Whether the automatic shrink should act on `page`: re-cropped on its original (`pending`),
    or never shrunk at all in a receipt that came in with "shrink new files" on."""
    state = (page.shrink or {}).get('state')
    if state == PENDING:
        return True
    return not page.shrink and receipt.shrink_requested


# -- Queueing -------------------------------------------------------------------------------------


@task(queue_name='receipts')
def shrink_page_task(receipt_id: str, file_key: str, automatic: bool = False) -> None:
    run_and_settle(receipt_id, file_key, automatic=automatic)


def run_and_settle(receipt_id: object, file_key: str, *, automatic: bool) -> str | None:
    """`shrink_page` by key, and never leave the file `pending` when nothing was done (the receipt
    was trashed, merged or split before the worker got to it) or it raised: `_drop_pending`, which
    leaves a receipt being read alone. What every queued shrink runs."""
    try:
        result = shrink_page(receipt_id, file_key=file_key, automatic=automatic)
    except Exception:
        logger.exception('Receipt %s: shrinking a file failed', receipt_id)
        result = None
    if result is None:
        _drop_pending(receipt_id, file_key)
    return result


def queue_page(receipt: Receipt, file_key: str) -> None:
    """Shrink the page of `receipt` whose file is `file_key` (by hand: whatever its earlier
    state), after commit. By key, not by number: a reorder before the task runs moves numbers."""
    enqueue_after_commit(shrink_page_task, str(receipt.pk), file_key, False)


def queue_after_reading(receipt_id: object) -> None:
    """After a reading settled, shrink the pages of the receipt the automatic shrink acts on
    (`_wanted_automatically`). The automatic merge may have folded the receipt into another one
    meanwhile: that one's pages are looked at instead. Never raises."""
    try:
        receipt = Receipt.objects.select_related('user').filter(pk=receipt_id).first()
        if receipt is None:
            holder = (
                ReceiptPage.objects.filter(source_receipt_id=receipt_id)
                .order_by('-merged_at')
                .values_list('receipt_id', flat=True)
                .first()
            )
            receipt = Receipt.objects.select_related('user').filter(pk=holder).first()
        if receipt is None:
            return
        for page in list_pages(receipt):
            if _wanted_automatically(receipt, page) and shrinkable(receipt, page):
                enqueue_after_commit(shrink_page_task, str(receipt.pk), page.file_key, True)
    except Exception:
        logger.exception('Receipt %s: could not queue shrinking its files', receipt_id)


# -- By hand: one page, or every file ------------------------------------------------------------


def check_request(receipt: Receipt, number: int, token: str | None) -> PageFile:
    """The refusals of a page's **Shrink file** button, with no write; returns the page.

    Raises:
        Http404: the receipt has no such page.
        ValidationError: the page is no longer the file `token` names (a merge, split or reorder
            in another tab), or any refusal of `check_shrink`.
    """
    page = page_file(receipt, number)
    if token is not None and not hmac.compare_digest(
        token.encode(), image_edit.page_token(page).encode()
    ):
        raise ValidationError(image_edit.CHANGED_MESSAGE)
    check_shrink(receipt, page)
    return page


def request_shrink(receipt: Receipt, page: PageFile) -> None:
    """Queue the shrink of `page` (what `check_request` returned): the page is `pending` until it
    is done, which is what the page shows meanwhile. Decided again under the receipt's lock.

    Raises:
        ValidationError: the page changed or can't be shrunk any more.
    """
    with transaction.atomic():
        locked = _lock(receipt.pk)
        found = _row_holding(locked, page.file_key) if locked is not None else None
        if found is None or locked is None:
            raise ValidationError(image_edit.CHANGED_MESSAGE)
        row, current = found
        check_shrink(locked, current)
        row.shrink = {'state': PENDING, 'at': timezone.now().isoformat()}
        _save_row(locked, row, ['shrink'])
        queue_page(locked, current.file_key)


def _never_shrunk(user) -> tuple:
    """The user's files that were never shrunk and could be: (receipts, pages) querysets."""
    receipts = (
        Receipt.objects.filter(
            user=user,
            uploaded=True,
            deleted_at__isnull=True,
            shrink={},
            kept_file_key='',
            content_type__in=SHRINKABLE_TYPES,
        )
        .exclude(status__in=IN_PROGRESS_STATUSES)
        .exclude(file_key='')
        .exclude(failure_reason__in=UNREADABLE_REASONS)
        # A key the JSON doesn't have is NULL in SQL, which `exclude` would drop too.
        .filter(
            Q(first_page_origin__failure_reason__isnull=True)
            | ~Q(first_page_origin__failure_reason__in=UNREADABLE_REASONS)
        )
    )
    pages = (
        ReceiptPage.objects.filter(
            receipt__user=user,
            receipt__uploaded=True,
            receipt__deleted_at__isnull=True,
            shrink={},
            kept_file_key='',
            content_type__in=SHRINKABLE_TYPES,
        )
        .exclude(receipt__status__in=IN_PROGRESS_STATUSES)
        .exclude(file_key='')
    )
    return receipts, pages


def count_unshrunk(user) -> int:
    """How many of the user's files "Shrink all" would shrink."""
    receipts, pages = _never_shrunk(user)
    return receipts.count() + pages.count()


def count_pending(user) -> int:
    """How many of the user's files are waiting to be shrunk."""
    return (
        Receipt.objects.filter(user=user, deleted_at__isnull=True, shrink__state=PENDING).count()
        + ReceiptPage.objects.filter(
            receipt__user=user, receipt__deleted_at__isnull=True, shrink__state=PENDING
        ).count()
    )


def shrink_all(user) -> int:
    """**Shrink all my receipt files**: mark every file never shrunk `pending` and queue them, a
    batch at a time (`shrink_pending`); returns how many. Files already shrunk, kept as they were,
    failed or undone are left alone; a receipt being read is shrunk once its reading settles."""
    receipts, pages = _never_shrunk(user)
    marked = {'state': PENDING, 'at': timezone.now().isoformat()}
    with transaction.atomic():
        # The receipt row is the lock (merge, split, reorder and a shrink take it first), taken in
        # pk order as a merge does, before any row is written: no deadlock with a merge.
        ids = {*receipts.values_list('pk', flat=True), *pages.values_list('receipt_id', flat=True)}
        list(
            Receipt.objects.select_for_update(of=('self',))
            .filter(pk__in=ids)
            .order_by('pk')
            .values_list('pk', flat=True)
        )
        receipts, pages = _never_shrunk(user)
        count = receipts.update(shrink=marked) + pages.update(shrink=marked)
        if count:
            enqueue_after_commit(shrink_pending_task, str(user.pk))
    return count


#: How many pending files one run of `shrink_pending` shrinks before it queues the next run, so
#: readings queued meanwhile go in between: a run is a few child processes (each up to the
#: document timeout), not hundreds.
BULK_BATCH = 5


@task(queue_name='receipts')
def shrink_pending_task(user_id: str) -> None:
    shrink_pending(user_id)


def shrink_pending(user_id: object, batch: int = BULK_BATCH) -> int:
    """Shrink up to `batch` of the user's `pending` files whose receipt is not being read, then
    queue the next run if there are more; returns how many were looked at. A file that can't be
    shrunk after all is taken out of `pending` (so the runs always end)."""
    due: list[tuple[object, str]] = list(
        Receipt.objects.filter(user_id=user_id, shrink__state=PENDING)
        .exclude(status__in=IN_PROGRESS_STATUSES)
        .values_list('pk', 'file_key')[:batch]
    )
    if len(due) < batch:
        due += list(
            ReceiptPage.objects.filter(receipt__user_id=user_id, shrink__state=PENDING)
            .exclude(receipt__status__in=IN_PROGRESS_STATUSES)
            .values_list('receipt_id', 'file_key')[: batch - len(due)]
        )
    for receipt_id, file_key in due:
        run_and_settle(receipt_id, file_key, automatic=True)
    if len(due) == batch:
        enqueue_after_commit(shrink_pending_task, str(user_id))
    return len(due)


#: A file `pending` for this long with nothing of its user's shrunk meanwhile, in a receipt not
#: being read, lost its task (a queueing failure, a worker that died mid-batch, a reading that
#: failed): `resume_stale_pending` queues its user's files again.
STALE_PENDING = timedelta(minutes=15)


def resume_stale_pending(now: datetime | None = None) -> int:
    """The safety net of `pending` files (run by `receipts.retry_due`): for each user with a
    `pending` file in a receipt out of the Trash and not being read, when none of their files was
    marked or shrunk for `STALE_PENDING`, queue `shrink_pending` again; returns how many users. A
    bulk shrink making progress stamps `at` on every file it finishes, so it is not doubled."""
    cutoff = (now or timezone.now()) - STALE_PENDING
    waiting = {
        *Receipt.objects.filter(shrink__state=PENDING, deleted_at__isnull=True)
        .exclude(status__in=IN_PROGRESS_STATUSES)
        .values_list('user_id', flat=True),
        *ReceiptPage.objects.filter(shrink__state=PENDING, receipt__deleted_at__isnull=True)
        .exclude(receipt__status__in=IN_PROGRESS_STATUSES)
        .values_list('receipt__user_id', flat=True),
    }
    resumed = 0
    for user_id in waiting:
        try:
            stamps = [
                *Receipt.objects.filter(user_id=user_id)
                .exclude(shrink={})
                .values_list('shrink__at', flat=True),
                *ReceiptPage.objects.filter(receipt__user_id=user_id)
                .exclude(shrink={})
                .values_list('shrink__at', flat=True),
            ]
            latest = max(
                (datetime.fromisoformat(stamp) for stamp in stamps if isinstance(stamp, str)),
                default=None,
            )
            if latest is not None and latest > cutoff:
                continue
            enqueue_after_commit(shrink_pending_task, str(user_id))
            resumed += 1
        except Exception:
            logger.exception('Could not resume the pending shrinks of user %s', user_id)
    return resumed


def _drop_pending(receipt_id: object, file_key: str) -> None:
    """Take a page that turned out not to be shrinkable out of `pending` (back to no state),
    unless its receipt started being read meanwhile."""
    with transaction.atomic():
        locked = _lock(receipt_id)
        found = _row_holding(locked, file_key) if locked is not None else None
        if found is None or locked is None or locked.status in IN_PROGRESS_STATUSES:
            # Being read now: its reading picks the pending file up when it settles.
            return
        row, _ = found
        if (row.shrink or {}).get('state') == PENDING:
            row.shrink = {}
            _save_row(locked, row, ['shrink'])


# -- Shrinking ------------------------------------------------------------------------------------


def _lock(receipt_id: object) -> Receipt | None:
    return (
        Receipt.objects.select_for_update(of=('self',))
        .select_related('user')
        .filter(pk=receipt_id, uploaded=True)
        .first()
    )


def _row_holding(locked: Receipt, file_key: str) -> tuple[Receipt | ReceiptPage, PageFile] | None:
    """The row of `locked` whose file is `file_key` (page 1 or one of its pages), or `None`."""
    if locked.file_key == file_key:
        return locked, own_file(locked)
    page = ReceiptPage.objects.filter(receipt=locked, file_key=file_key).first()
    if page is None:
        return None
    return page, row_file(page)


def _save_row(locked: Receipt, row: Receipt | ReceiptPage, fields: list[str]) -> None:
    now = timezone.now()
    if isinstance(row, Receipt):
        row.updated_at = now
        row.save(update_fields=[*fields, 'updated_at'])
    else:
        row.save(update_fields=fields)
        Receipt.objects.filter(pk=locked.pk).update(updated_at=now)


def _record(receipt_id: object, file_key: str, state: dict) -> None:
    """Remember what came of shrinking the page holding `file_key` (when it still does)."""
    with transaction.atomic():
        locked = _lock(receipt_id)
        found = _row_holding(locked, file_key) if locked is not None else None
        if found is None or locked is None:
            return
        row, _ = found
        row.shrink = {**state, 'at': timezone.now().isoformat()}
        _save_row(locked, row, ['shrink'])


def _new_name(name: str, content_type: str) -> str:
    """The shrunk file's name: its stem with the extension of its new type."""
    if not name:
        return ''
    stem, _ = split_extension(name)
    return f'{stem}{_EXTENSIONS.get(content_type, "")}'[:255]


def _validated(prepared: documents.PreparedInput, from_bytes: int) -> Swap | dict:
    """What the child answered, trusted only when it makes sense: a `Swap` for a shrunk file, or
    the state to record (`kept`, `failed`)."""
    meta = prepared.shrunk or {}
    kind = meta.get('kind')
    if kind == shrink_engine.KEPT and not prepared.images:
        return {'state': KEPT, 'kind': KEPT, 'from_bytes': from_bytes, 'to_bytes': from_bytes}
    content_type = meta.get('content_type')
    if (
        kind not in shrink_engine.KINDS
        or kind == shrink_engine.KEPT
        or content_type not in _EXTENSIONS
        or len(prepared.images) != 1
    ):
        return {'state': FAILED, 'error': 'BadReply'}
    data = prepared.images[0]
    if documents.sniff_content_type(data) != content_type:
        return {'state': FAILED, 'error': 'BadReply'}
    if not shrink_engine.worth_it(from_bytes, len(data)):
        return {'state': KEPT, 'kind': KEPT, 'from_bytes': from_bytes, 'to_bytes': from_bytes}
    return Swap(data, content_type, kind, from_bytes)


def _find_page(receipt: Receipt, number: int | None, file_key: str | None) -> PageFile | None:
    for page in list_pages(receipt):
        if (file_key is not None and page.file_key == file_key) or (
            file_key is None and page.number == number
        ):
            return page
    return None


def shrink_page(
    receipt_id: object,
    number: int | None = None,
    *,
    file_key: str | None = None,
    automatic: bool = False,
) -> str | None:
    """Shrink the page of the receipt `receipt_id` whose file is `file_key` (or, without one, page
    `number`; see the module docstring) and return the state it ends in (`shrunk`, `kept`,
    `failed`), or `None` when nothing was done: the receipt or page is gone, it can't be shrunk
    now, or (`automatic`) the automatic shrink does not act on it. Never raises for a file that
    can't be shrunk."""
    receipt = Receipt.objects.select_related('user').filter(pk=receipt_id, uploaded=True).first()
    if receipt is None:
        return None
    page = _find_page(receipt, number, file_key)
    if page is None or not shrinkable(receipt, page):
        return None
    if automatic and not _wanted_automatically(receipt, page):
        return None

    config = ReceiptsSettings.load()
    try:
        data = get_storage().get_object_bytes(
            page.file_key, max_bytes=max(config.max_file_bytes, page.size_bytes)
        )
    except (ObjectTooLargeError, ClientError, BotoCoreError) as exc:
        logger.warning('Receipt %s: could not read page %s to shrink it', receipt.pk, page.number)
        _record(receipt.pk, page.file_key, {'state': FAILED, 'error': type(exc).__name__})
        return FAILED
    edit = image_edit.stored(page.image_edit) if page.content_type in documents.IMAGE_TYPES else {}
    try:
        prepared = documents.prepare_input(
            data, page.content_type, shrink=True, image_edit=edit or None
        )
    except documents.DocumentError as exc:
        logger.warning(
            'Receipt %s: page %s could not be shrunk (%s)',
            receipt.pk,
            page.number,
            type(exc).__name__,
        )
        _record(receipt.pk, page.file_key, {'state': FAILED, 'error': type(exc).__name__})
        return FAILED

    result = _validated(prepared, len(data))
    if isinstance(result, dict):
        _record(receipt.pk, page.file_key, result)
        return result['state']
    return _store(receipt, page, edit, result)


def _store(receipt: Receipt, page: PageFile, edit: dict, swap: Swap) -> str | None:
    """Write the shrunk file and switch the page to it (see the module docstring)."""
    storage = get_storage()
    row_id = page.page_id or receipt.pk
    key = shrunk_key(receipt.user_id, row_id)
    try:
        storage.put_object(key, swap.data, content_type=swap.content_type)
    except (ClientError, BotoCoreError) as exc:
        logger.warning('Receipt %s: could not write the shrunk page %s', receipt.pk, page.number)
        _delete_quietly(key)
        _record(receipt.pk, page.file_key, {'state': FAILED, 'error': type(exc).__name__})
        return FAILED
    switched = False
    retention = 0
    try:
        with transaction.atomic():
            locked = _lock(receipt.pk)
            found = _row_holding(locked, page.file_key) if locked is not None else None
            if found is None or locked is None:
                return None
            row, current = found
            if (
                not shrinkable(locked, current)
                or image_edit.stored(current.image_edit) != edit
                or row.kept_file_key
            ):
                return None
            retention = ReceiptsSettings.load().original_retention_days
            now = timezone.now()
            row.kept_file_key = current.file_key
            row.kept_filename = current.original_filename
            row.kept_content_type = current.content_type
            row.kept_size_bytes = current.size_bytes
            row.kept_preview_key = current.preview_key
            row.kept_preview_size_bytes = current.preview_size_bytes
            row.kept_image_edit = current.image_edit or {}
            row.kept_until = now + timedelta(days=retention)
            row.file_key = key
            row.original_filename = _new_name(current.original_filename, swap.content_type)
            row.content_type = swap.content_type
            row.size_bytes = len(swap.data)
            row.preview_key = ''
            row.preview_size_bytes = 0
            row.image_edit = {}
            row.shrink = {
                'state': SHRUNK,
                'kind': swap.kind,
                'from_bytes': swap.from_bytes,
                'to_bytes': len(swap.data),
                'at': now.isoformat(),
            }
            _save_row(locked, row, [*_KEPT_COLUMNS, *_FILE_COLUMNS, 'shrink'])
            # Both are billed while the original is kept.
            add_stored_bytes(locked.user_id, len(swap.data))
            switched = True
    finally:
        if not switched:
            _delete_quietly(key)
    if retention == 0:
        # No undo: the original goes at once (unless the receipt is being read meanwhile: its
        # `kept_until` is now, so the daily job does it).
        delete_kept(receipt.pk, key, force=True)
    return SHRUNK


def _delete_quietly(*keys: str) -> None:
    for key in keys:
        if not key:
            continue
        try:
            get_storage().delete_object(key)
        except Exception:
            logger.exception('Could not delete the object %s', key)


# -- Undoing, re-cropping --------------------------------------------------------------------------


def _restored_name(current: str, kept: str) -> str:
    """The name the original gets back: the shrunk file's (it may have been renamed) with the
    original's extension; the original's own when the shrunk file has none."""
    if not current:
        return kept
    stem, _ = split_extension(current)
    _, extension = split_extension(kept)
    return f'{stem}{extension}'[:255]


def restore_locked(locked: Receipt, row: Receipt | ReceiptPage, *, edit: dict | None = None) -> str:
    """Put the kept original of `row` back as its file (with its crop, or `edit` when given: a new
    crop made on it, after which the page is `pending`, to shrink again), inside the caller's
    transaction with `locked` (the receipt) row-locked. Returns the original's key (the page's file
    now); the shrunk file is deleted after commit. Without `edit` the page's state becomes
    `undone`. The caller has checked there is a kept original."""
    shrunk = row.file_key
    shrunk_size = row.size_bytes
    row.original_filename = _restored_name(row.original_filename, row.kept_filename)
    row.file_key = row.kept_file_key
    row.content_type = row.kept_content_type
    row.size_bytes = row.kept_size_bytes
    row.preview_key = row.kept_preview_key
    row.preview_size_bytes = row.kept_preview_size_bytes
    row.image_edit = edit if edit is not None else (row.kept_image_edit or {})
    _clear_kept(row)
    now = timezone.now().isoformat()
    if edit is None:
        row.shrink = {**(row.shrink or {}), 'state': UNDONE, 'undone_at': now}
    else:
        row.shrink = {'state': PENDING, 'at': now}
    _save_row(locked, row, [*_FILE_COLUMNS, *_KEPT_COLUMNS, 'shrink'])
    add_stored_bytes(locked.user_id, -shrunk_size)
    transaction.on_commit(lambda: _delete_quietly(shrunk))
    return row.file_key


def _clear_kept(row: Receipt | ReceiptPage) -> None:
    row.kept_file_key = ''
    row.kept_filename = ''
    row.kept_content_type = ''
    row.kept_size_bytes = 0
    row.kept_preview_key = ''
    row.kept_preview_size_bytes = 0
    row.kept_image_edit = {}
    row.kept_until = None


def _find(locked: Receipt, number: int) -> Receipt | ReceiptPage:
    if number == 1:
        return locked
    page = ReceiptPage.objects.filter(receipt=locked, number=number).first()
    if page is None:
        raise Http404('There is no such page.')
    return page


def check_undo(receipt: Receipt, page: PageFile) -> None:
    """The refusals of Undo shrink, with no write.

    Raises:
        ValidationError: the receipt is in the Trash or being read, or no original is kept.
    """
    if receipt.deleted_at is not None:
        raise ValidationError(TRASHED_MESSAGE)
    if receipt.status in IN_PROGRESS_STATUSES:
        raise ValidationError(BEING_READ_MESSAGE)
    if not page.kept_file_key:
        raise ValidationError(NO_ORIGINAL_MESSAGE)


def undo(receipt: Receipt, number: int) -> None:
    """Put the kept original of page `number` back, with its crop (see the module docstring).

    Raises:
        ValidationError: any refusal of `check_undo`, decided again under the lock.
        Http404: the receipt or page no longer exists.
    """
    with transaction.atomic():
        locked = _lock(receipt.pk)
        if locked is None or locked.user_id != receipt.user_id:
            raise Http404('This receipt no longer exists.')
        row = _find(locked, number)
        check_undo(locked, own_file(row) if isinstance(row, Receipt) else row_file(row))
        restore_locked(locked, row)


# -- Deleting kept originals ----------------------------------------------------------------------


def delete_kept(receipt_id: object, file_key: str, *, force: bool = False) -> bool:
    """Delete the kept original of the page of `receipt_id` whose file is `file_key`, when its
    `kept_until` has passed (or `force`: retention 0) and the receipt is not being read (a reading
    may be using it; the next run does it). The page forgets the original and its bytes stop being
    billed in one transaction; the objects are deleted after commit (a failed delete leaves an
    orphan object, never a page pointing at nothing). Returns whether it was deleted."""
    with transaction.atomic():
        locked = _lock(receipt_id)
        found = _row_holding(locked, file_key) if locked is not None else None
        if found is None or locked is None:
            return False
        row, _ = found
        if not row.kept_file_key or locked.status in IN_PROGRESS_STATUSES:
            return False
        if not force and (row.kept_until is None or row.kept_until > timezone.now()):
            return False
        keys = (row.kept_file_key, row.kept_preview_key)
        freed = row.kept_size_bytes + row.kept_preview_size_bytes
        _clear_kept(row)
        _save_row(locked, row, _KEPT_COLUMNS)
        add_stored_bytes(locked.user_id, -freed)
        transaction.on_commit(lambda: _delete_quietly(*keys))
    return True


#: Rows read per query of the job, and how long one run may go on.
PURGE_BATCH = 500
PURGE_TIME_BUDGET_SECONDS = 600


def purge_expired_originals(now: datetime | None = None) -> int:
    """Delete the kept originals whose `kept_until` has passed (the daily job), oldest first, in
    batches until none is due or `PURGE_TIME_BUDGET_SECONDS` have gone; returns how many. One that
    fails, or whose receipt is being read, is logged or left for the next run."""
    now = now or timezone.now()
    started = time.monotonic()
    deleted = 0
    for model, owner in ((Receipt, 'pk'), (ReceiptPage, 'receipt_id')):
        after: tuple[datetime, object] | None = None
        while time.monotonic() - started < PURGE_TIME_BUDGET_SECONDS:
            due = model.objects.filter(kept_until__lte=now).exclude(kept_file_key='')
            if after is not None:
                until, pk = after
                due = due.filter(kept_until__gte=until).exclude(kept_until=until, pk__lte=pk)
            batch = list(
                due.order_by('kept_until', 'pk').values_list('pk', 'kept_until', owner, 'file_key')[
                    :PURGE_BATCH
                ]
            )
            if not batch:
                break
            for pk, until, receipt_id, file_key in batch:
                try:
                    deleted += delete_kept(receipt_id, file_key)
                except Exception:
                    logger.exception('Receipt %s: could not delete a kept original', receipt_id)
                after = (until, pk)
    return deleted


# -- Settings -------------------------------------------------------------------------------------


def _kept_originals(model):
    return model.objects.filter(kept_until__isnull=False).exclude(kept_file_key='')


def kept_original_count() -> int:
    """How many originals of shrunk files are kept now, for every user (two counts)."""
    return sum(_kept_originals(model).count() for model in (Receipt, ReceiptPage))


def originals_expiring(days: int, now: datetime | None = None) -> int:
    """How many originals kept now would be past their date if they were kept `days` days from
    when their file was shrunk instead of the site's current days: what lowering "Keep originals
    for" to `days` deletes at the next daily run (every kept original for 0)."""
    shift = days - ReceiptsSettings.load().original_retention_days
    if shift >= 0 and days:
        return 0
    cutoff = (now or timezone.now()) - timedelta(days=shift)
    return sum(
        _kept_originals(model).filter(kept_until__lte=cutoff).count()
        for model in (Receipt, ReceiptPage)
    )


def set_retention(days: int) -> int | None:
    """Make `days` the site's "Keep originals for" (the admin's settings page). `None` when it
    was already that; else how many kept originals were moved. The originals kept now follow:
    each `kept_until` moves by the difference (one `UPDATE` per table), so it stays "when it was
    shrunk + the days"; one whose time has then passed goes at the next run of the daily job (with
    0, every one of them).

    The two `UPDATE`s touch every user's kept originals and hold their row locks until the
    caller's transaction commits (the admin's change view is one), so a shrink, undo or merge of
    one of those receipts waits for it: an admin save, rare and short.

    Raises:
        ValidationError: `days` outside 0 to `MAX_RETENTION_DAYS`.
    """
    if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= MAX_RETENTION_DAYS:
        raise ValidationError({'original_retention_days': RETENTION_MESSAGE})
    ReceiptsSettings.load()  # Make sure the row exists before locking it.
    with transaction.atomic():
        # Locked, so two saves at once each move the kept originals by what they really change.
        config = ReceiptsSettings.objects.select_for_update().get(pk=1)
        shift = days - config.original_retention_days
        if not shift:
            return None
        config.original_retention_days = days
        config.save(update_fields=['original_retention_days'])
        moved = F('kept_until') + timedelta(days=shift)
        return sum(
            _kept_originals(model).update(kept_until=moved) for model in (Receipt, ReceiptPage)
        )


def update_settings(user, *, shrink_new_files: bool | None = None) -> bool:
    """Change the account's own shrink setting (`None` leaves it as it is) and return whether it
    changed. How long originals are kept is the site's, not the account's (`set_retention`)."""
    if shrink_new_files is None:
        return False
    account = get_account(user)
    if account.shrink_new_files == shrink_new_files:
        return False
    ReceiptsAccount.objects.filter(pk=account.pk).update(shrink_new_files=shrink_new_files)
    return True
