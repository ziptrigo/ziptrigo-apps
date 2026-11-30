"""The endpoints that ask a vendor for a W-9 (`/api/w9/requests`): the API/CLI twin of the request
dialog and the request pages (`apps.w9.views.requests`), calling `apps.w9.services.vendor_requests`.

A request is a link, `<BASE_URL>/w9r/<code>`, that the vendor opens to upload their W-9 straight
into your W-9 Tracker, with no account (uploading through the link is the vendor's, on the web).
Making a request spends `W9_REQUEST_USER` (one hit, and one more per email queued, charged once
nothing else can refuse it); editing and resending spend one hit each; revoking is never rate
limited. See `common.py` for the status codes.
"""

import functools
from uuid import UUID

from django.shortcuts import get_object_or_404
from ninja.errors import HttpError

from ..models import W9Request
from ..schemas import (
    W9RequestConflictSchema,
    W9RequestCreateSchema,
    W9RequestListSchema,
    W9RequestSchema,
    W9RequestUpdateSchema,
)
from ..services import vendor_requests
from ..services.vendor_requests import (
    NearVendorMatchError,
    OpenRequestExistsError,
    charge_request_hits,
    link_url,
)
from .common import DEFAULT_LIMIT, clamp_page, mapped_errors, validation_detail
from .router import router

#: A service's field name -> the one this API's body uses.
FIELDS = {'vendor_id': 'vendor_id'}


def _data(found: W9Request) -> dict:
    """A request as the `W9RequestSchema` dict (load it with `select_related('vendor')`)."""
    vendor = found.vendor if found.vendor_id is not None else None
    return {
        'id': found.pk,
        'state': found.state,
        'vendor': None if vendor is None else {'id': vendor.pk, 'name': vendor.name},
        'vendor_name': found.vendor_name,
        'email': found.email,
        'message': found.message,
        'url': link_url(found),
        'expires_at': found.expires_at,
        'revoked_at': found.revoked_at,
        'fulfilled_at': found.fulfilled_at,
        'form_id': found.form_id,
        'last_sent_at': found.last_sent_at,
        'created_at': found.created_at,
    }


def _owned(request, request_id: UUID) -> W9Request:
    return get_object_or_404(
        W9Request.objects.select_related('user', 'vendor'), pk=request_id, user=request.auth
    )


def _reload(request, found: W9Request) -> dict:
    return _data(_owned(request, found.pk))


@router.post('/requests', response={201: W9RequestSchema, 409: W9RequestConflictSchema})
def create_request(request, payload: W9RequestCreateSchema):
    """Ask a vendor for a W-9. The vendor is `vendor_id` (one of yours) or `vendor` (a name: the
    one it matches exactly, else a new vendor, confirmed because you asked), not both. With an
    `email` the link is emailed to the vendor (with the `message`); without, send `url` yourself.

    409 `existing_request_id` when the vendor already has an open request (use that one, or revoke
    it); 409 `similar_vendor_id` when the name only looks like one of your vendors (send that
    `vendor_id`, or `confirm_new: true` for a new one). 400 for an unconfirmed account email, a
    bad address, a message that holds a taxpayer ID or too many open requests; 402 while storage
    is paused; 503 while W-9 storage is not set up; 429 over `W9_REQUEST_USER`, which a refused
    request does not spend."""
    if payload.vendor and payload.vendor_id is not None:
        raise HttpError(400, 'vendor_id: Send either vendor or vendor_id, not both.')
    try:
        with mapped_errors(fields=FIELDS, keep=(OpenRequestExistsError, NearVendorMatchError)):
            created = vendor_requests.create_request(
                request.auth,
                vendor_name=payload.vendor or '',
                vendor_id=payload.vendor_id,
                email=payload.email,
                message=payload.message,
                confirm_new=payload.confirm_new,
                charge=functools.partial(charge_request_hits, request.auth),
            )
    except OpenRequestExistsError as exc:
        return 409, {'detail': validation_detail(exc), 'existing_request_id': exc.existing.pk}
    except NearVendorMatchError as exc:
        return 409, {
            'detail': validation_detail(exc),
            'similar_vendor_id': exc.vendor.pk,
            'similar_vendor_name': exc.vendor.name,
        }
    return 201, _reload(request, created)


@router.get('/requests', response=W9RequestListSchema)
def list_requests(request, limit: int = DEFAULT_LIMIT, offset: int = 0):
    """Your requests: the open ones first, then the others, newest first in each. `limit` (1-100,
    default 50) and `offset` page the result; `count` is the total."""
    queryset = vendor_requests.list_requests(request.auth)
    limit, offset = clamp_page(limit, offset)
    return {
        'count': W9Request.objects.filter(user=request.auth).count(),
        'limit': limit,
        'offset': offset,
        'results': [_data(found) for found in queryset[offset : offset + limit]],
    }


@router.get('/requests/{request_id}', response=W9RequestSchema)
def get_request(request, request_id: UUID):
    """One request: its state, the link, and (once fulfilled) the W-9 the vendor sent."""
    return _data(_owned(request, request_id))


@router.patch('/requests/{request_id}', response=W9RequestSchema)
def update_request(request, request_id: UUID, payload: W9RequestUpdateSchema):
    """Change the address and/or the message of an open request (only the keys present; `null`
    clears one). Nothing is emailed: `POST /requests/{id}/resend` does that. A body that changes
    nothing spends nothing; 400 for a request that is no longer open or a bad value; 429 over
    `W9_REQUEST_USER` (one hit), which a refused request does not spend."""
    found = _owned(request, request_id)
    changes = {key: value or '' for key, value in payload.dict(exclude_unset=True).items()}
    if changes:
        with mapped_errors():
            vendor_requests.edit_request(
                found, charge=functools.partial(charge_request_hits, request.auth), **changes
            )
    return _reload(request, found)


@router.post('/requests/{request_id}/resend', response=W9RequestSchema)
def resend_request(request, request_id: UUID):
    """Email the vendor the link again (with the message). 400 while the vendor was emailed in the
    last 10 minutes, for a request with no address or one that is no longer open, or an unconfirmed
    account email; 402/503 as for making one; 429 over `W9_REQUEST_USER` (one hit), which a
    refused request does not spend."""
    found = _owned(request, request_id)
    with mapped_errors():
        vendor_requests.resend(found, charge=functools.partial(charge_request_hits, request.auth))
    return _reload(request, found)


@router.post('/requests/{request_id}/revoke', response=W9RequestSchema)
def revoke_request(request, request_id: UUID):
    """Revoke the link: final (make another), idempotent, allowed whatever the state of your
    account and **never rate limited**. A W-9 the vendor was uploading is refused when it
    completes."""
    found = _owned(request, request_id)
    vendor_requests.revoke_request(found)
    return _reload(request, found)
