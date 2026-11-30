"""The W-9 endpoints (`/api/w9/forms`): list, read, edit, move to the Trash and back, mark as sent,
read again, fill in yourself, and the short-lived URL of the file. Each calls the service the W-9
page calls (`apps.w9.services`), so the same rules apply: **only the last 4 digits of a taxpayer ID
are ever kept or returned**, and a longer number is refused (400) without being stored or echoed.

Uploading a new W-9 is `POST /uploads` (`uploads.py`). See `common.py` for the status codes.
"""

from typing import Annotated
from uuid import UUID

from ninja import Query
from ninja.errors import HttpError

from apps.core.services.storage import GET_URL_EXPIRES_SECONDS

from .. import services
from ..models import IN_PROGRESS_STATUSES, W9Status
from ..schemas import (
    W9CostConflictSchema,
    W9FileUrlSchema,
    W9FormListSchema,
    W9FormSchema,
    W9FormUpdateSchema,
    W9SentSchema,
)
from ..services.actions import FILL_IN_GONE
from ..services.errors import ReadingCostChangedError
from ..services.listing import (
    TAB_ALL,
    TAB_SENT,
    TAB_TO_SEND,
    filter_forms,
    search_forms,
    trashed_forms,
)
from .common import (
    DEFAULT_LIMIT,
    body_vendor,
    charge,
    choice,
    clamp_page,
    cost_text,
    form_data,
    form_response,
    mapped_errors,
    owned_form,
)
from .router import router

TABS = (TAB_ALL, TAB_TO_SEND, TAB_SENT)
#: A `status=` shorthand for everything the reading still owns (received, processing, waiting for
#: credits), like the dashboard's in-flight forms.
IN_PROGRESS = 'in_progress'
DISPOSITIONS = ('attachment', 'inline')

#: The `expected_cost` query parameter of the endpoints that can charge: credits, so never negative.
ExpectedCost = Annotated[int | None, Query(ge=0)]  # ty: ignore[call-non-callable]


def _statuses(value: str | None) -> list[str] | None:
    """`status=` as a list of statuses (`in_progress` stands for the three being read), a 400 for
    one that is not a status."""
    if not value or not value.strip():
        return None
    allowed = [*W9Status.values, IN_PROGRESS]
    statuses: list[str] = []
    for part in (p.strip() for p in value.split(',')):
        if not part:
            continue
        choice('status', part, allowed)
        if part == IN_PROGRESS:
            statuses.extend(str(status) for status in IN_PROGRESS_STATUSES)
        else:
            statuses.append(part)
    return statuses or None


@router.get('/forms', response=W9FormListSchema)
def list_forms(
    request,
    tab: str = TAB_ALL,
    status: str | None = None,
    vendor: str | None = None,
    q: str = '',
    trashed: bool = False,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
):
    """List your W-9s (the ones on file; `trashed=true` lists the Trash instead), newest first.

    - `tab`: `all` (default), `to_send` (ready and not sent to accounting) or `sent`. Not with
      `trashed`.
    - `status`: one or more of `received`, `processing`, `waiting_for_credits`, `ready`,
      `needs_review`, `failed`, comma-separated; `in_progress` stands for the first three.
    - `vendor`: a vendor id, or `none` for W-9s filed under no vendor; an id that isn't yours
      matches nothing.
    - `q`: matches the legal and business names, the vendor's name and the file's name.
    - `limit` (1-100, default 50) and `offset` page the result; `count` is the total.
    """
    choice('tab', tab, TABS)
    if trashed and tab != TAB_ALL:
        raise HttpError(400, 'tab does not apply to the Trash: leave it out with trashed=true.')
    statuses = _statuses(status)
    no_vendor = False
    vendor_id: int | None = None
    if vendor is not None and vendor.strip():
        if vendor.strip().lower() == 'none':
            no_vendor = True
        elif vendor.strip().isdecimal():
            vendor_id = int(vendor.strip())
        else:
            raise HttpError(400, 'vendor must be a vendor id or none.')
    queryset = (
        search_forms(trashed_forms(request.auth), q)
        if trashed
        else filter_forms(request.auth, tab, q)
    )
    if statuses is not None:
        queryset = queryset.filter(status__in=statuses)
    if no_vendor:
        queryset = queryset.filter(vendor__isnull=True)
    elif vendor_id is not None:
        queryset = queryset.filter(vendor_id=vendor_id)
    limit, offset = clamp_page(limit, offset)
    return {
        'count': queryset.count(),
        'limit': limit,
        'offset': offset,
        'results': [form_data(form) for form in queryset[offset : offset + limit]],
    }


@router.get('/forms/{form_id}', response=W9FormSchema)
def get_form(request, form_id: UUID):
    """One W-9 (also one in the Trash: `deleted_at` is set). 404 for another user's, or an upload
    that has not completed."""
    return form_data(owned_form(request, form_id))


def _vendor_changes(request, changes: dict) -> dict:
    """The `vendor` / `vendor_id` of a `PATCH` as the service takes them: the typed name, with the
    picked id (checked to be yours). Either `null`, with no name to take its place, takes the
    vendor off. Both with a value is a 400."""
    name, picked = changes.get('vendor'), changes.get('vendor_id')
    if name is not None and picked is not None:
        raise HttpError(400, 'vendor_id: Send either vendor or vendor_id, not both.')
    if picked is not None:
        vendor = body_vendor(request, picked)
        return {'vendor': vendor.name, 'vendor_id': vendor.pk}
    return {'vendor': name or ''}


@router.patch('/forms/{form_id}', response=W9FormSchema)
def update_form(request, form_id: UUID, payload: W9FormUpdateSchema):
    """Change the fields of a W-9 (only the keys present; an explicit `null` clears one) and/or
    file it under a vendor. It is `ready` once it has a vendor and a legal name, else
    `needs_review`. Free, like the website's Save, except that a `vendor` name no vendor of yours
    has creates a new (vetted) vendor, which spends one hit of `W9_EDIT_USER` (429 over it; a
    refused request spends none). 400 for a value
    refused (a taxpayer ID longer than 4 digits among them; nothing is kept or echoed), for a W-9
    in the Trash and for `vendor` together with `vendor_id`; 409 while the W-9 is being read (its
    fields are not yours to edit until it settles) or after it changed in another tab."""
    form = owned_form(request, form_id)
    changes = payload.dict(exclude_unset=True)
    data = {k: v for k, v in changes.items() if k not in ('vendor', 'vendor_id')}
    if 'vendor' in changes or 'vendor_id' in changes:
        data.update(_vendor_changes(request, changes))
    if not data:
        return form_data(form)
    with mapped_errors():
        creates_vendor = services.check_update_w9(form, data)
    if creates_vendor:
        # A name no vendor has makes a new, vetted vendor, which nothing removes again: a script
        # renaming in a loop would pile them up, so creating one spends a hit. Everything else is
        # free, like the website's Save.
        charge(request, 'W9_EDIT_USER')
    with mapped_errors():
        services.update_w9(form, data)
    return form_response(request, form)


@router.delete('/forms/{form_id}', response={204: None})
def trash_form(request, form_id: UUID):
    """Move a W-9 to the Trash: it keeps counting toward storage until it is deleted for good
    (after the Trash period of `GET /settings`). Idempotent."""
    services.trash(owned_form(request, form_id))
    return 204, None


@router.post('/forms/{form_id}/restore', response=W9FormSchema)
def restore_form(request, form_id: UUID):
    """Take a W-9 out of the Trash (one that isn't in it is returned as it is)."""
    form = owned_form(request, form_id)
    services.restore(form)
    return form_response(request, form)


@router.post('/forms/{form_id}/reprocess', response={200: W9FormSchema, 409: W9CostConflictSchema})
def reprocess_form(request, form_id: UUID, expected_cost: ExpectedCost = None):
    """Read a W-9 again (or read it for the first time, for one that was only stored): it costs
    `price_per_file` credits (`GET /settings`), the fields you typed and the notes are kept, and it
    goes back to `received`: poll `GET /forms/{id}` until it settles. `expected_cost` guards the
    cost (a 409 `{detail, cost}` naming the real one, nothing charged). 400 for a W-9 in the Trash, one that cannot
    be read again, or reading switched off; 402 for a frozen account or too few credits; 409 while
    it is already being read; 429 over `W9_REPROCESS_USER`, which a refused request does not
    spend."""
    form = owned_form(request, form_id)
    try:
        with mapped_errors(keep=(ReadingCostChangedError,)):
            services.check_reprocess(form, expected_cost)
        charge(request, 'W9_REPROCESS_USER')
        with mapped_errors(keep=(ReadingCostChangedError,)):
            services.reprocess(form, expected_cost)
    except ReadingCostChangedError as exc:
        # The real cost travels in the body, so a client keys on it and not on the wording.
        return 409, {'detail': cost_text('reading this W-9', exc.cost), 'cost': exc.cost}
    return 200, form_response(request, form)


@router.post('/forms/{form_id}/fill-in', response=W9FormSchema)
def fill_in_form(request, form_id: UUID):
    """Fill it in yourself instead: cancel the pending reading of a W-9 that is waiting for
    credits (nothing was charged while it waited) and leave it to you. 409 when it is no longer
    waiting for credits (a worker claimed it, or it settled)."""
    form = owned_form(request, form_id)
    with mapped_errors():
        done = services.fill_in_myself(form)
    if not done:
        raise HttpError(409, FILL_IN_GONE)
    return form_response(request, form)


@router.post('/forms/{form_id}/sent', response=W9FormSchema)
def mark_form_sent(request, form_id: UUID, payload: W9SentSchema):
    """Say accounting has this W-9 (it went another way): stamps `sent_at`, with an optional
    `note` (the body is required: send `{}` for none). A W-9 that was already sent is returned as it
    is. 400 for a W-9 in the Trash or one
    that is not `ready` (it needs a vendor and a legal name)."""
    form = owned_form(request, form_id)
    with mapped_errors(fields={'sent_note': 'note'}):
        services.mark_sent(form, payload.note)
    return form_response(request, form)


@router.post('/forms/{form_id}/unsent', response=W9FormSchema)
def mark_form_unsent(request, form_id: UUID):
    """Take the "sent" mark off (it was a mistake). 400 for a W-9 in the Trash."""
    form = owned_form(request, form_id)
    with mapped_errors():
        services.mark_unsent(form)
    return form_response(request, form)


@router.get('/forms/{form_id}/file', response=W9FileUrlSchema)
def form_file_url(request, form_id: UUID, disposition: str = 'attachment'):
    """A short-lived presigned URL for the W-9's file (`GET` it with no `Authorization` header):
    `attachment` downloads the original, `inline` shows it in a browser (a PDF or an image; 400
    for one with nothing a browser can show). The response never contains the storage key. 402
    while the account is frozen, 503 while W-9 storage is not set up, 400 for a W-9 with no file;
    limited per user (`W9_DOWNLOAD_USER`, the website's budget), which a refused request does not
    spend."""
    choice('disposition', disposition, DISPOSITIONS)
    form = owned_form(request, form_id)
    with mapped_errors():
        url = services.preview_url(form) if disposition == 'inline' else services.download_url(form)
    charge(request, 'W9_DOWNLOAD_USER')
    inline = disposition == 'inline'
    return {
        'url': url,
        'filename': services.preview_name(form) if inline else services.download_name(form),
        'content_type': services.preview_content_type(form) if inline else form.content_type,
        'disposition': disposition,
        'expires_in': GET_URL_EXPIRES_SECONDS,
    }
