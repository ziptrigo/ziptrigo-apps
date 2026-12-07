"""Schemas for the receipts JWT API (`/api/receipts/`): one receipt, a page of them, the partial
update, and the short-lived file URL."""

from datetime import date, datetime
from uuid import UUID

from ninja import Schema
from pydantic import ConfigDict, Field

from ..models.page import MAX_PAGES
from .shrink import ReceiptPageShrinkSchema


class CategoryRefSchema(Schema):
    """A receipt's category: enough to show and to filter by, without the full category row."""

    id: int
    name: str


def shrink_data(page) -> dict | None:
    """A page's `shrink` (a `PageFile`), see `ReceiptPageShrinkSchema`."""
    report = page.shrink or {}
    if report.get('state') not in ('pending', 'shrunk', 'kept', 'failed', 'undone'):
        return None
    try:
        at = datetime.fromisoformat(report['at']) if report.get('at') else None
    except TypeError, ValueError:
        at = None
    kept = bool(page.kept_file_key)
    return {
        'state': report['state'],
        'kind': str(report.get('kind') or ''),
        'from_bytes': report.get('from_bytes'),
        'to_bytes': report.get('to_bytes'),
        'at': at,
        'original_kept_until': page.kept_until if kept else None,
        'original_size_bytes': page.kept_size_bytes if kept else None,
    }


class ReceiptPageSchema(Schema):
    """One file (page) of a receipt: the receipt's own is page 1, a merged receipt has more. Fetch
    a page's file with `GET /receipts/{id}/file?page=N`.

    `original_filename`, `content_type` and `size_bytes` describe the stored file, which may have
    been **shrunk** to save storage (issue #391: a smaller PNG, JPEG or PDF). `sha256` is always the
    file **as it was uploaded** (what duplicates are found by), so it does not match the stored
    file of a shrunk page. `shrink` says what came of shrinking it (`null` when it never was)."""

    number: int
    original_filename: str
    content_type: str
    size_bytes: int
    sha256: str
    shrink: ReceiptPageShrinkSchema | None


class ReceiptSchema(Schema):
    """One receipt, as every read and write endpoint returns it.

    Never exposes the S3 keys or the raw AI response. `amount` is a string with two decimals
    (`"42.10"`), never a float, so no client rounds it; it is `null` until one is set.
    `possible_duplicate_of` is the id of the receipt this one may repeat (cleared once the user
    says it is not a duplicate: `duplicate_dismissed`).

    A receipt has one or more files, its **pages** (`pages`, in order, page 1 first; `page_count`
    is how many). More than one means receipts were merged (`POST /receipts/merge`, or by
    themselves: `merge_kind` is `auto`, `manual`, or empty for a receipt never merged);
    `original_filename`, `content_type`, `size_bytes` and `sha256` are page 1's (`sha256` is the file
    as uploaded, the others the stored file, which may have been shrunk: see `ReceiptPageSchema`). `POST
    /receipts/{id}/split` takes pages out again and `POST /receipts/{id}/pages/reorder` puts them in
    another order.

    `vendor` is the vendor's name, as it has always been. `vendor_id` is the user's vendor it is
    filed under (`GET /vendors/{id}`; `null` while no vendor was read) and `vendor_vetted` whether
    the user has confirmed that vendor. `vendor_extracted` is the name the AI read on the receipt,
    before matching: it differs from `vendor` once the vendor was renamed, or the receipt moved to
    another vendor, and is empty for a receipt not read yet.
    """

    id: UUID
    status: str
    failure_reason: str
    source: str
    original_filename: str
    content_type: str
    size_bytes: int
    sha256: str
    vendor: str
    vendor_id: int | None
    vendor_vetted: bool
    vendor_extracted: str
    amount: str | None
    currency: str
    receipt_date: date | None
    document_type: str
    document_number: str
    payment_method: str
    category: CategoryRefSchema | None
    notes: str
    possible_duplicate_of: UUID | None
    duplicate_dismissed: bool
    missing_fields: list[str]
    page_count: int
    pages: list[ReceiptPageSchema]
    merge_kind: str
    merged_at: datetime | None
    created_at: datetime
    updated_at: datetime
    processed_at: datetime | None
    deleted_at: datetime | None

    @staticmethod
    def resolve_pages(obj) -> list[dict]:
        from ..services.pages import list_pages

        return [
            {
                'number': page.number,
                'original_filename': page.original_filename,
                'content_type': page.content_type,
                'size_bytes': page.size_bytes,
                'sha256': page.sha256,
                'shrink': shrink_data(page),
            }
            for page in list_pages(obj)
        ]

    @staticmethod
    def resolve_vendor_id(obj) -> int | None:
        return obj.vendor_ref_id

    @staticmethod
    def resolve_vendor_vetted(obj) -> bool:
        return obj.vendor_ref is not None and obj.vendor_ref.vetted

    @staticmethod
    def resolve_amount(obj) -> str | None:
        return None if obj.amount is None else f'{obj.amount:.2f}'

    @staticmethod
    def resolve_category(obj) -> dict | None:
        category = obj.category
        return None if category is None else {'id': category.pk, 'name': category.name}

    @staticmethod
    def resolve_possible_duplicate_of(obj) -> UUID | None:
        return obj.possible_duplicate_of_id

    @staticmethod
    def resolve_missing_fields(obj) -> list[str]:
        """Which of vendor, amount and receipt date are still unset (empty once settled)."""
        return obj.missing_required_fields


class ReceiptListSchema(Schema):
    count: int
    limit: int
    offset: int
    results: list[ReceiptSchema]


class ReceiptUpdateSchema(Schema):
    """Body for `PATCH /receipts/{id}`. Every field is optional and only the ones present in the
    body are applied (`payload.dict(exclude_unset=True)`), so omitting a field leaves it as it is.

    An explicit `null` **clears** the field (`{"vendor": null}`; for a text field an empty string
    does the same). This differs from `PATCH /inbox`, where `null` means "unchanged". `amount`
    takes `"42.10"` or `42.1`; `receipt_date` is `YYYY-MM-DD`; `category` is a category id (or
    `null` for uncategorized -- not an empty string, which is a 422 for an integer field).

    The vendor is either `vendor` (a name: the receipt moves to the vendor of that name or key, or
    to a new one) or `vendor_id` (one of your vendors; `null` clears it, like `vendor: null`),
    never both (a 400). Either moves **this receipt** only, vets the vendor and teaches the matcher
    the name the AI read on it; `PATCH /vendors/{id}` renames a vendor for all its receipts.
    Sending the vendor the receipt already has (the same `vendor_id`, or the same name) changes
    nothing, its vetted state included: to vet a vendor, send `PATCH /vendors/{id}` with
    `{"vetted": true}`.

    A key that is not one of these fields (a typo, or `status`, `id`, ...) is refused with a 422
    rather than ignored, so a client can't mistake a no-op for a saved edit.
    """

    model_config = ConfigDict(extra='forbid')

    vendor: str | None = None
    vendor_id: int | None = None
    amount: str | float | None = None
    currency: str | None = None
    receipt_date: str | None = None
    document_type: str | None = None
    document_number: str | None = None
    payment_method: str | None = None
    category: int | None = None
    notes: str | None = None


class FileUrlSchema(Schema):
    """A short-lived presigned URL for the original file (or its inline preview)."""

    url: str
    disposition: str
    filename: str
    expires_in: int


class ReceiptMergeSchema(Schema):
    """Body for `POST /receipts/merge`: the receipts to fold into one, in page order.

    `ids` (2 to 20, a repeat counts once) are in the order the pages are to have; the first receipt
    survives (it keeps its id and its file is page 1) and the others are folded into it and stop
    existing. `keep` says whose details win (one of `ids`; the first by default): every field it
    leaves empty is filled from the next receipt that has it, the notes are joined, and the
    receipt is `processed` when vendor, amount and date are all set, else `needs_review`.

    `reread: true` also reads the merged receipt again with the AI, all pages together: the same
    price as `POST /receipts/{id}/reprocess` (402 when the balance can't pay). `expected_cost` is
    the price you confirmed for it (0 without `reread`): a different price is a 409 naming the real
    one and nothing is merged or charged; left out, any price is accepted.
    """

    model_config = ConfigDict(extra='forbid')

    ids: list[UUID] = Field(min_length=2, max_length=MAX_PAGES)
    keep: UUID | None = None
    reread: bool = False
    expected_cost: int | None = Field(default=None, ge=0)


class ReceiptMergeQuoteSchema(Schema):
    """What `POST /receipts/merge/quote` answers: what merging the same body would cost and
    whether the balance covers it. Nothing was merged, charged or spent from a rate limit."""

    cost: int
    """Credits the merge would charge: the price of a re-read with `reread: true`, else 0."""
    balance: int


class ReceiptMergeConflictSchema(Schema):
    """The body of the 409 of `POST /receipts/merge` when `expected_cost` is no longer what the
    merge costs: `cost` is the real price in credits (send it as `expected_cost` to confirm it).
    Nothing was merged or charged."""

    detail: str
    cost: int


class ReceiptMergedIntoSchema(Schema):
    """The body of the 404 of `GET /receipts/{id}` for a receipt that was folded into another by a
    merge: `merged_into` is the receipt that has its file now (the id stays valid for
    `POST /uploads/{id}/complete`, which answers that receipt)."""

    detail: str
    merged_into: UUID


class ReceiptSplitSchema(Schema):
    """Body for `POST /receipts/{id}/split`: the pages to take out (2 and up; page 1 stays)."""

    model_config = ConfigDict(extra='forbid')

    pages: list[int] = Field(min_length=1, max_length=MAX_PAGES)


class ReceiptPageOrderSchema(Schema):
    """Body for `POST /receipts/{id}/pages/reorder`: the receipt's **current** page numbers in the
    order the pages are to have (`[2, 1, 3]` makes the file that was page 2 the first page). Every
    page number from 1 to `page_count` exactly once."""

    model_config = ConfigDict(extra='forbid')

    order: list[int] = Field(min_length=2, max_length=MAX_PAGES)


class ReceiptSplitResultSchema(Schema):
    """What a split gave: the receipt (with the pages that stayed) and the receipts the pages
    became, in page order, each with the details it had before the merge."""

    receipt: ReceiptSchema
    created: list[ReceiptSchema]
