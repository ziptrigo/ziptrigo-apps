"""The attachment endpoints (`/api/todo/tasks/{number}/attachments`, `/api/todo/attachments/{id}`):
the API/CLI twin of the task page's upload script (`apps.todo.views.attachments`), sharing its
rate limits.

1. `POST /tasks/{number}/attachments` registers the file and returns a presigned `PUT` URL.
2. The client `PUT`s the bytes to it with the returned headers.
3. `POST /tasks/{number}/attachments/{id}/complete` verifies the object (size and SHA-256) and
   counts it: only then is it attached, and billed as storage.

A client that gives up between 1 and 3 calls `POST /attachments/{id}/cancel` (a pending row counts
toward the task's file cap until it is cancelled or abandoned after 24 hours, so a client whose
`PUT` fails must cancel it); `DELETE /attachments/{id}` on a pending row does the same.

`PATCH /attachments/{id}` renames a file (a task's or a comment's), keeping its extension.

Downloading is a short-lived presigned URL (`GET /attachments/{id}/url`), never a redirect and
never the S3 key. While the account's storage is paused (unpaid) uploads and downloads are a 402.
"""

import logging
from uuid import UUID

from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404
from ninja.errors import HttpError

from ..models import Attachment
from ..schemas import (
    AttachmentRenameSchema,
    AttachmentSchema,
    FileUrlSchema,
    UploadStartSchema,
    UploadTicketSchema,
)
from ..services import attachments
from ..services.storage import GET_URL_EXPIRES_SECONDS
from .common import attachment_data, charge, choice, mapped_errors, owned_task
from .router import router

logger = logging.getLogger(__name__)


def _owned_attachment(request, attachment_id: UUID, *, uploaded: bool | None = True) -> Attachment:
    """The caller's attachment, or a 404. By default only an uploaded one (one that never completed
    isn't an attachment yet); `uploaded=None` accepts a pending upload too."""
    queryset = Attachment.objects.select_related('task', 'user').filter(user=request.auth)
    if uploaded is not None:
        queryset = queryset.filter(uploaded=uploaded)
    return get_object_or_404(queryset, pk=attachment_id)


@router.post('/tasks/{number}/attachments', response={201: UploadTicketSchema})
def start_upload(request, number: int, payload: UploadStartSchema):
    """Start attaching one file to an open task. 402 while storage is paused; 400 for an empty or
    too large file (`max_attachment_bytes`, 50 MB by default), a task that already has its
    `max_attachments_per_task` (20), a malformed checksum, or a task in the Trash or completed.
    With `for_comment: true` the file is a draft for a comment: a completed task takes it (a task
    in the Trash still does not), and it counts toward the same per-task limit."""
    charge(request, 'TODO_UPLOAD_USER')
    task = owned_task(request, number)
    with mapped_errors():
        ticket = attachments.start_upload(
            task,
            filename=payload.filename,
            size=payload.size,
            declared_type=payload.content_type,
            checksum_sha256=payload.checksum_sha256,
            for_comment=payload.for_comment,
            # The API's responses don't say a file was replaced by a WebP (its name, size and type
            # change after `complete` answered), so its uploads are left as they are until the
            # schema grows a `shrink` field (issue #403, PR 3).
            shrink=False,
        )
    return 201, {
        'attachment_id': ticket.attachment.pk,
        'url': ticket.url,
        'headers': ticket.headers,
        'expires_in': ticket.expires_in,
    }


@router.post('/tasks/{number}/attachments/{attachment_id}/complete', response=AttachmentSchema)
def complete_upload(request, number: int, attachment_id: UUID):
    """Finish an upload after the `PUT`. Idempotent. 400 if the object isn't there yet or can't be
    read back (try again), or if it was rejected (wrong size or checksum: the upload is discarded);
    404 if the upload no longer exists."""
    charge(request, 'TODO_UPLOAD_COMPLETE_USER')
    try:
        task = owned_task(request, number)
        attachment = get_object_or_404(Attachment, pk=attachment_id, task=task, user=request.auth)
        with mapped_errors():
            attachment = attachments.complete_upload(attachment)
    except Http404, Attachment.DoesNotExist:
        # The row (or its task) is gone: a PUT that landed afterwards must not stay behind.
        attachments.discard_orphan_object(request.auth.pk, attachment_id)
        raise HttpError(404, 'This upload no longer exists.') from None
    return attachment_data(attachment, task.number)


@router.get('/attachments/{attachment_id}/url', response=FileUrlSchema)
def attachment_url(request, attachment_id: UUID, disposition: str = 'attachment'):
    """A short-lived presigned URL for the file. `disposition=attachment` (the default) downloads
    it; `inline` is for showing it in a browser and is honoured only for a PDF or an image (by what
    the bytes are, never the name), otherwise the answer says `attachment`. 402 while storage is
    paused. Never cache the URL; ask again."""
    charge(request, 'TODO_DOWNLOAD_USER')
    choice('disposition', disposition, ('attachment', 'inline'))
    attachment = _owned_attachment(request, attachment_id)
    wants_inline = disposition == 'inline'
    try:
        with mapped_errors():
            url = attachments.download_url(attachment, inline=wants_inline)
    except HttpError as exc:
        if exc.status_code == 400:  # not downloadable (never completed): as the web, a 404
            raise HttpError(404, 'Not Found') from exc
        raise
    return {
        'url': url,
        'disposition': 'inline' if wants_inline and attachment.is_inline else 'attachment',
        'filename': attachment.filename,
        'expires_in': GET_URL_EXPIRES_SECONDS,
    }


@router.post('/attachments/{attachment_id}/cancel', response={204: None})
def cancel_upload(request, attachment_id: UUID):
    """Give up on an upload that was started and not completed: its row (so it stops counting
    toward the task's file cap) and its object, if the `PUT` landed. Idempotent: an upload that is
    already gone (cancelled, abandoned, its task deleted, or never yours) answers 204 too, and
    removes only an object under your own prefix. A file that is already attached is a 400: remove
    it with `DELETE /attachments/{id}`. Spends `TODO_EDIT_USER`, after the 400."""
    attachment = Attachment.objects.filter(pk=attachment_id, user=request.auth).first()
    if attachment is not None and attachment.uploaded:
        raise HttpError(400, 'This file is already attached.')
    charge(request, 'TODO_EDIT_USER')
    if attachment is None:
        attachments.discard_orphan_object(request.auth.pk, attachment_id)
        return 204, None
    with mapped_errors():
        attachments.cancel_upload(attachment)
    return 204, None


@router.post('/attachments/{attachment_id}/discard', response={204: None})
def discard_attachment(request, attachment_id: UUID):
    """Delete a comment file that was uploaded as a draft (`for_comment`) and not saved with a
    comment (the user took it out of the comment they were writing): the object and the row, and
    its bytes stop being billed. Idempotent: 204 for one that is already gone (or never yours,
    spending nothing). A file that is attached to a task or to a comment, or is not a comment
    file, is a 400: remove it with `DELETE /attachments/{id}` (or edit the comment). 503 when the
    object could not be deleted (try again). Spends `TODO_EDIT_USER`, after the 400."""
    attachment = Attachment.objects.filter(pk=attachment_id, user=request.auth).first()
    if attachment is None:
        return 204, None
    if not attachment.for_comment or attachment.comment_id is not None:
        raise HttpError(400, 'This file is attached.')
    charge(request, 'TODO_EDIT_USER')
    try:
        attachments.discard_draft(attachment)
    except ValidationError as exc:  # linked to a comment since it was read
        raise HttpError(400, 'This file is attached.') from exc
    except attachments.STORAGE_ERRORS as exc:
        logger.exception('Could not delete the unused comment file %s', attachment.pk)
        raise HttpError(503, 'The file could not be removed right now. Try again later.') from exc
    return 204, None


@router.patch('/attachments/{attachment_id}', response=AttachmentSchema)
def rename_attachment(request, attachment_id: UUID, payload: AttachmentRenameSchema):
    """Rename a file of a task or of a comment. `filename` is the new name **without the
    extension**, which is kept (`Whiteboard` makes `2026-11-21-10-45-30.webp` `Whiteboard.webp`).
    The same name changes nothing; a change is logged on the task (`attachment_renamed`). 400 for a
    name that is empty once cleaned (`filename: Give the file a name.`) or a task in the Trash; 404
    for another user's file or one still uploading. Spends `TODO_EDIT_USER`, after the 400s."""
    attachment = _owned_attachment(request, attachment_id)
    with mapped_errors():
        attachments.check_rename(attachment, payload.filename)
    charge(request, 'TODO_EDIT_USER')
    with mapped_errors():
        attachment = attachments.rename_attachment(attachment, payload.filename)
    return attachment_data(attachment, attachment.task.number)


@router.delete('/attachments/{attachment_id}', response={204: None})
def delete_attachment(request, attachment_id: UUID):
    """Remove a file from its task: the object and the row, and its bytes stop being billed. Also
    allowed for a task in the Trash and while storage is paused (it saves money). On an upload
    that was started and not completed it is the same as `POST /attachments/{id}/cancel`."""
    charge(request, 'TODO_EDIT_USER')  # before the lookup, as the web view does
    attachment = _owned_attachment(request, attachment_id, uploaded=None)
    if not attachment.uploaded:
        with mapped_errors():
            attachments.cancel_upload(attachment)
        return 204, None
    try:
        attachments.delete_attachment(attachment)
    except attachments.STORAGE_ERRORS as exc:
        logger.exception('Could not delete attachment %s', attachment.pk)
        raise HttpError(503, 'The file could not be removed right now. Try again later.') from exc
    return 204, None
