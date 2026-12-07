"""Shrinking stored files through the JWT API (issue #391): shrink a page by hand, undo a shrink,
the account's shrink settings and **shrink every file never shrunk**. The same services as the
receipt page and the Settings page, with the same rate limits. A page's original, while it is kept,
is fetched with `GET /receipts/{id}/file?original=true` (`receipts.py`)."""

from uuid import UUID

from apps.core import ratelimit

from ..schemas import (
    ReceiptSchema,
    ReceiptShrinkAllSchema,
    ReceiptShrinkSchema,
    ReceiptShrinkUpdateSchema,
)
from ..services import shrinking
from ..services.accounts import get_account
from .common import mapped_errors, owned_receipt
from .router import router


def _summary(user) -> dict:
    account = get_account(user)
    return {
        'shrink_new_files': account.shrink_new_files,
        'original_retention_days': account.original_retention_days,
        'unshrunk_count': shrinking.count_unshrunk(user),
        'pending_count': shrinking.count_pending(user),
    }


@router.get('/shrink', response=ReceiptShrinkSchema)
def shrink_summary(request):
    """The account's shrink settings and how many files are never shrunk or waiting to be."""
    return _summary(request.auth)


@router.patch('/shrink', response=ReceiptShrinkSchema)
def update_shrink(request, payload: ReceiptShrinkUpdateSchema):
    """Change "shrink new files" and how long originals are kept (only the fields sent). Not rate
    limited, like the Settings page: one row of the caller's."""
    data = payload.dict(exclude_unset=True)
    with mapped_errors():
        shrinking.update_settings(
            request.auth,
            shrink_new_files=data.get('shrink_new_files'),
            retention_days=data.get('original_retention_days'),
        )
    return _summary(request.auth)


@router.post('/shrink/all', response=ReceiptShrinkAllSchema)
def shrink_all(request):
    """Shrink every file never shrunk (what `unshrunk_count` counts): they are marked `pending` and
    shrunk in the background, a few at a time; a receipt's `pages[].shrink` shows each result.
    Files already shrunk, kept as they were, failed or undone are left alone. With
    `original_retention_days` at 0 every original is deleted as soon as its file is shrunk, with no
    undo: ask the person first. `RECEIPTS_SHRINK_ALL_USER` is spent only when there is something
    to shrink (`count` 0 otherwise)."""
    if not shrinking.count_unshrunk(request.auth):
        return {'count': 0}
    ratelimit.enforce(ratelimit.hit_user(request.auth, 'RECEIPTS_SHRINK_ALL_USER'))
    return {'count': shrinking.shrink_all(request.auth)}


@router.post('/receipts/{receipt_id}/pages/{number}/shrink', response=ReceiptSchema)
def shrink_page(request, receipt_id: UUID, number: int):
    """Shrink page `number` (1-based) of a receipt and return the receipt: the page's `shrink` is
    `pending` until the server has done it (read the receipt again a few seconds later). 400 for a
    receipt in the Trash or being read, a file already shrunk or being shrunk, or one that is not an
    image or a PDF; 404 for a page the receipt does not have. `RECEIPTS_SHRINK_USER` is charged
    after those refusals. The page is the one at that number now: a reorder or merge since the
    receipt was read shrinks whichever file is page `number` then (free, and undoable)."""
    receipt = owned_receipt(request, receipt_id)
    with mapped_errors():
        page = shrinking.check_request(receipt, number, None)
    ratelimit.enforce(ratelimit.hit_user(request.auth, 'RECEIPTS_SHRINK_USER'))
    with mapped_errors():
        shrinking.request_shrink(receipt, page)
    return owned_receipt(request, receipt_id)


@router.post('/receipts/{receipt_id}/pages/{number}/shrink/undo', response=ReceiptSchema)
def undo_shrink(request, receipt_id: UUID, number: int):
    """Put the kept original of page `number` back (with its crop) and return the receipt; the
    shrunk file is deleted. 400 when the original is no longer kept, or the receipt is in the Trash
    or being read; 404 for a page the receipt does not have. Not rate limited (one row)."""
    receipt = owned_receipt(request, receipt_id)
    with mapped_errors():
        shrinking.undo(receipt, number)
    return owned_receipt(request, receipt_id)
