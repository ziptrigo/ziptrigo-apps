"""Serving a W-9's stored file: presigned GET URLs. A W-9 carries a taxpayer ID, so every one is
short-lived, made on request for the signed-in owner, and refused while the account is frozen
(`AccountFrozenError`): no previews or downloads until the storage is paid for. Nothing is ever
deleted by freezing."""

from django.core.exceptions import ValidationError

from apps.core.services.filenames import split_extension
from apps.core.services.storage import INLINE_CONTENT_TYPES, Disposition

from ..models import W9Form
from .accounts import is_frozen
from .errors import AccountFrozenError, StorageNotConfiguredError
from .storage import get_storage, is_configured
from .tin import redact_filename


def _require_available(form: W9Form) -> None:
    if is_frozen(form.user):
        raise AccountFrozenError()
    if not form.uploaded or not form.file_key:
        raise ValidationError('There is no file for this W-9.')
    if not is_configured():
        raise StorageNotConfiguredError()


def can_preview(form: W9Form) -> bool:
    """Whether a browser can show the W-9 inline: a PDF or a JPEG/PNG/WebP image, or a HEIC through
    the JPEG made from it when it was read (until then, or with reading off, download it)."""
    if not (form.file_key and form.uploaded):
        return False
    return form.content_type in INLINE_CONTENT_TYPES or bool(form.preview_key)


def preview_content_type(form: W9Form) -> str:
    """What `preview_url` shows: the file's own type, or JPEG for the preview made from a HEIC."""
    return 'image/jpeg' if form.preview_key else form.content_type


def download_name(form: W9Form) -> str:
    """The name the original downloads as: the stored one with anything shaped like a whole
    taxpayer ID masked (`tin.redact_filename`; a file name is typed by the owner, an email's sender
    or a vendor), its extension kept. Never empty."""
    return redact_filename(form.original_filename) or 'w9'


def preview_name(form: W9Form) -> str:
    """The name of what `preview_url` shows: `download_name`, except that a HEIC is shown through
    the JPEG made from it, so its extension is `.jpg`."""
    name = download_name(form)
    if not form.preview_key:
        return name
    stem, _extension = split_extension(name)
    return f'{stem}.jpg'


def download_url(form: W9Form) -> str:
    """A short-lived "Save As" URL for the original file."""
    _require_available(form)
    return get_storage().presigned_get_url(
        form.file_key, download_name(form), disposition='attachment'
    )


def preview_url(form: W9Form) -> str:
    """A short-lived URL to show the W-9 inline in the browser.

    Raises:
        ValidationError: there is nothing a browser can show inline (a HEIC not read yet).
    """
    _require_available(form)
    if not can_preview(form):
        raise ValidationError('There is no preview for this kind of file. Download it to open it.')
    disposition: Disposition = 'inline'
    # A HEIC is shown through the JPEG made from it; the original is only ever downloaded.
    key = form.preview_key or form.file_key
    return get_storage().presigned_get_url(
        key,
        preview_name(form),
        disposition=disposition,
        content_type=preview_content_type(form),
    )
