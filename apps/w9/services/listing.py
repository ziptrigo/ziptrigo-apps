"""The lists on the W-9 Tracker dashboard: the tabs and their counts, the W-9s, and the "Missing
W-9" tab -- vendors the user buys from (this year, in some app) that have no W-9 on file.

"Buys from" is not known here: it is what the apps that use vendors report as activity
(`apps.vendors.registry.activity_of`, Receipts' processed receipts today), so this module never
imports a product."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db.models import Count, Exists, OuterRef, Q, QuerySet
from django.utils import timezone

from apps.accounts.models import User
from apps.vendors import registry
from apps.vendors.registry import Activity

from ..models import Vendor, W9Form, W9Request, W9Status
from .not_needed import without_not_needed

TAB_TO_SEND = 'to_send'
TAB_SENT = 'sent'
TAB_MISSING = 'missing'
TAB_ALL = 'all'
TABS = (
    (TAB_TO_SEND, 'To send'),
    (TAB_SENT, 'Sent'),
    (TAB_MISSING, 'Missing W-9'),
    (TAB_ALL, 'All'),
)
DEFAULT_TAB = TAB_TO_SEND

#: How many years the "Missing W-9" year select offers (this year and the ones before it).
YEAR_CHOICES = 5


def live_forms(user: User) -> QuerySet:
    """The user's W-9s that are on file: finished uploads, not in the Trash."""
    return W9Form.objects.filter(user=user, uploaded=True, deleted_at__isnull=True)


def with_live_form(vendors: QuerySet) -> QuerySet:
    """`vendors` that have a W-9 on file (annotated `has_w9`, then filtered)."""
    on_file = W9Form.objects.filter(vendor=OuterRef('pk'), uploaded=True, deleted_at__isnull=True)
    return vendors.filter(Exists(on_file))


def without_live_form(vendors: QuerySet) -> QuerySet:
    """`vendors` that have no W-9 on file."""
    on_file = W9Form.objects.filter(vendor=OuterRef('pk'), uploaded=True, deleted_at__isnull=True)
    return vendors.exclude(Exists(on_file))


def trashed_forms(user: User) -> QuerySet:
    """The user's W-9s in the Trash (finished uploads), the vendor loaded, last trashed first."""
    return (
        W9Form.objects.filter(user=user, uploaded=True, deleted_at__isnull=False)
        .select_related('vendor')
        .order_by('-deleted_at', '-pk')
    )


def search_forms(queryset: QuerySet, q: str) -> QuerySet:
    """`queryset` narrowed to the W-9s `q` matches: the names on the form, the vendor's name and
    the file's name (no change for an empty `q`)."""
    term = q.strip()
    if term:
        queryset = queryset.filter(
            Q(legal_name__icontains=term)
            | Q(business_name__icontains=term)
            | Q(original_filename__icontains=term)
            | Q(vendor__name__icontains=term)
        )
    return queryset


def filter_forms(user: User, tab: str = TAB_ALL, q: str = '') -> QuerySet:
    """The W-9s of a tab (`to_send`: ready and not sent; `sent`; `all`), newest first, with the
    vendor loaded. `q` matches the names on the form, the vendor's name and the file's name."""
    queryset = live_forms(user).select_related('vendor')
    if tab == TAB_TO_SEND:
        queryset = queryset.filter(status=W9Status.READY, sent_at__isnull=True)
    elif tab == TAB_SENT:
        queryset = queryset.filter(sent_at__isnull=False)
    return search_forms(queryset, q).order_by('-created_at', '-pk')


def form_counts(user: User) -> dict[str, int]:
    """The numbers on the tabs that count W-9s: `to_send`, `sent` and `all`."""
    return live_forms(user).aggregate(
        to_send=Count('pk', filter=Q(status=W9Status.READY, sent_at__isnull=True)),
        sent=Count('pk', filter=Q(sent_at__isnull=False)),
        all=Count('pk'),
    )


@dataclass(slots=True)
class MissingRow:
    """A vendor with activity in a year and no W-9 on file."""

    vendor: Vendor
    activity: Activity
    totals: list[tuple[str, Decimal]] = field(default_factory=list)
    """`activity.totals`, currencies in order, `''` (no currency) last."""
    open_request: W9Request | None = None
    """The vendor's open request for a W-9, if any (the row links to it instead of offering one)."""


def year_choices(current: int) -> list[int]:
    return [current - back for back in range(YEAR_CHOICES)]


def _missing_queryset(user: User, active: dict[int, Activity], *, vetted_only: bool) -> QuerySet:
    # A vendor marked "W-9 not needed" is not missing one.
    vendors = without_not_needed(
        without_live_form(Vendor.objects.filter(user=user, pk__in=list(active)))
    )
    if vetted_only:
        vendors = vendors.filter(vetted_at__isnull=False)
    return vendors


def missing_vendors(user: User, year: int, *, vetted_only: bool = True) -> list[MissingRow]:
    """The vendors with activity in `year` (any app: `registry.activity_of`) and no W-9 on file
    (leaving out the ones marked "W-9 not needed"), by name; `vetted_only` leaves out the ones the user never confirmed (a vendor the pipeline
    created from a receipt). Two queries per app that reports activity plus one for the vendors,
    however many vendors there are. Only the Missing W-9 tab needs the rows: the other tabs ask
    for `missing_count`."""
    active = registry.activity_of(user, year)
    if not active:
        return []
    rows = []
    vendors = list(_missing_queryset(user, active, vetted_only=vetted_only).order_by('name', 'pk'))
    # One query for the user's open requests (at most `MAX_OPEN_REQUESTS`): a vendor that has one
    # shows it instead of a button to make another.
    open_by_vendor: dict[int, W9Request] = {}
    now = timezone.now()
    for found in W9Request.objects.filter(
        user=user, revoked_at__isnull=True, fulfilled_at__isnull=True, expires_at__gt=now
    ).order_by('created_at'):
        if found.vendor_id is not None:
            open_by_vendor[found.vendor_id] = found
    for vendor in vendors:
        item = active[vendor.pk]
        totals = sorted(item.totals.items(), key=lambda pair: (pair[0] == '', pair[0]))
        rows.append(
            MissingRow(
                vendor=vendor,
                activity=item,
                totals=totals,
                open_request=open_by_vendor.get(vendor.pk),
            )
        )
    rows.sort(key=lambda row: (row.vendor.name.casefold(), row.vendor.pk))
    return rows


def missing_count(user: User, year: int, *, vetted_only: bool = True) -> int:
    """How many vendors `missing_vendors` would list, for the tab's number: the apps' activity
    (the heavy part: it aggregates the year) and then one `COUNT`, without loading the vendors,
    ordering them or building their totals."""
    active = registry.activity_of(user, year)
    if not active:
        return 0
    return _missing_queryset(user, active, vetted_only=vetted_only).count()


def activity_for(user: User, year: int, vendor_ids: list[int]) -> dict[int, Activity]:
    """What the apps did with these vendors in `year` (empty for none), in one query per app."""
    if not vendor_ids:
        return {}
    return registry.activity_of(user, year, vendor_ids)


def last_signed(forms: list[W9Form]) -> date | None:
    dates = [f.signed_on for f in forms if f.signed_on]
    return max(dates) if dates else None
