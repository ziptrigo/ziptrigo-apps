"""The direct-to-S3 upload endpoints (`/api/w9/uploads`): the API/CLI twin of the upload page's
JSON endpoints (`apps.w9.views.uploads`), sharing their rate limits.

1. `POST /uploads` registers the file and returns a presigned `PUT` URL.
2. The client `PUT`s the bytes to it with the returned headers.
3. `POST /uploads/{form_id}/complete` verifies the object; the W-9 then appears in the list (read
   automatically when reading is on, else `needs_review` for you to fill in).

An upload that is never completed is removed after 24 hours. See `common.py` for the status codes.
"""

from uuid import UUID

from ninja.errors import HttpError

from .. import services
from ..models import FormSource
from ..schemas import W9FormSchema, W9UploadStartSchema, W9UploadTicketSchema
from .common import body_vendor, charge, form_data, mapped_errors, owned_form
from .router import router


@router.post('/uploads', response={201: W9UploadTicketSchema})
def start_upload(request, payload: W9UploadStartSchema):
    """Start uploading one file (a PDF, JPG, PNG, HEIC or WebP, within the size limit of `GET
    /settings`). The W-9's `source` is `api`. 400 for an unsupported, empty or oversized file, a
    malformed checksum, a `vendor_id` that isn't yours or the daily cap of W-9s; 402 while the
    account is frozen; 503 while W-9 storage is not set up; 429 over `W9_UPLOAD_USER`, which a
    refused request does not spend."""
    if not payload.filename.strip():
        raise HttpError(400, 'The file needs a name.')
    vendor = None
    if payload.vendor_id is not None:
        vendor = body_vendor(request, payload.vendor_id)
    args = (payload.filename, payload.size, payload.content_type, payload.checksum_sha256)
    with mapped_errors():
        services.check_upload(request.auth, *args, vendor=vendor)
    charge(request, 'W9_UPLOAD_USER')
    with mapped_errors():
        ticket = services.start_upload(request.auth, *args, vendor=vendor, source=FormSource.API)
    return 201, {
        'form_id': ticket.form.pk,
        'url': ticket.url,
        'headers': ticket.headers,
        'expires_in': ticket.expires_in,
    }


@router.post('/uploads/{form_id}/complete', response=W9FormSchema)
def complete_upload(request, form_id: UUID):
    """Finish an upload after the `PUT`. Idempotent. 400 if the object isn't there yet or was
    rejected (wrong size, corrupted, or contents that aren't an allowed type: the upload is then
    deleted and you upload another); 404 for a W-9 that did not come in through an upload of yours
    (an email's, or a vendor's through a request link: those complete themselves); 503 while W-9 storage is not set up. Limited per user
    (`W9_UPLOAD_COMPLETE_USER`, charged first, like the website: each call is a storage lookup)."""
    charge(request, 'W9_UPLOAD_COMPLETE_USER')
    form = owned_form(
        request, form_id, include_unfinished=True, sources=services.OWNER_UPLOAD_SOURCES
    )
    with mapped_errors():
        services.complete_upload(form)
    return form_data(owned_form(request, form_id))
