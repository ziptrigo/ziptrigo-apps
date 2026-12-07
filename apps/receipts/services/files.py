"""Serving a receipt's stored file: presigned GET URLs, and the raw body of an HTML email.

All of it is refused while the account is frozen (`AccountFrozenError`): no previews or downloads
until the storage is paid for. Nothing is ever deleted by freezing.

Inline display (`disposition='inline'`) is allowed only for types a browser renders without running
script (`apps.core.services.storage.INLINE_CONTENT_TYPES`); a HEIC original is shown through its
JPEG `preview_key` instead. An HTML email body is *never* served by S3: a Django view streams it
with a strict CSP into a sandboxed iframe (a later release), reading it with `get_body_bytes`.
"""

from django.core.exceptions import ValidationError

from apps.core.services.storage import INLINE_CONTENT_TYPES, Disposition

from ..models import Receipt
from .accounts import is_frozen
from .documents import HEIC, JPEG
from .errors import AccountFrozenError
from .pages import PageFile, page_file
from .storage import get_storage

#: Largest email body (HTML or text) that `get_body_bytes` will load into memory.
MAX_BODY_BYTES = 5 * 1024 * 1024


def _require_available(receipt: Receipt) -> None:
    if is_frozen(receipt.user):
        raise AccountFrozenError()
    if not receipt.uploaded or not receipt.file_key:
        raise ValidationError('There is no file for this receipt.')


def default_name_for(content_type: str) -> str:
    """A name for a file that has none (an email body): `email.html` / `email.txt`, else
    `receipt`, so it opens in the right program when saved."""
    return {'text/html': 'email.html', 'text/plain': 'email.txt'}.get(content_type, 'receipt')


def file_name(receipt: Receipt, page: int = 1) -> str:
    """The name the original file is served under: its uploaded name, or for one that has none (an
    email body) `default_name_for` its type. Shared by `download_url` and the API's `.../file`
    answer, so the name a client is told is the name in the download's `Content-Disposition`.
    `page` (1-based) picks a file of a merged receipt (issue #383); a page the receipt has not is
    a 404."""
    found = page_file(receipt, page)
    return found.original_filename or default_name_for(found.content_type)


def download_url(receipt: Receipt, page: int = 1) -> str:
    """A short-lived "Save As" URL for the original file (page `page` of a merged receipt)."""
    found = page_file(receipt, page)
    _require_available(receipt)
    return get_storage().presigned_get_url(
        found.file_key,
        found.original_filename or default_name_for(found.content_type),
        disposition='attachment',
    )


def preview_url(receipt: Receipt, page: int = 1) -> str:
    """A short-lived URL to show the receipt inline in the browser: the original for a PDF or a
    JPEG/PNG/WebP image, the stored JPEG rendering for a HEIC one (page `page` of a merged
    receipt).

    Raises:
        ValidationError: there is nothing a browser can show inline (an HTML email body is shown
            by its own view, not through S3).
    """
    found = page_file(receipt, page)
    _require_available(receipt)
    if found.content_type == HEIC:
        if not found.preview_key:
            raise ValidationError('The preview is not ready yet.')
        key, content_type = found.preview_key, JPEG
    elif found.content_type in INLINE_CONTENT_TYPES:
        key, content_type = found.file_key, found.content_type
    else:
        raise ValidationError('This receipt has no inline preview.')
    disposition: Disposition = 'inline'
    return get_storage().presigned_get_url(
        key,
        found.original_filename or 'receipt',
        disposition=disposition,
        content_type=content_type,
    )


def original_download_url(receipt: Receipt, page: int = 1) -> str:
    """A short-lived "Save As" URL for the kept original of a shrunk page (issue #391).

    Raises:
        ValidationError: the page keeps no original (any more).
    """
    return original_download(receipt, page)[0]


def original_download(receipt: Receipt, page: int = 1) -> tuple[str, str]:
    """`original_download_url` and the name the original downloads under.

    Raises:
        ValidationError: the page keeps no original (any more).
    """
    found = page_file(receipt, page)
    _require_available(receipt)
    if not found.kept_file_key:
        raise ValidationError('The original of this file is no longer kept.')
    name = found.kept_filename or default_name_for(found.kept_content_type)
    url = get_storage().presigned_get_url(found.kept_file_key, name, disposition='attachment')
    return url, name


def original_preview_url(receipt: Receipt, page: PageFile) -> str | None:
    """A short-lived inline URL of the kept original of a shrunk `page` (what the Crop & rotate
    dialog edits, issue #391), or `None` when there is none a browser can show. The caller has
    checked that the account is not frozen."""
    if not page.kept_file_key:
        return None
    original = page.for_reading()
    if original.content_type == HEIC:
        key, content_type = original.preview_key, JPEG
    elif original.content_type in INLINE_CONTENT_TYPES and original.content_type.startswith(
        'image/'
    ):
        key, content_type = original.file_key, original.content_type
    else:
        return None
    if not key:
        return None
    disposition: Disposition = 'inline'
    return get_storage().presigned_get_url(
        key,
        original.original_filename or 'receipt',
        disposition=disposition,
        content_type=content_type,
    )


def thumbnail_url(page: PageFile) -> str | None:
    """A short-lived inline URL to use as a small picture of `page`, or `None` when it is not an
    image a browser shows (a PDF, an email body). Signing makes no request; the caller has already
    checked that the account is not frozen."""
    if page.content_type == HEIC:
        key, content_type = page.preview_key, JPEG
    elif page.content_type in INLINE_CONTENT_TYPES and page.content_type.startswith('image/'):
        key, content_type = page.file_key, page.content_type
    else:
        return None
    if not key:
        return None
    disposition: Disposition = 'inline'
    return get_storage().presigned_get_url(
        key,
        page.original_filename or 'receipt',
        disposition=disposition,
        content_type=content_type,
    )


def get_body_bytes(receipt: Receipt, page: int = 1) -> bytes:
    """The stored bytes of an email-body receipt (HTML or text), for the CSP-locked body view."""
    found = page_file(receipt, page)
    _require_available(receipt)
    return get_storage().get_object_bytes(found.file_key, max_bytes=MAX_BODY_BYTES)
