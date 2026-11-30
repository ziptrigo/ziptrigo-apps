"""The endpoints that send W-9s to accounting (`/api/w9/shares`): the API/CLI twin of the Send
dialog and the share pages (`apps.w9.views.shares`), calling `apps.w9.services.shares`.

A share is a link, `<BASE_URL>/w9s/<code>`, **emailed** to the people you chose: **the email
carries a link, never the files** (W-9s hold taxpayer IDs), and the page behind it emails each
reader a code before it lists anything. The owner's `url` is returned on the owner's own objects
only. Sending and resending spend `W9_SEND_USER`, one hit per email queued, charged once nothing
else can refuse the request (a request that does not fit emails nobody); removing a person and
revoking are never rate limited. See `common.py` for the status codes.
"""

import functools
from uuid import UUID

from django.shortcuts import get_object_or_404

from ..models import W9Share, W9ShareDownload, W9ShareRecipient
from ..schemas import (
    W9ShareCreateSchema,
    W9ShareDetailSchema,
    W9ShareListSchema,
)
from ..services import contacts, shares
from ..services.shares import attach_recipient_emails, charge_share_emails, link_url
from ..services.tin import redact_full_tin
from .common import DEFAULT_LIMIT, clamp_page, mapped_errors
from .router import router

#: A service's field name -> the one this API's body uses.
FIELDS = {'forms': 'form_ids', 'contacts': 'contact_ids'}
#: How many of the latest downloads a share's page lists.
DOWNLOAD_LOG = 100


def _item(share: W9Share) -> dict:
    return {
        'id': share.pk,
        'url': link_url(share),
        'state': share.state,
        'message': share.message,
        'expires_at': share.expires_at,
        'revoked_at': share.revoked_at,
        'created_at': share.created_at,
        'recipients': list(getattr(share, 'recipient_emails', [])),
        'recipient_count': getattr(share, 'recipient_count', 0),
        'form_count': getattr(share, 'form_count', 0),
        'download_count': getattr(share, 'download_count', 0),
    }


def _owned(request, share_id: UUID) -> W9Share:
    return get_object_or_404(W9Share.objects.select_related('user'), pk=share_id, user=request.auth)


def _detail(share: W9Share) -> dict:
    forms = share.forms.select_related('vendor').order_by('vendor__name', 'legal_name', 'pk')
    downloads = W9ShareDownload.objects.filter(share=share).order_by('-created_at', '-pk')
    return {
        'id': share.pk,
        'url': link_url(share),
        'state': share.state,
        'message': share.message,
        'expires_at': share.expires_at,
        'revoked_at': share.revoked_at,
        'created_at': share.created_at,
        'recipients': [
            {'id': p.pk, 'email': p.email, 'last_sent_at': p.last_sent_at}
            for p in share.recipients.all()
        ],
        'forms': [
            {'id': form.pk, 'label': shares.form_label(form), 'vendor_id': form.vendor_id}
            for form in forms
        ],
        'downloads': [
            {
                'id': row.pk,
                'email': row.email,
                'label': redact_full_tin(row.label),
                'is_zip': row.is_zip,
                'created_at': row.created_at,
            }
            for row in downloads[:DOWNLOAD_LOG]
        ],
    }


@router.post('/shares', response={201: W9ShareDetailSchema})
def create_share(request, payload: W9ShareCreateSchema):
    """Send W-9s to accounting: emails each person a link (never the files) and marks the W-9s as
    sent. The W-9s must be yours, finished, out of the Trash and `ready` (a vendor and a legal
    name); 1 to 20 different people between `contact_ids` and `emails`. 400 for an unconfirmed
    account email, a W-9 or contact that isn't yours or isn't ready, a bad address, a message that
    holds a taxpayer ID; 402 while storage is paused; 503 while W-9 storage is not set up; 429 over
    `W9_SEND_USER` (one hit per email), which a refused request does not spend."""
    with mapped_errors(fields=FIELDS):
        chosen = contacts.contacts_by_id(request.auth, payload.contact_ids)
        share = shares.send_share(
            request.auth,
            payload.form_ids,
            [c.email for c in chosen] + payload.emails,
            payload.message,
            charge=functools.partial(charge_share_emails, request.auth),
        )
    return 201, _detail(_owned(request, share.pk))


@router.get('/shares', response=W9ShareListSchema)
def list_shares(request, limit: int = DEFAULT_LIMIT, offset: int = 0):
    """Your shares, newest first, with who each was emailed to and how many W-9s and downloads it
    has. `limit` (1-100, default 50) and `offset` page the result; `count` is the total."""
    queryset = shares.list_shares(request.auth)
    limit, offset = clamp_page(limit, offset)
    rows = attach_recipient_emails(list(queryset[offset : offset + limit]))
    return {
        'count': W9Share.objects.filter(user=request.auth).count(),
        'limit': limit,
        'offset': offset,
        'results': [_item(share) for share in rows],
    }


@router.get('/shares/{share_id}', response=W9ShareDetailSchema)
def get_share(request, share_id: UUID):
    """One share: the link, the people it was emailed to (with when each was last emailed), the
    W-9s still on file and the download log (the latest 100, who and what, never an IP address)."""
    return _detail(_owned(request, share_id))


def _recipient(request, share_id: UUID, recipient_id: UUID) -> tuple[W9Share, W9ShareRecipient]:
    share = _owned(request, share_id)
    return share, get_object_or_404(W9ShareRecipient, pk=recipient_id, share=share)


@router.post('/shares/{share_id}/recipients/{recipient_id}/resend', response=W9ShareDetailSchema)
def resend_share(request, share_id: UUID, recipient_id: UUID):
    """Email one person the link again (with the share's message). 400 while they were emailed
    in the last 10 minutes, for a share that no longer works (revoked, expired) or an unconfirmed
    account email; 402/503 as for sending; 429 over `W9_SEND_USER` (one hit), which a refused
    request does not spend."""
    share, person = _recipient(request, share_id, recipient_id)
    with mapped_errors():
        shares.resend(person, charge=functools.partial(charge_share_emails, request.auth))
    return _detail(_owned(request, share.pk))


@router.delete('/shares/{share_id}/recipients/{recipient_id}', response={204: None})
def remove_share_recipient(request, share_id: UUID, recipient_id: UUID):
    """Take one person off the share (a wrong address): they can no longer open the W-9s, and a
    code already emailed to them is retired. The download log keeps their address. Never rate
    limited. The person is gone afterwards, so a second call is a 404."""
    _share, person = _recipient(request, share_id, recipient_id)
    shares.remove_recipient(person)
    return 204, None


@router.post('/shares/{share_id}/revoke', response=W9ShareDetailSchema)
def revoke_share(request, share_id: UUID):
    """Revoke the link: final (make another), idempotent, allowed whatever the state of your
    account and **never rate limited**. The "download all" zip is deleted too."""
    share = _owned(request, share_id)
    shares.revoke_share(share)
    return _detail(_owned(request, share.pk))
