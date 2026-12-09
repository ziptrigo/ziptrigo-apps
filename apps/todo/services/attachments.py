"""Attachments: files on a task, uploaded straight to S3 and billed by storage (issue #184).

1. `start_upload` validates the request and creates an `Attachment(uploaded=False)`, returning a
   presigned PUT URL whose signature binds the exact `Content-Length` and the client-computed
   `x-amz-checksum-sha256`: S3 refuses a body that differs in size or content. (That needs a SigV4
   client, which `services.storage.get_storage` builds; the core storage fails closed otherwise.)
2. The client PUTs the file to the URL.
3. `complete_upload` checks the object landed with the declared size, **reads it back and compares
   its SHA-256 with the declared one -- always, not only when S3 echoes a checksum** (streamed in
   chunks, so memory stays bounded for a 50 MiB file; a failed read-back is a failure, not a pass),
   **sniffs its first bytes** (`inline_type`: only a PDF or an image a browser may show inline is
   ever served inline, and only by what the bytes are, never the claimed type), marks it uploaded
   and counts its bytes against the account's storage. It refuses (and deletes the object) when the
   task was trashed or deleted since the upload began.

An upload the user cancels (`cancel_upload`) is removed at once, so it stops counting toward the
per-task cap; one that is never completed is cleaned up after 24 hours (`abandon_uploads`, by the
`cleanup_uploads` job). Both claim the row first (a conditional delete on `uploaded=False`) and
delete the object only after winning, so a `complete` that arrives late finds no row. Nothing is
billed for an upload until it completes. Downloads are short-
lived presigned GET URLs (`download_url`); uploads and downloads are refused while the account is
frozen (storage unpaid).

**Known window** (accepted): an upload still in flight when its task is deleted for good can
land its object *after* `delete_for_tasks` ran. Object keys are per attachment, not per task, so
there is no task prefix to sweep. The object is removed when the browser reports the finished PUT
(`complete` finds no row and calls `discard_orphan_object`), and the deletes above are repeated once
the rows are gone, which narrows it; what remains is a PUT landing after that with a browser that
never calls `complete` (the tab closed mid-upload). That object is never billed, and goes with the
user's prefix when the account is deleted.

**Files on comments.** A comment's files are the same rows with `for_comment` true. The browser
uploads them (the same `start` / PUT / `complete` calls, `start_upload(..., for_comment=True)`, which
also works on a completed task, since a completed task can be commented on) *before* the comment is
saved, as drafts with no comment yet; `link_to_comment` then ties the uploaded drafts to the comment
being added or edited, and `remove_from_comment` deletes ones the edit removes. The task's own
"Attachments" list and `attachment_count` leave `for_comment` rows out. A draft never linked
(`discard_draft`, or abandoned: `abandon_comment_files`, by `cleanup_uploads`) is deleted after a
day. Deleting a comment keeps its files, still billed, like the comment's own text, until it is
restored or its task is deleted. They share the task's cap on files.

**Shrinking** (issue #403, `services.shrinking`): an image uploaded with the "Shrink images" box
ticked (`Attachment.shrink_requested`) is queued for a smaller WebP once `complete_upload` has
verified it. The shrunk file is a second object (`Attachment.file_key`) and the original is kept
for a while (`kept_file_key`), so **every place that reads or deletes an object uses
`Attachment.object_key` / `object_keys`** and subtracts `stored_size` (both files), never
`attachment_key` and `size_bytes` alone.

Trashing a task keeps its attachments, still billed (like Receipts' Trash). They go with the task
when it is deleted for good or purged (`delete_for_tasks`, called by `services.tasks` inside the
transaction that deletes the task), and with the user (`services.lifecycle.delete_user_storage`).
"""

import base64
import binascii
import hashlib
import logging
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.core.services.filenames import EMPTY_NAME_MESSAGE, renamed
from apps.core.services.sniff import IMAGE_SNIFF_BYTES, sniff_image_type, sniff_inline_type

from ..models import Attachment, Comment, EventKind, Task, TodoSettings
from . import events, shrinking
from .accounts import add_stored_bytes, get_account, is_frozen, lock_account
from .errors import AccountFrozenError
from .storage import GET_URL_EXPIRES_SECONDS, PUT_URL_EXPIRES_SECONDS, attachment_key, get_storage

logger = logging.getLogger(__name__)

#: How long an upload may stay un-completed before `abandon_uploads` removes it.
ABANDONED_AFTER = timedelta(hours=24)

#: What a failing S3 call raises (a per-key failure of `delete_objects` is a `RuntimeError`).
STORAGE_ERRORS = (ClientError, BotoCoreError, RuntimeError)

#: What reading an object back can raise: a failing S3 call, or the connection dropping mid-body.
READ_ERRORS = (ClientError, BotoCoreError, OSError)

#: How much of the object `complete_upload` reads at a time when verifying it.
READ_CHUNK_BYTES = 1024 * 1024

FILENAME_MAX = 255
_MIB = 1024 * 1024


@dataclass(slots=True)
class UploadTicket:
    """What a client needs to upload one file: PUT the bytes to `url` with these `headers`."""

    attachment: Attachment
    url: str
    headers: dict[str, str]
    expires_in: int


def clean_filename(name: str) -> str:
    """A display-safe name: control characters stripped, `/` and `\\` replaced by `_` (a name is
    never a path), at most 255 characters, `file` when nothing is left."""
    stripped = ''.join(ch for ch in name if unicodedata.category(ch) != 'Cc')
    cleaned = stripped.replace('/', '_').replace('\\', '_').strip()
    return cleaned[:FILENAME_MAX].strip() or 'file'


def format_megabytes(size: int) -> str:
    """`50` for 50 MiB, `0.5` for half of one: the "N MB" of a limit message."""
    value = size / _MIB
    return f'{value:.0f}' if value >= 10 or value == int(value) else f'{value:.1f}'


def _validate_checksum(checksum_sha256: str) -> str:
    """The base64 SHA-256 S3 expects in `x-amz-checksum-sha256` (44 characters)."""
    try:
        if len(base64.b64decode(checksum_sha256, validate=True)) == 32:
            return checksum_sha256
    except binascii.Error, ValueError:
        pass
    raise ValidationError('The file checksum must be a base64-encoded SHA-256.')


def start_upload(
    task: Task,
    *,
    filename: str,
    size: int,
    declared_type: str,
    checksum_sha256: str,
    for_comment: bool = False,
    shrink: bool | None = None,
) -> UploadTicket:
    """Register a new upload on `task` and presign its PUT. The caller must have checked that
    `task` belongs to the requesting user. With `for_comment` the file is a draft for a comment
    (see the module docstring) and a completed task is fine. `shrink` is whether an image is
    shrunk once uploaded (the upload's "Shrink images" box); `None` follows the account's
    `shrink_new_images`.

    Raises:
        AccountFrozenError: the account's storage is unpaid.
        ValidationError: the task is in the Trash or completed, the size is not between 1 byte and
            `max_attachment_bytes`, the task already has `max_attachments_per_task` attachments
            (uploads in progress count), or the checksum is malformed.
    """
    config = TodoSettings.load()
    account = get_account(task.user)

    if task.is_trashed:
        raise ValidationError('Files cannot be attached to a task in the trash.')
    if task.is_completed and not for_comment:
        raise ValidationError('Files cannot be attached to a completed task.')
    if size < 1:
        raise ValidationError('The file is empty.')
    if size > config.max_attachment_bytes:
        raise ValidationError(
            f'The file is too large (max {format_megabytes(config.max_attachment_bytes)} MB).'
        )
    checksum_sha256 = _validate_checksum(checksum_sha256)

    attachment = Attachment(
        task=task,
        user=task.user,
        filename=clean_filename(filename),
        size_bytes=size,
        declared_type=(declared_type or '').split(';')[0].strip().lower()[:100],
        sha256=checksum_sha256,
        uploaded=False,
        for_comment=for_comment,
        shrink_requested=account.shrink_new_images if shrink is None else bool(shrink),
    )
    with transaction.atomic():
        # The task row is the lock the cap is counted under, so two starts can't both take the last
        # slot; the state is re-read under it (it may have been trashed or completed meanwhile).
        locked = Task.objects.select_for_update().get(pk=task.pk)
        if locked.is_trashed or (locked.is_completed and not for_comment):
            raise ValidationError('Files cannot be attached to this task any more.')
        # Checked under the lock, with the state of the task: an account frozen since the caller
        # looked takes no upload.
        if is_frozen(locked.user_id):
            raise AccountFrozenError()
        if Attachment.objects.filter(task=locked).count() >= config.max_attachments_per_task:
            raise ValidationError(f'A task can have up to {config.max_attachments_per_task} files.')
        attachment.save()
    url = get_storage().presigned_put_url(
        attachment_key(task.user_id, attachment.pk),
        content_length=size,
        checksum_sha256=checksum_sha256,
    )
    return UploadTicket(
        attachment=attachment,
        url=url,
        headers={'x-amz-checksum-sha256': checksum_sha256},
        expires_in=PUT_URL_EXPIRES_SECONDS,
    )


def _delete_object(user_id: object, attachment_id: object) -> None:
    """Delete the object of an upload that never completed (its default key: a file is only
    shrunk once uploaded), logging (not raising) a storage error: callers have already removed
    the row, and a lost delete only leaves an unreferenced object."""
    key = attachment_key(user_id, attachment_id)
    try:
        get_storage().delete_object(key)
    except ClientError, BotoCoreError:
        logger.exception('Could not delete the object %s of a removed upload', key)


def _discard(attachment: Attachment) -> None:
    """Remove an upload that cannot be completed: the row first (a conditional delete on
    `uploaded=False`, the claim), then its object, so a `complete` racing this finds no row. If the
    row is still there and uploaded, another call completed it and its object is not ours to delete.
    Nothing was ever counted."""
    Attachment.objects.filter(pk=attachment.pk, uploaded=False).delete()
    if not Attachment.objects.filter(pk=attachment.pk).exists():
        _delete_object(attachment.user_id, attachment.pk)


def discard_orphan_object(user_id: object, attachment_id: object) -> None:
    """Delete the object of an upload whose row no longer exists (the task was deleted, or the
    upload cancelled or abandoned, while the browser's PUT was in flight). The caller passes the
    requesting user's id, so this can only touch that user's own prefix; it does nothing while any
    row has that id."""
    if not Attachment.objects.filter(pk=attachment_id).exists():
        _delete_object(user_id, attachment_id)


def _read_back(storage, key: str) -> tuple[int, str, bytes]:
    """Stream the object once: its size, base64 SHA-256 and first `IMAGE_SNIFF_BYTES` bytes.
    Memory stays at one chunk, whatever the size."""
    digest = hashlib.sha256()
    total = 0
    head = b''
    stream = storage.get_object_stream(key)
    try:
        while chunk := stream.read(READ_CHUNK_BYTES):
            if len(head) < IMAGE_SNIFF_BYTES:
                head += chunk[: IMAGE_SNIFF_BYTES - len(head)]
            digest.update(chunk)
            total += len(chunk)
    finally:
        stream.close()
    return total, base64.b64encode(digest.digest()).decode(), head


def complete_upload(attachment: Attachment) -> Attachment:
    """Finish an upload after the client's PUT. Idempotent: completing a completed attachment
    returns it unchanged. The caller must have checked that `attachment` belongs to the requesting
    user.

    Raises:
        ValidationError: the object isn't there (yet) or can't be read back (the row is kept, try
            again); it is not the size or SHA-256 declared (the object and the row are deleted);
            or the task is in the Trash (the object and the row are deleted).
        Attachment.DoesNotExist: the row is gone (the task was deleted, or the upload cancelled or
            abandoned, meanwhile); any object found is deleted.
    """
    if attachment.uploaded:
        return attachment
    storage = get_storage()
    key = attachment.object_key

    try:
        info = storage.head_object(key)
    except (ClientError, BotoCoreError) as exc:
        if not Attachment.objects.filter(pk=attachment.pk).exists():
            raise Attachment.DoesNotExist('This upload no longer exists.') from exc
        raise ValidationError('The file has not been uploaded.') from exc
    if info.size != attachment.size_bytes:
        _discard(attachment)
        raise ValidationError('The upload did not complete correctly.')

    # The comparison never depends on S3 echoing a checksum: the bytes are hashed here.
    try:
        size, digest, head = _read_back(storage, key)
    except READ_ERRORS as exc:
        raise ValidationError('The file could not be read back; try again.') from exc
    if size != attachment.size_bytes or digest != attachment.sha256:
        _discard(attachment)
        raise ValidationError('The upload did not complete correctly.')
    inline_type = sniff_inline_type(head) or ''
    queue_shrink = shrinking.wanted(attachment.shrink_requested, sniff_image_type(head))

    with transaction.atomic():
        task = Task.objects.filter(pk=attachment.task_id).only('deleted_at').first()
        trashed = task is not None and task.is_trashed
        won = 0
        if task is not None and not trashed:
            fields: dict = {'uploaded': True, 'inline_type': inline_type}
            if queue_shrink:
                fields.update(shrinking.pending_fields())
            won = Attachment.objects.filter(pk=attachment.pk, uploaded=False).update(**fields)
            if won:
                add_stored_bytes(attachment.user_id, attachment.size_bytes)
                if queue_shrink:
                    shrinking.queue_pending(attachment.pk, key)
                if not attachment.for_comment:  # a comment's file is logged once it is attached
                    events.record_many(
                        [
                            events.Entry(
                                attachment.task_id,
                                attachment.user_id,
                                EventKind.ATTACHMENT_ADDED,
                                {'filename': attachment.filename, 'comment': False},
                            )
                        ]
                    )
    if won:
        attachment.uploaded = True
        attachment.inline_type = inline_type
        if queue_shrink:
            attachment.shrink = shrinking.pending_state()
        return attachment
    if trashed:
        _discard(attachment)
        raise ValidationError('Files cannot be attached to a task in the trash.')
    current = Attachment.objects.filter(pk=attachment.pk).first()
    if current is None:  # deleted meanwhile: don't leave its object behind
        _delete_object(attachment.user_id, attachment.pk)
        raise Attachment.DoesNotExist('This upload no longer exists.')
    return current  # completed by a concurrent call


def cancel_upload(attachment: Attachment) -> None:
    """Remove a pending upload the user gave up on: its row (so it stops counting toward the
    task's cap) and then its object, if the PUT landed. Raises `ValidationError` for an attachment
    that is already uploaded (delete it instead)."""
    if attachment.uploaded:
        raise ValidationError('This file is already attached.')
    claimed = Attachment.objects.filter(pk=attachment.pk, uploaded=False).delete()[0]
    if claimed:
        _delete_object(attachment.user_id, attachment.pk)
    elif Attachment.objects.filter(pk=attachment.pk).exists():
        raise ValidationError('This file is already attached.')


def abandon_uploads(*, older_than: timedelta = ABANDONED_AFTER) -> int:
    """Remove uploads started but never completed within `older_than`: their rows, then their
    objects (if any landed). The row is claimed first, with a conditional delete on
    `uploaded=False`, and the object deleted only after winning, so a `complete` arriving late
    finds no row instead of an attachment counted and billed with no object behind it. One bad row
    is logged and skipped. Returns how many were removed."""
    cutoff = timezone.now() - older_than
    removed = 0
    for attachment in Attachment.objects.filter(uploaded=False, created_at__lte=cutoff):
        try:
            claimed = Attachment.objects.filter(pk=attachment.pk, uploaded=False).delete()[0]
            if claimed:
                removed += claimed
                get_storage().delete_object(attachment_key(attachment.user_id, attachment.pk))
        except Exception:
            logger.exception('Failed to clean up abandoned upload %s', attachment.pk)
    return removed


def abandon_comment_files(*, older_than: timedelta = ABANDONED_AFTER) -> int:
    """Delete the comment files that were uploaded but never saved with a comment within
    `older_than` (the user closed the page, or removed the file from the form and the browser's
    `discard` call was lost). Each goes through `delete_attachment`, so its bytes stop being billed;
    one bad row is logged and skipped. Returns how many were removed."""
    cutoff = timezone.now() - older_than
    removed = 0
    drafts = Attachment.objects.filter(
        for_comment=True, comment__isnull=True, uploaded=True, created_at__lte=cutoff
    )
    for attachment in drafts:
        try:
            delete_attachment(attachment)
            removed += 1
        except Exception:
            logger.exception('Failed to clean up the unused comment file %s', attachment.pk)
    return removed


def with_attachment_counts(queryset: QuerySet) -> QuerySet:
    """Annotate `attachment_count` (uploaded attachments, not the files of comments; a pending
    upload isn't one yet) on a queryset of tasks. A subquery, not a join, like `comments.with_comment_counts`: a list already
    counts subtasks with a join, and two joins would multiply the counts."""
    counts = (
        Attachment.objects.filter(task=OuterRef('pk'), uploaded=True, for_comment=False)
        .order_by()
        .values('task')
        .annotate(total=Count('pk'))
        .values('total')
    )
    return queryset.annotate(attachment_count=Coalesce(Subquery(counts), 0))


def delete_attachment(attachment: Attachment) -> None:
    """Delete one attachment: its objects (the file and, while it is kept, the original of a
    shrunk image), then its row, subtracting its bytes from the account's storage. A storage error
    raises and leaves the attachment as it was. Deleting an attachment that is already gone is a
    no-op, and the bytes are subtracted only by the call that deleted the row."""
    fresh = Attachment.objects.filter(pk=attachment.pk).first()
    if fresh is None:
        return
    storage = get_storage()
    deleted = fresh.object_keys
    for key in deleted:
        storage.delete_object(key)
    with transaction.atomic():
        lock_account(fresh.user_id)  # first, as every write that moves `stored_bytes` does
        current = Attachment.objects.select_for_update().filter(pk=attachment.pk).first()
        if current is None:
            return
        current.delete()
        if current.uploaded:
            add_stored_bytes(current.user_id, -current.stored_size)
            if not current.for_comment or current.comment_id is not None:
                # A comment's file that was never attached was never logged either.
                events.record_many(
                    [
                        events.Entry(
                            current.task_id,
                            current.user_id,
                            EventKind.ATTACHMENT_REMOVED,
                            {'filename': current.filename, 'comment': current.for_comment},
                        )
                    ]
                )
        # A shrink that landed between the read above and the lock moved the file to a new key:
        # its object is not one we deleted.
        late = [key for key in current.object_keys if key not in deleted]
        if late:
            transaction.on_commit(lambda: shrinking.delete_quietly(*late))


TRASHED_TASK_MESSAGE = 'Restore the task before changing it.'


def check_rename(attachment: Attachment, name: str) -> str:
    """The name `rename_attachment` would give `attachment` (its extension kept, see
    `apps.core.services.filenames`), told without locking or writing, so a view refuses before it
    spends a rate limit. Raises `ValidationError` keyed `filename` for an empty name, and a plain
    one for a file still uploading or a task in the Trash."""
    if not attachment.uploaded:
        raise ValidationError('This file is still uploading.')
    if attachment.task.is_trashed:
        raise ValidationError(TRASHED_TASK_MESSAGE)
    new_name = renamed(attachment.filename, name, max_length=FILENAME_MAX)
    if not new_name:
        raise ValidationError({'filename': EMPTY_NAME_MESSAGE})
    return clean_filename(new_name)


def rename_attachment(attachment: Attachment, name: str) -> Attachment:
    """Give a file a new name, keeping its extension: `name` is the name without it
    (`Whiteboard` for `2026-11-21-10-45-30.webp` makes `Whiteboard.webp`). Works for a task's file
    and a comment's, on an open or completed task; refused for a task in the Trash and for an upload
    that hasn't finished. The same name changes nothing; a real change is logged (`attachment_renamed`)
    unless the file is a comment draft, which isn't logged until its comment is saved. Only the row
    changes: the object's key is the attachment's id, and the download name is read from the row.
    Returns the row as it is now."""
    check_rename(attachment, name)
    with transaction.atomic():
        # `of=('self',)`: the task is read, not locked (the To-do lock order is account, task,
        # then what hangs off it; "delete forever" holds the task while it deletes attachments).
        current = (
            Attachment.objects.select_for_update(of=('self',))
            .select_related('task')
            .filter(pk=attachment.pk)
            .first()
        )
        if current is None:
            raise ValidationError('This file no longer exists.')
        new_name = check_rename(current, name)
        old_name = current.filename
        if new_name != old_name:
            current.filename = new_name
            current.save(update_fields=['filename'])
            if not current.for_comment or current.comment_id is not None:
                events.record(
                    current.task,
                    EventKind.ATTACHMENT_RENAMED,
                    {'from': old_name, 'to': new_name, 'comment': current.for_comment},
                )
    attachment.filename = current.filename
    return current


#: The prefix of a comment form's file name boxes, `file_name_<attachment id>`: what a refused name
#: is keyed by, so the message shows under that box.
FILE_NAME_FIELD = 'file_name_'


def rename_comment_files(
    comment: Comment, names: Mapping[str, str], attaching: Iterable[object] = ()
) -> None:
    """Rename files of `comment` (`{attachment id: new name without the extension}`): the ones it
    has, and the drafts in `attaching` that the same save is about to link to it. Called *before*
    `link_to_comment`, so a draft renamed while the comment was written is logged once, as attached
    under its new name (a draft's rename isn't logged). Ids that are neither, and anything that is
    not an id, are ignored; a name that is already the file's changes nothing and takes no lock.
    The caller holds the comment's lock inside a transaction. An empty name raises
    `ValidationError` keyed `file_name_<id>` (the box's name) naming the file."""
    wanted: dict[str, str] = {}
    for key, value in names.items():
        try:
            wanted[str(UUID(str(key)))] = value
        except ValueError:
            continue
    if not wanted:
        return
    drafts: set[str] = set()
    for item in attaching:
        try:
            drafts.add(str(UUID(str(item))))
        except ValueError:
            continue
    rows = Attachment.objects.filter(
        Q(comment=comment) | Q(pk__in=[pk for pk in wanted if pk in drafts], comment__isnull=True),
        pk__in=list(wanted),
        task_id=comment.task_id,
        user_id=comment.user_id,
        for_comment=True,
    ).select_related('task')
    for row in rows:
        try:
            if check_rename(row, wanted[str(row.pk)]) == row.filename:
                continue
            rename_attachment(row, wanted[str(row.pk)])
        except ValidationError as exc:
            if not hasattr(exc, 'error_dict'):
                raise
            raise ValidationError(
                {f'{FILE_NAME_FIELD}{row.pk}': f'Give {row.filename} a name.'}
            ) from None


def delete_for_tasks(task_ids: Iterable[UUID]) -> int:
    """Delete every attachment of the given tasks: their objects first (one `delete_objects`; a
    per-key S3 error raises after deleting the rest, leaving the rows and the bytes for the next
    try), then the rows, subtracting the uploaded ones' bytes from each account.

    Called by `services.tasks` just before it deletes the tasks (a task trashed and then deleted
    forever, or purged), inside the transaction that deletes them. Returns how many were deleted.
    """
    ids = list(task_ids)
    if not ids:
        return 0
    rows = list(
        Attachment.objects.filter(task_id__in=ids).only(
            'id', 'user_id', 'file_key', 'kept_file_key'
        )
    )
    if not rows:
        return 0
    first_keys = {key for row in rows for key in row.object_keys}
    get_storage().delete_objects(sorted(first_keys))
    with transaction.atomic():
        # Re-read under a lock for what to subtract: an upload completed since the read above is
        # counted (and its object, deleted just now, is gone with it).
        locked = list(Attachment.objects.select_for_update().filter(task_id__in=ids))
        freed: dict[UUID, int] = {}
        for row in locked:
            if row.uploaded:
                freed[row.user_id] = freed.get(row.user_id, 0) + row.stored_size
        Attachment.objects.filter(pk__in=[row.pk for row in locked]).delete()
        for user_id, size in freed.items():
            add_stored_bytes(user_id, -size)
    # A pending upload's browser PUT may have landed between the delete above and the row going.
    # Keys are per attachment, not per task, so delete the pending rows' keys again now that the
    # rows are gone (best effort: the rows are already deleted, and failing here would only undo
    # the task's deletion). What still gets through is cleaned up by `complete_upload` when the
    # browser reports the finished PUT (`discard_orphan_object`); see the module docstring.
    # The same goes for the new object of a shrink that landed after the read above.
    pending_keys = [row.object_key for row in locked if not row.uploaded]
    late_keys = {key for row in locked for key in row.object_keys} - first_keys
    again = sorted({*pending_keys, *late_keys})
    if again:
        try:
            get_storage().delete_objects(again)
        except STORAGE_ERRORS:
            logger.exception('Could not re-delete the objects of %d late files', len(again))
    return len(locked)


def download_url(attachment: Attachment, *, inline: bool = False, original: bool = False) -> str:
    """A short-lived URL for the file. `inline=True` shows it in the browser, but only when its
    bytes were sniffed as an inline-safe type (an image or a PDF) at upload; anything else is
    always a download. Never decided by the type the browser declared. `original=True` is the kept
    original of a shrunk image (always a download, under the name it would be restored to).

    Raises:
        AccountFrozenError: the account's storage is unpaid.
        ValidationError: the upload never completed, or no original is kept.
    """
    if is_frozen(attachment.user_id):
        raise AccountFrozenError()
    if not attachment.uploaded:
        raise ValidationError('There is no file for this attachment.')
    if original:
        if not attachment.kept_file_key:
            raise ValidationError(shrinking.NO_ORIGINAL_MESSAGE)
        return get_storage().presigned_get_url(
            attachment.kept_file_key,
            shrinking.restored_name(attachment.filename, attachment.kept_filename) or 'file',
            GET_URL_EXPIRES_SECONDS,
            disposition='attachment',
            content_type=attachment.kept_inline_type or None,
        )
    show_inline = inline and bool(attachment.inline_type)
    return get_storage().presigned_get_url(
        attachment.object_key,
        attachment.filename or 'file',
        GET_URL_EXPIRES_SECONDS,
        disposition='inline' if show_inline else 'attachment',
        content_type=attachment.inline_type or None,
    )


def thumbnail_url(attachment: Attachment) -> str:
    """A short-lived inline URL of an image attachment, for the `<img>` of its thumbnail (issue
    #344). The browser scales the full image; nothing is rendered here.

    Raises:
        ValidationError: the file has no thumbnail (not an uploaded image by its sniffed type, or
            over `THUMBNAIL_MAX_BYTES`) or the account's storage is frozen. Nothing is signed then.
    """
    if not attachment.has_thumbnail or is_frozen(attachment.user_id):
        raise ValidationError('There is no thumbnail for this file.')
    return get_storage().presigned_get_url(
        attachment.object_key,
        attachment.filename or 'file',
        GET_URL_EXPIRES_SECONDS,
        disposition='inline',
        content_type=attachment.inline_type,
        cache_control=f'private, max-age={GET_URL_EXPIRES_SECONDS}',
    )


def discard_draft(attachment: Attachment) -> None:
    """Delete a comment file that was uploaded but not saved with a comment (the user removed it
    from the form). Raises `ValidationError` for any other attachment. A storage error raises and
    leaves it as it was (`abandon_comment_files` retries)."""
    if not attachment.for_comment or attachment.comment_id is not None:
        raise ValidationError('This file is attached.')
    with transaction.atomic():
        # Re-read under the row lock (`link_to_comment` takes the same one): a comment saved since
        # the caller read the row has made it a saved file, which must not be deleted.
        current = Attachment.objects.select_for_update().filter(pk=attachment.pk).first()
        if current is None:
            return
        if not current.for_comment or current.comment_id is not None:
            raise ValidationError('This file is attached.')
        delete_attachment(current)


NOT_READY_MESSAGE = 'A file is not ready to be attached. Wait for uploads to finish.'


def _ready_drafts(
    ids: list[str], *, task_id: object, user_id: object, comment_id: object, lock: bool
) -> list[Attachment]:
    """The uploaded comment files among `ids` that `comment_id` (a comment of `task_id`, or `None`
    for a comment about to be created) may take: each must be an uploaded comment file of that task
    and owner, unlinked or already on that comment. Raises `ValidationError` (keyed
    `attachment_ids`) when one is not, or is still uploading. `lock` takes the rows' locks (the
    caller is in the comment's transaction)."""
    try:  # building the filter is what refuses an id that is not a UUID
        queryset = Attachment.objects.filter(
            pk__in=ids, task_id=task_id, user_id=user_id, for_comment=True
        )
        rows = list(queryset.select_for_update() if lock else queryset)
    except ValidationError, ValueError:  # not UUIDs
        rows = []
    ready = [row for row in rows if row.uploaded and row.comment_id in (None, comment_id)]
    if len(ready) != len(ids):
        raise ValidationError({'attachment_ids': NOT_READY_MESSAGE})
    return ready


def check_comment_files(
    task: Task, attachment_ids: Iterable[object], comment: Comment | None = None
) -> None:
    """What `link_to_comment` would refuse for the comment files `attachment_ids`, told without
    locking or writing (the API checks before it spends its rate-limit budget). `comment` is the
    comment being edited, `None` for one about to be added."""
    ids = list(dict.fromkeys(str(item) for item in attachment_ids))
    if ids:
        _ready_drafts(
            ids,
            task_id=task.pk,
            user_id=task.user_id,
            comment_id=comment.pk if comment is not None else None,
            lock=False,
        )


def link_to_comment(comment: Comment, attachment_ids: Iterable[object]) -> list[Attachment]:
    """Tie uploaded drafts to `comment` (the caller holds the comment's lock inside a transaction).
    Every id must be an uploaded, unlinked comment file of the same task and owner; one already on
    this comment is left alone, so a repeated submit is harmless. Raises `ValidationError` (keyed
    `attachment_ids`) for an id that is not such a file, or one still uploading."""
    ids = list(dict.fromkeys(str(item) for item in attachment_ids))
    if not ids:
        return []
    ready = _ready_drafts(
        ids,
        task_id=comment.task_id,
        user_id=comment.user_id,
        comment_id=comment.pk,
        lock=True,
    )
    linked: list[events.Entry] = []
    for row in ready:
        if row.comment_id is None:
            row.comment = comment
            row.save(update_fields=['comment'])
            linked.append(
                events.Entry(
                    row.task_id,
                    row.user_id,
                    EventKind.ATTACHMENT_ADDED,
                    {'filename': row.filename, 'comment': True},
                )
            )
    events.record_many(linked)
    return ready


def remove_from_comment(comment: Comment, attachment_ids: Iterable[object]) -> int:
    """Delete the files of `comment` among `attachment_ids` (others, and anything that is not an
    id, are ignored). Storage errors raise `ValidationError`, after deleting what it could. Returns
    how many were removed."""
    ids: list[str] = []
    for item in dict.fromkeys(str(item) for item in attachment_ids):
        try:
            ids.append(str(UUID(item)))
        except ValueError:
            continue  # not an id: one stray value must not keep the others from going
    if not ids:
        return 0
    rows = list(Attachment.objects.filter(pk__in=ids, comment=comment))
    removed = 0
    failed = False
    for row in rows:
        try:
            delete_attachment(row)
            removed += 1
        except STORAGE_ERRORS:
            logger.exception('Could not delete attachment %s', row.pk)
            failed = True
    if failed:
        raise ValidationError('A file could not be removed right now. Try again later.')
    return removed
