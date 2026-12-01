"""The automatic merge (issue #383): a receipt that looks like the other half of one that is
already there is folded into it as soon as it has been read.

`attempt(receipt_id)` runs when a receipt settles after reading (`processing._apply_result`, once
its own transaction has committed, so whichever of two receipts settles last sees the other as
settled and does the merge). It finds the receipts of the same user that could be its other half
(`merge_rules.matches`, the strict rule written out there: same sender or both uploaded, close in
time, the same store or one without a vendor, the same amount or one without, nothing that
contradicts), and merges only when **exactly one** matches: with two candidates it can't tell
which receipt this is a part of, and leaves them all alone.

A receipt is **never** merged automatically when:

* the owner turned it off (`ReceiptsSettings.auto_merge_enabled`);
* the receipt is not settled (`processed` / `needs_review`: a failed one says nothing), is in the
  Trash, or has no file of its own yet;
* the user edited it (a field by hand, or notes: they have looked at it and decided what it is);
* the user split pages out of it (`merge_blocked`: they said these are not one receipt);
* it already has `MAX_PAGES` pages.

The earlier receipt survives and the later one becomes the next page (the order they arrived in),
the kept receipt's details win and the later one fills what is empty (`merging.combine`), with no
re-read and no charge. The merge is atomic and takes the locks `merge_receipts` takes; the rule is
checked again under them, so a receipt that changed since it was looked at is left alone.
"""

import logging
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import Http404

from ..models import (
    MAX_PAGES,
    MergeKind,
    Receipt,
    ReceiptsSettings,
    ReceiptStatus,
)
from .merge_rules import effective_time, matches
from .merging import merge_receipts

logger = logging.getLogger(__name__)

_SETTLED = (ReceiptStatus.PROCESSED, ReceiptStatus.NEEDS_REVIEW)


def is_enabled(config: ReceiptsSettings) -> bool:
    """Whether the owner of the site has the automatic merge on (tests turn it off by default and
    switch it on where they test it)."""
    return config.auto_merge_enabled


def eligible(receipt: Receipt) -> bool:
    """May `receipt` be merged by itself at all (see the module docstring)."""
    return (
        receipt.status in _SETTLED
        and receipt.uploaded
        and receipt.deleted_at is None
        and bool(receipt.file_key)
        and not receipt.merge_blocked
        and not receipt.user_edited_fields
        and not receipt.notes.strip()
        and receipt.page_count < MAX_PAGES
    )


def candidates(receipt: Receipt, window: timedelta) -> list[Receipt]:
    """The receipts that could be `receipt`'s other half, by the strict rule."""
    when = effective_time(receipt)
    nearby = (
        Receipt.objects.filter(
            user_id=receipt.user_id,
            uploaded=True,
            deleted_at__isnull=True,
            status__in=_SETTLED,
            merge_blocked=False,
            page_count__lt=MAX_PAGES,
        )
        .exclude(pk=receipt.pk)
        .select_related('inbound_email', 'vendor_ref')
    )
    bounds = (when - window, when + window)
    in_window = nearby.filter(
        Q(last_page_at__isnull=True, created_at__range=bounds) | Q(last_page_at__range=bounds)
    )
    return [
        other
        for other in in_window.order_by('created_at', 'pk')[:50]
        if eligible(other) and matches(receipt, other, window)
    ]


def attempt(receipt_id: object) -> Receipt | None:
    """Merge `receipt_id` with the receipt it looks like the other half of, if there is exactly
    one. Returns the merged receipt, or `None` when nothing was merged. Never raises for a refusal
    (it is a convenience: whatever stops it just leaves the receipts as they are)."""
    config = ReceiptsSettings.load()
    if not is_enabled(config):
        return None
    receipt = (
        Receipt.objects.select_related('user', 'inbound_email', 'vendor_ref')
        .filter(pk=receipt_id)
        .first()
    )
    # A receipt that took pages in (a re-run of a merged one) is not looked at again.
    if receipt is None or receipt.page_count > 1 or not eligible(receipt):
        return None
    window = timedelta(minutes=config.auto_merge_window_minutes)
    found = candidates(receipt, window)
    if len(found) != 1:
        if len(found) > 1:
            logger.info('Receipt %s fits %s receipts: not merged', receipt.pk, len(found))
        return None
    other = found[0]
    # The earlier one survives, the later one is its next page.
    pair = sorted((receipt, other), key=lambda r: (r.created_at, str(r.pk)))

    def still_matches(locked: list[Receipt]) -> bool:
        first, second = locked
        return eligible(first) and eligible(second) and matches(first, second, window)

    try:
        return merge_receipts(
            receipt.user,
            [pair[0].pk, pair[1].pk],
            kind=MergeKind.AUTO,
            guard=still_matches,
        )
    except (ValidationError, Http404) as exc:
        logger.info('Receipts %s and %s were not merged: %s', pair[0].pk, pair[1].pk, exc)
        return None


def attempt_safely(receipt_id: object) -> None:
    """`attempt`, for a caller that must not fail because of it (the pipeline that just settled the
    receipt): any error is logged."""
    try:
        attempt(receipt_id)
    except Exception:
        logger.exception('The automatic merge of receipt %s failed', receipt_id)


__all__ = ['attempt', 'attempt_safely', 'candidates', 'eligible', 'is_enabled']
