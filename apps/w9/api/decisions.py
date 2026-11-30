"""The 1099 decision endpoints (`/api/w9/decisions`) and the "Missing W-9" list (`/api/w9/missing`):
what accounting decided about each vendor for each tax year, and the vendors you spent money with
that have no W-9 on file. The same services the dashboard and the vendor pages call. See
`common.py` for the status codes."""

from decimal import Decimal
from typing import Annotated

from ninja import Query

from .. import services
from ..models import W9Decision
from ..schemas import (
    W9DecisionListSchema,
    W9DecisionSchema,
    W9DecisionSetSchema,
    W9MissingSchema,
)
from ..services.listing import missing_vendors
from ..services.tin import redact_full_tin
from .common import DEFAULT_LIMIT, body_vendor, clamp_page, mapped_errors
from .router import router

#: The years the dashboard's year select accepts (a 422 outside them).
MIN_YEAR = 2000
MAX_YEAR = 2100
Year = Annotated[int | None, Query(ge=MIN_YEAR, le=MAX_YEAR)]  # ty: ignore[call-non-callable]


def _decision_data(row: W9Decision) -> dict:
    return {
        'vendor_id': row.vendor_id,
        'vendor_name': redact_full_tin(row.vendor.name),
        'tax_year': row.tax_year,
        'decision': row.decision,
        'note': row.note,
        'decided_at': row.decided_at,
    }


@router.get('/decisions', response=W9DecisionListSchema)
def list_decisions(
    request,
    vendor: int | None = None,
    year: int | None = None,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
):
    """The 1099 decisions you have recorded, by vendor name then newest year first. A year with no
    row is "not decided" (and a row is kept only while it has a decision or a note). `vendor`
    keeps one vendor's (an id that isn't yours matches nothing), `year` one tax year; `limit`
    (1-100, default 50) and `offset` page the result; `count` is the total."""
    queryset = W9Decision.objects.filter(user=request.auth).select_related('vendor')
    if vendor is not None:
        queryset = queryset.filter(vendor_id=vendor)
    if year is not None:
        queryset = queryset.filter(tax_year=year)
    queryset = queryset.order_by('vendor__name', 'vendor_id', '-tax_year')
    limit, offset = clamp_page(limit, offset)
    return {
        'count': queryset.count(),
        'limit': limit,
        'offset': offset,
        'results': [_decision_data(row) for row in queryset[offset : offset + limit]],
    }


@router.put('/decisions', response=W9DecisionSchema)
def set_decision(request, payload: W9DecisionSetSchema):
    """Record the 1099 decision for a vendor and a tax year (this year or one of the four before
    it, by your time zone's calendar): created or updated. `undecided` removes the row unless a
    `note` is sent, and is answered as an `undecided` decision with no `decided_at`. Free: no
    rate limit and no charge, like the website. 400 for a `vendor_id` that isn't yours (`vendor_id: Unknown vendor.`), an
    unknown decision, a year that can't be set or a note that is too long or holds a taxpayer ID."""
    vendor = body_vendor(request, payload.vendor_id)
    with mapped_errors():
        row = services.set_decision(
            request.auth, vendor, payload.tax_year, payload.decision, payload.note
        )
    if row is None:
        return {
            'vendor_id': vendor.pk,
            'vendor_name': redact_full_tin(vendor.name),
            'tax_year': payload.tax_year,
            'decision': 'undecided',
            'note': '',
            'decided_at': None,
        }
    row.vendor = vendor
    return _decision_data(row)


def _amount(value: Decimal) -> str:
    return f'{value:.2f}'


@router.get('/missing', response=W9MissingSchema)
def list_missing(
    request,
    year: Year = None,
    vetted_only: bool = True,
):
    """The "Missing W-9" list: vendors with receipts (or other activity in an app that uses
    vendors) in the year and **no W-9 on file** (a finished upload not in the Trash), by name. Each
    has its receipt count, the totals **per currency (never added together)**, the last date and
    its open request for a W-9, if any. `year` is the calendar year to look at (default this year,
    by your time zone); `vetted_only` (default true) leaves out vendors you never confirmed (the
    ones only the AI created from a receipt)."""
    chosen = year if year is not None else services.current_tax_year(request.auth)
    rows = missing_vendors(request.auth, chosen, vetted_only=vetted_only)
    return {
        'year': chosen,
        'vetted_only': vetted_only,
        'count': len(rows),
        'results': [
            {
                'vendor_id': row.vendor.pk,
                'vendor_name': redact_full_tin(row.vendor.name),
                'vetted': row.vendor.vetted,
                'receipt_count': row.activity.count,
                'totals': [
                    {'currency': code, 'total': _amount(total)} for code, total in row.totals
                ],
                'last_date': row.activity.last_date,
                'open_request_id': None if row.open_request is None else str(row.open_request.pk),
            }
            for row in rows
        ],
    }
