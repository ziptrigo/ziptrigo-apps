"""Schemas for the direct-to-S3 upload endpoints (`POST /uploads`, `.../complete`)."""

from uuid import UUID

from ninja import Schema
from pydantic import Field


class ReceiptUploadStartSchema(Schema):
    """Body for `POST /uploads`. `checksum_sha256` is the base64 of the file's SHA-256 digest; it
    is bound into the presigned URL's signature, so S3 refuses a body that differs.

    (Named for Receipts: the spec keys a component by class name alone, and To-do has its own
    `UploadStartSchema`, which used to stand in for this one.)"""

    filename: str
    size: int
    content_type: str = ''
    checksum_sha256: str
    auto_crop: bool | None = Field(
        None,
        description='Whether a photo of a receipt is cropped to the paper before it is read '
        '(1 credit by default, only charged when a crop is made). The crop is an edit of how the '
        'page is shown and read: the stored file is never changed. Left out (or null), the '
        "account's setting applies (on by default). A PDF or an email body is never cropped.",
    )


class UploadTicketSchema(Schema):
    """What a client needs to upload one file: `PUT` the bytes to `url` with exactly these
    `headers` (and a `Content-Length` of the declared size) within `expires_in` seconds, then call
    `POST /uploads/{receipt_id}/complete`."""

    receipt_id: UUID
    url: str
    headers: dict[str, str]
    expires_in: int
