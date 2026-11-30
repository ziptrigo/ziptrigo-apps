"""Reading one W-9: charge, read the stored file, ask the AI, apply the result.

Receipts' pipeline (`apps.receipts.services.processing`: read its docstring for the long
reasoning) applied to a W-9. `process_w9(form_id)` is a `django.tasks` task on the **`receipts`
queue** -- the queue and the worker for slow document work, so a slow AI call or PDF render never
delays file transfer's emails and zip builds, and W-9 Tracker needs no worker of its own. The queue
is at-least-once and its backends don't retry, so everything here is written to be re-run safely:

1. **Claim and charge** (`claim`). One conditional `UPDATE` moves `received` /
   `waiting_for_credits` to `processing` (not before `next_attempt_at`, so a stray duplicate task
   can't skip a backoff); only the worker that wins it goes on. In the same `atomic()` it charges
   `W9Settings.price_per_file` once per `attempt_id` (`charged_attempt_id` records it, so a re-run
   of the same attempt never charges twice, while a user re-run takes a new `attempt_id` and is
   charged again). A price of 0 skips `spend_credits`. A frozen account, or not enough credits,
   parks the W-9 in `waiting_for_credits`; the `credits_added` receiver picks it up on a top-up.
2. **Prepare the input** (outside any transaction): read the object from S3, then
   `documents.prepare_input` (HEIC to JPEG, downscale, PDF text and rendered pages), which runs in
   a child process under a memory and time budget. A HEIC original also gets its JPEG preview
   stored. A file over that budget fails as `too_large` and is refunded.
3. **Call the AI** (outside any transaction, `services.ai`).
4. **Apply the result** under a row lock, only if the W-9 is still `processing` for the same
   `attempt_id` (a re-run or a purge in the meantime wins):
   - more than one form in the file: `failed` / `multiple_forms`;
   - not a W-9: `failed` / `not_a_w9`;
   - otherwise the fields are filled -- **except those the user typed** (`user_edited_fields`),
     and never the notes -- and the W-9 is `ready` when it has a vendor and a legal name and the
     reading was confident (>= `LOW_CONFIDENCE_THRESHOLD`, or the user typed the legal name), else
     `needs_review`.
   **The vendor is never filled in**: the user confirms it (`services.actions.update_w9`); a W-9
   uploaded for a vendor keeps that vendor. What the AI said is validated and masked (`ExtractedW9`,
   then `actions.clean_fields`, which refuses what a user could not type -- a whole taxpayer ID
   in free text -- and a refused field is simply left empty) and **the raw reply is not stored**.
5. **Transient errors** (timeouts, 5xx, 429, a malformed reply, a child process that failed in a way
   that says nothing about the file) put the W-9 back to `received` with `next_attempt_at` set from
   a backoff; `w9.retry_due` re-enqueues it. After `W9Settings.max_ai_attempts` it fails as
   `extraction_error`. Neither `django.tasks`'s retries nor `run_after` are used.
6. **Refunds.** When a W-9 fails *without a usable AI answer* -- retries exhausted, a permanent AI
   error, or a file that could not be read at all so no AI call was made -- the charge is returned
   (`add_credits(..., tx_type=REFUND)`, guarded by a compare-and-swap on `refunded_at`). A W-9 the
   AI *did* answer about (not a W-9, several forms, needs review) stays charged: the work was done.
"""

import logging
import uuid
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.tasks import task
from django.utils import timezone

from apps.billing.models import CreditTransactionType
from apps.billing.services import InsufficientCreditsError, add_credits, spend_credits
from apps.core.services.queue import enqueue_after_commit
from apps.core.services.storage import ObjectTooLargeError

from ..models import FailureReason, TaxClassification, W9Form, W9Settings, W9Status
from . import ai, documents, sniff
from .accounts import add_stored_bytes, get_account
from .actions import clean_fields, settled_status
from .storage import get_storage, preview_key

logger = logging.getLogger(__name__)

#: Below this the AI itself says it isn't sure, so a person should look (unless they already typed
#: the legal name themselves).
LOW_CONFIDENCE_THRESHOLD = 0.5

#: Delay before retry number 1, 2, 3, ... after a transient failure (the last repeats). The
#: `retry_due` job runs every 5 minutes, so there is no point in a shorter first step.
RETRY_BACKOFF = (timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2))

#: A W-9 `processing` for longer than this lost its worker (`w9.retry_due`).
STUCK_AFTER = timedelta(minutes=30)
#: A `received` W-9 nobody queued for this long (a queueing failure) is queued again.
UNQUEUED_AFTER = timedelta(minutes=15)
#: A W-9 queued and not yet claimed is queued again at most this often (`W9Form.queued_at`), so a
#: backed-up queue doesn't collect a task result per waiting W-9 every `retry_due` run.
REQUEUE_AFTER = timedelta(minutes=5)

#: `CreditTransaction.description` is a 255-character column.
_DESCRIPTION_MAX = 255
_NAME_IN_DESCRIPTION = 60

#: The columns the reading writes (the fields it fills, `FILLED_FIELDS`, are added below).
_BOOKKEEPING_FIELDS = [
    'status',
    'failure_reason',
    'attempt_id',
    'attempts',
    'next_attempt_at',
    'processing_started_at',
    'queued_at',
    'last_error',
    'refunded_at',
    'ai_confidence',
    'updated_at',
]
#: What the reading fills in (never `notes`, never the vendor).
FILLED_FIELDS = (
    'legal_name',
    'business_name',
    'tax_classification',
    'llc_tax_class',
    'other_classification',
    'exempt_payee_code',
    'fatca_code',
    'address',
    'tin_type',
    'tin_last4',
    'signed_on',
    'form_revision',
)
_SAVE_FIELDS = [*_BOOKKEEPING_FIELDS, *FILLED_FIELDS]


def retry_delay(failures: int) -> timedelta:
    """How long to wait after the `failures`-th transient failure."""
    return RETRY_BACKOFF[min(max(failures, 1), len(RETRY_BACKOFF)) - 1]


def enqueue_processing(form_id: object) -> None:
    """Queue `process_w9` once the surrounding transaction (if any) has committed, and note when
    (`queued_at`, which the claim clears) so `retry_due` and `queue_waiting` don't queue it again
    for `REQUEUE_AFTER`."""
    W9Form.objects.filter(pk=form_id).update(queued_at=timezone.now())
    enqueue_after_commit(process_w9, str(form_id))


def recently_queued(form: W9Form, now: datetime | None = None) -> bool:
    """Whether its reading was queued less than `REQUEUE_AFTER` ago and not yet claimed."""
    queued = form.queued_at
    return queued is not None and queued > (now or timezone.now()) - REQUEUE_AFTER


def _description(prefix: str, form: W9Form) -> str:
    name = ' '.join((form.original_filename or 'W-9').split())[:_NAME_IN_DESCRIPTION]
    return f'{prefix}: {name}'[:_DESCRIPTION_MAX]


@task(queue_name='receipts')
def process_w9(form_id: str) -> None:
    process(form_id)


def process(form_id: str) -> None:
    """The body of `process_w9`. Safe to call for any W-9 in any state: it does nothing unless it
    wins the claim. While reading is off (switched off, or the AI not configured) it reads nothing:
    a W-9 it was queued for is given up for the user to fill in (`give_up_reading`)."""
    if not ai.reading_enabled():
        give_up_reading(form_id)
        return
    form = claim(form_id)
    if form is None:
        return
    try:
        _run(form)
    except Exception:
        # A bug or an unforeseen failure must not leave the W-9 `processing` for the 30 minutes
        # `retry_due` waits; count it as a failed try instead. Never log content, only who.
        logger.exception('Reading W-9 %s failed unexpectedly', form.pk)
        _transient_failure(form.pk, form.attempt_id, 'Unexpected error while reading')


# -- 1. Claim and charge --------------------------------------------------------------------------


def claim(form_id: object) -> W9Form | None:
    """Win the right to read `form_id` and charge for the attempt. Returns the W-9 (now
    `processing`) or `None` if it wasn't claimable or couldn't be paid for (then it is parked in
    `waiting_for_credits`)."""
    now = timezone.now()
    with transaction.atomic():
        claimed = W9Form.objects.filter(
            Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now),
            pk=form_id,
            status__in=[W9Status.RECEIVED, W9Status.WAITING_FOR_CREDITS],
            uploaded=True,
            deleted_at__isnull=True,
        ).update(
            status=W9Status.PROCESSING,
            processing_started_at=now,
            next_attempt_at=None,
            queued_at=None,
        )
        if not claimed:
            return None
        form = W9Form.objects.select_related('user').get(pk=form_id)
        if form.attempt_id is None:  # a row written before reading existed
            form.attempt_id = uuid.uuid4()
            W9Form.objects.filter(pk=form.pk).update(attempt_id=form.attempt_id)

        if get_account(form.user).is_frozen:
            _park_waiting(form)
            return None

        if form.charged_attempt_id != form.attempt_id:
            price = W9Settings.load().price_per_file
            if price > 0:
                try:
                    spend_credits(
                        form.user,
                        price,
                        description=_description('W-9 Tracker: reading', form),
                        source='w9',
                    )
                except InsufficientCreditsError:
                    _park_waiting(form)
                    return None
            W9Form.objects.filter(pk=form.pk).update(
                charged_attempt_id=form.attempt_id, credits_charged=price
            )
            form.charged_attempt_id = form.attempt_id
            form.credits_charged = price
        return form


def _park_waiting(form: W9Form) -> None:
    W9Form.objects.filter(pk=form.pk).update(
        status=W9Status.WAITING_FOR_CREDITS, processing_started_at=None
    )
    form.status = W9Status.WAITING_FOR_CREDITS


# -- 2-3. Read, prepare, ask the AI ---------------------------------------------------------------


def _is_missing_object(exc: ClientError) -> bool:
    return str(exc.response.get('Error', {}).get('Code', '')) in ('NoSuchKey', '404', 'NotFound')


def _run(form: W9Form) -> None:
    config = W9Settings.load()
    storage = get_storage()
    attempt_id = form.attempt_id

    try:
        data = storage.get_object_bytes(
            form.file_key, max_bytes=max(config.max_file_bytes, form.size_bytes)
        )
    except ObjectTooLargeError:
        _fail(form.pk, attempt_id, FailureReason.TOO_LARGE, 'The stored file is too large.')
        return
    except ClientError as exc:
        if _is_missing_object(exc):
            _fail(form.pk, attempt_id, FailureReason.UNREADABLE, 'The stored file is missing.')
        else:
            _transient_failure(form.pk, attempt_id, 'Could not read the stored file')
        return
    except BotoCoreError:
        _transient_failure(form.pk, attempt_id, 'Could not read the stored file')
        return

    content_type = form.content_type or sniff.sniff_content_type(data) or ''
    try:
        prepared = documents.prepare_input(
            data, content_type, max_pdf_pages=config.max_pdf_pages_to_ai
        )
    except documents.UnsupportedDocumentError as exc:
        _fail(form.pk, attempt_id, FailureReason.UNREADABLE, str(exc))
        return
    except documents.DocumentTooComplexError as exc:
        # Over the memory/time budget of `documents.prepare_input` (or a hard size limit): not
        # corrupt, so "upload a sharper scan" would be wrong. Refunded like any file that could not
        # be read. Never log content, only who and why.
        logger.warning('W-9 %s is too complex to read: %s', form.pk, exc)
        _fail(form.pk, attempt_id, FailureReason.TOO_LARGE, str(exc))
        return
    except documents.UnreadableDocumentError as exc:
        _fail(form.pk, attempt_id, FailureReason.UNREADABLE, str(exc))
        return
    except documents.DocumentChildError as exc:
        # The child failed in a way that says nothing about the file (it crashed or timed out
        # without hitting a limit, was signalled from outside, could not start, or is broken):
        # retried like an AI outage, so a hostile file still ends after `max_ai_attempts` budgets
        # and a mistake in the setup shows up as errors in the log, not as every W-9 failed.
        logger.error('W-9 %s: reading the file failed, will retry: %s', form.pk, exc)
        _transient_failure(form.pk, attempt_id, str(exc))
        return

    if prepared.preview_jpeg and not form.preview_key:
        _store_preview(form, prepared.preview_jpeg)

    request = ai.ReadRequest(
        images=[ai.ImagePart('image/jpeg', jpeg) for jpeg in prepared.images],
        text=prepared.text,
    )
    try:
        extracted = ai.get_client().read(request)
    except ai.PermanentAIError as exc:
        _fail(form.pk, attempt_id, FailureReason.EXTRACTION_ERROR, str(exc), refund=True)
        return
    except ai.TransientAIError as exc:
        _transient_failure(form.pk, attempt_id, str(exc))
        return

    _apply_result(form.pk, attempt_id, extracted)


def _store_preview(form: W9Form, jpeg: bytes) -> None:
    """Store the JPEG made from a HEIC original (a browser can't show HEIC) next to the file, and
    count it as stored."""
    key = preview_key(form.user_id, form.pk)
    get_storage().put_object(key, jpeg, content_type='image/jpeg')
    stored = W9Form.objects.filter(pk=form.pk, preview_key='').update(
        preview_key=key, preview_size_bytes=len(jpeg)
    )
    if stored:
        add_stored_bytes(form.user_id, len(jpeg))
        form.preview_key = key
    elif not W9Form.objects.filter(pk=form.pk, preview_key=key).exists():
        # The W-9 was purged (or its user deleted) while we were working: nothing references the
        # object we just wrote and nothing bills it, so remove it. (If instead a concurrent run
        # stored the same key first, the row references it and it must stay.)
        try:
            get_storage().delete_object(key)
        except ClientError, BotoCoreError:
            logger.exception('Could not delete the orphaned W-9 preview %s', key)


# -- 4. Apply the result --------------------------------------------------------------------------


def _lock_current(form_id: object, attempt_id: UUID | None) -> W9Form | None:
    """The W-9, row-locked, if it is still `processing` this attempt (else `None`: it was purged,
    re-run, or already settled by another run)."""
    return (
        W9Form.objects.select_for_update(of=('self',))
        .select_related('user')
        .filter(pk=form_id, status=W9Status.PROCESSING, attempt_id=attempt_id)
        .first()
    )


def read_values(extracted: ai.ExtractedW9) -> dict[str, Any]:
    """The fields a reading fills, as `services.actions.clean_fields` takes them (`''` and `None`
    for what was not read), **validated by the very rules a typed value goes through**: a value
    `clean_fields` refuses (a whole taxpayer ID in the address, a classification that is no choice)
    is left empty rather than failing the reading."""
    values: dict[str, Any] = {
        name: getattr(extracted, name) if getattr(extracted, name) is not None else ''
        for name in FILLED_FIELDS
    }
    values['signed_on'] = extracted.signed_on
    for _ in range(len(values) + 1):
        try:
            return clean_fields(values)
        except ValidationError as exc:
            bad = [name for name in getattr(exc, 'error_dict', {}) if name in values]
            if not bad:  # not keyed by a field: nothing to drop precisely, so none are trusted
                return clean_fields({})
            for name in bad:
                values[name] = None if name == 'signed_on' else ''
    return clean_fields({})


def _apply_result(form_id: object, attempt_id: UUID | None, extracted: ai.ExtractedW9) -> None:
    with transaction.atomic():
        form = _lock_current(form_id, attempt_id)
        if form is None:
            return
        # What it was before this reading, for "a re-read of a W-9 the user already had in order":
        # the earlier reading's confidence, and whether it had a vendor and a legal name.
        earlier_confident = (
            form.ai_confidence is not None and form.ai_confidence >= LOW_CONFIDENCE_THRESHOLD
        )
        was_complete = form.vendor_id is not None and bool(form.legal_name.strip())
        form.ai_confidence = extracted.confidence
        form.next_attempt_at = None
        form.processing_started_at = None
        form.last_error = ''

        if extracted.form_count > 1:
            form.status = W9Status.FAILED
            form.failure_reason = FailureReason.MULTIPLE_FORMS
        elif not extracted.is_w9 or extracted.form_count == 0:
            form.status = W9Status.FAILED
            form.failure_reason = FailureReason.NOT_A_W9
        else:
            _fill_fields(form, extracted)
            edited = set(form.user_edited_fields or [])
            confident = extracted.confidence >= LOW_CONFIDENCE_THRESHOLD or 'legal_name' in edited
            # A re-read of a W-9 that was already in order (sent, or read confidently, or typed in
            # by the user) is not downgraded on this reading's confidence alone: its vendor and
            # legal name survive a reading (`_fill_fields` never blanks a field), `sent_at` stays.
            already_in_order = was_complete and (
                form.sent_at is not None or earlier_confident or 'legal_name' in edited
            )
            complete = form.vendor_id is not None and bool(form.legal_name.strip())
            form.status = (
                W9Status.READY
                if complete and (confident or already_in_order)
                else W9Status.NEEDS_REVIEW
            )
            form.failure_reason = ''
        form.save(update_fields=_SAVE_FIELDS)


def _fill_fields(form: W9Form, extracted: ai.ExtractedW9) -> None:
    """Copy the read values onto `form`, except the fields the user typed. **A field this reading
    missed (empty) keeps what the W-9 already holds**: a re-read never blanks an address or a name
    an earlier reading found and the user may have confirmed by saving."""
    edited = set(form.user_edited_fields or [])
    values = read_values(extracted)
    for name, value in values.items():
        current = getattr(form, name)
        if name not in edited and value in ('', None) and current not in ('', None):
            values[name] = current
    classification = (
        form.tax_classification if 'tax_classification' in edited else values['tax_classification']
    )
    # What only makes sense with the classification it belongs to is empty without it (the user's
    # own choice of classification decides, if they made one).
    for name, needed in (
        ('llc_tax_class', TaxClassification.LLC),
        ('other_classification', TaxClassification.OTHER),
    ):
        if classification != needed:
            values[name] = ''
    for name, value in values.items():
        if name not in edited:
            setattr(form, name, value)


# -- 5-6. Failures, retries, refunds --------------------------------------------------------------


def _refund_locked(form: W9Form, description: str = 'W-9 could not be read') -> None:
    """Give back what the current attempt cost, once (compare-and-swap on `refunded_at`)."""
    if not form.credits_charged or form.charged_attempt_id != form.attempt_id:
        return
    now = timezone.now()
    won = W9Form.objects.filter(pk=form.pk, refunded_at__isnull=True).update(refunded_at=now)
    if not won:
        return
    form.refunded_at = now
    add_credits(
        form.user,
        form.credits_charged,
        tx_type=CreditTransactionType.REFUND,
        description=_description(description, form),
        source='w9',
    )


def release_locked(form: W9Form) -> None:
    """Take a locked W-9 that is waiting to be read (or whose reading was given up) out of the
    reading: any charge for the current attempt that never produced a reading is returned, once,
    and the scheduling fields are cleared. Does not save, and does not set the status: the caller
    decides where the W-9 goes (`settled_status`)."""
    _refund_locked(form, 'W-9 reading cancelled')
    form.next_attempt_at = None
    form.processing_started_at = None
    form.queued_at = None
    form.last_error = ''


#: Failures that come without an answer from the AI: refunded when they happen (a W-9 that
#: failed so and still carries a charge is refunded when it is purged).
_REFUNDABLE_FAILURES = (
    FailureReason.UNREADABLE,
    FailureReason.TOO_LARGE,
    FailureReason.EXTRACTION_ERROR,
)


def refund_unread_locked(form: W9Form) -> bool:
    """For a locked W-9 about to be deleted for good: a charge for an attempt that never produced
    a reading (it is still waiting, or between retries, or failed without an answer and was never
    refunded) is returned, once (compare-and-swap on `refunded_at`, like every refund). A W-9 the
    AI did answer about (read, needs review, not a W-9, several forms) keeps its charge: the work
    was done. Returns whether a refund was made."""
    unread = form.status in (W9Status.RECEIVED, W9Status.WAITING_FOR_CREDITS) or (
        form.status == W9Status.FAILED and form.failure_reason in _REFUNDABLE_FAILURES
    )
    if not unread or form.refunded_at is not None:
        return False
    _refund_locked(form, 'W-9 deleted before it was read')
    return form.refunded_at is not None


def give_up_reading(form_id: object, *, stuck_after: timedelta = STUCK_AFTER) -> bool:
    """Reading is off: move a W-9 that is `received`, `waiting_for_credits` or `processing` for
    longer than `stuck_after` (its worker is gone) to where the user fills it in -- `needs_review`,
    or `ready` when it already has a vendor and a legal name -- and return what was charged for
    the attempt, once. A conditional write keyed on the status and attempt it read under the lock,
    so a worker finishing at the same moment wins. Returns whether it moved."""
    cutoff = timezone.now() - stuck_after
    with transaction.atomic():
        form = (
            W9Form.objects.select_for_update(of=('self',))
            .select_related('user')
            .filter(pk=form_id, uploaded=True)
            .first()
        )
        if form is None:
            return False
        if form.status == W9Status.PROCESSING:
            if form.processing_started_at is None or form.processing_started_at >= cutoff:
                return False  # a worker is (probably) still on it
        elif form.status not in (W9Status.RECEIVED, W9Status.WAITING_FOR_CREDITS):
            return False
        status = settled_status(has_vendor=form.vendor_id is not None, legal_name=form.legal_name)
        won = W9Form.objects.filter(
            pk=form.pk, status=form.status, attempt_id=form.attempt_id
        ).update(
            status=status,
            failure_reason='',
            next_attempt_at=None,
            processing_started_at=None,
            queued_at=None,
            last_error='',
            updated_at=timezone.now(),
        )
        if won:
            release_locked(form)
        return bool(won)


def _fail_locked(form: W9Form, reason: str, detail: str = '', *, refund: bool = False) -> None:
    form.status = W9Status.FAILED
    form.failure_reason = reason
    form.next_attempt_at = None
    form.processing_started_at = None
    form.last_error = detail[:255]
    if refund:
        _refund_locked(form)
    form.save(update_fields=_SAVE_FIELDS)


def _fail(
    form_id: object,
    attempt_id: UUID | None,
    reason: str,
    detail: str = '',
    *,
    refund: bool = True,
) -> None:
    """Fail the W-9 (if it is still this attempt's). By default refunds: this is for failures
    where no AI answer exists (see the module docstring)."""
    with transaction.atomic():
        form = _lock_current(form_id, attempt_id)
        if form is not None:
            _fail_locked(form, reason, detail, refund=refund)


def _retry_or_fail_locked(form: W9Form, detail: str) -> None:
    config = W9Settings.load()
    form.attempts += 1
    if form.attempts >= config.max_ai_attempts:
        _fail_locked(form, FailureReason.EXTRACTION_ERROR, detail, refund=True)
        return
    form.status = W9Status.RECEIVED
    form.next_attempt_at = timezone.now() + retry_delay(form.attempts)
    form.processing_started_at = None
    form.last_error = detail[:255]
    form.save(update_fields=_SAVE_FIELDS)


def _transient_failure(form_id: object, attempt_id: UUID | None, detail: str) -> None:
    """A try failed in a way that may work later: back off, or fail for good after the last."""
    with transaction.atomic():
        form = _lock_current(form_id, attempt_id)
        if form is not None:
            _retry_or_fail_locked(form, detail)


def requeue_stuck(form_id: object, older_than: timedelta) -> bool:
    """For `retry_due`: a W-9 that has been `processing` for longer than `older_than` lost its
    worker. Count it as a failed try (so an input that keeps killing the worker ends up failed
    instead of looping forever). Returns whether it was stuck."""
    cutoff = timezone.now() - older_than
    with transaction.atomic():
        form = (
            W9Form.objects.select_for_update(of=('self',))
            .select_related('user')
            .filter(pk=form_id, status=W9Status.PROCESSING, processing_started_at__lt=cutoff)
            .first()
        )
        if form is None:
            return False
        _retry_or_fail_locked(form, 'Reading timed out')
        return True
