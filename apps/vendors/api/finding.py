"""Finding vendors: the vendor field's suggestions, a read-only lookup by name and what the apps
did with a vendor in a year (`/api/vendors/suggest`, `/lookup` and `/{id}/activity`). Nothing here
writes: an app that wants to file something under a vendor does it through its own endpoint (with
`vendor` or `vendor_id`), which matches, creates and vets as its rules say.

`suggest` and `lookup` spend `VENDORS_LOOKUP_USER` (per user), charged once the text is valid: a
`q` too short to search answers `[]` and spends nothing, and a `name` that is empty once cleaned is
`none` without a hit. Over it, a 429 (`Retry-After`). `activity` has no rule of its own.
"""

from decimal import Decimal

from ninja.errors import HttpError

from apps.accounts.services.timezones import user_today
from apps.core import ratelimit

from .. import registry, services
from ..models import MAX_VENDOR_NAME_LENGTH, VendorAlias
from ..schemas import VendorsActivitySchema, VendorsLookupSchema, VendorsRefSchema
from .common import mapped_errors, owned_vendor
from .router import router

#: The rate limit rule of `suggest` and `lookup` (`settings.RATELIMIT_RULES`).
LOOKUP_RULE = 'VENDORS_LOOKUP_USER'
#: How many vendors `GET /suggest` offers, and the shortest `q` it answers for.
SUGGEST_LIMIT = 10
MIN_QUERY_LENGTH = 2
#: The years `GET /{id}/activity` accepts: from here to next year.
FIRST_YEAR = 2000


def _ref(vendor) -> dict:
    return {'id': vendor.pk, 'name': vendor.name, 'vetted': vendor.vetted}


@router.get('/suggest', response=list[VendorsRefSchema])
def suggest_vendors(request, q: str = ''):
    """The vendor field's suggestions: your vendors whose name or one of whose other names
    contains `q`, vetted ones first, then the ones the apps use most, then by name; at most 10. A
    `q` under 2 characters answers `[]`."""
    term = services.clean_name(q)[:MAX_VENDOR_NAME_LENGTH]
    if len(term) < MIN_QUERY_LENGTH:
        return []
    ratelimit.enforce(ratelimit.hit_user(request.auth, LOOKUP_RULE))
    popular = any(use.annotate is not None for use in registry.uses())
    found = services.suggest_vendors(
        request.auth,
        term,
        SUGGEST_LIMIT,
        annotate=registry.annotate_usage,
        popularity='usage_total' if popular else None,
    )
    return [_ref(vendor) for vendor in found]


def _match_kind(vendor, name: str) -> str:
    """How `vendor` matched `name`: by its own name (`exact`), by the same normalized key (`alias`)
    or only by a close spelling (`near`)."""
    cleaned = services.clean_name(name)[:MAX_VENDOR_NAME_LENGTH]
    if vendor.name.casefold() == cleaned.casefold():
        return 'exact'
    key = services.normalize_key(cleaned)
    if VendorAlias.objects.filter(vendor=vendor, key=key).exists():
        return 'alias'
    return 'near'


@router.get('/lookup', response=VendorsLookupSchema)
def lookup_vendor(request, name: str):
    """The vendor a name would be filed under, **without creating or changing anything**: the
    decision the apps make when they read a name (a vetted vendor by name or alias, then a close
    spelling of a vetted vendor's name, then an unvetted one by name or alias). `vendor` is `null`
    and `match` `none` when nothing matches or the name is empty. For a client that wants to offer
    a vendor before it files something under it."""
    if services.clean_name(name):
        ratelimit.enforce(ratelimit.hit_user(request.auth, LOOKUP_RULE))
    found = services.lookup_vendor(request.auth, name)
    if found is None:
        return {'vendor': None, 'match': 'none'}
    return {'vendor': _ref(found), 'match': _match_kind(found, name)}


@router.get('/{int:vendor_id}/activity', response=VendorsActivitySchema)
def vendor_activity(request, vendor_id: int, year: int | None = None):
    """What the apps that report it did with a vendor in a calendar `year` (default: this year
    where you are): how many items they report (Receipts: its processed receipts, by receipt date),
    their totals **per currency** (never added together; items with no currency are the last entry,
    with `currency` `""`) and the latest date. All zeros for a vendor with no activity; a `year`
    before 2000 or after next year is a 400."""
    with mapped_errors():
        vendor = owned_vendor(request.auth, vendor_id)
        this_year = user_today(request.auth).year
        chosen = this_year if year is None else year
        if not FIRST_YEAR <= chosen <= this_year + 1:
            raise HttpError(400, f'year: Choose a year from {FIRST_YEAR} to {this_year + 1}.')
        item = registry.activity_of(request.auth, chosen, [vendor.pk]).get(vendor.pk)
    # Per currency, in name order, the no-currency group last (as Receipts' reports list it).
    totals = sorted((item.totals if item else {}).items(), key=lambda t: (t[0] == '', t[0]))
    return {
        'vendor_id': vendor.pk,
        'year': chosen,
        'count': item.count if item else 0,
        'totals': [
            {'currency': currency, 'amount': f'{Decimal(amount).quantize(Decimal("0.01"))}'}
            for currency, amount in totals
        ],
        'last_date': item.last_date if item else None,
    }
