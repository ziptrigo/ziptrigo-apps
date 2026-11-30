"""What the vendors API endpoints share: the ownership lookup, the mapping from service errors to
HTTP statuses and how a vendor becomes JSON.

Status codes (documented once, here):

- **400** a `ValidationError` from a service (`field: message`, or the message alone for one that
  belongs to no field): an empty or too long name, a vendor that is still used (the message names
  the apps and says to merge it instead), nothing to merge, an unknown `status`, a `year` out of
  range.
- **404** a vendor named in the **path** that isn't yours (or an alias that is another vendor's) (never 403, so an id can't be probed),
  also a foreign id inside `POST /merge`; a vendor deleted or merged away by another request while
  this one ran is the same 404.
- **409** a rename, or a new alias (`POST /{id}/aliases`), that another vendor's name (or an
  equivalent one) already takes, with `conflicting_vendor_id` in the body so a client can offer
  `POST /merge`.
- **422** django-ninja's own validation, before an endpoint runs, with a *list-valued* `detail`: a
  mistyped query parameter or body field, an unknown key in a body, a `merge` list over 100 ids.
- **429** the site-wide rate limiter (`Retry-After`). Only `GET /lookup` and `GET /suggest` have a
  rule of their own, `VENDORS_LOOKUP_USER` (they search a vendor's names, `lookup` with a
  similarity pass over all of the caller's vetted names); the other endpoints are one indexed read
  or one write of the caller's own list (like the Vendors pages and Receipts' vendor endpoints
  they replace), so the site's coarse limit is all there is.

The usage numbers on a vendor are **display** numbers and degrade: an app whose `annotate` or
`count` hook raises is logged and left out of `usage` and `usage_text`. `deletable` is the
**guard** and fails closed (an app whose check raises makes the vendor not deletable).
"""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from typing import Any, cast
from uuid import UUID

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from ninja.errors import HttpError

from apps.accounts.models import User

from .. import registry
from ..models import Vendor, VendorAlias
from ..services import list_vendors, normalize_key

#: Page size bounds of the list endpoint (clamped, not rejected).
DEFAULT_LIMIT = 20
MAX_LIMIT = 100


def clamp_page(limit: int, offset: int) -> tuple[int, int]:
    return max(1, min(limit, MAX_LIMIT)), max(0, offset)


def validation_detail(exc: ValidationError) -> str:
    """One readable line for a `ValidationError`: the first message, or `field: message` pairs
    when the service keyed its errors by field."""
    if hasattr(exc, 'error_dict'):
        return ' '.join(
            f'{field}: {message}'
            for field, messages in exc.message_dict.items()
            for message in messages
        )
    return exc.messages[0]


@contextmanager
def mapped_errors() -> Generator[None]:
    """Turn the services' exceptions into the API's statuses: a `ValidationError` is a 400, and a
    vendor that vanished after the ownership check (merged or deleted from another tab or client;
    `rename_vendor` re-reads the row under its lock) is the same 404 as one that was never the
    caller's."""
    try:
        yield
    except Vendor.DoesNotExist as exc:
        raise HttpError(404, 'Not Found') from exc
    except ValidationError as exc:
        raise HttpError(400, validation_detail(exc)) from exc


def owned_vendor(user: User, vendor_id: int) -> Vendor:
    """The caller's vendor, or a 404. A plain lookup: no usage, for the endpoints that only need
    to know the vendor is theirs (`detail` builds what a response shows)."""
    return get_object_or_404(Vendor, pk=vendor_id, user=user)


def annotated(user: User, **filters: Any):
    """The user's vendors by name with every app's usage count in the same query."""
    return list_vendors(user, annotate=registry.annotate_usage).filter(**filters)


def _aliases(vendors: Sequence[Vendor]) -> dict[int, list[dict]]:
    """Each vendor's other names (not the one for its own name), oldest first: one query."""
    own = {vendor.pk: normalize_key(vendor.name) for vendor in vendors}
    found: dict[int, list[dict]] = {pk: [] for pk in own}
    for alias in VendorAlias.objects.filter(vendor_id__in=list(own)).order_by('created_at', 'pk'):
        if alias.key != own[alias.vendor_id]:
            found[alias.vendor_id].append(
                {'id': alias.pk, 'name': alias.name, 'source': alias.source}
            )
    return found


def vendor_data(user: User, vendors: Sequence[Vendor]) -> list[dict]:
    """Vendors as the list response reads them. The vendors must have come from `annotated` /
    `list_vendors(..., annotate=registry.annotate_usage)`: the usage numbers are then read off
    them, so the page costs one query (aliases) beyond the vendors, plus one per app that has no
    `annotate` hook and reads the database in `count`. The usage is a display number: an app whose
    hook raises is logged and left out (see `registry.usage_of`), it never fails the page."""
    aliases = _aliases(vendors)
    usage = registry.usage_of(cast(UUID, user.pk), vendors)
    return [
        {
            'id': vendor.pk,
            'name': vendor.name,
            'vetted': vendor.vetted,
            'vetted_at': vendor.vetted_at,
            'aliases': aliases[vendor.pk],
            'usage': [
                {'app': use.label, 'noun': use.noun, 'count': rows}
                for use, rows in usage.get(vendor.pk, [])
            ],
            'usage_text': registry.usage_text(usage.get(vendor.pk, [])),
            'created_at': vendor.created_at,
        }
        for vendor in vendors
    ]


def detail(user: User, vendor_id: int) -> dict:
    """One vendor of the caller as the detail response reads it (`VendorsVendorDetailSchema`: the
    list's shape plus `deletable`), or a 404. `deletable` is the registry's guard, which fails
    closed; it costs a query per app, so only a single vendor gets it."""
    vendor = annotated(user, pk=vendor_id).first()
    if vendor is None:
        raise HttpError(404, 'Not Found')
    data = vendor_data(user, [vendor])[0]
    data['deletable'] = registry.is_deletable(cast(UUID, user.pk), vendor.pk)
    return data
