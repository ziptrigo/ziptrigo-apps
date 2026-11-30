"""What Receipts shows on the shared vendor pages (`apps.vendors`, `/vendors/` and
`/vendors/<id>/`): its column on the list (how many receipts, how many in the Trash, the latest
receipt date) and its card on a vendor's page (receipts per year, with the totals by currency).

Both are `VendorUse` hooks (see `apps.vendors.registry`): the column is one query for the page's
vendors, the section a few for one vendor. The totals count what Receipts' reports count: live,
processed receipts only, and currencies are never added together.

**Which receipts a number counts.** A receipt with `uploaded=False` (an upload still in flight) is
invisible everywhere in Receipts, so every number the user *sees* here leaves it out: the column, the
card, the receipt count of the vendor field and the `annotate` hook (live and trashed ones both).
The two *guards* that stop a vendor from being deleted (`count` and `exists`, in `vendors.py`) do
count it: it references the vendor, and the database refuses to delete a vendor a receipt points at.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from urllib.parse import urlencode

from django.db.models import Count, Max, Q, Sum
from django.db.models.functions import ExtractYear
from django.urls import reverse

from apps.accounts.models import User
from apps.vendors.registry import Activity, VendorColumn, VendorSection

from ..models import Receipt, Vendor
from .reports import ReportFilters, money_text, report_receipts


def vendor_column(user: User, vendors: Sequence[Vendor]) -> VendorColumn:
    """The "Receipts" column: per vendor, `count` (live receipts), `trashed` and `last` (the latest
    live `receipt_date`), in one query however many vendors there are."""
    rows = (
        Receipt.objects.filter(
            user=user, uploaded=True, vendor_ref_id__in=[vendor.pk for vendor in vendors]
        )
        .order_by()
        .values('vendor_ref_id')
        .annotate(
            count=Count('pk', filter=Q(deleted_at__isnull=True)),
            trashed=Count('pk', filter=Q(deleted_at__isnull=False)),
            last=Max('receipt_date', filter=Q(deleted_at__isnull=True)),
        )
    )
    cells = {
        row['vendor_ref_id']: {
            'count': row['count'],
            'trashed': row['trashed'],
            'last': row['last'],
        }
        for row in rows
    }
    for vendor in vendors:
        cells.setdefault(vendor.pk, {'count': 0, 'trashed': 0, 'last': None})
    return VendorColumn(
        heading='Receipts',
        icon='fas fa-receipt',
        template='receipts/partials/vendor_cell.html',
        cells=cells,
        numeric=True,
        width='9rem',
    )


def vendor_activity(
    user: User, year: int, vendor_ids: Sequence[int] | None = None
) -> dict[int, Activity]:
    """What other apps read of Receipts' use of each vendor (`VendorUse.activity`, issue #360): per
    vendor with processed receipts dated in the calendar `year`, how many, the totals by currency
    and the latest date, in one query. The definition is the Reports' and the vendor card's (live,
    finished uploads, processed only), so the numbers never disagree."""
    queryset = report_receipts(
        user, ReportFilters(date_from=date(year, 1, 1), date_to=date(year, 12, 31))
    ).filter(vendor_ref__isnull=False)
    if vendor_ids is not None:
        queryset = queryset.filter(vendor_ref_id__in=list(vendor_ids))
    rows = (
        queryset.order_by()
        .values('vendor_ref_id', 'currency')
        .annotate(receipts=Count('pk'), total=Sum('amount'), last=Max('receipt_date'))
    )
    found: dict[int, Activity] = {}
    for row in rows:
        total = (row['total'] or Decimal('0')).quantize(Decimal('0.01'))
        item = Activity(row['receipts'], {row['currency']: total}, row['last'])
        vendor_id = row['vendor_ref_id']
        found[vendor_id] = found[vendor_id].plus(item) if vendor_id in found else item
    return found


def vendor_section(user: User, vendor: Vendor) -> VendorSection:
    """The Receipts card of a vendor's page: receipts per year (and currency) with their totals,
    the latest receipt date and the link to the dashboard filtered to the vendor."""
    queryset = report_receipts(user, ReportFilters()).filter(vendor_ref=vendor)
    aggregated = (
        queryset.order_by()
        .annotate(year=ExtractYear('receipt_date'))
        .values('year', 'currency')
        .annotate(receipts=Count('pk'), priced=Count('amount'), total=Sum('amount'))
    )
    years = [
        {
            'year': item['year'],
            'currency': item['currency'],
            'count': item['receipts'],
            'total': money_text((item['total'] or Decimal('0')).quantize(Decimal('0.01')))
            if item['priced']
            else '',
        }
        for item in aggregated
    ]
    # Newest year first, undated last; a year's currencies alphabetically.
    years.sort(key=lambda row: (row['year'] is None, -int(row['year'] or 0), str(row['currency'])))
    last: date | None = queryset.aggregate(last=Max('receipt_date'))['last']
    everything = Receipt.objects.filter(user=user, vendor_ref=vendor, uploaded=True)
    counts = everything.aggregate(
        live=Count('pk', filter=Q(deleted_at__isnull=True)),
        trashed=Count('pk', filter=Q(deleted_at__isnull=False)),
    )
    return VendorSection(
        template='receipts/partials/vendor_section.html',
        context={
            'vendor': vendor,
            'years': years,
            'last': last,
            'live_count': counts['live'],
            'trashed_count': counts['trashed'],
        },
        link_url=f'{reverse("receipts:dashboard")}?{urlencode({"vendor": vendor.pk, "date_range": "any"})}',
        link_label='View receipts',
    )
