"""Receipts' side of vendors. The vendor list itself (the models, matching, aliases, rename, vet,
merge, delete, the lists the pages are built from) lives in `apps.vendors` and is shared with the
other apps that use vendors; this module re-exports it, so every call site and test in Receipts
keeps importing from here, and keeps what only makes sense for a receipt:

* `assign_vendor` / `clear_vendor`: the user (or an edit) moving *one receipt* to a vendor, with
  the teaching described in `apps.vendors.services`; `lock_vendor_for_assignment`, the lock that
  goes with it;
* `link_unlinked_receipts`, which only fills in the link of a receipt that has a vendor text and
  none;
* the receipt statistics the Vendors page shows (`receipt_count`, `trashed_count`,
  `last_receipt_date`), through `list_vendors` / `suggest_vendors` here, which pass them to the
  shared services;
* `VENDOR_USE`, the `apps.vendors.registry.VendorUse` registered from `ReceiptsConfig.ready()`:
  how many receipts use a vendor (trashed ones too), re-pointing them on a merge, rewriting
  `Receipt.vendor` on a rename and re-checking duplicates after a merge.

A rename or a merge rewrites `Receipt.vendor` (the text that search, duplicates, the CSV and the API
read) for the vendor's receipts in one `UPDATE`.
"""

from collections import Counter
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, IntegerField, Max, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.accounts.models import User
from apps.vendors import registry
from apps.vendors.services import (  # noqa: F401 -- re-exported, see `__all__`
    LEGAL_FORMS,
    MIN_NEAR_LENGTH,
    NEAR_RATIO,
    SUGGESTION_LIMIT,
    VENDOR_STATUSES,
    VendorNameTaken,
    check_name,
    clean_name,
    create_with_alias,
    delete_vendor,
    drop_if_orphan,
    ensure_alias,
    find_vendor,
    lock_vendor,
    match_vendor,
    merge_vendors,
    normalize_key,
    point_alias,
    rename_vendor,
    set_vetted,
    teaches_extracted_name,
    vendor_counts,
    vet_vendor,
    with_alias_names,
)
from apps.vendors.services import list_vendors as _list_vendors
from apps.vendors.services import suggest_vendors as _suggest_vendors

from ..models import MAX_VENDOR_NAME_LENGTH, Receipt, Vendor, VendorAliasSource
from .duplicates import refresh_duplicate
from .vendor_pages import vendor_activity, vendor_column, vendor_section

__all__ = [
    'LEGAL_FORMS',
    'LINK_BATCH',
    'MERGE_DUPLICATE_CHECK_LIMIT',
    'MIN_NEAR_LENGTH',
    'NEAR_RATIO',
    'SUGGESTION_LIMIT',
    'VENDOR_STATUSES',
    'VENDOR_USE',
    'VendorNameTaken',
    'assign_vendor',
    'clean_name',
    'clear_vendor',
    'count_receipts',
    'delete_vendor',
    'drop_if_orphan',
    'link_unlinked_receipts',
    'list_vendors',
    'lock_vendor_for_assignment',
    'match_vendor',
    'merge_vendors',
    'normalize_key',
    'rename_vendor',
    'set_vetted',
    'suggest_vendors',
    'teaches_extracted_name',
    'unlinked_receipts',
    'users_with_unlinked_receipts',
    'vendor_counts',
    'with_alias_names',
]

#: How many of the receipts a merge moves are checked again for duplicates (see `merged`), and how
#: many unlinked receipts `link_unlinked_receipts` reads at a time.
MERGE_DUPLICATE_CHECK_LIMIT = 200
LINK_BATCH = 200


# -- Editing a receipt's vendor --------------------------------------------------------------------


def assign_vendor(
    receipt: Receipt, *, vendor: Vendor | None = None, name: str | None = None
) -> Vendor:
    """Move `receipt` to a vendor the user chose: `vendor` (one of theirs) or `name`, which is
    resolved to the user's vendor with that name or key, else a new vendor is created. The chosen
    vendor becomes vetted (the user confirmed it), the receipt's `vendor_ref` and `vendor` are
    written, and the alias for the name the AI read on the receipt (`vendor_extracted`) is pointed
    at it, so the next receipt read that way lands there, unless a vetted vendor is called that
    (`teaches_extracted_name` says which; the receipt moves either way). Receipts already filed are
    not touched. A vendor the receipt leaves that is unvetted and has no receipts left is deleted.

    The caller holds the receipt's row lock (`update_receipt`) and saves nothing more than the
    fields this sets; the receipt's row is already updated here, because the old vendor can only
    go once it no longer references it."""
    if (vendor is None) == (name is None):
        raise ValueError('Pass either vendor or name.')
    with transaction.atomic():
        if vendor is None:
            cleaned = check_name(name or '')
            key = normalize_key(cleaned)
            vendor = find_vendor(
                receipt.user, cleaned, key, VendorAliasSource.USER
            ) or create_with_alias(
                receipt.user, cleaned, key, vetted=True, source=VendorAliasSource.USER
            )
        elif vendor.user_id != receipt.user_id:
            raise ValidationError('Unknown vendor.')
        vet_vendor(vendor)

        old_id = receipt.vendor_ref_id
        now = timezone.now()
        Receipt.objects.filter(pk=receipt.pk).update(
            vendor_ref=vendor, vendor=vendor.name, updated_at=now
        )
        receipt.vendor_ref = vendor
        receipt.vendor = vendor.name

        if receipt.vendor_extracted:
            point_alias(
                vendor,
                normalize_key(receipt.vendor_extracted),
                receipt.vendor_extracted,
                VendorAliasSource.USER,
            )
        if old_id is not None and old_id != vendor.pk:
            drop_if_orphan(old_id)
    return vendor


def lock_vendor_for_assignment(
    receipt: Receipt, *, vendor: Vendor | None = None, name: str | None = None
) -> None:
    """Take the vendor row lock `assign_vendor` is about to need, **before** the caller locks the
    receipt. `assign_vendor` vets the chosen vendor with an `UPDATE` while `update_receipt` holds
    the receipt's lock; a rename or merge of that vendor holds the vendor's lock and then updates
    its receipts, including this one. Taking the two in opposite orders is a deadlock on Postgres
    (one request is aborted with an error). So both take the vendor first (see "Lock order" in
    CLAUDE.md), with the same `FOR NO KEY UPDATE` rename and merge use.

    `vendor` is one of the user's vendors the receipt is being moved to, or `name` is what was typed
    and is resolved the way `assign_vendor` will (a name no vendor has needs no lock: the vendor
    does not exist yet for anyone else to lock). The receipt is read unlocked, to skip the lock for
    a vendor it already has (which `assign_vendor` leaves alone too); a change in between only
    means `assign_vendor` locks in its own order, as before. Call it inside the transaction the
    receipt lock will be taken in, as the lock lasts until that ends."""
    if vendor is None:
        cleaned = clean_name(name)
        if not cleaned or cleaned == receipt.vendor:
            return
        vendor = find_vendor(receipt.user, cleaned, normalize_key(cleaned), VendorAliasSource.USER)
    if vendor is None or vendor.user_id != receipt.user_id or vendor.pk == receipt.vendor_ref_id:
        return
    lock_vendor(vendor.pk)


def clear_vendor(receipt: Receipt) -> None:
    """Take the vendor off `receipt` (the user cleared the field). The vendor it leaves goes if it
    is unvetted and has no receipts left."""
    old_id = receipt.vendor_ref_id
    with transaction.atomic():
        Receipt.objects.filter(pk=receipt.pk).update(
            vendor_ref=None, vendor='', updated_at=timezone.now()
        )
        receipt.vendor_ref = None
        receipt.vendor = ''
        if old_id is not None:
            drop_if_orphan(old_id)


# -- What `apps.vendors` asks of Receipts ----------------------------------------------------------


def count_by_vendor(user_id: UUID, vendor_ids: Sequence[int]) -> dict[int, int]:
    """How many receipts reference each vendor (`VendorUse.count`, a guard): live, in the Trash and
    unfinished uploads alike, since every one of them blocks deleting the vendor. The numbers the
    user sees (`annotate_receipt_count`, the column, the card) leave unfinished uploads out."""
    rows = (
        Receipt.objects.filter(user_id=user_id, vendor_ref_id__in=vendor_ids)
        .order_by()
        .values('vendor_ref_id')
        .annotate(total=Count('pk'))
    )
    return {row['vendor_ref_id']: row['total'] for row in rows}


def exists_for_vendor(user_id: UUID, vendor_id: int) -> bool:
    """Whether any receipt references the vendor, live, trashed or an unfinished upload
    (`VendorUse.exists`, a guard like `count_by_vendor`)."""
    return Receipt.objects.filter(user_id=user_id, vendor_ref_id=vendor_id).exists()


def annotate_receipt_count(queryset: QuerySet) -> QuerySet:
    """Add `receipts_count`, the receipts the user can see (finished uploads, live and trashed)
    under each vendor, as one subquery (`VendorUse.annotate`, the display number)."""
    per_vendor = (
        Receipt.objects.filter(vendor_ref=OuterRef('pk'), uploaded=True)
        .order_by()
        .values('vendor_ref')
        .annotate(total=Count('pk'))
        .values('total')
    )
    return queryset.annotate(
        receipts_count=Coalesce(Subquery(per_vendor, output_field=IntegerField()), 0)
    )


def reassign_receipts(keep: Vendor, others: Sequence[Vendor]) -> list[Any]:
    """Merge (`VendorUse.reassign`): the receipts of `others` move to `keep`, link and text. Returns
    the ids of the live receipts whose text changed, newest first and bounded
    (`MERGE_DUPLICATE_CHECK_LIMIT`), for `merged` to check again for duplicates."""
    other_ids = [other.pk for other in others]
    to_recheck = list(
        Receipt.objects.filter(vendor_ref_id__in=other_ids, uploaded=True, deleted_at__isnull=True)
        .exclude(vendor=keep.name)
        .order_by('-created_at', '-id')
        .values_list('pk', flat=True)[:MERGE_DUPLICATE_CHECK_LIMIT]
    )
    Receipt.objects.filter(vendor_ref_id__in=other_ids).update(
        vendor_ref=keep, vendor=keep.name, updated_at=timezone.now()
    )
    return to_recheck


def rewrite_vendor_text(vendor: Vendor, old_name: str) -> None:
    """Rename (`VendorUse.renamed`): every receipt of `vendor` shows its new name."""
    Receipt.objects.filter(vendor_ref=vendor).exclude(vendor=vendor.name).update(
        vendor=vendor.name, updated_at=timezone.now()
    )


def recheck_duplicates(keep: Vendor, moved: list[Any]) -> None:
    """After a merge (`VendorUse.merged`): the moved live receipts whose text changed are re-checked
    for duplicates (`refresh_duplicate`, which leaves a flag the user dismissed alone), since "ACME"
    and "ACME Industrial Supply" are now one vendor. Newest first, each flag saved before the next
    receipt is checked: a copy flagged as a duplicate of another is not offered that one back, so
    the older receipt of a pair keeps being the original instead of the two flagging each other.
    Bounded by `MERGE_DUPLICATE_CHECK_LIMIT` (applied by `reassign_receipts`): the rest keep their
    flags until they are edited or read again."""
    for receipt in Receipt.objects.filter(pk__in=moved).order_by('-created_at', '-id'):
        if refresh_duplicate(receipt):
            Receipt.objects.filter(pk=receipt.pk).update(
                possible_duplicate_of=receipt.possible_duplicate_of_id
            )


VENDOR_USE = registry.VendorUse(
    label='receipts',
    noun='receipts',
    singular='receipt',
    count=count_by_vendor,
    exists=exists_for_vendor,
    annotate=annotate_receipt_count,
    reassign=reassign_receipts,
    renamed=rewrite_vendor_text,
    merged=recheck_duplicates,
    column=vendor_column,
    section=vendor_section,
    activity=vendor_activity,
)


# -- Receipts with a vendor text and no vendor -------------------------------------------------------


def unlinked_receipts(user_id: UUID | None = None) -> QuerySet:
    """Receipts, live or in the Trash, that have a vendor text but no `vendor_ref`: what a
    container running the previous release processes while the migration has already run.
    `Receipt`'s partial index covers exactly this filter, so it costs nothing once none are
    left."""
    queryset = Receipt.objects.filter(vendor_ref__isnull=True).exclude(vendor='')
    return queryset if user_id is None else queryset.filter(user_id=user_id)


def users_with_unlinked_receipts() -> list[UUID]:
    """The ids of the users who have any `unlinked_receipts`."""
    return list(
        unlinked_receipts().order_by('user_id').values_list('user_id', flat=True).distinct()
    )


def _vendor_called(user_id: UUID, name: str) -> tuple[Vendor, bool]:
    """The user's vendor called `name` (ignoring case), else a new, unvetted one; either gets the
    alias for its name if nobody holds that key. Also says whether it was just created. Losing a
    race to create it uses the winner's."""
    vendor = Vendor.objects.filter(user_id=user_id, name__iexact=name).first()
    created = vendor is None
    if vendor is None:
        try:
            with transaction.atomic():
                vendor = Vendor.objects.create(user_id=user_id, name=name)
        except IntegrityError:
            vendor = Vendor.objects.filter(user_id=user_id, name__iexact=name).first()
            if vendor is None:
                raise
            created = False
    ensure_alias(vendor, normalize_key(name), name, VendorAliasSource.EXTRACTED)
    return vendor, created


def link_unlinked_receipts(user_id: UUID | None = None, *, batch_size: int = LINK_BATCH) -> int:
    """Link each of `unlinked_receipts` (of one user, or everybody's) to the user's vendor called
    what its text says, creating an unvetted one when there is none. Returns how many receipts
    were linked. Idempotent and safe to run concurrently (the update only touches a receipt that is
    still unlinked, and a vendor created at the same moment by another run is shared).

    It never changes a receipt's `vendor` text and never picks a vendor by key or near match:
    those could file the receipt under a differently named vendor, which is a retroactive change
    that only a rename or a merge makes. (A text that is only whitespace can't name a vendor and
    is skipped; it is looked at again every run.) Read in batches of `batch_size`, by id."""
    linked = 0
    last: UUID | None = None
    while True:
        queryset = unlinked_receipts(user_id).order_by('id')
        if last is not None:
            queryset = queryset.filter(id__gt=last)
        rows = list(queryset.values_list('id', 'user_id', 'vendor')[:batch_size])
        if not rows:
            return linked
        last = rows[-1][0]

        groups: dict[tuple[UUID, str], tuple[Counter[str], list[UUID], set[str]]] = {}
        for receipt_id, owner_id, text in rows:
            name = clean_name(text)[:MAX_VENDOR_NAME_LENGTH]
            if name:
                spellings, ids, texts = groups.setdefault(
                    (owner_id, name.casefold()), (Counter(), [], set())
                )
                spellings[name] += 1
                ids.append(receipt_id)
                texts.add(text)
        for (owner_id, _), (spellings, ids, texts) in groups.items():
            # A new vendor is named by the commonest spelling, like the backfill does.
            name = min(spellings, key=lambda spelling: (-spellings[spelling], spelling))
            vendor, created = _vendor_called(owner_id, name)
            # (`update` leaves `updated_at` alone: this is bookkeeping, not an edit.)
            count = Receipt.objects.filter(
                pk__in=ids, vendor_ref__isnull=True, vendor__in=texts
            ).update(vendor_ref=vendor)
            if created and not count:
                drop_if_orphan(vendor.pk)
            linked += count


# -- Listing ---------------------------------------------------------------------------------------


def _with_receipt_stats(queryset: QuerySet) -> QuerySet:
    """Annotate vendors with how many live receipts they have (`receipt_count`), how many are in
    the Trash (`trashed_count`) and the latest `receipt_date` (`last_receipt_date`); unfinished
    uploads are not counted, like everywhere the user sees a number."""
    finished = Q(receipts__uploaded=True)
    return queryset.annotate(
        receipt_count=Count('receipts', filter=finished & Q(receipts__deleted_at__isnull=True)),
        trashed_count=Count('receipts', filter=finished & Q(receipts__deleted_at__isnull=False)),
        last_receipt_date=Max(
            'receipts__receipt_date', filter=finished & Q(receipts__deleted_at__isnull=True)
        ),
    )


def list_vendors(user: User, *, status: str = 'all', q: str = '') -> QuerySet:
    """The user's vendors, by name, each with `receipt_count`, `trashed_count` and
    `last_receipt_date`. `status` is `all`, `to_vet` or `vetted`; `q` matches names and the names
    of aliases (`apps.vendors.services.list_vendors`).

    Raises:
        ValidationError: unknown `status`.
    """
    return _list_vendors(user, status=status, q=q, annotate=_with_receipt_stats)


def suggest_vendors(user: User, q: str = '', limit: int = SUGGESTION_LIMIT) -> list[Vendor]:
    """Up to `limit` of the user's vendors whose name or an alias contains `q` (all of them when
    `q` is empty) for the vendor field's list: vetted ones first, then the one with the most
    receipts."""
    return _suggest_vendors(
        user, q, limit, annotate=_with_receipt_stats, popularity='receipt_count'
    )


def count_receipts(vendor: Vendor) -> int:
    """How many live receipts are filed under `vendor`."""
    return Receipt.objects.filter(vendor_ref=vendor, uploaded=True, deleted_at__isnull=True).count()
