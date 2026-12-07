"""Putting the pages of a merged receipt in another order (issue #383 follow-up).

The order is a permutation of the page numbers: `order` lists the **current** page numbers in the
new sequence (`[2, 1, 3]`: the file that was page 2 is now page 1). Page 1 lives on the `Receipt`
row and the others on `ReceiptPage` rows numbered 2.. with no gaps, so the rows keep their place
and **the files move between them**: for each position the row is rewritten with the file (the
keys, name, type, sizes, checksums, the email it came in, its crop and rotation) it now holds, together with what that
file was before the merge (`ReceiptPage.origin` / `Receipt.first_page_origin`) and whose page it
was (`ReceiptPage.source_receipt_id` / `Receipt.first_page_source_id`), so **split** still gives
each page back the receipt it was and `pages.folded_into` still finds the merged receipt from an
old id. Because the numbers never change on a row, the `(receipt, number)` constraint is never
touched and no renumbering step is needed.

A receipt merged before page 1 kept an origin has none for it: when that file leaves the front its
snapshot is taken from the receipt as it is now (the merged details), which is what a split then
gives it. A merged receipt is never `failed`, so that snapshot cannot say whether the file was
readable; `_front_origin` records `unsupported_type` / `too_large` when the file is missing, of a
type the site does not read or over the size limit today. The remaining risk (a file that failed
for an `extraction` reason is not recorded) only means a re-read is offered for it.

Nothing is read again, charged or refunded, no byte moves (`stored_bytes` is unchanged) and the
receipt's own details (vendor, amount, ...) stay as they are. Lock order is the merge's: the
receipt's row, then its pages in primary-key order. A refusal changes nothing.
"""

from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404

from ..models import (
    IN_PROGRESS_STATUSES,
    KEPT_FIELDS,
    FailureReason,
    Receipt,
    ReceiptPage,
    ReceiptsSettings,
)
from .merging import CHANGED_MESSAGE, snapshot

#: The file columns that move together (a receipt and a page name them the same).
_FILE_FIELDS = (
    'original_filename',
    'content_type',
    'file_key',
    'preview_key',
    'size_bytes',
    'preview_size_bytes',
    'sha256',
    'upload_checksum_sha256',
    'inbound_email_id',
    'image_edit',  # a page's crop and rotation belong to its file (issue #385)
    'auto_crop_checked',  # and so does "auto-crop was tried for it" (issue #388)
    *KEPT_FIELDS,  # and a shrunk file's kept original (issue #391)
)


def _front_origin(receipt: Receipt) -> dict:
    """What page 1 was before the merge: the stored origin, else (a receipt merged before it was
    kept) a snapshot of the receipt now, with the file's own unreadability filled in."""
    if receipt.first_page_origin:
        return receipt.first_page_origin
    origin = snapshot(receipt)
    config = ReceiptsSettings.load()
    if not receipt.file_key or receipt.content_type not in config.allowed_types_list():
        origin['failure_reason'] = FailureReason.UNSUPPORTED_TYPE
    elif receipt.size_bytes > config.max_file_bytes:
        origin['failure_reason'] = FailureReason.TOO_LARGE
    return origin


def _clean_order(receipt: Receipt, order: list[Any]) -> list[int]:
    """`order` as page numbers, checked to be each of 1..page_count exactly once."""
    try:
        numbers = [int(value) for value in order]
    except TypeError, ValueError:
        raise ValidationError('Send the page numbers in the order you want them.') from None
    if sorted(numbers) != list(range(1, receipt.page_count + 1)):
        raise ValidationError(
            f'Send every page number from 1 to {receipt.page_count} exactly once.'
        )
    return numbers


def _refuse_state(receipt: Receipt) -> None:
    if receipt.deleted_at is not None:
        raise ValidationError('Restore the receipt before changing its pages.')
    if receipt.status in IN_PROGRESS_STATUSES:
        raise ValidationError('This receipt is being read. Try again in a moment.')
    if receipt.page_count < 2:
        raise ValidationError('This receipt has only one page.')


def check_reorder(receipt: Receipt, order: list[Any]) -> list[int]:
    """Every refusal that needs no lock and no write, so a view can refuse before it does
    anything; returns `order` as page numbers.

    Raises:
        ValidationError: the receipt is in the Trash, being read or has one page, or `order` is
            not each page number once.
    """
    _refuse_state(receipt)
    return _clean_order(receipt, order)


def is_noop(order: list[int]) -> bool:
    return order == sorted(order)


def reorder_pages(receipt: Receipt, order: list[Any]) -> Receipt:
    """Put the pages in the order `order` (current page numbers, new sequence) and return the
    receipt. The identity order changes nothing (not even `updated_at`)."""
    numbers = check_reorder(receipt, order)
    if is_noop(numbers):
        return receipt
    with transaction.atomic():
        locked = (
            Receipt.objects.select_for_update(of=('self',))
            .filter(pk=receipt.pk, user=receipt.user, uploaded=True)
            .first()
        )
        if locked is None:
            raise Http404('Receipt not found')
        _refuse_state(locked)
        numbers = _clean_order(locked, order)  # the page count may have changed (a split)
        rows = list(ReceiptPage.objects.select_for_update().filter(receipt=locked).order_by('pk'))
        by_number = {row.number: row for row in rows}
        if sorted(by_number) != list(range(2, locked.page_count + 1)):
            raise ValidationError(CHANGED_MESSAGE)

        # Each page's file with what travels with it, by current number.
        bundles: dict[int, dict[str, Any]] = {
            1: {
                **{name: getattr(locked, name) for name in _FILE_FIELDS},
                # Only needed when page 1 moves (`_front_origin` may read the settings).
                'origin': _front_origin(locked) if numbers[0] != 1 else {},
                'source': locked.first_page_source_id,
            }
        }
        for number, row in by_number.items():
            bundles[number] = {
                **{name: getattr(row, name) for name in _FILE_FIELDS},
                'origin': row.origin,
                'source': row.source_receipt_id,
            }

        for position, current in enumerate(numbers, start=1):
            bundle = bundles[current]
            if position == current == 1:
                continue  # page 1 stays: its origin stays too, even when it is still empty
            if position == 1:
                for name in _FILE_FIELDS:
                    setattr(locked, name, bundle[name])
                locked.first_page_origin = bundle['origin']
                locked.first_page_source_id = bundle['source']
            else:
                row = by_number[position]
                for name in _FILE_FIELDS:
                    setattr(row, name, bundle[name])
                row.origin = bundle['origin']
                row.source_receipt_id = bundle['source']
                row.save(update_fields=[*_FILE_FIELDS, 'origin', 'source_receipt_id'])
        if numbers[0] == 1:  # page 1 did not change: only the other rows were rewritten
            locked.save(update_fields=['updated_at'])
        else:
            locked.save(
                update_fields=[
                    *_FILE_FIELDS,
                    'first_page_origin',
                    'first_page_source_id',
                    'updated_at',
                ]
            )
    return Receipt.objects.select_related('category', 'vendor_ref').get(pk=receipt.pk)
