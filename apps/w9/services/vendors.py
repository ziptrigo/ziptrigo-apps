"""What `apps.vendors` asks of W-9 Tracker, and what W-9 Tracker shows on the shared vendor pages:
`VENDOR_USE`, the `apps.vendors.registry.VendorUse` registered from `W9Config.ready()`.

**What references a vendor** (and so blocks deleting it): a `W9Form` of any state (live, in the
Trash, an unfinished upload), a `W9Decision` and an **open** `W9Request` (not revoked, fulfilled or
expired: the link still works and its page names the vendor). An ended request is **not** a use:
`W9Request.vendor` is `SET_NULL`, so deleting the vendor leaves it with its `vendor_name` (a
fulfilled one points at its W-9, which keeps its own, `RESTRICT`, link to the vendor). The address
remembered for a vendor (`W9VendorEmail`) is a convenience, **not a use**: it is not counted and
goes with the vendor. `count` / `exists` are those guards; `annotate`
(`w9_count`) is the number the user sees: finished uploads that are not in the Trash.

**Wording**: what a vendor has is "W-9 records" (a W-9 or a 1099 decision, either one blocks a
delete), so the refusals read "still has W-9 records" even for a vendor with only a decision.

**"W-9 not needed"** (`W9NotNeeded`, issue #381) is a preference, not a use: it is neither counted nor
blocks a delete, and goes with the vendor. A merge keeps the kept vendor's flag, else takes one of the
merged vendors'.

**Merge** (`reassign_w9`): the requests and then the W-9s of the merged vendors move to the one kept
(that order is the lock order of `vendor_requests`: request, then W-9 rows; two vendors that each
have an open request leave the kept one with both, which is allowed), and so does a remembered
address when the kept vendor has none. A decision for the
same tax year on both: the kept vendor's stays unless it says nothing ("not decided", a note
aside) and the other one does, in which case the decided one is taken; the rest are dropped. The
note of the row that is dropped is joined to the winner's (`join_notes`), never lost.

**On the pages**: the "W-9" column of the list (`vendor_column`), the card on a vendor's page
(`vendor_section`: the current W-9, the decisions by year, earlier W-9s) and the "No W-9" tab.
"""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from django.db.models import Count, F, IntegerField, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.vendors import registry
from apps.vendors.registry import VendorColumn, VendorSection, VendorTab

from ..models import (
    MAX_DECISION_NOTE_LENGTH,
    Decision,
    Vendor,
    W9Decision,
    W9Form,
    W9NotNeeded,
    W9Request,
    W9Status,
    W9VendorEmail,
)
from .decisions import current_tax_year, decision_years, decisions_for
from .listing import live_forms, without_live_form
from .not_needed import is_not_needed, not_needed_ids, with_not_needed, without_not_needed
from .vendor_requests import open_filter, open_request_for_vendor


def count_by_vendor(user_id: UUID, vendor_ids: Sequence[int]) -> dict[int, int]:
    """How many rows reference each vendor (`VendorUse.count`, a guard): W-9s of any state, 1099
    decisions and **open** W-9 requests, since each of them blocks deleting the vendor."""
    found: dict[int, int] = {}
    now = timezone.now()
    for model, narrow in (
        (W9Form, Q()),
        (W9Decision, Q()),
        (W9Request, open_filter(now)),
    ):
        rows = (
            model.objects.filter(narrow, user_id=user_id, vendor_id__in=vendor_ids)
            .order_by()
            .values('vendor_id')
            .annotate(total=Count('pk'))
        )
        for row in rows:
            found[row['vendor_id']] = found.get(row['vendor_id'], 0) + row['total']
    return found


def exists_for_vendor(user_id: UUID, vendor_id: int) -> bool:
    """Whether any W-9 (any state), decision or open request references the vendor
    (`VendorUse.exists`)."""
    return (
        W9Form.objects.filter(user_id=user_id, vendor_id=vendor_id).exists()
        or W9Decision.objects.filter(user_id=user_id, vendor_id=vendor_id).exists()
        or W9Request.objects.filter(
            open_filter(timezone.now()), user_id=user_id, vendor_id=vendor_id
        ).exists()
    )


def annotate_w9_count(queryset: QuerySet) -> QuerySet:
    """Add `w9_count`, the W-9s the user can see under each vendor (finished uploads not in the
    Trash), as one subquery (`VendorUse.annotate`, the display number)."""
    per_vendor = (
        W9Form.objects.filter(vendor=OuterRef('pk'), uploaded=True, deleted_at__isnull=True)
        .order_by()
        .values('vendor')
        .annotate(total=Count('pk'))
        .values('total')
    )
    return queryset.annotate(
        w9_count=Coalesce(Subquery(per_vendor, output_field=IntegerField()), 0)
    )


def join_notes(winner: str, other: str) -> str:
    """`winner`'s note with `other`'s after it (a blank line between), for the two rows of one tax
    year a merge brings together. Nothing is added when `other` is empty or already in `winner`;
    the result is cut to the note's limit."""
    winner, other = winner.strip(), other.strip()
    if not other or other in winner:
        return winner
    if not winner:
        return other[:MAX_DECISION_NOTE_LENGTH]
    return f'{winner}\n\n{other}'[:MAX_DECISION_NOTE_LENGTH]


def _merge_emails(keep: Vendor, other_ids: list[int]) -> None:
    """The remembered W-9 address: the kept vendor's stays; with none, the most recently updated
    of the merged vendors' moves to it. The others go (they would cascade with their vendor)."""
    rows = list(W9VendorEmail.objects.filter(vendor_id__in=[keep.pk, *other_ids]))
    if not rows:
        return
    kept = next((row for row in rows if row.vendor_id == keep.pk), None)
    others = sorted(
        (row for row in rows if row.vendor_id != keep.pk),
        key=lambda row: row.updated_at,
        reverse=True,
    )
    if kept is None and others:
        winner = others.pop(0)
        W9VendorEmail.objects.filter(pk=winner.pk).update(vendor=keep)
    for row in others:
        row.delete()


def _merge_not_needed(keep: Vendor, other_ids: list[int]) -> None:
    """The "W-9 not needed" flag: the kept vendor's stays; with none, the oldest of the merged
    vendors' moves to it. The others go (they would cascade with their vendor)."""
    rows = list(W9NotNeeded.objects.filter(vendor_id__in=[keep.pk, *other_ids]).order_by('pk'))
    if not rows or any(row.vendor_id == keep.pk for row in rows):
        return
    W9NotNeeded.objects.filter(pk=rows[0].pk).update(vendor=keep)


def reassign_w9(keep: Vendor, others: Sequence[Vendor]) -> list[Any]:
    """Merge (`VendorUse.reassign`): the W-9s of `others` move to `keep`, and so do their decisions
    where `keep` has none for that year (see the module docstring for a clash)."""
    other_ids = [other.pk for other in others]
    now = timezone.now()
    # Requests first, then the W-9 rows: the order a vendor's upload takes (`vendor_requests`: the
    # request row is locked, then the request's W-9 is written). The other way round, a merge
    # would hold a request's in-flight W-9 and wait for the request while the upload holds the
    # request and waits for the W-9: a deadlock on Postgres.
    # Requests follow the vendor (their `vendor_name` keeps the wording they were made with).
    W9Request.objects.filter(vendor_id__in=other_ids).update(vendor=keep)
    _merge_emails(keep, other_ids)
    _merge_not_needed(keep, other_ids)
    W9Form.objects.filter(vendor_id__in=other_ids).update(vendor=keep, updated_at=now)

    kept = {row.tax_year: row for row in W9Decision.objects.filter(vendor=keep)}
    moving = W9Decision.objects.filter(vendor_id__in=other_ids).order_by(
        'tax_year', '-updated_at', 'pk'
    )
    for row in moving:
        existing = kept.get(row.tax_year)
        if existing is None:
            W9Decision.objects.filter(pk=row.pk).update(vendor=keep)
            kept[row.tax_year] = row
        elif existing.decision == Decision.UNDECIDED and row.decision != Decision.UNDECIDED:
            # The decided row wins; the note of the "not decided" one it replaces comes along.
            row.note = join_notes(row.note, existing.note)
            existing.delete()
            W9Decision.objects.filter(pk=row.pk).update(vendor=keep, note=row.note)
            kept[row.tax_year] = row
        else:
            joined = join_notes(existing.note, row.note)
            if joined != existing.note:
                existing.note = joined
                W9Decision.objects.filter(pk=existing.pk).update(note=joined)
            row.delete()
    return []


# -- The pages ---------------------------------------------------------------------------------------


def _current_forms(user: User, vendor_ids: Sequence[int]) -> dict[int, W9Form]:
    """Each vendor's current W-9: the live one signed last (undated last, newest upload first)."""
    forms = (
        live_forms(user)
        .filter(vendor_id__in=list(vendor_ids))
        .order_by(F('signed_on').desc(nulls_last=True), '-created_at', '-pk')
    )
    current: dict[int, W9Form] = {}
    for form in forms:
        if form.vendor_id is not None:
            current.setdefault(form.vendor_id, form)
    return current


def cell_state(form: W9Form | None, *, has_activity: bool, not_needed: bool = False) -> str:
    """What the vendor's "W-9" cell says: `sent`, `to_send`, `needs_review` (a W-9 is on file),
    `not_needed` (none, and the user marked the vendor "W-9 not needed"), `missing` (none, but the
    user buys from it this year) or `none`. A W-9 on file wins over the mark."""
    if form is None:
        if not_needed:
            return 'not_needed'
        return 'missing' if has_activity else 'none'
    if form.sent_at is not None:
        return 'sent'
    return 'to_send' if form.status == W9Status.READY else 'needs_review'


def vendor_column(user: User, vendors: Sequence[Vendor]) -> VendorColumn:
    """The "W-9" column: per vendor, `state` (see `cell_state`) and the W-9's id and sent date, from
    one query for the page's vendors plus the activity of this year when some vendor has no W-9."""
    ids = [vendor.pk for vendor in vendors]
    current = _current_forms(user, ids)
    without = [pk for pk in ids if pk not in current]
    marked = not_needed_ids(user, without) if without else set()
    # A vendor marked "not needed" is never "Missing": its activity is not even asked for.
    asking = [pk for pk in without if pk not in marked]
    active = registry.activity_of(user, current_tax_year(user), asking) if asking else {}
    cells = {}
    for vendor in vendors:
        form = current.get(vendor.pk)
        cells[vendor.pk] = {
            'state': cell_state(
                form, has_activity=vendor.pk in active, not_needed=vendor.pk in marked
            ),
            'form_id': form.pk if form is not None else None,
            'sent_at': form.sent_at if form is not None else None,
        }
    return VendorColumn(
        heading='W-9',
        icon='fas fa-file-signature',
        template='w9/partials/vendor_cell.html',
        cells=cells,
        width='9.5rem',
    )


def vendor_section(user: User, vendor: Vendor) -> VendorSection:
    """The W-9 card of a vendor's page: the current W-9, the 1099 decisions by tax year (this year
    and the four before, each settable) and the earlier W-9s."""
    forms = list(
        live_forms(user)
        .filter(vendor=vendor)
        .order_by(F('signed_on').desc(nulls_last=True), '-created_at', '-pk')
    )
    current = forms[0] if forms else None
    year = current_tax_year(user)
    years = decision_years(year)
    rows = decisions_for(user, [vendor.pk], years)
    decisions = []
    for tax_year in years:
        row = rows.get((vendor.pk, tax_year))
        decisions.append(
            {
                'year': tax_year,
                'decision': row.decision if row is not None else Decision.UNDECIDED,
                'note': row.note if row is not None else '',
            }
        )
    upload_url = f'{reverse("w9:upload")}?vendor={vendor.pk}'
    open_request = open_request_for_vendor(user, vendor)
    return VendorSection(
        template='w9/partials/vendor_section.html',
        context={
            'vendor': vendor,
            'current': current,
            'earlier': forms[1:],
            'decisions': decisions,
            'choices': Decision.choices,
            'this_year': year,
            'not_needed': is_not_needed(user, vendor.pk),
            'upload_url': upload_url,
            # Asking the vendor for a W-9 (the dialog is fetched into the page's `#vendor-modal`).
            'open_request': open_request,
            'request_new_url': f'{reverse("w9:request-new")}?vendor={vendor.pk}',
        },
        link_url=upload_url,
        link_label='Upload a new one' if current is not None else 'Upload a W-9',
    )


def section_context(user: User, vendor: Vendor) -> dict[str, Any]:
    """The context of `vendor_section`'s template, for the view that re-renders the card."""
    return vendor_section(user, vendor).context


def _no_w9(vendors: QuerySet) -> QuerySet:
    return without_not_needed(without_live_form(vendors))


def no_w9_tabs(user: User) -> list[VendorTab]:
    """The tabs of the vendors list: "No W-9" (vendors with no W-9 on file that are not marked
    "W-9 not needed": the ones still to chase) and "W-9 not needed" (the marked ones, where the
    mark can be undone)."""
    return [
        VendorTab(key='no_w9', label='No W-9', narrow=_no_w9),
        VendorTab(key='w9_not_needed', label='W-9 not needed', narrow=with_not_needed),
    ]


VENDOR_USE = registry.VendorUse(
    label='w9',
    noun='W-9 records',
    singular='W-9 record',
    count=count_by_vendor,
    exists=exists_for_vendor,
    annotate=annotate_w9_count,
    reassign=reassign_w9,
    column=vendor_column,
    section=vendor_section,
    tabs=no_w9_tabs,
)
