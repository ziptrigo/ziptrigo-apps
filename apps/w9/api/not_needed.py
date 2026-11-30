"""The "W-9 not needed" endpoints (`/api/w9/not-needed`): vendors that don't need a W-9 (a
corporation, a utility, a store) are marked so, and then leave the "Missing W-9" list. The same
`apps.w9.services.not_needed` the dashboard and the vendor pages call. See `common.py` for the
status codes."""

from django.db.models.functions import Lower

from ..models import W9NotNeeded
from ..schemas import W9NotNeededListSchema, W9NotNeededSchema, W9NotNeededSetSchema
from ..services.not_needed import is_not_needed, set_not_needed
from ..services.tin import redact_full_tin
from .common import DEFAULT_LIMIT, body_vendor, charge, clamp_page, mapped_errors
from .router import router


@router.get('/not-needed', response=W9NotNeededListSchema)
def list_not_needed(request, limit: int = DEFAULT_LIMIT, offset: int = 0):
    """The vendors you marked "W-9 not needed", by name; `limit` (1-100, default 50) and `offset`
    page the result and `count` is the total."""
    queryset = (
        W9NotNeeded.objects.filter(user=request.auth)
        .select_related('vendor')
        .order_by(Lower('vendor__name'), 'vendor_id')
    )
    limit, offset = clamp_page(limit, offset)
    return {
        'count': queryset.count(),
        'limit': limit,
        'offset': offset,
        'results': [
            {
                'vendor_id': row.vendor_id,
                'vendor_name': redact_full_tin(row.vendor.name),
                'marked_at': row.created_at,
            }
            for row in queryset[offset : offset + limit]
        ],
    }


@router.put('/not-needed', response=W9NotNeededSchema)
def set_vendor_not_needed(request, payload: W9NotNeededSetSchema):
    """Mark a vendor "W-9 not needed" (`not_needed: true`) or undo it (`false`). Idempotent: saying
    what is already true changes nothing and **spends nothing**; a change spends `W9_EDIT_USER`,
    like the website, after the vendor was checked (only a race with another request can cost a
    hit for nothing). 400 for a `vendor_id` that isn't yours
    (`vendor_id: Unknown vendor.`). A vendor with a W-9 on file can be marked too (the website
    still shows the W-9 as on file)."""
    vendor = body_vendor(request, payload.vendor_id)
    if is_not_needed(request.auth, vendor.pk) != payload.not_needed:
        charge(request, 'W9_EDIT_USER')
        with mapped_errors():
            set_not_needed(request.auth, vendor, payload.not_needed)
    return {
        'vendor_id': vendor.pk,
        'vendor_name': redact_full_tin(vendor.name),
        'not_needed': payload.not_needed,
    }
