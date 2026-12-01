"""Merging receipts and splitting them (issue #383): `POST /receipts/merge` and `POST
/receipts/{id}/split`. Registered before the `{receipt_id}` routes (a router matches paths in the
order they were added: `/receipts/merge` must not be read as a receipt id).

Both call the services the web dialogs call (`services.merging`), so the same rules apply: see
there for what is combined and the lock order. Status codes are `common.py`'s: 400 a refusal (fewer
than two receipts, one in the Trash or still being read, more than 20 pages, page 1 or a page the
receipt has not in a split), 402 a re-read the balance can't pay (or a frozen account), 404 a
receipt that isn't yours, 409 a changed `expected_cost` (a body `{detail, cost}`: `cost` is the
real price), 429 the rate limit. A refused request spends no rate-limit budget:
`RECEIPTS_MERGE_USER` (and `RECEIPTS_REPROCESS_USER` for a re-read) is charged after the refusals
that need no write. `POST /receipts/merge/quote` is the read-only price of the same body, so a
client can confirm it before anything is written (an `expected_cost` of 0 on a free re-read would
merge at once).
"""

from uuid import UUID

from apps.billing.services import get_balance
from apps.core import ratelimit

from ..schemas import (
    ReceiptMergeConflictSchema,
    ReceiptMergeQuoteSchema,
    ReceiptMergeSchema,
    ReceiptPageOrderSchema,
    ReceiptSchema,
    ReceiptSplitResultSchema,
    ReceiptSplitSchema,
)
from ..services.errors import MergeCostChangedError
from ..services.merging import check_merge, check_split, merge_receipts, split_receipt
from ..services.page_order import check_reorder, is_noop, reorder_pages
from .common import mapped_errors, merge_cost_text, owned_receipt
from .router import router


@router.post('/receipts/merge/quote', response=ReceiptMergeQuoteSchema)
def merge_quote(request, payload: ReceiptMergeSchema):
    """What `POST /receipts/merge` with the same body would cost, and your balance: the price of
    reading the merged receipt again with `reread: true`, else 0. Writes and charges nothing; the
    refusals of a merge (404, 400, 402) are the same, `expected_cost` is ignored. Spends
    `RECEIPTS_MERGE_VIEW_USER` once the body is valid."""
    with mapped_errors():
        plan = check_merge(
            request.auth, list(payload.ids), keep_id=payload.keep, reread=payload.reread
        )
    ratelimit.enforce(ratelimit.hit_user(request.auth, 'RECEIPTS_MERGE_VIEW_USER'))
    return {'cost': plan.cost, 'balance': get_balance(request.auth)}


@router.post('/receipts/merge', response={200: ReceiptSchema, 409: ReceiptMergeConflictSchema})
def merge(request, payload: ReceiptMergeSchema):
    """Fold the receipts `ids` (in page order) into one receipt with several pages and return it.
    See the body schema for what survives and what is combined. The receipts that are folded in
    stop existing (their files are the new pages); `POST /receipts/{id}/split` takes pages out
    again. 404 when an id isn't yours, before anything is merged. 409 `{detail, cost}` when
    `expected_cost` is not the price of the re-read now (nothing merged or charged)."""
    try:
        with mapped_errors(keep=(MergeCostChangedError,)):
            plan = check_merge(
                request.auth,
                list(payload.ids),
                keep_id=payload.keep,
                reread=payload.reread,
                expected_cost=payload.expected_cost,
            )
    except MergeCostChangedError as exc:
        return 409, {'detail': merge_cost_text(exc.cost), 'cost': exc.cost}
    rules = ['RECEIPTS_MERGE_USER', *(['RECEIPTS_REPROCESS_USER'] if plan.reread else [])]
    for rule in rules:  # a request that does not fit spends none of them
        ratelimit.enforce(ratelimit.peek_user(request.auth, rule))
    for rule in rules:
        ratelimit.enforce(ratelimit.hit_user(request.auth, rule))
    with mapped_errors():
        return 200, merge_receipts(request.auth, list(payload.ids), plan=plan)


@router.post('/receipts/{receipt_id}/split', response=ReceiptSplitResultSchema)
def split(request, receipt_id: UUID, payload: ReceiptSplitSchema):
    """Take pages 2 and up out of a merged receipt: each becomes a receipt of its own again, with
    the details it had before the merge (and is never merged automatically again). The pages that
    stay are numbered again without gaps; page 1 always stays."""
    receipt = owned_receipt(request, receipt_id)
    with mapped_errors():
        check_split(receipt, list(payload.pages))
    ratelimit.enforce(ratelimit.hit_user(request.auth, 'RECEIPTS_MERGE_USER'))
    with mapped_errors():
        result = split_receipt(receipt, list(payload.pages))
    return {'receipt': result.receipt, 'created': result.created}


@router.post('/receipts/{receipt_id}/pages/reorder', response=ReceiptSchema)
def reorder(request, receipt_id: UUID, payload: ReceiptPageOrderSchema):
    """Put the pages of a merged receipt in another order and return the receipt. `order` is the
    current page numbers in the new sequence (every number from 1 to `page_count` once): `[2, 1,
    3]` makes the file that was page 2 the first page. Nothing is read again or charged and the
    receipt's details stay as they are; splitting afterwards still gives each page back what it
    was. The order it already has is answered and spends nothing. 400 for a receipt in the Trash,
    being read or with one page, or an `order` that is not each page number once."""
    receipt = owned_receipt(request, receipt_id)
    with mapped_errors():
        numbers = check_reorder(receipt, list(payload.order))
    if is_noop(numbers):
        return receipt
    ratelimit.enforce(ratelimit.hit_user(request.auth, 'RECEIPTS_REORDER_USER'))
    with mapped_errors():
        return reorder_pages(receipt, list(payload.order))
