"""The pages (files) of a receipt (issue #383). A receipt's own file is page 1; a merged receipt
has `ReceiptPage` rows for pages 2, 3, ... (`services.merging`). Everything that serves, reads,
exports or deletes "the receipt's file" asks here for the list of its files, so a merged receipt is
handled the same way everywhere and a receipt with one page costs no extra query."""

from dataclasses import dataclass, field
from uuid import UUID

from django.http import Http404

from ..models import FailureReason, Receipt, ReceiptPage

#: The failures that read the file itself and can never change: a type the site doesn't read, a
#: file over the limits of reading it. A file that failed so is never read again.
UNREADABLE_REASONS = (FailureReason.UNSUPPORTED_TYPE, FailureReason.TOO_LARGE)


@dataclass(frozen=True, slots=True)
class PageFile:
    """One stored file of a receipt: what is needed to serve, read, export or delete it."""

    number: int
    file_key: str
    preview_key: str
    content_type: str
    original_filename: str
    size_bytes: int
    preview_size_bytes: int
    sha256: str
    page_id: UUID | None = None
    """The `ReceiptPage` row, or `None` for page 1 (the receipt's own file)."""
    inbound_email_id: UUID | None = None
    image_edit: dict = field(default_factory=dict)
    """How the page's image is cropped and rotated (`services.image_edit`), `{}` for no edit. The
    raw stored value: read it with `image_edit.stored`."""
    auto_crop_checked: bool = False
    """Auto-crop (issue #388) was tried for this file, whatever came of it."""


def own_file(receipt: Receipt) -> PageFile:
    """Page 1: the receipt's own file."""
    return PageFile(
        number=1,
        file_key=receipt.file_key,
        preview_key=receipt.preview_key,
        content_type=receipt.content_type,
        original_filename=receipt.original_filename,
        size_bytes=receipt.size_bytes,
        preview_size_bytes=receipt.preview_size_bytes,
        sha256=receipt.sha256,
        inbound_email_id=receipt.inbound_email_id,
        image_edit=receipt.image_edit,
        auto_crop_checked=receipt.auto_crop_checked,
    )


def row_file(page: ReceiptPage) -> PageFile:
    """A page after the first, from its row."""
    return PageFile(
        number=page.number,
        file_key=page.file_key,
        preview_key=page.preview_key,
        content_type=page.content_type,
        original_filename=page.original_filename,
        size_bytes=page.size_bytes,
        preview_size_bytes=page.preview_size_bytes,
        sha256=page.sha256,
        page_id=page.pk,
        inbound_email_id=page.inbound_email_id,
        image_edit=page.image_edit,
        auto_crop_checked=page.auto_crop_checked,
    )


def list_pages(receipt: Receipt) -> list[PageFile]:
    """Every file of `receipt`, page 1 first. A receipt with one page needs no query; a merged one
    reads its pages (`receipt.pages`, which honours a `prefetch_related('pages')`)."""
    first = own_file(receipt)
    if receipt.page_count <= 1:
        return [first]
    return [
        first,
        *(row_file(page) for page in sorted(receipt.pages.all(), key=lambda page: page.number)),
    ]


def page_file(receipt: Receipt, number: int = 1) -> PageFile:
    """Page `number` (1-based) of `receipt`.

    Raises:
        Http404: the receipt has no such page.
    """
    if number == 1:
        return own_file(receipt)
    if number > 1 and receipt.page_count > 1:
        for page in list_pages(receipt):
            if page.number == number:
                return page
    raise Http404('There is no such page.')


def total_bytes(receipt: Receipt) -> int:
    """What the receipt's files and previews add up to (what its purge frees)."""
    return sum(page.size_bytes + page.preview_size_bytes for page in list_pages(receipt))


def folded_into(user, receipt_id: object) -> UUID | None:
    """The receipt that took the receipt `receipt_id` in as one of its pages (the id is the
    caller's: a link, a notification or an upload that was still finishing when the automatic merge
    folded it away), or `None` when no page of the user's came from it."""
    found = (
        ReceiptPage.objects.filter(receipt__user=user, source_receipt_id=receipt_id)
        .order_by('-merged_at')
        .values_list('receipt_id', flat=True)
        .first()
    )
    if found is not None:
        return found
    # The file may have been moved to the front by reordering the pages: the receipt itself then
    # remembers whose page 1 it is (`Receipt.first_page_source_id`).
    return (
        Receipt.objects.filter(user=user, first_page_source_id=receipt_id, uploaded=True)
        .values_list('pk', flat=True)
        .first()
    )


def unreadable_page(receipt: Receipt, *, offset: int = 0) -> int | None:
    """The number of the first page of `receipt` that can never be read, or `None`: its own file
    failed as `unsupported_type` / `too_large` (or has no file left), or, for a page after the
    first, the receipt it was before the merge did (`ReceiptPage.origin` keeps that failure: a
    merged receipt itself is never `failed`; page 1's own is `Receipt.first_page_origin`).
    Re-reading a receipt with such a page would fail it after charging, so every re-read asks
    first. `offset` shifts the numbers, for the receipts
    that come after others in a merge about to happen."""
    if receipt.failure_reason in UNREADABLE_REASONS or not receipt.file_key:
        return offset + 1
    if receipt.page_count > 1:
        if (receipt.first_page_origin or {}).get('failure_reason') in UNREADABLE_REASONS:
            return offset + 1
        for page in sorted(receipt.pages.all(), key=lambda page: page.number):
            failure = (page.origin or {}).get('failure_reason')
            if failure in UNREADABLE_REASONS or not page.file_key:
                return offset + page.number
    return None


def cannot_read_again_message(page_number: int) -> str:
    return f"Page {page_number} can't be read again."
