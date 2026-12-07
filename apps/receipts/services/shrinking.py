"""Shrinking a receipt's stored files to save storage, and undoing it (issue #391).

**What happens.** A page (an image or a PDF; `shrinkable`) is read from storage and handed to the
sandboxed document child (`documents.prepare_input(..., shrink=True)`, the work is
`shrink_engine`'s), **with its crop and rotation**: an image's edit is baked into the shrunk file.
When the result is at least `shrink_engine.MIN_GAIN` smaller, it is written under a new key
(`storage.shrunk_key`) and the page's file columns are switched to it in one transaction; the
columns of the file it replaces move to the page's `kept_*` columns (`models.kept`) together with
the edit, which becomes `{}` (it is in the file now). The original is **kept** for the account's
`original_retention_days` (0 to 365, default 30; 0 = deleted at once, no undo) and **billed**
while it is: `stored_bytes` counts both files until `delete_kept` removes it (the daily
`receipts.purge_shrunk_originals` job, or at once for 0). Shrinking itself is free.

**Never bigger, never lost.** A result that does not save enough, or any failure (a file that
can't be read, the child's budget), leaves the file as it is and is remembered on the page
(`shrink`: state `kept` / `failed`), never retried automatically.

**When.** Automatically once a receipt has been read (`queue_after_reading`, called by
`processing` after the result is saved and the automatic merge has had its go), when the
account's `shrink_new_files` is on, for pages that were never shrunk (any `shrink` state means
"leave it": shrunk, kept, failed or undone). By hand from a page (`queue_page`, issue #391's
button, also for files stored before the feature). The AI reads the kept original while there is
one (`pages.PageFile.for_reading`).

**Undo** (`undo`) puts the original back, with its crop, while it is kept; the page's state
becomes `undone` (never shrunk by itself again). **Cropping a shrunk page again** while the
original is kept edits the original: `image_edit.save_edit` puts it back with the new edit
(`restore_locked`) and the page is shrunk again from it (`queue_page`).

**Races.** The child runs outside any transaction; the swap locks the receipt's row (what merge,
split, reordering and `image_edit.save_edit` lock first) and finds the page again by the key it
read: a page that moved, was re-cropped, put back or trashed meanwhile is not touched, and the
object just written is deleted again.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.tasks import task
from django.utils import timezone

from apps.core.services.filenames import split_extension
from apps.core.services.queue import enqueue_after_commit

from ..models import (
    IN_PROGRESS_STATUSES,
    MAX_RETENTION_DAYS,
    Receipt,
    ReceiptPage,
    ReceiptsSettings,
)
from . import documents, image_edit, shrink_engine
from .accounts import add_stored_bytes, get_account
from .pages import UNREADABLE_REASONS, PageFile, list_pages, own_file, row_file
from .storage import get_storage, shrunk_key

logger = logging.getLogger(__name__)

# The states a page's `shrink` can be in (any of them stops the automatic shrink).
SHRUNK = 'shrunk'
KEPT = 'kept'
FAILED = 'failed'
UNDONE = 'undone'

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
RETENTION_MESSAGE = f'Keep originals for 0 to {MAX_RETENTION_DAYS} days.'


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
    if page.kept_file_key:
        raise ValidationError(ALREADY_SHRUNK_MESSAGE)
    if not shrinkable(receipt, page):
        raise ValidationError(NOT_SHRINKABLE_MESSAGE)


# -- Queueing -------------------------------------------------------------------------------------


@task(queue_name='receipts')
def shrink_page_task(receipt_id: str, number: int, automatic: bool = False) -> None:
    shrink_page(receipt_id, number, automatic=automatic)


def queue_page(receipt: Receipt, number: int) -> None:
    """Shrink page `number` of `receipt` (by hand: whatever its earlier state), after commit."""
    enqueue_after_commit(shrink_page_task, str(receipt.pk), number, False)


def queue_after_reading(receipt_id: object) -> None:
    """Shrink, after a reading settled, the pages of the receipt that were never shrunk, when its
    account has `shrink_new_files` on. The automatic merge may have folded the receipt into
    another one meanwhile: that one's pages are looked at instead. Never raises."""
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
        if receipt is None or not get_account(receipt.user).shrink_new_files:
            return
        for page in list_pages(receipt):
            if not page.shrink and shrinkable(receipt, page):
                enqueue_after_commit(shrink_page_task, str(receipt.pk), page.number, True)
    except Exception:
        logger.exception('Receipt %s: could not queue shrinking its files', receipt_id)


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
        row.shrink = state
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


def shrink_page(receipt_id: object, number: int, *, automatic: bool = False) -> str | None:
    """Shrink page `number` of the receipt `receipt_id` (see the module docstring) and return the
    state it ends in (`shrunk`, `kept`, `failed`), or `None` when nothing was done: the receipt or
    page is gone, it can't be shrunk now, or (`automatic`) it was shrunk, kept, undone or failed
    before. Never raises for a file that can't be shrunk."""
    receipt = Receipt.objects.select_related('user').filter(pk=receipt_id, uploaded=True).first()
    if receipt is None:
        return None
    try:
        page = next(p for p in list_pages(receipt) if p.number == number)
    except StopIteration:
        return None
    if not shrinkable(receipt, page) or (automatic and page.shrink):
        return None

    config = ReceiptsSettings.load()
    try:
        data = get_storage().get_object_bytes(
            page.file_key, max_bytes=max(config.max_file_bytes, page.size_bytes)
        )
    except (ClientError, BotoCoreError) as exc:
        logger.warning('Receipt %s: could not read page %s to shrink it', receipt.pk, number)
        _record(receipt.pk, page.file_key, {'state': FAILED, 'error': type(exc).__name__})
        return FAILED
    edit = image_edit.stored(page.image_edit) if page.content_type in documents.IMAGE_TYPES else {}
    try:
        prepared = documents.prepare_input(
            data, page.content_type, shrink=True, image_edit=edit or None
        )
    except documents.DocumentError as exc:
        logger.warning(
            'Receipt %s: page %s could not be shrunk (%s)', receipt.pk, number, type(exc).__name__
        )
        _record(receipt.pk, page.file_key, {'state': FAILED, 'error': type(exc).__name__})
        return FAILED

    result = _validated(prepared, len(data))
    if isinstance(result, dict):
        _record(receipt.pk, page.file_key, {**result, 'at': timezone.now().isoformat()})
        return result['state']
    return _store(receipt, page, edit, result)


def _store(receipt: Receipt, page: PageFile, edit: dict, swap: Swap) -> str | None:
    """Write the shrunk file and switch the page to it (see the module docstring)."""
    storage = get_storage()
    row_id = page.page_id or receipt.pk
    key = shrunk_key(receipt.user_id, row_id)
    storage.put_object(key, swap.data, content_type=swap.content_type)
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
            retention = get_account(locked.user).original_retention_days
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
            _save_row(
                locked,
                row,
                [
                    'kept_file_key',
                    'kept_filename',
                    'kept_content_type',
                    'kept_size_bytes',
                    'kept_preview_key',
                    'kept_preview_size_bytes',
                    'kept_image_edit',
                    'kept_until',
                    'file_key',
                    'original_filename',
                    'content_type',
                    'size_bytes',
                    'preview_key',
                    'preview_size_bytes',
                    'image_edit',
                    'shrink',
                ],
            )
            # Both files are billed while the original is kept.
            add_stored_bytes(locked.user_id, len(swap.data))
            switched = True
    finally:
        if not switched:
            _delete_quietly(key)
    if retention == 0:
        # No undo: the original goes at once (a storage error leaves it to the daily job, its
        # `kept_until` being now).
        try:
            delete_kept(receipt.pk, key, force=True)
        except Exception:
            logger.exception("Receipt %s: could not delete a shrunk file's original", receipt.pk)
    return SHRUNK


def _delete_quietly(key: str) -> None:
    try:
        get_storage().delete_object(key)
    except ClientError, BotoCoreError:
        logger.exception('Could not delete the object %s', key)


# -- Undoing, re-cropping --------------------------------------------------------------------------


def restore_locked(locked: Receipt, row: Receipt | ReceiptPage, *, edit: dict | None = None) -> str:
    """Put the kept original of `row` back as its file (with its crop, or `edit` when given: a new
    crop made on it), inside the caller's transaction with `locked` (the receipt) row-locked.
    Returns the shrunk file's key, which the caller deletes after commit; the page's state becomes
    `undone`. The caller has checked there is a kept original."""
    shrunk = row.file_key
    shrunk_size = row.size_bytes
    row.file_key = row.kept_file_key
    row.original_filename = row.kept_filename
    row.content_type = row.kept_content_type
    row.size_bytes = row.kept_size_bytes
    row.preview_key = row.kept_preview_key
    row.preview_size_bytes = row.kept_preview_size_bytes
    row.image_edit = edit if edit is not None else (row.kept_image_edit or {})
    row.kept_file_key = ''
    row.kept_filename = ''
    row.kept_content_type = ''
    row.kept_size_bytes = 0
    row.kept_preview_key = ''
    row.kept_preview_size_bytes = 0
    row.kept_image_edit = {}
    row.kept_until = None
    row.shrink = {**(row.shrink or {}), 'state': UNDONE, 'undone_at': timezone.now().isoformat()}
    _save_row(
        locked,
        row,
        [
            'file_key',
            'original_filename',
            'content_type',
            'size_bytes',
            'preview_key',
            'preview_size_bytes',
            'image_edit',
            'kept_file_key',
            'kept_filename',
            'kept_content_type',
            'kept_size_bytes',
            'kept_preview_key',
            'kept_preview_size_bytes',
            'kept_image_edit',
            'kept_until',
            'shrink',
        ],
    )
    add_stored_bytes(locked.user_id, -shrunk_size)
    transaction.on_commit(lambda: _delete_quietly(shrunk))
    return shrunk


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
    `kept_until` has passed (or `force`: retention 0). The objects are deleted under the receipt's
    lock, before the columns are cleared (a storage error leaves everything for the next run).
    Returns whether it was deleted."""
    storage = get_storage()
    with transaction.atomic():
        locked = _lock(receipt_id)
        found = _row_holding(locked, file_key) if locked is not None else None
        if found is None or locked is None:
            return False
        row, _ = found
        if not row.kept_file_key:
            return False
        if not force and (row.kept_until is None or row.kept_until > timezone.now()):
            return False
        for key in (row.kept_file_key, row.kept_preview_key):
            if key:
                storage.delete_object(key)
        freed = row.kept_size_bytes + row.kept_preview_size_bytes
        row.kept_file_key = ''
        row.kept_filename = ''
        row.kept_content_type = ''
        row.kept_size_bytes = 0
        row.kept_preview_key = ''
        row.kept_preview_size_bytes = 0
        row.kept_image_edit = {}
        row.kept_until = None
        _save_row(
            locked,
            row,
            [
                'kept_file_key',
                'kept_filename',
                'kept_content_type',
                'kept_size_bytes',
                'kept_preview_key',
                'kept_preview_size_bytes',
                'kept_image_edit',
                'kept_until',
            ],
        )
        add_stored_bytes(locked.user_id, -freed)
    return True


#: Rows looked at per run of the job, per table.
PURGE_BATCH = 500


def purge_expired_originals(now: datetime | None = None) -> int:
    """Delete the kept originals whose `kept_until` has passed (the daily job); returns how many.
    One that fails is logged and left for the next run."""
    now = now or timezone.now()
    due: list[tuple[object, str]] = list(
        Receipt.objects.filter(kept_until__lte=now)
        .exclude(kept_file_key='')
        .values_list('pk', 'file_key')[:PURGE_BATCH]
    )
    due += list(
        ReceiptPage.objects.filter(kept_until__lte=now)
        .exclude(kept_file_key='')
        .values_list('receipt_id', 'file_key')[:PURGE_BATCH]
    )
    deleted = 0
    for receipt_id, file_key in due:
        try:
            deleted += delete_kept(receipt_id, file_key)
        except Exception:
            logger.exception('Receipt %s: could not delete a kept original', receipt_id)
    return deleted


# -- The account's settings -----------------------------------------------------------------------


def clean_retention(value: object) -> int:
    """`value` as a number of days to keep originals.

    Raises:
        ValidationError: not a whole number from 0 to `MAX_RETENTION_DAYS`.
    """
    if isinstance(value, bool):
        raise ValidationError({'original_retention_days': RETENTION_MESSAGE})
    try:
        days = int(str(value).strip())
    except TypeError, ValueError:
        raise ValidationError({'original_retention_days': RETENTION_MESSAGE}) from None
    if not 0 <= days <= MAX_RETENTION_DAYS:
        raise ValidationError({'original_retention_days': RETENTION_MESSAGE})
    return days


def update_settings(
    user, *, shrink_new_files: bool | None = None, retention_days: object = None
) -> None:
    """Change the account's shrink settings (`None` leaves one as it is). A new retention applies
    to the originals still kept, counted from when each was shrunk: they are deleted at the next
    run of the job when that time has passed (or at once with 0, by the job too).

    Raises:
        ValidationError: a retention outside 0 to `MAX_RETENTION_DAYS`.
    """
    days = clean_retention(retention_days) if retention_days is not None else None
    account = get_account(user)
    fields = []
    if shrink_new_files is not None and account.shrink_new_files != shrink_new_files:
        account.shrink_new_files = shrink_new_files
        fields.append('shrink_new_files')
    if days is not None and account.original_retention_days != days:
        account.original_retention_days = days
        fields.append('original_retention_days')
    if not fields:
        return
    with transaction.atomic():
        account.save(update_fields=fields)
        if days is not None:
            for model, owner in ((Receipt, 'user'), (ReceiptPage, 'receipt__user')):
                rows = model.objects.filter(**{owner: user}).exclude(kept_file_key='')
                for row in rows.only('pk', 'shrink', 'kept_until'):
                    shrunk_at = _parse_time((row.shrink or {}).get('at'))
                    if shrunk_at is None:
                        continue
                    model.objects.filter(pk=row.pk).update(
                        kept_until=shrunk_at + timedelta(days=days)
                    )


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
