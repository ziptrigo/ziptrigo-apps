"""Merging receipts into one receipt with several pages, and splitting them again (issue #383).

A receipt that is too long for one photo comes in as two or more files, often in two emails, and
each one becomes a receipt of its own. A **merged receipt** is one `Receipt` with several files, in
order: its own file is page 1 and the others are `ReceiptPage` rows (`models.page`). Merging is
by the user (the dashboard's selection bar and a receipt's "Merge with another receipt...") or by
`services.auto_merge` when the receipts look like parts of one.

**Merging** (`merge_receipts`). The receipts are given in page order. The first is the one that
*survives* (it keeps its id and its file as page 1); every other receipt is folded into it: its own
file becomes the next page, the pages it already had follow, and its row is deleted (the objects
stay where they are: nothing is copied, nothing is billed again, `stored_bytes` does not change).
What the merged receipt reads is **combined**: the details of the `keep` receipt (the first one
unless the user chose another) win, and every field it leaves empty is filled from the next
receipt that has it (the amount brings its currency along; the notes are joined, one after the
other); the fields the user edited stay edited. A merged receipt is never `failed`: it is
`processed` when vendor, amount and date are all set, else `needs_review`. Each page keeps a
snapshot of the receipt it came from (`ReceiptPage.origin`), which is what split restores.

**Reading again.** The user may ask for the merged receipt to be read again by the AI with all the
pages together (`reread=True`): the normal re-run (`actions.rearm`: a new paid attempt, the same
price, `expected_cost` confirmed first), nothing refunded either way. The receipts' details are
combined first, so nothing is lost if the AI reads less than the receipts had.

**Splitting** (`split_receipt`). Pages 2 and up can be taken out; each becomes a receipt of its own
again with the details it had before the merge (its old id when it is still free), and both sides
are marked `merge_blocked`, so the automatic merge never joins them again. The page that stays
keeps the merged details.

**Locks** (see "Lock order" for vendors in CLAUDE.md): the vendors of the receipts first
(`FOR NO KEY UPDATE`, in id order), then the receipts' rows in primary-key order. A change to what
was read before the locks (a receipt trashed, merged elsewhere, moved to another vendor) is
refused with `CHANGED_MESSAGE`, never half-applied: a refusal changes nothing.
"""

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.timesince import timesince

from apps.accounts.models import User
from apps.billing.services import InsufficientCreditsError, get_balance
from apps.vendors.services import lock_vendor

from ..models import (
    IN_PROGRESS_STATUSES,
    KEPT_FIELDS,
    MAX_NOTES_LENGTH,
    MAX_PAGES,
    InboundEmail,
    MergeKind,
    Receipt,
    ReceiptCategory,
    ReceiptPage,
    ReceiptsSettings,
    ReceiptStatus,
    Vendor,
)
from .accounts import is_frozen
from .actions import rearm
from .duplicates import refresh_duplicate
from .errors import AccountFrozenError, MergeCostChangedError
from .filters import ReceiptFilters, filter_receipts
from .merge_rules import NEAR_DAYS, look_related
from .pages import cannot_read_again_message, unreadable_page
from .vendors import drop_if_orphan

#: At most this many receipts in one merge (a merged receipt cannot have more pages anyway).
MAX_MERGE_RECEIPTS = MAX_PAGES

CHANGED_MESSAGE = 'A receipt was changed in another tab. Reload the page and try again.'
PAGE_ONE_MESSAGE = 'Page 1 stays in this receipt: choose pages 2 and up to split off.'

#: The columns of a receipt a snapshot keeps (besides the ones that need converting).
_SNAPSHOT_FIELDS = (
    'source',
    'vendor',
    'vendor_extracted',
    'amount',
    'currency',
    'receipt_date',
    'document_type',
    'document_number',
    'payment_method',
    'notes',
    'status',
    'failure_reason',
    'ai_result',
    'ai_confidence',
    'processed_at',
    'created_at',
    'user_edited_fields',
    'duplicate_dismissed',
)


def _label(receipt: Receipt) -> str:
    return receipt.vendor or receipt.original_filename or 'A receipt'


# -- Snapshots ----------------------------------------------------------------------------------


def _json_default(value: Any) -> str:
    """Dates and times with all their digits (`DjangoJSONEncoder` cuts microseconds), decimals and
    ids as text."""
    return value.isoformat() if isinstance(value, date | datetime) else str(value)


def snapshot(receipt: Receipt) -> dict:
    """What `receipt` looks like, as JSON-safe data (kept on the page it becomes)."""
    data: dict[str, Any] = {name: getattr(receipt, name) for name in _SNAPSHOT_FIELDS}
    data['id'] = receipt.pk
    data['vendor_ref_id'] = receipt.vendor_ref_id
    data['category_id'] = receipt.category_id
    data['inbound_email_id'] = receipt.inbound_email_id
    return json.loads(json.dumps(data, default=_json_default))


def _parse_datetime(value: Any) -> datetime | None:
    parsed = parse_datetime(value) if isinstance(value, str) else None
    return parsed if parsed is None or timezone.is_aware(parsed) else timezone.make_aware(parsed)


def _origin_fields(user: User, origin: dict) -> dict[str, Any]:
    """The `Receipt` columns a snapshot restores, checked against what still exists: a vendor,
    category or email that is gone is left empty (the hourly vendor linking finds the vendor again
    by its name)."""
    amount = origin.get('amount')
    receipt_date = origin.get('receipt_date')
    vendor = Vendor.objects.filter(pk=origin.get('vendor_ref_id'), user=user).first()
    category = ReceiptCategory.objects.filter(pk=origin.get('category_id'), user=user).first()
    email = InboundEmail.objects.filter(pk=origin.get('inbound_email_id'), user=user).first()
    status = origin.get('status')
    if status not in (ReceiptStatus.PROCESSED, ReceiptStatus.NEEDS_REVIEW, ReceiptStatus.FAILED):
        status = ReceiptStatus.NEEDS_REVIEW
    return {
        'source': origin.get('source') or 'upload',
        # `Receipt.vendor` always equals its vendor's name: the vendor may have been renamed since
        # the snapshot, and the snapshot's text is only what a vendor that is gone leaves.
        'vendor': vendor.name if vendor is not None else origin.get('vendor') or '',
        'vendor_ref': vendor,
        'vendor_extracted': origin.get('vendor_extracted') or '',
        'amount': Decimal(amount) if amount not in (None, '') else None,
        'currency': origin.get('currency') or '',
        'receipt_date': date.fromisoformat(receipt_date) if receipt_date else None,
        'document_type': origin.get('document_type') or '',
        'document_number': origin.get('document_number') or '',
        'payment_method': origin.get('payment_method') or '',
        'category': category,
        'notes': origin.get('notes') or '',
        'status': status,
        'failure_reason': origin.get('failure_reason') or '',
        'ai_result': origin.get('ai_result'),
        'ai_confidence': origin.get('ai_confidence'),
        'processed_at': _parse_datetime(origin.get('processed_at')),
        'user_edited_fields': list(origin.get('user_edited_fields') or []),
        'inbound_email': email,
    }


# -- Combining the details ----------------------------------------------------------------------


def _joined_notes(receipts: list[Receipt]) -> str:
    parts: list[str] = []
    for receipt in receipts:
        text = receipt.notes.strip()
        if text and text not in parts:
            parts.append(text)
    notes = '\n\n'.join(parts)
    if len(notes) > MAX_NOTES_LENGTH:
        raise ValidationError(
            f'The notes of these receipts are too long to combine (over {MAX_NOTES_LENGTH} '
            'characters). Shorten them first.'
        )
    return notes


def combine(receipts: list[Receipt]) -> dict[str, Any]:
    """The details of the merged receipt, from `receipts` in order of precedence (the one whose
    details win first): each field is the first non-empty one. The vendor is taken as a whole (its
    link and the name the AI read with it), and the amount brings its currency. Returns the
    values to set (it changes nothing)."""
    values: dict[str, Any] = {}
    for receipt in receipts:
        if receipt.vendor_ref_id is not None or receipt.vendor.strip():
            values.update(
                vendor=receipt.vendor,
                vendor_ref=receipt.vendor_ref,
                vendor_extracted=receipt.vendor_extracted,
            )
            break
    with_amount = next((r for r in receipts if r.amount is not None), None)
    if with_amount is not None:
        values.update(amount=with_amount.amount, currency=with_amount.currency)
    else:
        currency = next((r.currency for r in receipts if r.currency), '')
        if currency:
            values['currency'] = currency
    for name in ('receipt_date', 'document_type', 'document_number', 'payment_method'):
        found = next((getattr(r, name) for r in receipts if getattr(r, name)), None)
        if found:
            values[name] = found
    category = next((r.category for r in receipts if r.category_id is not None), None)
    if category is not None:
        values['category'] = category
    values['notes'] = _joined_notes(receipts)
    edited: list[str] = []
    for receipt in receipts:
        for name in receipt.user_edited_fields or []:
            if name not in edited:
                edited.append(name)
    values['user_edited_fields'] = edited
    return values


@dataclass(frozen=True, slots=True)
class MergePreview:
    """What a merge would read, for the dialog: the `values` `combine` gives, and for each of
    `vendor`, `receipt_date`, `amount`, `category` the page position (1-based, in the order
    given) of the receipt it comes from (`None` when no receipt has it)."""

    keep: Receipt
    keep_position: int
    values: dict[str, Any]
    sources: dict[str, int | None]
    notes_from: int
    """How many of the receipts have notes (they are joined when more than one)."""


def preview(receipts: list[Receipt], keep_id: object) -> MergePreview:
    """What merging `receipts` (in page order, `keep_id` winning) would give. Changes nothing.

    Raises:
        ValidationError: the notes are too long to combine."""
    keep = next((r for r in receipts if str(r.pk) == str(keep_id)), receipts[0])
    precedence = [keep, *(r for r in receipts if r is not keep)]
    values = combine(precedence)
    position = {r.pk: number for number, r in enumerate(receipts, start=1)}

    def source(has: Callable[[Receipt], bool]) -> int | None:
        found = next((r for r in precedence if has(r)), None)
        return None if found is None else position[found.pk]

    return MergePreview(
        keep=keep,
        keep_position=position[keep.pk],
        values=values,
        sources={
            'vendor': source(lambda r: r.vendor_ref_id is not None or bool(r.vendor.strip())),
            'receipt_date': source(lambda r: r.receipt_date is not None),
            'amount': source(lambda r: r.amount is not None),
            'category': source(lambda r: r.category_id is not None),
        },
        notes_from=sum(1 for r in receipts if r.notes.strip()),
    )


# -- Merging ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MergePlan:
    """What `check_merge` found: the receipts in page order, which one's details win, whether the
    merged receipt is read again and what that costs."""

    ids: list[UUID]
    keep_id: UUID
    reread: bool
    cost: int
    vendor_ids: list[int]


def _as_uuid(value: object) -> UUID:
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except ValueError:
        raise Http404('Receipt not found') from None


def _refuse_state(receipts: list[Receipt]) -> None:
    """The refusals that depend on the receipts' state (also decided again under the locks)."""
    for receipt in receipts:
        if receipt.deleted_at is not None:
            raise ValidationError(
                f'{_label(receipt)} is in the Trash. Restore it before merging it.'
            )
        if receipt.status in IN_PROGRESS_STATUSES:
            raise ValidationError(f'{_label(receipt)} is still being read. Try again in a moment.')
    if sum(receipt.page_count for receipt in receipts) > MAX_PAGES:
        raise ValidationError(f'A receipt can have at most {MAX_PAGES} pages.')


def check_merge(
    user: User,
    ids: list[Any],
    *,
    keep_id: object = None,
    reread: bool = False,
    expected_cost: int | None = None,
) -> MergePlan:
    """Every refusal of a merge that needs no lock and no write, so a view can refuse before it
    spends a rate-limit hit. `ids` are in page order (a repeated id counts once).

    Raises:
        Http404: an id is not one of the user's receipts (or never finished uploading).
        ValidationError: fewer than two receipts, more than `MAX_PAGES` pages, one in the Trash or
            still being read, `keep` not one of them, or a file that cannot be read again.
        AccountFrozenError: a re-read was asked for while storage is paused.
        MergeCostChangedError: the cost of the re-read is not `expected_cost` (`None` accepts any).
        InsufficientCreditsError: the balance cannot pay for the re-read.
    """
    ordered = list(dict.fromkeys(_as_uuid(value) for value in ids))
    if len(ordered) < 2:
        raise ValidationError('Choose at least two receipts to merge.')
    if len(ordered) > MAX_MERGE_RECEIPTS:
        raise ValidationError(f'You can merge at most {MAX_MERGE_RECEIPTS} receipts at a time.')
    found = {
        receipt.pk: receipt
        for receipt in Receipt.objects.filter(pk__in=ordered, user=user, uploaded=True)
    }
    if len(found) != len(ordered):
        raise Http404('Receipt not found')
    receipts = [found[pk] for pk in ordered]
    _refuse_state(receipts)

    keep = _as_uuid(keep_id) if keep_id not in (None, '') else ordered[0]
    if keep not in found:
        raise ValidationError('Choose which of these receipts keeps its details.')

    cost = 0
    if reread:
        if is_frozen(user):
            raise AccountFrozenError()
        position = 0  # the page the next receipt's first file will have in the merged receipt
        for receipt in receipts:
            unreadable = unreadable_page(receipt, offset=position)
            if unreadable is not None:
                raise ValidationError(cannot_read_again_message(unreadable))
            position += receipt.page_count
        cost = ReceiptsSettings.load().price_per_file
    if expected_cost is not None and expected_cost != cost:
        raise MergeCostChangedError(cost)
    if cost and get_balance(user) < cost:
        raise InsufficientCreditsError('Insufficient credits')
    vendor_ids = sorted({r.vendor_ref_id for r in receipts if r.vendor_ref_id is not None})
    return MergePlan(ordered, keep, reread, cost, vendor_ids)


def merge_receipts(
    user: User,
    ids: list[Any],
    *,
    keep_id: object = None,
    reread: bool = False,
    expected_cost: int | None = None,
    kind: str = MergeKind.MANUAL,
    guard: Callable[[list[Receipt]], bool] | None = None,
    plan: MergePlan | None = None,
) -> Receipt:
    """Merge the receipts `ids` (in page order) into the first one and return it.

    `guard`, for the automatic merge, is asked again with the receipts as they are **under their
    locks** and refuses (a `ValidationError`, nothing changed) when it says no: the rule was judged
    on a read that can be stale. `plan` is what `check_merge` returned, to not read twice; it is
    re-checked, not trusted. See the module docstring for what is combined and the lock order.
    """
    plan = plan or check_merge(
        user, ids, keep_id=keep_id, reread=reread, expected_cost=expected_cost
    )
    now = timezone.now()
    with transaction.atomic():
        for vendor_id in plan.vendor_ids:  # the vendors first: see "Lock order"
            lock_vendor(vendor_id)
        # Deleting the folded rows un-flags every receipt that points at one as a possible
        # duplicate (`SET_NULL`), which would lock those rows in no particular order, while a
        # receipt settling at the same moment holds its own lock and wants to point at a folded
        # one: so the pointing rows are locked here, in the same primary-key order as the
        # receipts, and un-flagged before anything is deleted (see "Lock order" in CLAUDE.md).
        pointing = set(
            Receipt.objects.filter(possible_duplicate_of_id__in=plan.ids[1:], user=user)
            .exclude(pk__in=plan.ids)
            .values_list('pk', flat=True)
        )
        rows = {
            receipt.pk: receipt
            for receipt in Receipt.objects.select_for_update(of=('self',))
            .select_related('user', 'category', 'vendor_ref', 'inbound_email')
            .filter(Q(pk__in=plan.ids, uploaded=True) | Q(pk__in=pointing), user=user)
            .order_by('pk')
        }
        locked = {pk: rows[pk] for pk in plan.ids if pk in rows}
        if len(locked) != len(plan.ids):
            raise ValidationError(CHANGED_MESSAGE)
        pointing = {pk for pk in rows if pk not in locked}
        ordered = [locked[pk] for pk in plan.ids]
        _refuse_state(ordered)
        if any(
            r.vendor_ref_id is not None and r.vendor_ref_id not in plan.vendor_ids for r in ordered
        ):
            raise ValidationError(CHANGED_MESSAGE)  # filed under another vendor meanwhile
        if guard is not None and not guard(ordered):
            raise ValidationError(CHANGED_MESSAGE)

        survivor, absorbed = ordered[0], ordered[1:]
        if not survivor.first_page_origin:
            # What page 1 was before this merge, kept with its file so that putting the pages in
            # another order (`services.page_order`) and splitting still restore it.
            survivor.first_page_origin = snapshot(survivor)
        keep = locked[plan.keep_id]
        precedence = [keep, *(r for r in ordered if r is not keep)]
        values = combine(precedence)

        number = survivor.page_count
        last_page_at = survivor.last_page_at
        for receipt in absorbed:
            number += 1
            ReceiptPage.objects.create(
                receipt=survivor,
                number=number,
                original_filename=receipt.original_filename,
                content_type=receipt.content_type,
                file_key=receipt.file_key,
                preview_key=receipt.preview_key,
                size_bytes=receipt.size_bytes,
                preview_size_bytes=receipt.preview_size_bytes,
                sha256=receipt.sha256,
                upload_checksum_sha256=receipt.upload_checksum_sha256,
                # A receipt that was merged (and maybe reordered) keeps what its page 1 was and
                # whose it was; its own file, if it is not in front, is one of its pages below.
                origin=receipt.first_page_origin or snapshot(receipt),
                image_edit=receipt.image_edit,  # the edit belongs to the file (issue #385)
                auto_crop_checked=receipt.auto_crop_checked,  # and so does "tried" (issue #388)
                **{name: getattr(receipt, name) for name in KEPT_FIELDS},  # issue #391
                inbound_email_id=receipt.inbound_email_id,
                source_receipt_id=receipt.first_page_source_id or receipt.pk,
            )
            for page in ReceiptPage.objects.filter(receipt=receipt).order_by('number'):
                number += 1
                # A page with no source is the receipt's own file (moved off the front by
                # reordering); the receipt is deleted below, so its id is kept on the page and
                # `folded_into` finds the survivor from the old id.
                ReceiptPage.objects.filter(pk=page.pk).update(
                    receipt=survivor,
                    number=number,
                    source_receipt_id=page.source_receipt_id or receipt.pk,
                )
            arrived = max((t for t in (receipt.last_page_at, receipt.created_at) if t is not None))
            last_page_at = arrived if last_page_at is None else max(last_page_at, arrived)

        for name, value in values.items():
            setattr(survivor, name, value)
        survivor.failure_reason = ''
        if survivor.missing_required_fields:
            survivor.status = ReceiptStatus.NEEDS_REVIEW
            survivor.processed_at = None
        else:
            survivor.status = ReceiptStatus.PROCESSED
            survivor.processed_at = survivor.processed_at or now
        survivor.page_count = number
        survivor.merge_kind = kind
        survivor.merged_at = now
        survivor.merge_seen_at = now if kind == MergeKind.MANUAL else None
        survivor.last_page_at = last_page_at
        survivor.save(
            update_fields=[
                *values.keys(),
                'first_page_origin',
                'failure_reason',
                'status',
                'processed_at',
                'page_count',
                'merge_kind',
                'merged_at',
                'merge_seen_at',
                'last_page_at',
                'updated_at',
            ]
        )

        # The other rows are folded in: deleting them un-flags whatever pointed at them as a
        # possible duplicate (`SET_NULL`); the survivor is checked again afterwards.
        left_vendor_ids = {r.vendor_ref_id for r in absorbed} - {survivor.vendor_ref_id, None}
        absorbed_ids = [r.pk for r in absorbed]
        Receipt.objects.filter(pk__in=pointing).update(possible_duplicate_of=None)
        if survivor.possible_duplicate_of_id in absorbed_ids:
            survivor.possible_duplicate_of = None  # the delete clears it in the database too
        Receipt.objects.filter(pk__in=absorbed_ids).delete()
        if refresh_duplicate(survivor):
            survivor.save(update_fields=['possible_duplicate_of', 'updated_at'])
        for vendor_id in sorted(left_vendor_ids):
            drop_if_orphan(vendor_id)
        if plan.reread:
            rearm(survivor)
    return Receipt.objects.select_related('category', 'vendor_ref').get(pk=survivor.pk)


# -- Splitting ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SplitResult:
    receipt: Receipt
    """The receipt that kept page 1 (and the pages not taken out)."""
    created: list[Receipt]
    """The receipts the pages became, in page order."""


def _page_numbers(receipt: Receipt, numbers: list[Any]) -> list[int]:
    try:
        chosen = sorted({int(number) for number in numbers})
    except TypeError, ValueError:
        raise ValidationError('Choose the pages to split off.') from None
    if not chosen:
        raise ValidationError('Choose at least one page to split off.')
    if 1 in chosen:
        raise ValidationError(PAGE_ONE_MESSAGE)
    if receipt.page_count < 2 or any(n < 2 or n > receipt.page_count for n in chosen):
        raise ValidationError('This receipt has no such page.')
    return chosen


def _refuse_split_state(receipt: Receipt) -> None:
    if receipt.deleted_at is not None:
        raise ValidationError('Restore the receipt before splitting it.')
    if receipt.status in IN_PROGRESS_STATUSES:
        raise ValidationError('This receipt is being read. Try again in a moment.')


def check_split(receipt: Receipt, numbers: list[Any]) -> list[int]:
    """The refusals of a split that need no lock and no write; returns the page numbers (sorted).

    Raises:
        ValidationError: nothing chosen, page 1 chosen, a page the receipt has not, a receipt in
            the Trash or being read.
    """
    _refuse_split_state(receipt)
    return _page_numbers(receipt, numbers)


def split_receipt(receipt: Receipt, numbers: list[Any]) -> SplitResult:
    """Take the pages `numbers` (2 and up) out of `receipt`: each becomes a receipt of its own
    with the details it had before the merge. The pages that stay are numbered again without gaps;
    when none is left the receipt is not merged any more. Both sides are marked `merge_blocked`."""
    chosen = check_split(receipt, numbers)
    user = receipt.user
    origin_vendor_ids: set[int] = set()
    for origin in ReceiptPage.objects.filter(receipt=receipt, number__in=chosen).values_list(
        'origin', flat=True
    ):
        vendor_id = (origin or {}).get('vendor_ref_id')
        if vendor_id is not None:
            origin_vendor_ids.add(vendor_id)
    now = timezone.now()
    with transaction.atomic():
        for vendor_id in sorted(origin_vendor_ids):
            lock_vendor(vendor_id)
        locked = (
            Receipt.objects.select_for_update(of=('self',))
            .select_related('user')
            .filter(pk=receipt.pk, uploaded=True)
            .first()
        )
        if locked is None:
            raise Http404('Receipt not found')
        _refuse_split_state(locked)
        chosen = _page_numbers(locked, numbers)
        pages = list(ReceiptPage.objects.filter(receipt=locked).order_by('number'))
        taken = [page for page in pages if page.number in chosen]
        if len(taken) != len(chosen):
            raise ValidationError(CHANGED_MESSAGE)

        created: list[Receipt] = []
        for page in taken:
            created.append(_receipt_from_page(user, page))
        ReceiptPage.objects.filter(pk__in=[page.pk for page in taken]).delete()
        remaining = [page for page in pages if page.number not in chosen]
        for new_number, page in enumerate(remaining, start=2):
            if page.number != new_number:
                ReceiptPage.objects.filter(pk=page.pk).update(number=new_number)

        locked.page_count = 1 + len(remaining)
        locked.merge_blocked = True
        update_fields = ['page_count', 'merge_blocked', 'updated_at']
        if not remaining:
            locked.merge_kind = MergeKind.NONE
            locked.merged_at = None
            locked.merge_seen_at = None
            locked.last_page_at = None
            update_fields += ['merge_kind', 'merged_at', 'merge_seen_at', 'last_page_at']
            if locked.first_page_source_id is None:
                # Page 1 is the receipt's own file: the next merge takes a new snapshot. A foreign
                # file in front keeps its origin and source (they still describe it).
                locked.first_page_origin = {}
                update_fields.append('first_page_origin')
        else:
            locked.merge_seen_at = locked.merge_seen_at or now
            update_fields.append('merge_seen_at')
        locked.save(update_fields=update_fields)
    return SplitResult(
        receipt=Receipt.objects.select_related('category', 'vendor_ref').get(pk=receipt.pk),
        created=created,
    )


def _receipt_from_page(user: User, page: ReceiptPage) -> Receipt:
    """A receipt of its own from a page, with what its source receipt looked like: the old id when
    no receipt has it any more, the old creation date, and the flags that keep it from being
    merged or flagged as a duplicate again by itself."""
    origin = page.origin or {}
    wanted = origin.get('id')
    try:
        receipt_id = UUID(str(wanted)) if wanted else uuid.uuid4()
    except ValueError:
        receipt_id = uuid.uuid4()
    if Receipt.objects.filter(pk=receipt_id).exists():
        receipt_id = uuid.uuid4()
    receipt = Receipt.objects.create(
        id=receipt_id,
        user=user,
        original_filename=page.original_filename,
        content_type=page.content_type,
        file_key=page.file_key,
        preview_key=page.preview_key,
        size_bytes=page.size_bytes,
        preview_size_bytes=page.preview_size_bytes,
        sha256=page.sha256,
        upload_checksum_sha256=page.upload_checksum_sha256,
        image_edit=page.image_edit,  # the edit belongs to the file (issue #385)
        auto_crop_checked=page.auto_crop_checked,  # and so does "tried" (issue #388)
        **{name: getattr(page, name) for name in KEPT_FIELDS},  # issue #391
        uploaded=True,
        merge_blocked=True,
        duplicate_dismissed=True,
        **_origin_fields(user, origin),
    )
    created = _parse_datetime(origin.get('created_at')) or page.merged_at
    # `created_at` is `auto_now_add`: it takes an update to give the receipt its old date back.
    Receipt.objects.filter(pk=receipt.pk).update(
        created_at=created, charged_attempt_id=receipt.attempt_id
    )
    receipt.refresh_from_db()
    return receipt


# -- Finding receipts to merge with -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Candidate:
    """A receipt the picker offers, and why it is near the one being merged."""

    receipt: Receipt
    likely: bool
    near: bool
    when: str
    """`1 minute after`, `3 hours before`, ... relative to the receipt being merged."""


def merge_candidates(receipt: Receipt, query: str = '', *, limit: int = 30) -> list[Candidate]:
    """The user's other receipts that can be merged with `receipt`, the likely ones first: those
    added within `NEAR_DAYS` of it whose vendor and amount fit (`merge_rules.look_related`), then
    the others added that near, then the rest, each group closest in time first. `query` narrows
    the list to a vendor, notes or amount (the dashboard's search)."""
    user = receipt.user
    found = (
        filter_receipts(user, ReceiptFilters(q=query))
        .exclude(pk=receipt.pk)
        .exclude(status__in=IN_PROGRESS_STATUSES)
        .filter(page_count__lte=MAX_PAGES - receipt.page_count)
        .select_related('category')
        .order_by('-created_at')[:200]
    )
    window = NEAR_DAYS * 86400
    candidates: list[Candidate] = []
    for other in found:
        delta = (other.created_at - receipt.created_at).total_seconds()
        near = abs(delta) <= window
        when = timesince(
            min(other.created_at, receipt.created_at), max(other.created_at, receipt.created_at)
        )
        candidates.append(
            Candidate(
                receipt=other,
                likely=near and look_related(receipt, other),
                near=near,
                when=f'{when} {"after" if delta >= 0 else "before"}',
            )
        )
    candidates.sort(
        key=lambda c: (
            not c.likely,
            not c.near,
            abs((c.receipt.created_at - receipt.created_at).total_seconds()),
        )
    )
    return candidates[:limit]


# -- The dashboard notice of an automatic merge --------------------------------------------------

#: An automatic merge is announced on the dashboard for this many days, unless it is dismissed.
NOTICE_DAYS = 14


def unseen_auto_merges(user: User, limit: int = 3) -> list[Receipt]:
    """Receipts merged automatically in the last `NOTICE_DAYS` that the user has not looked at,
    newest first."""
    since = timezone.now() - timedelta(days=NOTICE_DAYS)
    return list(
        Receipt.objects.filter(
            user=user,
            uploaded=True,
            deleted_at__isnull=True,
            merge_kind=MergeKind.AUTO,
            merge_seen_at__isnull=True,
            merged_at__gte=since,
            page_count__gt=1,
        ).order_by('-merged_at')[:limit]
    )


def acknowledge_merge(receipt: Receipt) -> bool:
    """The owner saw an automatic merge (opened the receipt or dismissed the notice). Returns
    whether this call recorded it."""
    return bool(
        Receipt.objects.filter(
            pk=receipt.pk, merge_kind=MergeKind.AUTO, merge_seen_at__isnull=True
        ).update(merge_seen_at=timezone.now())
    )
