"""The apps that use vendors, and what `apps.vendors` asks of them.

`apps.vendors` owns the vendor list and every rule about it (matching, rename, vet, merge, delete),
but it can't import the apps that *use* a vendor (Receipts today): products may not be imported by
a lower layer. So each such app registers one `VendorUse` from its own `AppConfig.ready()`, the way
products fill `apps.core.products` and `apps.core.scheduler`, and the vendor services call the
hooks where they used to touch `Receipt` directly.

The hooks:

``count(user_id, vendor_ids) -> {vendor id: rows}``
    How many rows of the app use each vendor, **whatever their state** (Receipts counts the ones in
    the Trash too: a trashed receipt still references its vendor). A vendor id missing from the
    answer, or mapped to 0, is not used. Delete is refused while any app counts a row, and an
    unvetted vendor no app uses is dropped (`drop_if_orphan`). `user_id` rather than a user so the
    orphan check, which runs inside a receipt's transaction, costs no extra query.
``exists(user_id, vendor_id) -> bool``
    Optional. Whether any row of the app uses the vendor: a cheap `.exists()` for the single-vendor
    questions (delete, `drop_if_orphan`). Without it, `count` answers.
``annotate(queryset) -> queryset``
    Optional. Adds an integer annotation named ``<label>_count`` (the same number `count` gives) to a
    queryset of vendors, in one query, for the admin's "In use" column and its sorting; an app
    without it is counted one vendor at a time with `count`.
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
vendor list and the app's rows can't disagree. Later hooks (activity, a column and a section on the
vendor pages) are added to this dataclass with defaults, so apps registered before them keep working.

Lock order, which every hook must respect: vendor rows first, then the app's own rows.
"""

from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.db.models import QuerySet

from .models import Vendor


def _no_rows(user_id: UUID, vendor_ids: Sequence[int]) -> dict[int, int]:
    return {}


def _nothing_to_move(keep: Vendor, others: Sequence[Vendor]) -> list[Any]:
    return []


def _ignore_rename(vendor: Vendor, old_name: str) -> None:
    return None


def _ignore_merge(keep: Vendor, moved: list[Any]) -> None:
    return None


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
