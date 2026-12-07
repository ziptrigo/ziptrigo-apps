"""Processing one receipt: charge, read the stored file, ask the AI, apply the result.

`process_receipt(receipt_id)` is a `django.tasks` task on the `receipts` queue, so a slow AI or PDF
job never delays file transfer's emails and zip builds. The queue is at-least-once and its
backends don't retry, so everything here is written to be re-run safely:

1. **Claim and charge** (`claim`). One conditional `UPDATE` moves `received` / `waiting_for_credits`
   to `processing`; only the worker that wins it goes on. In the same `atomic()` it charges
   `ReceiptsSettings.price_per_file` once per `attempt_id` (`charged_attempt_id` records it, so a
   re-run of the same attempt never charges twice, while a user re-run takes a new `attempt_id` and
   is charged again). A price of 0 skips `spend_credits`. A frozen account, or not enough credits,
   parks the receipt in `waiting_for_credits`; `services.metering.resume_account` picks it up on a
   top-up.
2. **Prepare the input** (outside any transaction): read the object from S3, `documents.
   prepare_input` (HEIC to JPEG, downscale, PDF text or rendered pages, HTML to text), which runs
   in a child process under a memory and time budget. A HEIC original also gets its JPEG preview
   stored. A file over that budget fails as `too_large` (and is refunded, logged with the receipt
   id): not corrupt, so "try a sharper scan" would be wrong. An image page the user cropped or
   rotated (`services.image_edit`, issue #385) is read as edited: the edit goes to the child with
   the bytes (`prepare_input(..., image_edit=...)`). A photo added with auto-crop on
   (`Receipt.auto_crop_requested`, issue #388) is first cropped to the receipt (`services.
   autocrop`, after the reading's claim and charge): one more AI call, outside any transaction,
   whose edit is stored and charged in one transaction and then read like any other edit. It never
   fails, delays or retries the receipt: a failure just leaves the photo as it is.
3. **Call the AI** (outside any transaction, `services.ai`).
4. **Apply the result** under a row lock, only if the receipt is still `processing` for the same
   `attempt_id` (a trash/re-run in the meantime wins):
   - more than one receipt in the file: `failed` / `multiple_receipts`;
   - not a receipt: `failed` / `not_a_receipt`;
   - vendor, amount or receipt date missing, or a low confidence: `needs_review`;
   - otherwise `processed`.
   Fields the user edited (`user_edited_fields`) are never overwritten, and `notes` is never
   touched. A failed outcome stores the raw result in `ai_result` but fills no fields.
   The vendor is matched to one of the user's own (`services.vendors.match_vendor`; an unvetted
   vendor is created when nothing matches): `vendor_extracted` keeps what the AI read, `vendor_ref`
   the match and `vendor` its name. A new vendor does not change the outcome above. An order from
   a marketplace (`services.marketplaces`: an Etsy order, told by the email's sender or a
   forwarded `From:` line) is filed under the marketplace whatever shop the AI read.
5. **Transient AI errors** (timeouts, 5xx, 429, a malformed reply) put the receipt back to `received`
   with `next_attempt_at` set from a backoff; `retry_due` re-enqueues it. After
   `ReceiptsSettings.max_ai_attempts` it fails as `extraction_error`. Neither `django.tasks`'s
   retries nor `run_after` are used (the Immediate backend rejects `run_after`).
6. **Refunds.** When a receipt fails *without a usable AI answer* -- retries exhausted, a permanent
   AI error, or a file that could not be read at all so no AI call was made -- the charge is
   returned (`add_credits(..., tx_type=REFUND)`, guarded by a compare-and-swap on `refunded_at`).
   A receipt the AI did answer about (not a receipt, several receipts, needs review) stays charged:
   the work was done.
7. **Notify**: when this settles the last receipt of an inbound email and any failed or need
   review, the owner gets one "needs your attention" email (`services.emails`).
"""

import logging
from datetime import timedelta
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from django.db import transaction
from django.db.models import Q
from django.tasks import task
from django.utils import timezone

from apps.billing.models import CreditTransactionType
from apps.billing.services import InsufficientCreditsError, add_credits, spend_credits
from apps.core.services.queue import enqueue_after_commit
from apps.core.services.storage import ObjectTooLargeError

from ..models import (
    EXTRACTED_FIELDS,
    MAX_VENDOR_NAME_LENGTH,
    REQUIRED_FIELDS,
    FailureReason,
    Receipt,
    ReceiptCategory,
    ReceiptsSettings,
    ReceiptStatus,
)
from . import ai, autocrop, documents, image_edit
from .accounts import add_stored_bytes, get_account
from .duplicates import refresh_duplicate
from .emails import lock_inbound_email, queue_attention_email_if_settled
from .marketplaces import detect as detect_marketplace
from .pages import PageFile, list_pages
from .storage import get_storage
from .vendors import clean_name, drop_if_orphan, match_vendor

logger = logging.getLogger(__name__)

#: Below this the AI itself says it isn't sure, so a person should look (unless they already
#: filled in every required field themselves).
LOW_CONFIDENCE_THRESHOLD = 0.5

#: Delay before retry number 1, 2, 3, ... after a transient failure (the last repeats). The
#: `retry_due` job runs every 5 minutes, so there is no point in a shorter first step.
RETRY_BACKOFF = (timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2))

#: `CreditTransaction.description` is a 255-character column.
_DESCRIPTION_MAX = 255

_SAVE_FIELDS = [
    'status',
    'failure_reason',
    'attempts',
    'next_attempt_at',
    'processing_started_at',
    'last_error',
    'refunded_at',
    'processed_at',
    'ai_result',
    'ai_confidence',
    'possible_duplicate_of',
    'updated_at',
    'vendor_ref',
    'vendor_extracted',
    *EXTRACTED_FIELDS,
]


def retry_delay(failures: int) -> timedelta:
    """How long to wait after the `failures`-th transient failure."""
    return RETRY_BACKOFF[min(max(failures, 1), len(RETRY_BACKOFF)) - 1]


def enqueue_processing(receipt_id: object) -> None:
    """Queue `process_receipt` once the surrounding transaction (if any) has committed."""
    enqueue_after_commit(process_receipt, str(receipt_id))


def _description(prefix: str, receipt: Receipt) -> str:
    name = receipt.original_filename or 'email'
    return f'{prefix}: {name}'[:_DESCRIPTION_MAX]


@task(queue_name='receipts')
def process_receipt(receipt_id: str) -> None:
    process(receipt_id)


def process(receipt_id: str) -> None:
    """The body of `process_receipt`. Safe to call for any receipt in any state: it does nothing
    unless it wins the claim."""
    receipt = claim(receipt_id)
    if receipt is None:
        return
    try:
        _run(receipt)
    except Exception:
        # A bug or an unforeseen failure must not leave the receipt `processing` for the 30
        # minutes `retry_due` waits; count it as a failed try instead.
        logger.exception('Processing receipt %s failed unexpectedly', receipt.pk)
        _transient_failure(receipt.pk, receipt.attempt_id, 'Unexpected error while processing')


# -- 1. Claim and charge --------------------------------------------------------------------------


def claim(receipt_id: object) -> Receipt | None:
    """Win the right to process `receipt_id` and charge for the attempt. Returns the receipt (now
    `processing`) or `None` if it wasn't claimable or couldn't be paid for (then it is parked in
    `waiting_for_credits`)."""
    now = timezone.now()
    with transaction.atomic():
        claimed = Receipt.objects.filter(
            Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now),
            pk=receipt_id,
            status__in=[ReceiptStatus.RECEIVED, ReceiptStatus.WAITING_FOR_CREDITS],
            uploaded=True,
            deleted_at__isnull=True,
        ).update(status=ReceiptStatus.PROCESSING, processing_started_at=now, next_attempt_at=None)
        if not claimed:
            return None
        receipt = Receipt.objects.select_related('user').get(pk=receipt_id)

        if get_account(receipt.user).is_frozen:
            _park_waiting(receipt)
            return None

        if receipt.charged_attempt_id != receipt.attempt_id:
            price = ReceiptsSettings.load().price_per_file
            if price > 0:
                try:
                    spend_credits(
                        receipt.user,
                        price,
                        description=_description('Receipt processing', receipt),
                        source='receipts',
                    )
                except InsufficientCreditsError:
                    _park_waiting(receipt)
                    return None
            Receipt.objects.filter(pk=receipt.pk).update(
                charged_attempt_id=receipt.attempt_id, credits_charged=price
            )
            receipt.charged_attempt_id = receipt.attempt_id
            receipt.credits_charged = price
        return receipt


def _park_waiting(receipt: Receipt) -> None:
    Receipt.objects.filter(pk=receipt.pk).update(
        status=ReceiptStatus.WAITING_FOR_CREDITS, processing_started_at=None
    )
    receipt.status = ReceiptStatus.WAITING_FOR_CREDITS


# -- 2-3. Read, prepare, ask the AI ---------------------------------------------------------------


def _is_missing_object(exc: ClientError) -> bool:
    return str(exc.response.get('Error', {}).get('Code', '')) in ('NoSuchKey', '404', 'NotFound')


def _run(receipt: Receipt) -> None:
    config = ReceiptsSettings.load()
    attempt_id = receipt.attempt_id

    # A merged receipt (issue #383) is read as one: every page is prepared on its own (each file
    # through the sandboxed child, under its own budget) and they go to the AI together.
    pages = list_pages(receipt)
    parts: list[documents.PreparedInput] = []
    for page in pages:
        prepared_page = _prepare_page(receipt, page, config)
        if prepared_page is None:
            return
        parts.append(prepared_page)
    prepared = _combine(parts)

    categories = list(
        ReceiptCategory.objects.filter(user_id=receipt.user_id).values_list('name', flat=True)
    )
    request = ai.ExtractionRequest(
        categories=categories,
        images=[ai.ImagePart('image/jpeg', jpeg) for jpeg in prepared.images],
        text=prepared.text,
        pages=len(pages),
    )
    try:
        extracted = ai.get_client().extract(request)
    except ai.PermanentAIError as exc:
        _fail(receipt.pk, attempt_id, FailureReason.EXTRACTION_ERROR, str(exc), refund=True)
        return
    except ai.TransientAIError as exc:
        _transient_failure(receipt.pk, attempt_id, str(exc))
        return

    _apply_result(
        receipt.pk, attempt_id, extracted, marketplace=_marketplace(receipt, prepared.text)
    )


def _prepare_page(
    receipt: Receipt, page: PageFile, config: ReceiptsSettings
) -> documents.PreparedInput | None:
    """Read one stored file of the receipt and prepare it for the AI (a HEIC original also gets its
    JPEG preview stored). Returns `None` after failing the receipt (or scheduling a retry) when it
    can't be done: the caller stops."""
    attempt_id = receipt.attempt_id
    which = f' of page {page.number}' if page.number > 1 else ''
    # A shrunk file is read from its kept original while there is one (issue #391), with the crop
    # the original had: the best copy there is.
    page = page.for_reading()
    try:
        data = get_storage().get_object_bytes(
            page.file_key, max_bytes=max(config.max_file_bytes, page.size_bytes)
        )
    except ObjectTooLargeError:
        _fail(
            receipt.pk,
            attempt_id,
            FailureReason.TOO_LARGE,
            f'The stored file{which} is too large.',
        )
        return None
    except ClientError as exc:
        if _is_missing_object(exc):
            _fail(
                receipt.pk,
                attempt_id,
                FailureReason.UNREADABLE,
                f'The stored file{which} is missing.',
            )
        else:
            _transient_failure(receipt.pk, attempt_id, f'Could not read the stored file{which}')
        return None
    except BotoCoreError:
        _transient_failure(receipt.pk, attempt_id, f'Could not read the stored file{which}')
        return None

    content_type = page.content_type or documents.sniff_content_type(data, allow_text=True) or ''
    # An image the user cropped or rotated (issue #385) is read as edited: the child turns and cuts
    # the full-size image before shrinking it. The stored file and a HEIC's stored preview are
    # never edited.
    # A HEIC is edited only once its preview is stored (`image_edit.is_editable`); one without
    # is read plain, which also stores that preview.
    editable = content_type in documents.IMAGE_TYPES and (
        content_type != documents.HEIC or bool(page.preview_key)
    )
    edit = image_edit.stored(page.image_edit) if editable else {}

    # Auto-crop (issue #388): the photo is cropped to the receipt before it is read, when the
    # receipt was added with it on and this file was never tried. A HEIC with no stored preview
    # yet can't hold an edit until that preview is stored (`image_edit.is_editable`), so it is
    # located in the HEIC itself, read with that crop -- the child hands back the plain preview
    # from the same decode -- and the crop is stored and charged once the preview is: two child
    # runs, like any other photo.
    wants_crop = _wants_auto_crop(receipt, page, content_type, edit)
    pending: dict = {}
    if wants_crop and content_type == documents.HEIC and not page.preview_key:
        pending = autocrop.locate_edit(data, content_type) or {}
        if not pending:
            autocrop.store_located(receipt, page, {})  # tried: nothing found
    elif wants_crop:
        edit = autocrop.crop_page(receipt, page, data, content_type) or edit

    prepared = _prepare_data(receipt, data, content_type, pending or edit, config)
    if prepared is None:
        return None
    if prepared.preview_jpeg and not page.preview_key and not page.from_kept:
        if page.page_id is None:
            _store_preview(receipt, prepared.preview_jpeg)
        else:
            _store_page_preview(receipt, page, prepared.preview_jpeg)
    if pending:
        # `save_auto_edit` reads the page again under the receipt's lock, preview included.
        stored_edit = autocrop.store_located(receipt, page, pending)
        if stored_edit != pending:
            # Not stored (an account that can't pay, a crop made by hand meanwhile): the reading
            # must be of what the page shows. Rare: a third child run.
            prepared = _prepare_data(receipt, data, content_type, stored_edit, config)
    return prepared


def _wants_auto_crop(receipt: Receipt, page: PageFile, content_type: str, edit: dict) -> bool:
    """Whether to auto-crop this file now: **the receipt's own original upload only** -- page 1
    while no other file has been put in front of it (`first_page_source_id` is set when a merged
    file, or a reordered one, is page 1), so a file that came in by a merge is never cropped by
    the receipt's request, whatever its flag or the order of the pages --, added with auto-crop
    on, an image with no crop or rotation, never tried before (a retry, a re-run, a merge or a
    split never tries the same file twice), and the AI available."""
    return (
        page.number == 1
        and receipt.first_page_source_id is None
        and receipt.auto_crop_requested
        and not page.auto_crop_checked
        and not edit
        and content_type in documents.IMAGE_TYPES
        and autocrop.available()
    )


def _prepare_data(
    receipt: Receipt,
    data: bytes,
    content_type: str,
    edit: dict,
    config: ReceiptsSettings,
) -> documents.PreparedInput | None:
    """`documents.prepare_input` with what it raises mapped to the receipt's outcome: `None` after
    failing the receipt (or scheduling a retry) when the file can't be prepared."""
    attempt_id = receipt.attempt_id
    try:
        prepared = documents.prepare_input(
            data,
            content_type,
            max_pdf_pages=config.max_pdf_pages_to_ai,
            image_edit=edit or None,
        )
    except documents.UnsupportedDocumentError as exc:
        _fail(receipt.pk, attempt_id, FailureReason.UNSUPPORTED_TYPE, str(exc))
        return None
    except documents.DocumentTooComplexError as exc:
        # Over the memory/time budget of `documents.prepare_input` (or a hard size limit): reported
        # as too large (nothing to retry, a smaller or simpler file is the way out) and refunded
        # like any file that could not be read. Never log content, only who and why.
        logger.warning('Receipt %s is too complex to read: %s', receipt.pk, exc)
        _fail(receipt.pk, attempt_id, FailureReason.TOO_LARGE, str(exc))
        return None
    except documents.UnreadableDocumentError as exc:
        _fail(receipt.pk, attempt_id, FailureReason.UNREADABLE, str(exc))
        return None
    except documents.DocumentChildError as exc:
        # The child failed in a way that says nothing about the file (it crashed or timed out
        # without hitting a limit, was signalled from outside, could not start, or is broken):
        # not a permanent failure of this receipt. Retried like an AI outage, so a hostile file
        # still ends after `max_ai_attempts` budgets and a mistake in the setup shows up as errors
        # in the log, not as every receipt failed for good.
        logger.error('Receipt %s: reading the file failed, will retry: %s', receipt.pk, exc)
        _transient_failure(receipt.pk, attempt_id, str(exc))
        return None
    return prepared


#: A merged receipt sends the AI at most this many page images in all (shared between its pages),
#: and this much text.
MAX_AI_IMAGES = 12
MAX_AI_TEXT_CHARS = 60_000


def _image_budget(counts: list[int]) -> list[int]:
    """How many images each page may send when `counts[i]` is how many it has: the budget goes
    out one image at a time to every page that still has one, in page order, so the pages share it
    evenly and the total never passes `MAX_AI_IMAGES` (with more pages than that, the first ones
    send one each)."""
    taken = [0] * len(counts)
    left = MAX_AI_IMAGES
    while left > 0:
        progressed = False
        for index, available in enumerate(counts):
            if left > 0 and taken[index] < available:
                taken[index] += 1
                left -= 1
                progressed = True
        if not progressed:
            break
    return taken


def _combine(parts: list[documents.PreparedInput]) -> documents.PreparedInput:
    """The prepared pages as one input for the AI: the text of each page under a "[Page N]" line,
    the images in page order (the pages share `MAX_AI_IMAGES`, see `_image_budget`). One page is
    itself."""
    if len(parts) == 1:
        return parts[0]
    budget = _image_budget([len(part.images) for part in parts])
    texts = [f'[Page {number}]\n{part.text}' for number, part in enumerate(parts, 1) if part.text]
    images = [image for part, take in zip(parts, budget) for image in part.images[:take]]
    return documents.PreparedInput(text='\n\n'.join(texts)[:MAX_AI_TEXT_CHARS], images=images)


def _marketplace(receipt: Receipt, text: str) -> str | None:
    """The marketplace whose name is the vendor (`services.marketplaces`), from the email the
    receipt came in (its sender) or a forwarded `From:` line in the document's text."""
    email = receipt.inbound_email
    senders = [email.from_address, email.envelope_sender] if email is not None else []
    return detect_marketplace(senders, text)


def _store_preview(receipt: Receipt, jpeg: bytes) -> None:
    from .storage import preview_key

    key = preview_key(receipt.user_id, receipt.pk)
    get_storage().put_object(key, jpeg, content_type='image/jpeg')
    stored = Receipt.objects.filter(pk=receipt.pk, preview_key='').update(
        preview_key=key, preview_size_bytes=len(jpeg)
    )
    if stored:
        add_stored_bytes(receipt.user_id, len(jpeg))
        receipt.preview_key = key
    elif not Receipt.objects.filter(pk=receipt.pk, preview_key=key).exists():
        # The receipt was purged (or its user deleted) while we were working: nothing references
        # the object we just wrote and nothing bills it, so remove it. (If instead a concurrent run
        # stored the same key first, the row references it and it must stay.)
        try:
            get_storage().delete_object(key)
        except ClientError, BotoCoreError:
            logger.exception('Could not delete the orphaned preview %s', key)


def _store_page_preview(receipt: Receipt, page: PageFile, jpeg: bytes) -> None:
    """`_store_preview` for a page after the first (a HEIC original in a merged receipt)."""
    from ..models import ReceiptPage
    from .storage import preview_key

    key = preview_key(receipt.user_id, page.page_id)
    get_storage().put_object(key, jpeg, content_type='image/jpeg')
    stored = ReceiptPage.objects.filter(pk=page.page_id, preview_key='').update(
        preview_key=key, preview_size_bytes=len(jpeg)
    )
    if stored:
        add_stored_bytes(receipt.user_id, len(jpeg))
    elif not ReceiptPage.objects.filter(pk=page.page_id, preview_key=key).exists():
        try:
            get_storage().delete_object(key)
        except ClientError, BotoCoreError:
            logger.exception('Could not delete the orphaned preview %s', key)


# -- 4. Apply the result --------------------------------------------------------------------------


def _lock_current(receipt_id: object, attempt_id: UUID) -> Receipt | None:
    """The receipt, row-locked, if it is still `processing` this attempt (else `None`: it was
    trashed-and-purged, re-run, or already settled by another run)."""
    receipt = (
        Receipt.objects.select_for_update(of=('self',))
        .select_related('user')
        .filter(pk=receipt_id, status=ReceiptStatus.PROCESSING, attempt_id=attempt_id)
        .first()
    )
    if receipt is not None:
        # Serializes the siblings' "everyone settled?" check; see `emails.lock_inbound_email`.
        lock_inbound_email(receipt.inbound_email_id)
    return receipt


def _apply_result(
    receipt_id: object,
    attempt_id: UUID,
    extracted: ai.ExtractedReceipt,
    *,
    marketplace: str | None = None,
) -> None:
    now = timezone.now()
    settled = False
    with transaction.atomic():
        receipt = _lock_current(receipt_id, attempt_id)
        if receipt is None:
            return
        receipt.ai_result = extracted.model_dump(mode='json')
        receipt.ai_confidence = extracted.confidence
        receipt.next_attempt_at = None
        receipt.processing_started_at = None
        receipt.last_error = ''
        left_vendor_id = None

        if extracted.receipt_count > 1:
            receipt.status = ReceiptStatus.FAILED
            receipt.failure_reason = FailureReason.MULTIPLE_RECEIPTS
        elif not extracted.is_receipt or extracted.receipt_count == 0:
            receipt.status = ReceiptStatus.FAILED
            receipt.failure_reason = FailureReason.NOT_A_RECEIPT
        else:
            left_vendor_id = _fill_fields(receipt, extracted, marketplace=marketplace)
            edited = set(receipt.user_edited_fields or [])
            confident = extracted.confidence >= LOW_CONFIDENCE_THRESHOLD or all(
                name in edited for name in REQUIRED_FIELDS
            )
            if receipt.missing_required_fields or not confident:
                receipt.status = ReceiptStatus.NEEDS_REVIEW
                receipt.processed_at = None
            else:
                receipt.status = ReceiptStatus.PROCESSED
                receipt.processed_at = now
            receipt.failure_reason = ''
            settled = True
            if receipt.deleted_at is None:
                refresh_duplicate(receipt)

        receipt.save(update_fields=_SAVE_FIELDS)
        # Only now: until the row is saved it still references the vendor a re-run moved it from.
        drop_if_orphan(left_vendor_id)
        queue_attention_email_if_settled(receipt)
    if settled:
        # After the commit, so whichever of two receipts settles last sees the other as settled
        # (see `services.auto_merge`). Imported here: it imports `actions`, which imports us.
        from . import auto_merge, shrinking

        auto_merge.attempt_safely(receipt_id)
        # Then its files are shrunk, when the account says so (issue #391): after the merge, so a
        # file folded into another receipt is shrunk there.
        shrinking.queue_after_reading(receipt_id)


def _fill_fields(
    receipt: Receipt, extracted: ai.ExtractedReceipt, *, marketplace: str | None = None
) -> int | None:
    """Copy the extracted values onto `receipt`, except the fields the user edited. The vendor is
    matched to the user's own (unless they set it by hand); `vendor_extracted` always keeps what the
    AI read, or the `marketplace` the order came from (an Etsy order is filed under "Etsy", not the
    shop the AI may have read; the AI's own reading stays in `ai_result`). Returns the id of the vendor a re-run moved the receipt away from, if any: the caller
    deletes it once the receipt is saved, should nothing else use it."""
    edited = set(receipt.user_edited_fields or [])
    account = get_account(receipt.user)
    categories = {
        category.name.casefold(): category
        for category in ReceiptCategory.objects.filter(user_id=receipt.user_id)
    }
    values = {
        'amount': extracted.amount,
        'currency': extracted.currency or account.default_currency,
        'receipt_date': extracted.receipt_date,
        'document_type': extracted.document_type or '',
        'document_number': extracted.document_number or '',
        'payment_method': extracted.payment_method or '',
        'category': categories.get((extracted.category or '').casefold()),
    }
    for name, value in values.items():
        if name not in edited:
            setattr(receipt, name, value)

    vendor_read = marketplace or extracted.vendor
    receipt.vendor_extracted = clean_name(vendor_read)[:MAX_VENDOR_NAME_LENGTH]
    if 'vendor' in edited:
        return None
    left_vendor_id = receipt.vendor_ref_id
    vendor = match_vendor(receipt.user, vendor_read)
    receipt.vendor_ref = vendor
    receipt.vendor = vendor.name if vendor is not None else ''
    return left_vendor_id if left_vendor_id != receipt.vendor_ref_id else None


# -- 5-6. Failures, retries, refunds --------------------------------------------------------------


def _refund_locked(receipt: Receipt) -> None:
    """Give back what the current attempt cost, once (compare-and-swap on `refunded_at`)."""
    if not receipt.credits_charged or receipt.charged_attempt_id != receipt.attempt_id:
        return
    now = timezone.now()
    won = Receipt.objects.filter(pk=receipt.pk, refunded_at__isnull=True).update(refunded_at=now)
    if not won:
        return
    receipt.refunded_at = now
    add_credits(
        receipt.user,
        receipt.credits_charged,
        tx_type=CreditTransactionType.REFUND,
        description=_description('Receipt could not be processed', receipt),
        source='receipts',
    )


def _fail_locked(receipt: Receipt, reason: str, detail: str = '', *, refund: bool = False) -> None:
    receipt.status = ReceiptStatus.FAILED
    receipt.failure_reason = reason
    receipt.next_attempt_at = None
    receipt.processing_started_at = None
    receipt.last_error = detail[:255]
    if refund:
        _refund_locked(receipt)
    receipt.save(update_fields=_SAVE_FIELDS)
    queue_attention_email_if_settled(receipt)


def _fail(
    receipt_id: object,
    attempt_id: UUID,
    reason: str,
    detail: str = '',
    *,
    refund: bool = True,
) -> None:
    """Fail the receipt (if it is still this attempt's). By default refunds: this is for failures
    where no AI answer exists (see the module docstring)."""
    with transaction.atomic():
        receipt = _lock_current(receipt_id, attempt_id)
        if receipt is not None:
            _fail_locked(receipt, reason, detail, refund=refund)


def _retry_or_fail_locked(receipt: Receipt, detail: str) -> None:
    config = ReceiptsSettings.load()
    receipt.attempts += 1
    if receipt.attempts >= config.max_ai_attempts:
        _fail_locked(receipt, FailureReason.EXTRACTION_ERROR, detail, refund=True)
        return
    receipt.status = ReceiptStatus.RECEIVED
    receipt.next_attempt_at = timezone.now() + retry_delay(receipt.attempts)
    receipt.processing_started_at = None
    receipt.last_error = detail[:255]
    receipt.save(update_fields=_SAVE_FIELDS)


def _transient_failure(receipt_id: object, attempt_id: UUID, detail: str) -> None:
    """A try failed in a way that may work later: back off, or fail for good after the last."""
    with transaction.atomic():
        receipt = _lock_current(receipt_id, attempt_id)
        if receipt is not None:
            _retry_or_fail_locked(receipt, detail)


#: What a merged receipt is given on top of the stuck limit for each page after the first: every
#: page is prepared on its own in a child process (up to `RECEIPTS_DOCUMENT_TIMEOUT_SECONDS` each),
#: one after the other, before the single AI call, so a long read is not a lost worker.
STUCK_ALLOWANCE_PER_PAGE = timedelta(minutes=2)


def requeue_stuck(receipt_id: object, older_than: timedelta) -> bool:
    """For `retry_due`: a receipt that has been `processing` for longer than `older_than` lost its
    worker (a merged receipt is given `STUCK_ALLOWANCE_PER_PAGE` more for each page after the
    first). Count it as a failed try (so an input that keeps killing the worker ends up failed
    instead of looping forever). Returns whether it was stuck."""
    now = timezone.now()
    with transaction.atomic():
        receipt = (
            Receipt.objects.select_for_update(of=('self',))
            .select_related('user')
            .filter(
                pk=receipt_id,
                status=ReceiptStatus.PROCESSING,
                processing_started_at__lt=now - older_than,
            )
            .first()
        )
        if receipt is None:
            return False
        allowance = STUCK_ALLOWANCE_PER_PAGE * max(receipt.page_count - 1, 0)
        if receipt.processing_started_at is None or (
            receipt.processing_started_at >= now - older_than - allowance
        ):
            return False
        lock_inbound_email(receipt.inbound_email_id)
        _retry_or_fail_locked(receipt, 'Processing timed out')
        return True
