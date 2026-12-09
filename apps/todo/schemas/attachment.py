"""Schemas for the attachment endpoints (`/api/todo/tasks/{number}/attachments`,
`/api/todo/attachments/{id}`)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from ninja import Schema
from pydantic import ConfigDict, Field


class AttachmentShrinkSchema(Schema):
    """What shrinking an image attachment came to; `null` on a file never tried.

    A JPEG, PNG, WebP or HEIC image is made smaller on the server after it is uploaded (a WebP of
    at most 2000 px on its long side, kept only when at least 10% smaller). **The attachment then
    describes the smaller file**: its `filename` ends in `.webp` and its `size_bytes`,
    `declared_type` and `inline_type` change, a moment after `complete` answered (`pending`), so
    read the attachment again to see them.

    `state`: `pending` (queued: done in a moment), `shrunk` (the stored file is the smaller one),
    `kept` (it would have come out no smaller, so it was left as it is), `refused` (the file can't
    be shrunk, see `reason`; trying again changes nothing), `failed` (it could not be shrunk right
    now; it can be tried again) or `undone` (the original was put back; it is not shrunk by itself
    again). `reason` (with `refused` only, else `null`): `animated`, `too_many_pixels`,
    `unsupported`, `unreadable`, `unsupported_mode` or `too_complex`. `from_bytes` / `to_bytes` are
    the sizes before and after and `at` when that happened (for `pending`, when it was asked for;
    an `undone` file keeps the numbers of the shrink that was undone). While the original is kept,
    `original_kept_until` says until when and `original_size_bytes` its size: download it with
    `GET /attachments/{id}/url?original=true`, or put it back with `POST
    /attachments/{id}/shrink/undo`. Both are `null` once it is gone (the site keeps originals for
    `original_retention_days` of `GET /settings`)."""

    # Adding a state later is a breaking change for clients with strict enums (see the W-9
    # `source` note in CLAUDE.md); `reason` is a plain string on purpose.
    state: Literal['pending', 'shrunk', 'kept', 'refused', 'failed', 'undone']
    reason: str | None
    from_bytes: int | None
    to_bytes: int | None
    at: datetime | None
    original_kept_until: datetime | None
    original_size_bytes: int | None


class AttachmentSchema(Schema):
    """An uploaded attachment. `task` is its task's number. `inline_type` is the type sniffed from
    the bytes when a browser may show the file inline (a PDF or an image), else empty. `shrink` is
    what shrinking an image came to (`null`: never tried)."""

    id: UUID
    task: int
    filename: str
    size_bytes: int
    declared_type: str
    inline_type: str
    created_at: datetime
    shrink: AttachmentShrinkSchema | None


class CommentAttachmentSchema(Schema):
    """A file attached to a comment. `inline` says whether it may be shown in a browser (a PDF or
    an image, by what the bytes are: `inline_type` is the sniffed type, empty otherwise);
    download it with `GET /attachments/{id}/url`."""

    id: UUID = Field(description='The attachment id (`GET /attachments/{id}/url`).')
    filename: str = Field(description='The file name as uploaded (cleaned).')
    size_bytes: int = Field(description='The size in bytes.')
    inline_type: str = Field(
        description='The type sniffed from the bytes when a browser may show the file inline '
        '(PDF, JPEG, PNG, GIF, WebP), else empty.'
    )
    inline: bool = Field(
        description='Whether `GET /attachments/{id}/url?disposition=inline` works.'
    )
    shrink: AttachmentShrinkSchema | None = Field(
        description='What shrinking an image came to; `null` for a file never tried.'
    )


class AttachmentRenameSchema(Schema):
    """Body for `PATCH /attachments/{id}`: the new name **without the extension**, which the file
    keeps (`Whiteboard` renames `2026-11-21-10-45-30.webp` to `Whiteboard.webp`). A name that
    already ends in the file's extension doesn't get it twice; any other ending is part of the
    name. Control characters are dropped and `/` or `\\` become `_`."""

    model_config = ConfigDict(extra='forbid')

    filename: str = Field(
        max_length=255,
        description='The new name, without the extension (which is kept). At most 255 characters '
        '(a longer one is a 422); the name, never the extension, is cut so the whole fits in 255.',
    )


class UploadStartSchema(Schema):
    """Body for `POST /tasks/{number}/attachments`. `checksum_sha256` is the base64 of the file's
    SHA-256 digest; it is bound into the presigned URL's signature, so S3 refuses a body that
    differs.

    `for_comment` makes the file a **draft for a comment**: it is uploaded and completed the same
    way, shown with the comment (never in the task's own attachment list) once its id is sent in
    `attachment_ids` when the comment is added or edited, and allowed on a completed task (but not
    on one in the Trash). A draft nobody attaches is removed after a day; remove one yourself with
    `POST /attachments/{id}/discard`."""

    model_config = ConfigDict(extra='forbid')

    filename: str
    size: int
    content_type: str = ''
    checksum_sha256: str
    for_comment: bool = Field(
        default=False, description='Upload the file as a draft for a comment (see above).'
    )
    shrink: bool | None = Field(
        default=None,
        description='Shrink the image once it is uploaded (see `AttachmentShrinkSchema`): `true` '
        'asks for it, `false` leaves the file as it is, `null` or left out follows the account '
        'setting `shrink_new_images` (as the website\'s "Shrink images" box). Only a JPEG, PNG, '
        'WebP or HEIC image is shrunk, whatever this says. Clients that never send it now get '
        'their images shrunk: the attachment becomes a `.webp` shortly after `complete` '
        '(`shrink.state` `pending`), so re-read it or send `false`.',
    )


class UploadTicketSchema(Schema):
    """What a client needs to upload one file: `PUT` the bytes to `url` with exactly these
    `headers` within `expires_in` seconds, then `POST .../attachments/{attachment_id}/complete`."""

    attachment_id: UUID
    url: str
    headers: dict[str, str]
    expires_in: int


class FileUrlSchema(Schema):
    """A short-lived presigned URL for an attachment. `disposition` is what the URL does:
    `inline` only when asked for and the file is a PDF or an image, else `attachment`."""

    url: str
    disposition: str
    filename: str
    expires_in: int
