"""What the W-9 Tracker API endpoints share: ownership lookups, the mapping from service errors to
HTTP statuses, how a W-9 and an export become JSON, and the export range's strict parsing.

Status codes (documented once, here):

- **400** a `ValidationError` from a service (`field: message`, or the message alone for one that
  belongs to no field: a W-9 in the Trash, the daily cap, ...), or one of the few query parameters
  read by hand (`tab`, `status`, `vendor`, `disposition`, the export range). A reference in a
  *body* to something that isn't yours (a `vendor_id`, a contact, a W-9 to share) is a 400 too,
  with the service's own message (`vendor_id: Unknown vendor.`): the thing being changed exists, it
  is the value that is refused. A taxpayer ID longer than 4 digits, in `tin_last4` or in any free
  text, is a 400, and is never kept or echoed.
- **402** `AccountFrozenError` (storage unpaid: uploads, previews, downloads, exports, sending and
  requests are refused until the balance is topped up; reading, listing and editing stay
  available) and `InsufficientCreditsError` (the balance can't cover a reading or an export).
- **404** a W-9, upload, contact, share, request or export that is named in the **path** and isn't
  yours (never 403, so an id can't be probed), a deleted export, and a part number an export doesn't
  have. (A vendor is only ever named in a body or a query, so a vendor that isn't yours is a 400 or
  matches nothing, never a 404.)
- **409** a conflict the caller can resolve and retry: the W-9 is being read, or was changed in
  another tab (its vendor merged away); `expected_cost` is no longer the cost of reading again or of
  an export (the detail names the real total, nothing is charged); another export is being prepared
  (one at a time) or the one being deleted is still being built; an open request already exists
  for the vendor, or the typed vendor name only looks like one of yours; "fill it in myself" on a
  W-9 that is no longer waiting for credits.
- **422** django-ninja's own validation, before an endpoint runs, with a *list-valued* `detail`: a
  malformed id in the path, a mistyped query parameter or body field, an unknown key in a body
  (`extra='forbid'`).
- **429** the site-wide rate limiter (`ratelimit.enforce`), with `Retry-After`. The rules and so
  the budgets are the web's (`W9_UPLOAD_USER`, `W9_EDIT_USER`, `W9_SEND_USER`, ...); a request
  that is refused for any other reason spends none of its budget.
- **503** W-9 file storage is not set up on this site (uploads, downloads and exports; the rest
  works).

**Costs.** Reading a W-9 automatically costs `price_per_file` credits (`GET /settings`) and
downloading the files as zip files `export_price_per_file` per file. The web asks the person to
confirm the cost first; the API has no one to ask, so it accepts whatever a request costs *unless
the client says what it expects*: `expected_cost` (a query parameter of `POST
/forms/{id}/reprocess`, a field of the body of `POST /exports`) makes the call refuse with a 409
when the real cost differs.
"""

import re
from collections.abc import Generator, Iterable, Mapping
from contextlib import contextmanager
from datetime import date
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from ninja.errors import HttpError

from apps.billing.services import InsufficientCreditsError
from apps.core import ratelimit
from apps.core.date_ranges import DATE_RANGE_ANY, DATE_RANGE_CUSTOM, DATE_RANGES
from apps.core.services.export_errors import (
    ExportCostChangedError,
    ExportInProgressError,
    ExportPartMissingError,
)

from ..models import ExportStatus, FormSource, Vendor, W9Export, W9Form
from ..services.errors import (
    AccountFrozenError,
    BeingReadError,
    ChangedElsewhereError,
    ReadingCostChangedError,
    StorageNotConfiguredError,
    UnknownVendorError,
)
from ..services.export_range import ExportRange
from ..services.exports import part_name

#: Page size bounds of the list endpoints (clamped, not rejected).
DEFAULT_LIMIT = 50
MAX_LIMIT = 100

#: The only date format an export takes (see `strict_date`).
_STRICT_DATE = re.compile(r'\d{4}-\d{2}-\d{2}', re.ASCII)


def validation_detail(exc: ValidationError, fields: Mapping[str, str] | None = None) -> str:
    """One readable line for a `ValidationError`: the first message, or `field: message` pairs when
    the service keyed its errors by field (a message that belongs to no field is plain). `fields`
    maps a service's field name to the one the API's request body uses where they differ (the
    share's `forms` is the body's `form_ids`), so a client can find the field."""
    names = fields or {}
    if hasattr(exc, 'error_dict'):
        return ' '.join(
            message
            if field_name == '__all__'
            else f'{names.get(field_name, field_name)}: {message}'
            for field_name, messages in exc.message_dict.items()
            for message in messages
        )
    return exc.messages[0]


def cost_text(subject: str, total: int) -> str:
    price = 'free' if total == 0 else f'{total} credit{"" if total == 1 else "s"}'
    return (
        f'The cost changed: {subject} is now {price}. Send expected_cost={total} to confirm it, '
        'or leave expected_cost out to accept any cost. Nothing was charged.'
    )


@contextmanager
def mapped_errors(
    *,
    fields: Mapping[str, str] | None = None,
    keep: tuple[type[ValidationError], ...] = (),
) -> Generator[None]:
    """Turn the services' exceptions into the API's statuses (see the module docs). The typed
    errors come first, mapped **by class, never by their text**; every one of them is a
    `ValidationError` subclass, so the generic 400 is last. `fields` renames service field names
    in the detail (`validation_detail`). `keep` lists `ValidationError` subclasses the caller
    answers itself (the 409s of `POST /requests` with a body of their own): they pass through."""
    try:
        yield
    except AccountFrozenError as exc:
        raise HttpError(402, exc.message) from exc
    except InsufficientCreditsError as exc:
        raise HttpError(402, str(exc) or 'Insufficient credits') from exc
    except StorageNotConfiguredError as exc:  # also the export flavour of it
        raise HttpError(503, exc.messages[0]) from exc
    except ExportCostChangedError as exc:
        raise HttpError(409, cost_text('the export', exc.quote)) from exc
    except ReadingCostChangedError as exc:
        if keep and isinstance(exc, keep):  # `POST /forms/{id}/reprocess` answers it with the cost
            raise
        raise HttpError(409, cost_text('reading this W-9', exc.cost)) from exc
    except (ExportInProgressError, BeingReadError, ChangedElsewhereError) as exc:
        raise HttpError(409, exc.messages[0]) from exc
    except UnknownVendorError as exc:  # a `vendor_id` of a body (gone since it was looked up)
        raise HttpError(400, f'vendor_id: {exc.messages[0]}') from exc
    except ExportPartMissingError as exc:
        raise HttpError(404, exc.messages[0]) from exc
    except ValidationError as exc:
        if keep and isinstance(exc, keep):
            raise
        raise HttpError(400, validation_detail(exc, fields)) from exc


def clamp_page(limit: int, offset: int) -> tuple[int, int]:
    return max(1, min(limit, MAX_LIMIT)), max(0, offset)


def charge(request, rule: str) -> None:
    """Spend one hit of the user's `rule` budget: a 429 when it is over."""
    ratelimit.enforce(ratelimit.hit_user(request.auth, rule))


def choice(name: str, value: str, allowed: Iterable[str]) -> str:
    """`value` if it is one of `allowed`, else a 400 naming the choices."""
    options = tuple(allowed)
    if value not in options:
        raise HttpError(400, f'{name} must be one of: {", ".join(options)}.')
    return value


# -- The export range -------------------------------------------------------------------------


def _strict_date(name: str, value: str | None) -> date | None:
    """A `YYYY-MM-DD` date, or `None` for none. `date.fromisoformat` also reads `20261009` and the
    ISO week date `2026-W41-5`, which would quietly mean another day than the documented format."""
    if value is None or not value.strip():
        return None
    text = value.strip()
    if not _STRICT_DATE.fullmatch(text):
        raise HttpError(400, f'{name} must be a date like 2026-10-09.')
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise HttpError(400, f'{name} must be a date like 2026-10-09.') from None


def export_range(date_range: str | None, date_from: str | None, date_to: str | None) -> ExportRange:
    """The "Date added" range of an export request, validated (a 400 for anything wrong, before
    any rate limit is charged). Stricter than the account page's form, which quietly drops what it
    can't read: a client that pays for an export must get the range it asked for, so an unknown
    `date_range`, a malformed date, dates sent with a preset (or with `any`) and a first date after
    the last are all refused. No `date_range` is `custom` when a date is sent, else `any`."""
    first = _strict_date('date_from', date_from)
    last = _strict_date('date_to', date_to)
    key = (date_range or '').strip()
    if key:
        key = choice('date_range', key, (value for value, _label in DATE_RANGES))
    else:
        key = DATE_RANGE_CUSTOM if first or last else DATE_RANGE_ANY
    if key != DATE_RANGE_CUSTOM:
        if first or last:
            raise HttpError(
                400, f'date_from and date_to go with date_range=custom, not with {key}.'
            )
        return ExportRange(date_range=key)
    if first and last and first > last:
        raise HttpError(400, 'date_from must not be after date_to.')
    return ExportRange(date_range=key, date_from=first, date_to=last)


# -- Lookups ----------------------------------------------------------------------------------


def owned_form(
    request,
    form_id: UUID,
    *,
    include_unfinished: bool = False,
    sources: tuple[str, ...] | None = None,
) -> W9Form:
    """The caller's W-9 (live or trashed), or a 404. An upload that has not completed
    (`uploaded=False`) is not a W-9 yet: only the `complete` endpoint asks for those, and only for
    the `sources` whose upload the owner finishes (a vendor's, through a request link, is not)."""
    queryset = W9Form.objects.select_related('user', 'vendor')
    if not include_unfinished:
        queryset = queryset.filter(uploaded=True)
    if sources is not None:
        queryset = queryset.filter(source__in=sources)
    return get_object_or_404(queryset, pk=form_id, user=request.auth)


def body_vendor(request, vendor_id: int) -> Vendor:
    """The caller's vendor named by a `vendor_id` in a **body**, or a 400 `vendor_id: Unknown
    vendor.` (the project's rule for a body reference to something that isn't yours: the thing
    being changed exists, it is the value that is refused)."""
    vendor = Vendor.objects.filter(pk=vendor_id, user=request.auth).first()
    if vendor is None:
        raise HttpError(400, f'vendor_id: {UnknownVendorError.MESSAGE}')
    return vendor


def owned_export(request, export_id: UUID) -> W9Export:
    """The caller's export (not a deleted one), or a 404, never a 403. Its owner is joined (the
    part names are dated in their time zone) and its parts are prefetched."""
    return get_object_or_404(
        W9Export.objects.exclude(status=ExportStatus.DELETED)
        .select_related('user')
        .prefetch_related('parts'),
        pk=export_id,
        user=request.auth,
    )


# -- Serialising ------------------------------------------------------------------------------


def form_data(form: W9Form) -> dict[str, Any]:
    """A W-9 as the `W9FormSchema` dict. Load it with `select_related('vendor')`: no query is made
    here. **Only `tin_last4` of the taxpayer ID is ever read**; the storage key, the checksums, the
    attempt id and the AI's replies are not in the response."""
    vendor = form.vendor if form.vendor_id is not None else None
    return {
        'id': form.pk,
        'status': form.status,
        'failure_reason': form.failure_reason,
        # A W-9 moved here from Receipts was added through the website: the API's `source` has no
        # value of its own for it until the next major version (a new value in a response enum
        # breaks clients with strict enums; the mapping is documented on `W9FormSchema`).
        'source': 'upload' if form.source == FormSource.RECEIPTS else form.source,
        'original_filename': form.safe_filename,
        'content_type': form.content_type,
        'size_bytes': form.size_bytes,
        'vendor': (
            None
            if vendor is None
            else {'id': vendor.pk, 'name': form.safe_vendor_name, 'vetted': vendor.vetted}
        ),
        'legal_name': form.legal_name,
        'business_name': form.business_name,
        'tax_classification': form.tax_classification,
        'llc_tax_class': form.llc_tax_class,
        'other_classification': form.other_classification,
        'exempt_payee_code': form.exempt_payee_code,
        'fatca_code': form.fatca_code,
        'address': form.address,
        'tin_type': form.tin_type,
        'tin_last4': form.tin_last4,
        'signed_on': form.signed_on,
        'form_revision': form.form_revision,
        'notes': form.notes,
        'user_edited_fields': list(form.user_edited_fields),
        'missing_fields': form.missing_required_fields,
        'email_from': form.email_from,
        'email_from_authenticated': form.email_from_authenticated,
        'sent_at': form.sent_at,
        'sent_note': form.sent_note,
        'reading': {
            'credits_charged': form.credits_charged,
            'refunded': form.refunded_at is not None,
            'never_read': form.never_read,
        },
        'created_at': form.created_at,
        'updated_at': form.updated_at,
        'deleted_at': form.deleted_at,
    }


def form_response(request, form: W9Form) -> dict[str, Any]:
    """`form`, reloaded with its vendor, as its JSON dict (what every endpoint that changes a W-9
    answers: the instance a service was handed can hold a stale vendor)."""
    return form_data(owned_form(request, form.pk))


def export_data(export: W9Export) -> dict[str, Any]:
    """An export as the response schema reads it. The parts come from a prefetch (`parts` is
    ordered by number), so a list of exports costs one query for all of them."""
    stored = export.filters or {}
    return {
        'id': export.pk,
        'status': export.status,
        'filters': {'summary': stored.get('summary', []), 'params': stored.get('params', {})},
        'file_count': export.file_count,
        'skipped_count': export.skipped_count,
        'total_bytes': export.total_bytes,
        'part_count': export.part_count,
        'price_per_file': export.price_per_file,
        'charged_credits': export.charged_credits,
        'refunded_credits': export.refunded_credits,
        'parts': [
            {
                'number': part.number,
                'filename': part_name(export, part.number),
                'size_bytes': part.size_bytes,
                'file_count': part.file_count,
                'built': part.built_at is not None,
            }
            for part in export.parts.all()
        ],
        'created_at': export.created_at,
        'ready_at': export.ready_at,
        'expires_at': export.expires_at,
    }
