"""Possible-duplicate detection: another live (not trashed) receipt of the same user with the same
file contents (`sha256`, of any of its pages: a merged receipt has several files, issue #383), or
with the same vendor, receipt date and amount. Two receipts are from the same vendor when they are
filed under the same `Vendor` (so "ACME" and a receipt read as "ACME Industries, LLC" count), or,
for one without a link, have the same vendor text."""

from django.db import connection
from django.db.models import Q

from ..models import Receipt, ReceiptPage


def _hashes(receipt: Receipt) -> set[str]:
    """The SHA-256 of each file of `receipt` (its own and its other pages')."""
    found = {receipt.sha256}
    if receipt.page_count > 1:
        found.update(ReceiptPage.objects.filter(receipt=receipt).values_list('sha256', flat=True))
    found.discard('')
    return found


def find_duplicate(receipt: Receipt) -> Receipt | None:
    """The oldest other live receipt of `receipt`'s owner that looks like the same document, or
    `None`. A receipt already flagged as a duplicate *of this one* is not offered back, so two
    copies don't flag each other. A file that is page 2 of another receipt counts as that
    receipt's file: re-uploading it is a possible duplicate."""
    others = (
        Receipt.objects.filter(user_id=receipt.user_id, deleted_at__isnull=True)
        .exclude(pk=receipt.pk)
        .exclude(possible_duplicate_of_id=receipt.pk)
        .order_by('created_at', 'id')
    )
    hashes = _hashes(receipt)
    if hashes:
        match = others.filter(Q(sha256__in=hashes) | Q(pages__sha256__in=hashes)).first()
        if match is not None:
            return match
    if receipt.vendor and receipt.amount is not None and receipt.receipt_date:
        same_vendor = Q(vendor__iexact=receipt.vendor)
        if receipt.vendor_ref_id is not None:
            same_vendor |= Q(vendor_ref_id=receipt.vendor_ref_id)
        return others.filter(
            same_vendor, receipt_date=receipt.receipt_date, amount=receipt.amount
        ).first()
    return None


def _can_point_at(match: Receipt) -> bool:
    """Whether the receipt being checked may be flagged as a duplicate of `match` right now.

    Pointing at a row (a foreign key) needs a `FOR KEY SHARE` lock on it, which waits for a merge
    that holds the row (`services.merging.merge_receipts` locks the receipts it folds in and
    deletes them) while that merge waits for the lock of the row that is pointing: a deadlock. So
    on PostgreSQL the same lock is taken here, **without waiting** (`SKIP LOCKED`, and compatible
    with another receipt doing the same): a row a merge holds, or that is gone, is not pointed at
    (the flag is simply left as it was; the next check decides again). Only inside a transaction
    (the lock would end at once outside one); other databases have no row locks to wait on."""
    if connection.vendor != 'postgresql' or not connection.in_atomic_block:
        return True
    table = connection.ops.quote_name(Receipt._meta.db_table)  # ty: ignore[missing-attribute]
    with connection.cursor() as cursor:
        cursor.execute(
            f'SELECT 1 FROM {table} WHERE id = %s FOR KEY SHARE SKIP LOCKED',
            [match.pk],
        )
        return cursor.fetchone() is not None


def refresh_duplicate(receipt: Receipt) -> bool:
    """Re-run detection and set `receipt.possible_duplicate_of` (in memory; the caller saves it,
    including that field). Does nothing once the user dismissed the flag. Returns whether the
    value changed."""
    if receipt.duplicate_dismissed:
        return False
    match = find_duplicate(receipt)
    if match is not None and not _can_point_at(match):
        return False
    new_id = match.pk if match is not None else None
    if new_id == receipt.possible_duplicate_of_id:
        return False
    receipt.possible_duplicate_of = match
    receipt.possible_duplicate_of_id = new_id
    return True
