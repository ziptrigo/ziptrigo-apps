"""Schemas for the image endpoints (`/api/notes/notes/{id}/images`)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from ninja import Schema
from pydantic import ConfigDict, Field


class NoteImageShrinkSchema(Schema):
    """What shrinking an image came to; `null` on an image never tried.

    An image is made smaller on the server after it is uploaded, when asked to (a WebP of at most
    2000 px on its long side, kept only when at least 10% smaller, without the camera's data). A
    HEIC is **always** turned into a WebP, because a browser can't show it. **The image then
    describes the new file** (`filename` ends in `.webp`; `size_bytes`, `content_type`, `width`
    and `height` change) a moment after `complete` answered (`pending`), so read it again. Its
    `reference` stays the same.

    `state`: `pending` (queued: done in a moment), `shrunk` (the stored file is the new one),
    `kept` (it would have come out no smaller, so it was left as it is), `refused` (it can't be
    shrunk, see `reason`), `failed` (it could not be shrunk right now; it can be tried again) or
    `undone` (the original was put back). `reason` (with `refused` only): `animated`,
    `too_many_pixels`, `unsupported`, `unreadable`, `unsupported_mode` or `too_complex`.
    `converted` is true when a HEIC was turned into a WebP. While the original is kept,
    `original_kept_until` says until when and `original_size_bytes` its size: download it with
    `GET .../url?original=true`, or put it back with `POST .../shrink/undo` (not a HEIC). Both are
    `null` once it is gone."""

    state: Literal['pending', 'shrunk', 'kept', 'refused', 'failed', 'undone']
    reason: str | None
    converted: bool
    from_bytes: int | None
    to_bytes: int | None
    at: datetime | None
    original_kept_until: datetime | None
    original_size_bytes: int | None


class NoteImageSchema(Schema):
    """An uploaded image of a note. Put `reference` in the note's content to show it there; `used`
    says whether the content references it now (an unused image is still stored and billed until
    it is deleted)."""

    id: UUID
    note: UUID
    filename: str
    size_bytes: int
    content_type: str = Field(description='The type read from the bytes.')
    width: int | None = Field(description='In pixels; `null` when it could not be read.')
    height: int | None
    reference: str = Field(description='The Markdown that shows the image: `![name](image:<id>)`.')
    used: bool
    created_at: datetime
    shrink: NoteImageShrinkSchema | None


class NoteImageListSchema(Schema):
    count: int
    results: list[NoteImageSchema]


class NoteImageUploadStartSchema(Schema):
    """Body for `POST /notes/{id}/images`. `checksum_sha256` is the base64 of the file's SHA-256
    digest; it is bound into the presigned URL's signature, so S3 refuses a body that differs.
    `content_type` is accepted and ignored: the type is read from the bytes."""

    model_config = ConfigDict(extra='forbid')

    filename: str = Field(max_length=1000)
    size: int
    content_type: str = ''
    checksum_sha256: str = Field(max_length=100)
    shrink: bool | None = Field(
        default=None,
        description='Shrink the image once it is uploaded: `true`, `false`, or `null` / left out '
        'to follow the account setting `shrink_new_images`. A HEIC is converted to WebP whatever '
        'this says.',
    )


class NoteImageUploadTicketSchema(Schema):
    """What a client needs to upload one image: `PUT` the bytes to `url` with exactly these
    `headers` within `expires_in` seconds, then
    `POST /notes/{id}/images/{image_id}/complete`."""

    image_id: UUID
    url: str
    headers: dict[str, str]
    expires_in: int


class NoteImageUrlSchema(Schema):
    """A short-lived presigned URL that downloads an image (or its kept original). Fetch it without
    the `Authorization` header."""

    url: str
    filename: str
    expires_in: int
