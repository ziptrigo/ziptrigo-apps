"""The pages (files) of a receipt (issue #383). A receipt's own file is page 1; a merged receipt
has `ReceiptPage` rows for pages 2, 3, ... (`services.merging`). Everything that serves, reads,
exports or deletes "the receipt's file" asks here for the list of its files, so a merged receipt is
handled the same way everywhere and a receipt with one page costs no extra query."""

from dataclasses import dataclass
from uuid import UUID

from django.http import Http404

from ..models import Receipt, ReceiptPage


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


def _own_file(receipt: Receipt) -> PageFile:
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
    )


def list_pages(receipt: Receipt) -> list[PageFile]:
    """Every file of `receipt`, page 1 first. A receipt with one page needs no query; a merged one
    reads its pages (`receipt.pages`, which honours a `prefetch_related('pages')`)."""
    first = _own_file(receipt)
    if receipt.page_count <= 1:
        return [first]
    return [
        first,
        *(
            PageFile(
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
            )
            for page in sorted(receipt.pages.all(), key=lambda page: page.number)
        ),
    ]


def page_file(receipt: Receipt, number: int = 1) -> PageFile:
    """Page `number` (1-based) of `receipt`.

    Raises:
        Http404: the receipt has no such page.
    """
    if number == 1:
        return _own_file(receipt)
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
    return (
        ReceiptPage.objects.filter(receipt__user=user, source_receipt_id=receipt_id)
        .order_by('-merged_at')
        .values_list('receipt_id', flat=True)
        .first()
    )
