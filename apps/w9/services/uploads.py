"""Direct-to-S3 uploads of W-9s: the browser never sends the file through Django. Receipts'
pattern (read `apps.receipts.services.uploads` for the long version):

1. `start_upload` validates the request and creates a `W9Form` with `uploaded=False`, returning a
   presigned PUT URL whose signature binds the exact `Content-Length` and the client-computed
   `x-amz-checksum-sha256`: S3 refuses a body that differs in size or content.
2. The client PUTs the file to the URL.
3. `complete_upload` checks the object landed with the declared size, reads it back, **sniffs its
   magic bytes** (the claimed type is never trusted), computes the SHA-256 server-side and checks it
   against the declared checksum whatever S3 echoed back, then counts the bytes against the
   account's storage. With the AI configured the form is then `received` and queued to be read
   (`services.processing`: it costs `W9Settings.price_per_file`); without it, it is `needs_review`
   and the user types what is on it.

An upload that is never completed is cleaned up after 24 hours (`abandon_upload`, by the
`cleanup_uploads` job). Nothing is billed for an upload until it completes.
"""

import base64
import binascii
import logging
import os
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from typing import NoReturn

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.core.services.storage import ObjectTooLargeError

from ..models import FormSource, Vendor, W9Form, W9Settings, W9Status
from . import ai, sniff
from .accounts import add_stored_bytes, get_account, intake_slots_remaining, take_intake_slot
from .errors import AccountFrozenError, DailyLimitExceededError, StorageNotConfiguredError
from .processing import enqueue_processing
from .storage import PUT_URL_EXPIRES_SECONDS, file_key, get_storage, is_configured

logger = logging.getLogger(__name__)

#: How long an upload may stay un-completed before `cleanup_uploads` removes it.
ABANDONED_AFTER = timedelta(hours=24)

#: The sources of a W-9 whose upload the **owner** finishes (the upload page, the API). A vendor's
#: upload through a request link is finished by the vendor (`vendor_requests.complete_request_upload`,
#: which fulfils the request and tells the owner), and an email's by the intake: the owner's
#: `complete` must not reach those rows, or it would mark one uploaded behind the request's back.
OWNER_UPLOAD_SOURCES = (FormSource.UPLOAD, FormSource.API)

_EXTENSION_TYPES = {
    '.pdf': sniff.PDF,
    '.jpg': sniff.JPEG,
    '.jpeg': sniff.JPEG,
    '.png': sniff.PNG,
    '.webp': sniff.WEBP,
    '.heic': sniff.HEIC,
    '.heif': sniff.HEIC,
}
_TYPE_ALIASES = {
    'image/jpg': sniff.JPEG,
    'image/pjpeg': sniff.JPEG,
    'image/x-png': sniff.PNG,
    'image/heif': sniff.HEIC,
    'image/heic-sequence': sniff.HEIC,
    'image/heif-sequence': sniff.HEIC,
}
_GENERIC_TYPES = ('', 'application/octet-stream', 'binary/octet-stream')


@dataclass(slots=True)
class UploadTicket:
    """What a client needs to upload one file: PUT the bytes to `url` with these `headers`."""

    form: W9Form
    url: str
    headers: dict[str, str]
    expires_in: int


def clean_filename(name: str) -> str:
    """A display-safe name: no control characters, no directory part, at most 255 characters."""
    stripped = ''.join(ch for ch in name if unicodedata.category(ch) != 'Cc')
    base = stripped.replace('\\', '/').rsplit('/', 1)[-1].strip()
    return base[:255] or 'w9'


def declared_content_type(filename: str, content_type: str) -> str:
    """The content type the client claims, normalized (`image/jpg` -> `image/jpeg`, `image/heif`
    -> `image/heic`), falling back to the file extension when the browser sent none -- Chrome
    sends an empty type for `.heic`."""
    declared = (content_type or '').split(';')[0].strip().lower()
    declared = _TYPE_ALIASES.get(declared, declared)
    if declared in _GENERIC_TYPES:
        declared = _EXTENSION_TYPES.get(os.path.splitext(filename)[1].lower(), declared)
    return declared


def _validate_checksum(checksum_sha256: str) -> str:
    """The base64 SHA-256 S3 expects in `x-amz-checksum-sha256` (44 characters)."""
    try:
        if len(base64.b64decode(checksum_sha256, validate=True)) == 32:
            return checksum_sha256
    except binascii.Error, ValueError:
        pass
    raise ValidationError('The file checksum must be a base64-encoded SHA-256.')


def check_upload(
    user: User,
    filename: str,
    size: int,
    content_type: str,
    checksum_sha256: str,
    *,
    vendor: Vendor | None = None,
    request_limit: int | None = None,
) -> tuple[str, str, str]:
    """Every refusal `start_upload` can make, with no writes: the view runs it *before* it charges
    the user's upload budget, so a refused request spends none of it. Returns the cleaned
    `(filename, declared content type, checksum)`. `request_limit` is the sub-cap of a vendor's
    upload through a request link (`W9Settings.max_request_files_per_day`).

    Raises:
        StorageNotConfiguredError: W-9 storage is not set up on this site.
        AccountFrozenError: the account's storage is unpaid.
        DailyLimitExceededError: the daily cap of W-9s (uploads and emails together) is used up
            (an unlocked read: `start_upload` decides for good, under the account's lock).
        ValidationError: the vendor isn't the user's, the size is not between 1 byte and
            `max_file_bytes`, the type is not an allowed one, or the checksum is malformed.
    """
    if not is_configured():
        raise StorageNotConfiguredError()
    config = W9Settings.load()
    if get_account(user).is_frozen:
        raise AccountFrozenError()
    if intake_slots_remaining(user, config.max_files_per_user_per_day, None, request_limit) < 1:
        raise DailyLimitExceededError(
            f'You can add up to {config.max_files_per_user_per_day} W-9s per day.'
        )

    if vendor is not None and vendor.user_id != user.pk:
        raise ValidationError('Unknown vendor.')
    filename = clean_filename(filename)
    if size < 1:
        raise ValidationError('The file is empty.')
    if size > config.max_file_bytes:
        raise ValidationError(
            f'The file is too large (the limit is {config.max_file_bytes} bytes).'
        )
    declared = declared_content_type(filename, content_type)
    if not config.is_type_allowed(declared):
        raise ValidationError(
            f'This file type is not supported. Use {config.allowed_types_text()}.'
        )
    return filename, declared, _validate_checksum(checksum_sha256)


def start_upload(
    user: User,
    filename: str,
    size: int,
    content_type: str,
    checksum_sha256: str,
    *,
    vendor: Vendor | None = None,
    source: str = FormSource.UPLOAD,
) -> UploadTicket:
    """Register a new upload and presign its PUT (`source` says where it came from: the web page,
    or `FormSource.API`). `vendor` (one of the user's, from the vendor page
    or the "Missing W-9" list) is the one the W-9 is for: it is filed under it from the start,
    though nothing confirms the vendor until the user saves the form.

    Raises:
        StorageNotConfiguredError: W-9 storage is not set up on this site.
        AccountFrozenError: the account's storage is unpaid.
        DailyLimitExceededError: `max_files_per_user_per_day` W-9s (uploaded or emailed) were
            already started in the account's current 24-hour window (`accounts.take_intake_slot`;
            deleting W-9s does not give a slot back).
        ValidationError: the vendor isn't the user's, the size is not between 1 byte and
            `max_file_bytes`, the type is not an allowed one, or the checksum is malformed
            (see `check_upload`).
    """
    filename, declared, checksum_sha256 = check_upload(
        user, filename, size, content_type, checksum_sha256, vendor=vendor
    )

    form = W9Form(
        user=user,
        vendor=vendor,
        original_filename=filename,
        content_type=declared,
        size_bytes=size,
        upload_checksum_sha256=checksum_sha256,
        uploaded=False,
        status=W9Status.RECEIVED,
        source=source,
    )
    form.file_key = file_key(user.pk, form.pk)
    with transaction.atomic():
        take_intake_slot(user, W9Settings.load().max_files_per_user_per_day)
        form.save()
    url = get_storage().presigned_put_url(
        form.file_key, content_length=size, checksum_sha256=checksum_sha256
    )
    return UploadTicket(
        form=form,
        url=url,
        headers={'x-amz-checksum-sha256': checksum_sha256},
        expires_in=PUT_URL_EXPIRES_SECONDS,
    )


def _reject(form: W9Form, message: str) -> NoReturn:
    """Delete the uploaded object and the row, then tell the caller. Nothing was ever counted as
    stored, and a rejected file is not kept: the user just uploads another."""
    try:
        get_storage().delete_object(form.file_key)
    except ClientError, BotoCoreError:
        logger.exception('Could not delete the rejected W-9 upload %s', form.pk)
    W9Form.objects.filter(pk=form.pk, uploaded=False).delete()
    raise ValidationError(message)


#: `_reject` for the callers that decide to refuse an upload themselves (a W-9 request that no
#: longer takes one).
reject_upload = _reject


@dataclass(slots=True)
class VerifiedUpload:
    """What `verify_upload` learned about an object that landed: what `mark_uploaded` writes."""

    sha256_hex: str
    content_type: str
    size: int
    reading: bool
    """Whether the W-9 is to be read automatically (else the user types it in)."""


def verify_upload(form: W9Form) -> VerifiedUpload:
    """Everything `complete_upload` checks before it writes: the object is there with the declared
    size and checksum, it is read back and its magic bytes sniffed. A rejected upload is deleted
    (object and row). Needs no transaction.

    Raises:
        StorageNotConfiguredError: W-9 storage is not set up on this site.
        ValidationError: the object isn't there (yet), or it was rejected.
    """
    if not is_configured():
        raise StorageNotConfiguredError()
    config = W9Settings.load()
    storage = get_storage()

    try:
        info = storage.head_object(form.file_key)
    except (ClientError, BotoCoreError) as exc:
        raise ValidationError('The file has not been uploaded.') from exc
    if info.size != form.size_bytes:
        _reject(form, 'The uploaded file is not the size declared.')
    if (
        form.upload_checksum_sha256
        and info.checksum_sha256
        and info.checksum_sha256 != form.upload_checksum_sha256
    ):
        _reject(form, 'The uploaded file is corrupted.')

    try:
        data = storage.get_object_bytes(form.file_key, max_bytes=config.max_file_bytes)
    except ObjectTooLargeError:
        _reject(form, 'The file is too large.')
    except (ClientError, BotoCoreError) as exc:
        raise ValidationError('The file could not be read back; try again.') from exc

    # Whatever the backend echoes (Floci and others may not), compare what we actually read.
    digest = sha256(data)
    if (
        form.upload_checksum_sha256
        and base64.b64encode(digest.digest()).decode('ascii') != form.upload_checksum_sha256
    ):
        _reject(form, 'The uploaded file is corrupted.')

    sniffed = sniff.sniff_content_type(data)
    if sniffed is None or not config.is_type_allowed(sniffed):
        _reject(form, f'This file is not a supported type. Use {config.allowed_types_text()}.')
    if form.content_type and sniffed != form.content_type:
        _reject(form, "The file's contents do not match its type.")

    return VerifiedUpload(
        sha256_hex=digest.hexdigest(),
        content_type=sniffed,
        size=len(data),
        reading=ai.reading_enabled(config),
    )


def mark_uploaded(form: W9Form, verified: VerifiedUpload) -> bool:
    """The write that finishes an upload, inside the caller's transaction: one conditional
    `UPDATE ... WHERE uploaded = false` (so two racing completes count once), then the bytes are
    counted and, when it is to be read, the reading is queued on commit. Returns whether this call
    did it."""
    won = W9Form.objects.filter(pk=form.pk, uploaded=False).update(
        uploaded=True,
        content_type=verified.content_type,
        sha256=verified.sha256_hex,
        size_bytes=verified.size,
        # Read automatically when it can be; else the user types the details in.
        status=W9Status.RECEIVED if verified.reading else W9Status.NEEDS_REVIEW,
        attempt_id=uuid.uuid4(),
        updated_at=timezone.now(),  # `retry_due` judges "nobody queued it" by this
    )
    if won:
        add_stored_bytes(form.user_id, verified.size)
        if verified.reading:
            enqueue_processing(form.pk)
    return bool(won)


def complete_upload(form: W9Form) -> W9Form:
    """Finish an upload after the client's PUT. Idempotent: completing a completed W-9 returns it
    unchanged. The caller must have checked that `form` belongs to the requesting user.

    Raises:
        StorageNotConfiguredError: W-9 storage is not set up on this site.
        ValidationError: the object isn't there (yet), or it was rejected -- wrong size, too large,
            or contents that aren't an allowed type (the object and the row are deleted).
    """
    if form.uploaded:
        return form
    verified = verify_upload(form)
    with transaction.atomic():
        mark_uploaded(form, verified)
    form.refresh_from_db()
    return form


def abandon_upload(form: W9Form) -> None:
    """Remove a never-completed upload: its object (if any landed) and its row."""
    if form.uploaded:
        return
    if form.file_key:
        get_storage().delete_object(form.file_key)
    W9Form.objects.filter(pk=form.pk, uploaded=False).delete()
