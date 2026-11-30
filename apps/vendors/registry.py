"""The apps that use vendors, and what `apps.vendors` asks of them.

`apps.vendors` owns the vendor list and every rule about it (matching, rename, vet, merge, delete),
but it can't import the apps that *use* a vendor (Receipts today): products may not be imported by
a lower layer. So each such app registers one `VendorUse` from its own `AppConfig.ready()`, the way
products fill `apps.core.products` and `apps.core.scheduler`, and the vendor services call the
hooks where they used to touch `Receipt` directly.

The hooks:

``count(user_id, vendor_ids) -> {vendor id: rows}``
    The **guard**: how many rows of the app reference each vendor, **whatever their state** (Receipts
    counts the ones in the Trash and an unfinished upload too: they all reference the vendor, and the
    database refuses to delete a vendor a row points at). A vendor id missing from the answer, or
    mapped to 0, is not used. Delete is refused while any app counts a row, and an unvetted vendor no
    app uses is dropped (`drop_if_orphan`). `user_id` rather than a user so the orphan check, which
    runs inside a receipt's transaction, costs no extra query.
``exists(user_id, vendor_id) -> bool``
    Optional. The guard for one vendor: whether any row of the app references it, a cheap `.exists()`
    for the single-vendor questions (delete, `drop_if_orphan`). Without it, `count` answers.
``annotate(queryset) -> queryset``
    Optional. The **display** number: adds an integer annotation named ``<label>_count`` to a queryset
    of vendors, in the same query, for the list ("in use"), the vendor field's suggestions, the merge
    dialogs, the admin's "In use" column and its sorting. It counts what the user can see under the
    vendor (Receipts: finished uploads, live or in the Trash), so it can be lower than `count` by
    rows the user can't see yet (an unfinished upload); `usage_of` reads it and asks `count` only for
    an app without it or a vendor that was loaded without it.
``reassign(keep, others) -> list``
    Merge: re-point the app's rows from the vendors `others` to `keep`. Runs inside the merge
    transaction, **after** the vendor rows are locked (`FOR NO KEY UPDATE`, in id order), so an app's
    own row locks always come second. What it returns (a bounded list of ids, say) is handed back
    to the same app's `merged` hook, since the rows can no longer be found by their old vendor.
``renamed(vendor, old_name)``
    Rename: `vendor` is saved with its new name; the app updates whatever it copied of the old one
    (Receipts rewrites `Receipt.vendor`).
``merged(keep, moved)``
    After a merge, once the other vendors are deleted: `moved` is what that app's `reassign`
    returned (Receipts re-checks those receipts for duplicates).

Rename, merge and delete hooks are **not** caught: an exception rolls the whole change back, so the
vendor list and the app's rows can't disagree.

What an app shows on the vendor pages (`/vendors/` and `/vendors/<id>/`) is its own, through three
optional hooks that are **read-only and caught**: a provider that raises is logged
(`logger.exception`) and its column or section says "Not available right now", its tabs are left
out, and the page stays up (like the account page's App actions). The apps are shown in the user's
app order (`apps.core.products.products_for`), a switched-off app included: its data is still there.

``activity(user, year, vendor_ids) -> {vendor id: Activity}``
    Optional. What the app did with each vendor in a calendar `year` (Receipts: the processed receipts
    dated in it): how many, the totals by currency and the latest date, for the vendors that have
    any (`vendor_ids=None` means every vendor of the user that does), in **one query**. It lets an
    app that does not use receipts (W-9 Tracker's "Missing W-9" tab and its "Receipts 2026" column)
    read "what do we do with this vendor?" without importing the app that knows: `activity_of` asks
    every app that has the hook and adds the answers up. Read-only and caught, like `column`: an app
    that raises is logged and counts as having none.

``column(user, vendors) -> VendorColumn | None``
    One column on the list, for the page's `vendors` (at most 50) in **one or two queries in all**,
    never one per row. `VendorColumn` is a heading, an icon, a template rendered once per vendor
    with `cell` (that vendor's entry of `cells`, `{}` when it has none) and `vendor` in its context
    (and no request: it is rendered up to 50 times a page, so a context processor would run for each),
    and whether the column is right-aligned (`numeric`) and how wide it is. A cell whose template
    raises says "Not available right now" for that cell only.
``section(user, vendor) -> VendorSection | None``
    One section on the vendor's page: a template and its context (the shape of
    `apps.core.app_actions.AppActions`), laid out in a card headed with the app's icon and name and,
    when it gives `link_url` and `link_label`, a link on the right of that header.
``tabs(user) -> [VendorTab]``
    Extra tabs on the list after All / To vet / Vetted (W-9 Tracker's "No W-9"). A `VendorTab` is a
    `key` (what `?status=` carries), a label and `narrow`, a function from the user's vendors
    queryset to the ones the tab lists; its count is that queryset's length. A tab whose `narrow`
    raises, or returns a queryset that fails when it is evaluated, is logged and left out.

The vendor field's suggestions are ordered vetted first, then by how many rows the apps have under
each vendor (the sum of every app's `annotate` count), then by name: an app gets its vendors
suggested first by providing `annotate`.

Lock order, which every hook must respect: vendor rows first, then the app's own rows.
"""

import logging
import operator
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import reduce
from typing import Any
from uuid import UUID

from django.db.models import F, QuerySet

from apps.accounts.models import User
from apps.core.products import products_for

from .models import Vendor

logger = logging.getLogger(__name__)


def _no_rows(user_id: UUID, vendor_ids: Sequence[int]) -> dict[int, int]:
    return {}


def _nothing_to_move(keep: Vendor, others: Sequence[Vendor]) -> list[Any]:
    return []


def _ignore_rename(vendor: Vendor, old_name: str) -> None:
    return None


def _ignore_merge(keep: Vendor, moved: list[Any]) -> None:
    return None


@dataclass(frozen=True, slots=True)
class Activity:
    """What the apps did with one vendor in a year (see `VendorUse.activity`)."""

    count: int = 0
    totals: Mapping[str, Decimal] = field(default_factory=dict)
    """The amount per currency (`''` for none); currencies are never added together."""
    last_date: date | None = None

    def plus(self, other: 'Activity') -> 'Activity':
        totals = dict(self.totals)
        for currency, amount in other.totals.items():
            totals[currency] = totals.get(currency, Decimal('0')) + amount
        dates = [d for d in (self.last_date, other.last_date) if d is not None]
        return Activity(self.count + other.count, totals, max(dates) if dates else None)


@dataclass(frozen=True, slots=True)
class VendorColumn:
    """An app's column on the vendors list (see `VendorUse.column`)."""

    heading: str
    template: str
    """Rendered once per vendor, with `cell` and `vendor` (and the page's context) available."""
    cells: Mapping[int, Mapping[str, Any]] = field(default_factory=dict)
    """`{vendor id: what its cell shows}`; a vendor without an entry gets an empty `cell`."""
    icon: str = ''
    """Font Awesome classes shown before the heading."""
    numeric: bool = False
    """Right-aligned, for numbers."""
    width: str = '9rem'
    """The column's width on a wide screen (a CSS length)."""


@dataclass(frozen=True, slots=True)
class VendorSection:
    """An app's section on a vendor's page (see `VendorUse.section`)."""

    template: str
    context: dict[str, Any] = field(default_factory=dict)
    scripts: tuple[str, ...] = ()
    """Static paths of scripts the section needs, written once each as classic scripts."""
    link_url: str = ''
    """A link in the card's header, next to the app's name ("View receipts"); none when empty."""
    link_label: str = ''


@dataclass(frozen=True, slots=True)
class VendorTab:
    """An app's extra tab on the vendors list (see `VendorUse.tabs`)."""

    key: str
    """What `?status=` carries; not one of `all`, `to_vet` or `vetted`."""
    label: str
    narrow: Callable[[QuerySet], QuerySet]
    """Takes the user's vendors, returns the ones the tab lists."""


@dataclass(frozen=True)
class VendorUse:
    """One app's use of vendors (see the module docstring for the hooks)."""

    #: The app's label, which is also the registry key: registering it again replaces the entry.
    label: str
    #: What a row of the app is called, plural and singular, for the messages that refuse a delete
    #: ("ACME still has receipts.") or tell the user to try a merge again.
    noun: str = 'records'
    singular: str = 'record'
    count: Callable[[UUID, Sequence[int]], dict[int, int]] = _no_rows
    exists: Callable[[UUID, int], bool] | None = None
    annotate: Callable[[QuerySet], QuerySet] | None = None
    reassign: Callable[[Vendor, Sequence[Vendor]], list[Any]] = _nothing_to_move
    renamed: Callable[[Vendor, str], None] = _ignore_rename
    merged: Callable[[Vendor, list[Any]], None] = _ignore_merge
    column: Callable[[User, Sequence[Vendor]], VendorColumn | None] | None = None
    section: Callable[[User, Vendor], VendorSection | None] | None = None
    tabs: Callable[[User], Sequence[VendorTab]] | None = None
    activity: Callable[[User, int, Sequence[int] | None], Mapping[int, Activity]] | None = None

    @property
    def count_field(self) -> str:
        """The name of the annotation `annotate` adds."""
        return f'{self.label}_count'

    def has_rows(self, user_id: UUID, vendor_id: int) -> bool:
        """Whether any row of the app uses the vendor (`exists`, else derived from `count`)."""
        if self.exists is not None:
            return self.exists(user_id, vendor_id)
        return bool(self.count(user_id, [vendor_id]).get(vendor_id, 0))


_uses: dict[str, VendorUse] = {}


def register(use: VendorUse) -> None:
    """Register (or replace, by label) an app's use of vendors. Called from `AppConfig.ready()`."""
    _uses[use.label] = use


def unregister(label: str) -> None:
    _uses.pop(label, None)


def uses() -> list[VendorUse]:
    """The registered apps, in registration order."""
    return list(_uses.values())


@contextmanager
def registered(*extra: VendorUse) -> Generator[None]:
    """Register `extra` for the duration of the block and put the registry back as it was (tests)."""
    saved = dict(_uses)
    try:
        for use in extra:
            register(use)
        yield
    finally:
        _uses.clear()
        _uses.update(saved)


def in_use(user_id: UUID, vendor_ids: Sequence[int]) -> dict[int, list[VendorUse]]:
    """For each of `vendor_ids` that some app uses, the apps that do (one `count` call per app)."""
    found: dict[int, list[VendorUse]] = {}
    for use in uses():
        for vendor_id, rows in use.count(user_id, vendor_ids).items():
            if rows:
                found.setdefault(vendor_id, []).append(use)
    return found


def is_in_use(user_id: UUID, vendor_id: int) -> bool:
    """Whether any app uses the vendor; stops at the first that does."""
    return any(use.has_rows(user_id, vendor_id) for use in uses())


def is_deletable(user_id: UUID, vendor_id: int) -> bool:
    """Whether the guard lets the vendor be deleted: no app has a row under it, whatever the row's
    state. **Fails closed**: a guard hook that raises is logged and counts as "in use", so the
    answer is never a promise the delete then breaks. For *telling* a client (the API's
    `deletable`); the delete itself goes through `in_use`."""
    for use in uses():
        try:
            if use.has_rows(user_id, vendor_id):
                return False
        except Exception:
            logger.exception('Vendor guard of %s failed', use.label)
            return False
    return True


# -- What the vendor pages ask of the apps ---------------------------------------------------------


def annotate_usage(queryset: QuerySet) -> QuerySet:
    """Annotate vendors with every app's count (`annotate`) and `usage_total`, their sum: what the
    vendor field's suggestions are ordered by after "vetted first". Without any app's `annotate`
    the queryset is returned as it is (and has no `usage_total`). An `annotate` that raises while
    the queryset is built is logged and that app has no annotation (`usage_of` then asks its
    `count`); one whose SQL fails when the query runs can't be isolated here."""
    fields = []
    for use in uses():
        if use.annotate is not None:
            try:
                queryset = use.annotate(queryset)
            except Exception:
                # A display number: the page stays up without this app's (see `usage_of`).
                logger.exception('Vendor usage annotation of %s failed', use.label)
                continue
            fields.append(F(use.count_field))
    if fields:
        queryset = queryset.annotate(usage_total=reduce(operator.add, fields))
    return queryset


def usage_by_vendor(
    user_id: UUID, vendor_ids: Sequence[int]
) -> dict[int, list[tuple[VendorUse, int]]]:
    """For each of `vendor_ids` that some app uses, `(app, rows)` for each app that does (one
    `count` call per app); the rows are whatever state they are in, trashed ones included."""
    found: dict[int, list[tuple[VendorUse, int]]] = {}
    for use in uses():
        for vendor_id, rows in use.count(user_id, vendor_ids).items():
            if rows:
                found.setdefault(vendor_id, []).append((use, rows))
    return found


def usage_of(user_id: UUID, vendors: Sequence[Vendor]) -> dict[int, list[tuple[VendorUse, int]]]:
    """Like `usage_by_vendor` for these `vendors`, but reading the number each app's `annotate`
    already put on them (`<label>_count`, see `annotate_usage`) instead of counting again: one
    source of truth, no extra query. An app without `annotate`, or a vendor loaded without it, is
    counted with `count` (one call per app for all such vendors: one query for an app that reads
    the database). These are **display** numbers, so a `count` that raises is logged and that app
    is left out of the answer; the guards (`in_use`, `is_deletable`) are not softened like this."""
    found: dict[int, list[tuple[VendorUse, int]]] = {}
    for use in uses():
        missing: list[int] = []
        for vendor in vendors:
            rows = getattr(vendor, use.count_field, None) if use.annotate is not None else None
            if rows is None:
                missing.append(vendor.pk)
            elif rows:
                found.setdefault(vendor.pk, []).append((use, rows))
        if missing:
            try:
                counted = use.count(user_id, missing)
            except Exception:
                logger.exception('Vendor usage count of %s failed', use.label)
                continue
            for vendor_id, rows in counted.items():
                if rows:
                    found.setdefault(vendor_id, []).append((use, rows))
    return found


def usage_text(pairs: Sequence[tuple[VendorUse, int]]) -> str:
    """`[(receipts, 3)]` as "3 receipts", `[(receipts, 3), (forms, 1)]` as "3 receipts and 1
    form"; empty when nothing uses the vendor."""
    parts = [f'{rows} {use.singular if rows == 1 else use.noun}' for use, rows in pairs]
    if len(parts) > 1:
        return f'{", ".join(parts[:-1])} and {parts[-1]}'
    return parts[0] if parts else ''


def merge_usage(
    per_vendor: Sequence[Sequence[tuple[VendorUse, int]]],
) -> list[tuple[VendorUse, int]]:
    """The `usage_by_vendor` entries of several vendors added up per app (the first app first)."""
    totals: dict[str, tuple[VendorUse, int]] = {}
    for pairs in per_vendor:
        for use, rows in pairs:
            previous = totals.get(use.label, (use, 0))[1]
            totals[use.label] = (use, previous + rows)
    return list(totals.values())


def extra_tabs(user: User) -> list[tuple[VendorUse, VendorTab]]:
    """The apps' extra tabs, in the order the apps are shown. A provider that raises is logged and
    contributes none."""
    found: list[tuple[VendorUse, VendorTab]] = []
    for use in ordered_uses(user):
        if use.tabs is None:
            continue
        try:
            found.extend((use, tab) for tab in use.tabs(user))
        except Exception:
            logger.exception('Vendor tabs of %s failed', use.label)
    return found


def ordered_uses(user: User) -> list[VendorUse]:
    """The registered apps in the user's app order (`products_for`: a switched-off app included),
    then any app that isn't a product."""
    by_label = {use.label: use for use in uses()}
    ordered = [by_label.pop(p.label) for p, _visible in products_for(user) if p.label in by_label]
    return [*ordered, *by_label.values()]


def visible_uses(user: User) -> list[VendorUse]:
    """The registered apps whose product is shown to the user (not switched off)."""
    by_label = {use.label: use for use in uses()}
    return [
        by_label[p.label] for p, visible in products_for(user) if visible and p.label in by_label
    ]


def activity_of(
    user: User, year: int, vendor_ids: Sequence[int] | None = None
) -> dict[int, Activity]:
    """What every app that has the `activity` hook did with each vendor in `year`, added up (one
    query per such app). Only vendors with activity are in the answer; `vendor_ids=None` asks for
    all of the user's. An app that raises is logged and counts as having none."""
    found: dict[int, Activity] = {}
    for use in uses():
        if use.activity is None:
            continue
        try:
            answered = use.activity(user, year, vendor_ids)
        except Exception:
            logger.exception('Vendor activity of %s failed', use.label)
            continue
        for vendor_id, item in answered.items():
            if item.count:
                found[vendor_id] = found[vendor_id].plus(item) if vendor_id in found else item
    return found
