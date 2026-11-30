"""Receive W-9s by email (issue #360, phase 5a): from an object SES dropped in S3 to W-9s.

To-do's intake (`apps.todo.services.inbound`, itself Receipts' reproduced) for `w9/inbound/`, on the
mail-reading code shared in `apps.core.services.mail`. A vendor emails their W-9 to the user's
`w9+<code>@ziptrigo.com`; SES writes every message it accepts to `w9/inbound/<message id>` (see
`services.storage`). Nothing is pushed to us: a scheduler job polls that prefix, and the rest runs
on the `default` queue. **Everything is off while W-9 storage isn't configured** (the job does
nothing, `ingest` returns without claiming anything).

1. **`poll`** (job `w9.poll_inbound`, every minute): list up to 100 keys; each key without a
   `W9InboundMessage` row gets one (`pending`) and an `ingest_message` task, queued on commit. It
   parses nothing. It also re-queues `pending` rows that are due -- never picked up for 10
   minutes (a crash between the commit and the enqueue), or whose retry time has come -- deletes
   the object of a `done` message that is still listed (its delete failed), and finishes moving
   a `failed` message's object out of the prefix (see Retries).
2. **`ingest`** (task `ingest_message`): claim the row, download the object, parse it
   (`core.services.mail.mime`), and for each recipient that is an *active* inbox code of an active
   user do the work below, then delete the object and mark the row `done`.

   Per recipient, in this order (the first that applies decides the `W9InboundEmail.status`):

   - SES flagged it as spam / a virus (`FAIL`): `rejected_spam` / `rejected_virus`.
   - The account has a sender allowlist and the sender is not on it, or SES did not authenticate
     the address that matched (`Verdicts.vouches_for`, exactly Receipts' and To-do's rule):
     `rejected_sender`. An empty allowlist accepts anyone, with no authentication needed.
   - **Only attachments become W-9s, never the body.** No attachment of an allowed type (what the
     file *really is*, from its bytes: `W9Settings.allowed_types`) within `max_file_bytes`, tiny
     inline images (logos, signatures) not counted: `no_attachment`; when something was left out
     for its size: `rejected_too_large`.
   - A **frozen** storage account (the web refuses uploads then): nothing is stored; the email is
     `accepted` with no W-9 and the note `FROZEN_NOTE` (To-do's behaviour).
   - The daily cap (`W9Settings.max_files_per_user_per_day`, **the same counter web uploads use**,
     `accounts.take_intake_slot`) and the email sub-cap (`max_email_files_per_day`: email may take
     at most that many of the shared slots, so a flood of mail can't use up the uploads'
     allowance): files beyond either are skipped and said so in the email's `note`; none fitting
     is `rejected_cap`.
   - Otherwise one `W9Form` per file: `source='email'`, `uploaded`, the sniffed type, the SHA-256,
     the sender (`email_from`, and whether SES authenticated it), a fresh `attempt_id`, the bytes
     added to the account's `stored_bytes`. **It is read automatically (status `received`, its
     reading queued on commit, charged per W-9 as usual) only when the account has accepted senders
     set, which the sender had to match and SES to authenticate**; with "Anyone" nobody vouches for
     the sender and a reading costs credits, so the W-9 is stored as `needs_review`, nothing is
     charged, and the user chooses "Read it" on its page (the "Read again" flow with its cost
     confirmation). With reading off altogether it is `needs_review` too.

   A rejected email keeps its metadata only (from, subject, time, status, note). **No `.eml` copy
   is stored** and nothing of the body is kept.

**Retention.** A `done` message with no email line is bookkeeping and goes after
`DONE_MESSAGE_RETENTION`. A `failed` one is parked under `w9/failed/` and deleted (object first,
then the row, which takes its email lines with it) after `FAILED_MESSAGE_RETENTION`.

**Retries.** A claim bumps `attempts` and sets `next_attempt_at` to a lease. A failure puts the row
back to `pending` with a backoff (1 min, then 5 min) and the poller re-queues it when due; after
`MAX_ATTEMPTS` it is `failed`. An unrecoverable message (over the size guard, too many parts,
unparseable, object gone) fails at once. A worker that dies mid-ingest just lets the lease run out.
The final writes (`done`, `failed`, the retry schedule) only apply while `attempts` is still the
value the writing worker claimed with, so a slow worker whose lease ran out can't disturb the
one that took over.

**A failed message's object is moved** to `w9/failed/<name>` (`W9InboundMessage.failed_key`;
`s3_key` stays the original key, which identifies the message) -- it must not stay under
`w9/inbound/`, where a pile of failures would crowd new mail out of the poller's listing
(anyone can make a message fail). Admin "retry" moves it back and resets the row.

Each recipient's work is done so that "the `W9InboundEmail` row exists" means "fully done" and a
retry skips recipients already handled: the email row, the W-9 rows and the cap slots are one
transaction. The email's id and each W-9's id are derived from (message, recipient[, leaf]) with
`uuid5`, so the S3 keys are the same on every try: objects written by a try that died hard (OOM,
SIGKILL -- no cleanup ran) are overwritten by the next one instead of being orphaned. The objects
are written first, then the transaction creates the rows; if it fails the objects are deleted
again.

Delivered mail is untrusted input: everything here is bounded (raw size, number of MIME parts,
nesting depth, per-file size, header lengths, the files per user per day, rows per user per day)
and nothing from the message reaches a subject line or a key.
"""

import hashlib
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.message import Message

from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.tasks import task
from django.utils import timezone

from apps.accounts.models import User
from apps.core.services.mail import mime
from apps.core.services.mail.addresses import matches_allowlist
from apps.core.services.mail.images import IMAGE_TYPES, image_dimensions
from apps.core.services.queue import enqueue_after_commit
from apps.core.services.storage import ObjectTooLargeError

from ..limits import INLINE_IMAGE_MIN_PX
from ..models import (
    FormSource,
    W9Account,
    W9Form,
    W9InboundEmail,
    W9InboundEmailStatus,
    W9InboundMessage,
    W9InboundMessageStatus,
    W9InboxCode,
    W9Settings,
    W9Status,
)
from . import ai, sniff
from .accounts import (
    add_stored_bytes,
    email_slots_remaining,
    intake_slots_remaining,
    take_intake_slot,
)
from .errors import DailyLimitExceededError
from .processing import enqueue_processing
from .storage import INBOUND_PREFIX, failed_key_for, file_key, get_storage, is_configured
from .uploads import clean_filename

logger = logging.getLogger(__name__)

#: Keys listed per poll.
POLL_BATCH = 100
#: A `pending` message nobody has claimed for this long was probably never queued.
PENDING_STALE_AFTER = timedelta(minutes=10)

#: A `done` message that produced no `W9InboundEmail` (mail for an unknown or retired code, a
#: message nobody wanted) is only a bookkeeping row; it is deleted after this long, measured from
#: when it went `done` (`processed_at`). One that did produce an email stays, since the user sees
#: that email (and deleting the message would cascade).
#: **Keep this well above the expiry the `infra` repo puts on `w9/inbound/`** (14 days, like
#: Receipts' and To-do's): `poll` registers any key under that prefix it has no row for, so a row
#: may only go once its object is gone. `purge_done_messages` deletes the object itself before the
#: row; the expiry is the second guard, for an object that is somehow still there.
DONE_MESSAGE_RETENTION = timedelta(days=30)
#: A message that could not be processed is parked under `w9/failed/` for the admin to retry. It is
#: a raw email, with whatever full taxpayer IDs its attachments hold, so it must not be kept
#: forever: `purge_failed_messages` deletes the parked object and the row this long after it
#: failed. **The `infra` repo's lifecycle expiry on `w9/failed/` (35 days) is the second guard and
#: must stay above this**, so the job normally deletes first and the row never points at a vanished
#: object for long.
FAILED_MESSAGE_RETENTION = timedelta(days=30)
#: The note of an email whose files were not stored because the account's storage is paused (like
#: To-do's: the web refuses uploads then too).
FROZEN_NOTE = 'files skipped: storage is paused'
#: The note of an email whose W-9s were stored but not read, because nothing vouches for who sent
#: them (no accepted senders are set) and a reading costs credits.
NOT_READ_NOTE = 'Not read automatically: no accepted senders are set.'
#: Rows per batch: short transactions and small WAL bursts on a table that was never pruned.
PURGE_BATCH = 1000
#: Don't queue the same message again within this window (a slow queue would otherwise collect a
#: duplicate task per message per poll).
REQUEUE_THROTTLE = timedelta(minutes=5)
#: How long a claim holds the message before a crashed worker's claim counts as abandoned.
CLAIM_LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 3
#: Delay before try number 2 and 3.
RETRY_BACKOFF = (timedelta(minutes=1), timedelta(minutes=5))
#: SES accepts messages up to 40 MB; nothing bigger is ever read into memory.
MAX_RAW_BYTES = 40 * 1024 * 1024
MAX_ERROR_CHARS = 2000
#: The window the per-user `max_inbound_rows_per_day` ceiling counts rows over.
ROWS_WINDOW = timedelta(hours=24)
#: How often the plan for the daily cap is made again when another upload takes slots meanwhile.
STORE_ROUNDS = 3

#: Namespace of the deterministic ids (`email_id_for`, `form_id_for`). Random, and fixed forever:
#: changing it would change the keys a retry writes.
_ID_NAMESPACE = uuid.UUID('6d0f4a1e-93b7-4c52-a8e0-2f51c7d3b946')

_EXTENSIONS = {
    sniff.PDF: '.pdf',
    sniff.JPEG: '.jpg',
    sniff.PNG: '.png',
    sniff.WEBP: '.webp',
    sniff.HEIC: '.heic',
}


class PermanentIngestError(Exception):
    """A message that can never be ingested, however often it is retried (the row fails at once)."""


class _SlotsChangedError(Exception):
    """Another upload took daily-cap slots between the plan and the transaction: plan again."""


def email_id_for(message_id: int, recipient: str) -> uuid.UUID:
    """The id of the `W9InboundEmail` for one recipient of one message: the same on every try."""
    return uuid.uuid5(_ID_NAMESPACE, f'email:{message_id}:{recipient}')


def form_id_for(message_id: int, recipient: str, leaf_index: int) -> uuid.UUID:
    """The id of the `W9Form` made from one part of one message for one recipient."""
    return uuid.uuid5(_ID_NAMESPACE, f'form:{message_id}:{recipient}:{leaf_index}')


# -- 1. Polling ---------------------------------------------------------------------------------


def poll() -> None:
    """One run of the `w9.poll_inbound` job. Keep it light: one S3 listing, a few queries."""
    storage = get_storage()
    keys = [
        key
        for key in storage.list_keys(INBOUND_PREFIX, max_keys=POLL_BATCH)
        if key != INBOUND_PREFIX and not key.endswith('/')
    ]
    known = {m.s3_key: m for m in W9InboundMessage.objects.filter(s3_key__in=keys)}
    for key in keys:
        try:
            message = known.get(key)
            if message is None:
                _register(key)
            elif message.status == W9InboundMessageStatus.DONE:
                # Done, but the delete after it failed: finish it.
                delete_inbound_object(key)
            elif message.status == W9InboundMessageStatus.FAILED:
                # Failed, but the move out of this prefix didn't finish: finish it.
                park_failed_object(message)
        except Exception:
            logger.exception('Could not handle inbound key %s', key)
    _requeue_due()


def purge_done_messages() -> int:
    """Delete `done` messages older than `DONE_MESSAGE_RETENTION` (from `processed_at`, else
    `created_at` for a row without one) that have no `W9InboundEmail`, in batches. `pending` and
    `failed` ones are never touched (a failed one is parked for the admin to retry).

    A batch's S3 objects are deleted before its rows (a missing key is a no-op): a row that is gone
    while its object is not would be registered and ingested again by `poll`. A storage error
    propagates, leaving the rows for the next run, and the scheduler records it as the job's
    `last_error`. Idempotent; returns how many rows went."""
    cutoff = timezone.now() - DONE_MESSAGE_RETENTION
    total = 0
    while True:
        batch = list(
            W9InboundMessage.objects.filter(
                Q(processed_at__lte=cutoff) | Q(processed_at__isnull=True, created_at__lte=cutoff),
                status=W9InboundMessageStatus.DONE,
                emails__isnull=True,
            ).values_list('pk', 's3_key', 'failed_key')[:PURGE_BATCH]
        )
        if not batch:
            return total
        keys = [key for _, s3_key, failed_key in batch for key in (s3_key, failed_key) if key]
        get_storage().delete_objects(keys)
        # Re-check "no emails" in the delete itself: the FK cascades, and a row that gained an
        # email since the read above must not take it along.
        total += W9InboundMessage.objects.filter(
            pk__in=[pk for pk, _, _ in batch], emails__isnull=True
        ).delete()[0]


def purge_failed_messages() -> int:
    """Delete `failed` messages older than `FAILED_MESSAGE_RETENTION` (from when they failed,
    `processed_at`, else `created_at`), in batches: the parked object (`failed_key`) and the
    original (`s3_key`, in case the move out of the polled prefix never finished) first, then the
    row. The row takes the `W9InboundEmail` lines it had made before failing along (the W-9s keep
    existing: `W9Form.inbound_email` is `SET_NULL`).

    A message that fails holds a raw email, with whatever taxpayer IDs its attachments carry, and
    anyone can make one fail, so it must not be kept forever. A storage error propagates, leaving
    the rows for the next run (and the scheduler records it as the job's `last_error`): a row
    whose object is still there would be a leak nobody can see. Idempotent; returns how many rows
    went."""
    cutoff = timezone.now() - FAILED_MESSAGE_RETENTION
    total = 0
    while True:
        batch = list(
            W9InboundMessage.objects.filter(
                Q(processed_at__lte=cutoff) | Q(processed_at__isnull=True, created_at__lte=cutoff),
                status=W9InboundMessageStatus.FAILED,
            ).values_list('pk', 's3_key', 'failed_key')[:PURGE_BATCH]
        )
        if not batch:
            return total
        keys = [key for _, s3_key, failed_key in batch for key in (s3_key, failed_key) if key]
        get_storage().delete_objects(keys)
        # Only the rows still `failed`: one retried from the admin meanwhile is pending again (its
        # object was moved back, and the next retry will say it is missing).
        deleted = W9InboundMessage.objects.filter(
            pk__in=[pk for pk, _, _ in batch], status=W9InboundMessageStatus.FAILED
        ).delete()[1]
        total += deleted.get('w9.W9InboundMessage', 0)


def _register(key: str) -> None:
    with transaction.atomic():
        message, created = W9InboundMessage.objects.get_or_create(
            s3_key=key, defaults={'queued_at': timezone.now()}
        )
        if created:
            enqueue_after_commit(ingest_message, message.pk)


def _requeue_due() -> None:
    """Queue `pending` messages whose time has come: never claimed and old, or a retry that is due.
    (A claimed message holds a lease in `next_attempt_at`, so it only shows up here once the lease
    has run out.)"""
    now = timezone.now()
    due = (
        W9InboundMessage.objects.filter(status=W9InboundMessageStatus.PENDING)
        .filter(
            Q(next_attempt_at__lte=now)
            | Q(next_attempt_at__isnull=True, created_at__lte=now - PENDING_STALE_AFTER)
        )
        .filter(Q(queued_at__isnull=True) | Q(queued_at__lte=now - REQUEUE_THROTTLE))
        .order_by('created_at')
        .values_list('pk', flat=True)[:POLL_BATCH]
    )
    for message_id in list(due):
        try:
            queue_message(message_id)
        except Exception:
            logger.exception('Could not queue inbound message %s', message_id)


def queue_message(message_id: int) -> None:
    """Stamp the message as just queued and queue `ingest_message` for it (now, not on commit:
    call it outside a transaction or from one that has the row committed)."""
    W9InboundMessage.objects.filter(pk=message_id).update(queued_at=timezone.now())
    ingest_message.enqueue(message_id)


def delete_inbound_object(key: str) -> None:
    try:
        get_storage().delete_object(key)
    except ClientError, BotoCoreError:
        logger.exception('Could not delete the inbound object %s', key)


def park_failed_object(message: W9InboundMessage) -> None:
    """Move a failed message's object out of the polled prefix: copy it to `w9/failed/...`,
    record where, delete the original. Idempotent and safe to interrupt (the copy is repeated, the
    record only ever points at an object that exists); a failure is logged and the poller tries
    again. Nothing to do if the object is already gone."""
    destination = message.failed_key or failed_key_for(message.s3_key)
    try:
        get_storage().copy_object(message.s3_key, destination)
    except ClientError as exc:
        if not _is_missing(exc):
            logger.exception('Could not move the failed object %s', message.s3_key)
        return
    except BotoCoreError:
        logger.exception('Could not move the failed object %s', message.s3_key)
        return
    W9InboundMessage.objects.filter(pk=message.pk).update(failed_key=destination)
    delete_inbound_object(message.s3_key)


def reset_message_for_retry(message: W9InboundMessage) -> bool:
    """Put a `failed` message back to `pending` with a fresh attempt count and queue it, for the
    admin's "retry" action: its object is moved back to where SES put it first. Returns whether
    anything changed. (`created_at` is left alone.)"""
    current = W9InboundMessage.objects.filter(
        pk=message.pk, status=W9InboundMessageStatus.FAILED
    ).first()
    if current is None:
        return False
    if current.failed_key:
        try:
            get_storage().copy_object(current.failed_key, current.s3_key)
        except ClientError as exc:
            if not _is_missing(exc):
                logger.exception('Could not move %s back for a retry', current.failed_key)
                return False
            # Not there: either it was never parked or it is already back; the ingest will say.
        except BotoCoreError:
            logger.exception('Could not move %s back for a retry', current.failed_key)
            return False
    changed = W9InboundMessage.objects.filter(
        pk=current.pk, status=W9InboundMessageStatus.FAILED
    ).update(
        status=W9InboundMessageStatus.PENDING,
        attempts=0,
        last_error='',
        failed_key='',
        processed_at=None,
        next_attempt_at=None,
        queued_at=timezone.now(),
    )
    if changed:
        if current.failed_key:
            delete_inbound_object(current.failed_key)
        enqueue_after_commit(ingest_message, current.pk)
    return bool(changed)


# -- 2. Ingesting -------------------------------------------------------------------------------


@task(queue_name='default')
def ingest_message(message_id: int) -> None:
    ingest(message_id)


def ingest(message_id: int, *, recipients: Sequence[str] | None = None) -> None:
    """The body of `ingest_message`; never raises (a failure is recorded on the row, which is the
    retry mechanism -- the queue backends don't retry). `recipients`, when given, replaces the
    recipients found in the message's headers (the management command's `--to`). Does nothing
    while W-9 storage isn't set up (the message stays `pending`, unclaimed)."""
    if not is_configured():
        return
    message = _claim(message_id)
    if message is None:
        return
    try:
        _ingest_claimed(message, recipients)
    except PermanentIngestError as exc:
        logger.error('Inbound message %s cannot be ingested: %s', message.s3_key, exc)
        _mark_failed(message, str(exc))
    except Exception as exc:
        logger.exception('Ingesting inbound message %s failed', message.s3_key)
        _record_failure(message, exc)


def _claim(message_id: int) -> W9InboundMessage | None:
    """Win the right to ingest the message: one conditional `UPDATE` (pending and not before its
    `next_attempt_at`) that also counts the attempt and takes the lease."""
    now = timezone.now()
    claimed = W9InboundMessage.objects.filter(
        Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now),
        pk=message_id,
        status=W9InboundMessageStatus.PENDING,
    ).update(attempts=F('attempts') + 1, next_attempt_at=now + CLAIM_LEASE)
    if not claimed:
        return None
    message = W9InboundMessage.objects.get(pk=message_id)
    if message.attempts > MAX_ATTEMPTS:
        # Claimed over and over without ever finishing or recording a failure: the worker keeps
        # dying on it. Stop.
        _mark_failed(message, 'Gave up: the ingest was interrupted too many times.')
        return None
    return message


def _mark_failed(message: W9InboundMessage, error: str) -> None:
    """Fail the message for good (only if the caller still holds the claim) and move its object out
    of the polled prefix."""
    updated = W9InboundMessage.objects.filter(
        pk=message.pk, status=W9InboundMessageStatus.PENDING, attempts=message.attempts
    ).update(
        status=W9InboundMessageStatus.FAILED,
        last_error=error[:MAX_ERROR_CHARS],
        next_attempt_at=None,
        processed_at=timezone.now(),
    )
    if updated:
        park_failed_object(message)


def _record_failure(message: W9InboundMessage, exc: Exception) -> None:
    error = f'{type(exc).__name__}: {exc}'
    if message.attempts >= MAX_ATTEMPTS:
        _mark_failed(message, error)
        return
    delay = RETRY_BACKOFF[min(message.attempts, len(RETRY_BACKOFF)) - 1]
    W9InboundMessage.objects.filter(
        pk=message.pk, status=W9InboundMessageStatus.PENDING, attempts=message.attempts
    ).update(
        last_error=error[:MAX_ERROR_CHARS],
        next_attempt_at=timezone.now() + delay,
        queued_at=None,
    )


def _mark_done(message: W9InboundMessage) -> bool:
    """Mark the message done, if the caller still holds the claim. Returns whether it did."""
    return bool(
        W9InboundMessage.objects.filter(
            pk=message.pk, status=W9InboundMessageStatus.PENDING, attempts=message.attempts
        ).update(
            status=W9InboundMessageStatus.DONE,
            processed_at=timezone.now(),
            next_attempt_at=None,
            last_error='',
        )
    )


def _is_missing(exc: ClientError) -> bool:
    return str(exc.response.get('Error', {}).get('Code', '')) in ('NoSuchKey', '404', 'NotFound')


def _inbound_address() -> str:
    return settings.W9_INBOUND_ADDRESS


def _ingest_claimed(message: W9InboundMessage, override: Sequence[str] | None) -> None:
    storage = get_storage()
    try:
        raw = storage.get_object_bytes(message.s3_key, max_bytes=MAX_RAW_BYTES)
    except ObjectTooLargeError as exc:
        raise PermanentIngestError(f'The message is over {MAX_RAW_BYTES} bytes.') from exc
    except ClientError as exc:
        if not _is_missing(exc):
            raise
        if message.emails.exists():
            # A previous try did the work and removed the object before it could say so.
            _mark_done(message)
            return
        raise PermanentIngestError('The inbound object is missing.') from exc

    try:
        parsed = mime.parse_message(raw)
        scan = (
            mime.recipients_from_addresses(list(override), inbound_address=_inbound_address())
            if override is not None
            else mime.scan_recipients(parsed, inbound_address=_inbound_address())
        )
        context = _Context(message=message, parsed=parsed)
    except mime.MessageTooLargeError as exc:
        raise PermanentIngestError(str(exc)) from exc
    except Exception as exc:
        raise PermanentIngestError(f'The message could not be parsed: {exc}') from exc

    if not scan.matches:
        logger.info(
            'Inbound message %s has no inbox recipient (looked at %s)',
            message.s3_key,
            ', '.join(scan.seen[:5]) or 'nothing',
        )
    for recipient in scan.matches:
        _ingest_for_recipient(context, recipient)

    if _mark_done(message):
        delete_inbound_object(message.s3_key)


# -- Per recipient ------------------------------------------------------------------------------


@dataclass
class _Context:
    """What is the same for every recipient of one message. The (costly) analysis of the parts
    is made lazily, once."""

    message: W9InboundMessage
    parsed: Message
    verdicts: mime.Verdicts = field(init=False)
    from_address: str = field(init=False)
    envelope_sender: str = field(init=False)
    subject: str = field(init=False)
    received_at: datetime = field(init=False)
    _analysis: mime.Analysis | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.verdicts = mime.read_verdicts(self.parsed)
        self.from_address = mime.from_address(self.parsed)
        self.envelope_sender = mime.envelope_sender(self.parsed)
        self.subject = mime.subject(self.parsed)
        self.received_at = mime.received_at(self.parsed)

    def analysis(self, config: W9Settings) -> mime.Analysis:
        """Which parts are W-9 files: attachments whose **sniffed** type is an allowed one, within
        the size limit, tiny inline images skipped. No body is chosen (`html_to_text` is not
        given): a W-9 is never made from the text of an email."""
        if self._analysis is None:
            self._analysis = mime.analyze(
                self.parsed,
                allowed_types=config.allowed_types_list(),
                max_file_bytes=config.max_file_bytes,
                min_inline_image_px=INLINE_IMAGE_MIN_PX,
                sniff=sniff.sniff_content_type,
                image_dimensions=image_dimensions,
                image_types=IMAGE_TYPES,
            )
        return self._analysis


@dataclass
class _File:
    """One attachment about to become a W-9."""

    leaf_index: int
    filename: str
    content_type: str
    data: bytes
    form_id: uuid.UUID


def _filename(info: mime.AttachmentInfo) -> str:
    name = mime.clean_text(info.filename, 255)
    return clean_filename(name) if name else f'w9{_EXTENSIONS.get(info.content_type, "")}'


def _megabytes(size: int) -> str:
    return f'{size / (1024 * 1024):.1f}'.removesuffix('.0')


def _ingest_for_recipient(context: _Context, recipient: mime.InboxRecipient) -> None:
    message = context.message
    if W9InboundEmail.objects.filter(message=message, recipient=recipient.address).exists():
        return  # a previous try finished this recipient
    inbox = W9InboxCode.objects.select_related('account__user').filter(code=recipient.code).first()
    if inbox is None:
        logger.info('Inbound %s: unknown inbox code %s, dropped', message.s3_key, recipient.code)
        return
    if not inbox.active:
        logger.info('Inbound %s: retired inbox code %s, dropped', message.s3_key, recipient.code)
        return
    account = inbox.account
    user = account.user
    if user.status != User.STATUS_ACTIVE or not user.is_active:
        logger.info(
            'Inbound %s: user of code %s is not active, dropped', message.s3_key, recipient.code
        )
        return

    config = W9Settings.load()
    email = W9InboundEmail(
        id=email_id_for(message.pk, recipient.address),
        user=user,
        message=message,
        recipient=recipient.address,
        from_address=mime.clean_text(context.from_address, 320),
        envelope_sender=mime.clean_text(context.envelope_sender, 320),
        subject=context.subject,
        received_at=context.received_at,
    )

    email.sender_authenticated = _authenticated(context)
    rejection = _rejection(context, account)
    if rejection is not None:
        email.status, email.note = rejection
        _record_unaccepted(email, user, config, message.s3_key)
        return

    analysis = context.analysis(config)
    files = [
        _File(
            info.index,
            _filename(info),
            info.content_type,
            info.data,
            form_id_for(message.pk, recipient.address, info.index),
        )
        for info in analysis.eligible
    ]
    if not files:
        if analysis.too_large:
            email.status = W9InboundEmailStatus.REJECTED_TOO_LARGE
            email.note = f'A file is over the {_megabytes(config.max_file_bytes)} MB limit.'
        else:
            email.status = W9InboundEmailStatus.NO_ATTACHMENT
            email.note = f'No {config.allowed_types_text()} file attached.'
        _record_unaccepted(email, user, config, message.s3_key)
        return

    if account.is_frozen:
        # The web refuses uploads while storage is unpaid, and the days a frozen account holds are
        # never billed: store nothing, or a forgotten account would keep collecting objects at our
        # cost. (To-do's rule.)
        email.status = W9InboundEmailStatus.ACCEPTED
        email.note = FROZEN_NOTE
        _record_unaccepted(email, user, config, message.s3_key)
        return

    # A reading costs credits: only an email from a sender the user listed (and SES authenticated:
    # `_rejection` already checked) is read without being asked to.
    auto_read = bool(account.sender_allowlist)
    _store(context, config, user, email, analysis, files, auto_read=auto_read)


def _cap_reason(user: User, config: W9Settings) -> str:
    """Which cap is the binding one, in words for the email's note."""
    total_left = intake_slots_remaining(user, config.max_files_per_user_per_day)
    if email_slots_remaining(user, config.max_email_files_per_day) < total_left:
        return f'limit of {config.max_email_files_per_day} W-9s a day by email reached.'
    return f'daily limit of {config.max_files_per_user_per_day} W-9s reached.'


def _store(
    context: _Context,
    config: W9Settings,
    user: User,
    email: W9InboundEmail,
    analysis: mime.Analysis,
    files: list[_File],
    *,
    auto_read: bool,
) -> None:
    """Store the files (as many as the daily caps allow) and create the rows.

    The objects are written first, outside any transaction; then one short transaction takes the
    cap slots (locking the account row only for its own duration), creates the rows and adds the
    bytes. If the transaction fails the objects are deleted again. The number of files is planned
    from an unlocked look at the caps; if another upload takes slots in between, the plan is made
    again, **keeping the objects already written** (their keys are the same on every try) and
    deleting only those the new plan no longer includes."""
    limit = config.max_files_per_user_per_day
    email_limit = config.max_email_files_per_day
    storage = get_storage()
    written: set[str] = set()
    try:
        for _ in range(STORE_ROUNDS):
            planned = files[: intake_slots_remaining(user, limit, email_limit)]
            _discard(storage, written - {file_key(user.pk, item.form_id) for item in planned})
            reason = _cap_reason(user, config)
            if not planned:
                email.status = W9InboundEmailStatus.REJECTED_CAP
                email.note = reason[0].upper() + reason[1:]
                _record_unaccepted(email, user, config, context.message.s3_key)
                return
            try:
                _store_round(
                    context,
                    config,
                    user,
                    email,
                    analysis,
                    files,
                    planned,
                    reason,
                    written,
                    auto_read=auto_read,
                )
            except _SlotsChangedError:
                continue
            return
        raise RuntimeError('The daily W-9 cap kept changing while storing; will retry.')
    except BaseException:
        # Another worker may have finished this very recipient meanwhile (the keys are the same
        # for both of us): then the objects are its, and must stay.
        if not W9InboundEmail.objects.filter(
            message=email.message, recipient=email.recipient
        ).exists():
            _discard(storage, written)
        raise


def _discard(storage, keys: set[str]) -> None:
    """Delete objects this ingest wrote and no longer needs, forgetting them. A failure is logged
    (the object is then orphaned, unbilled: it goes with the user's prefix)."""
    for key in list(keys):
        try:
            storage.delete_object(key)
        except ClientError, BotoCoreError:
            logger.exception('Could not delete the orphaned object %s', key)
        keys.discard(key)


def _store_round(
    context: _Context,
    config: W9Settings,
    user: User,
    email: W9InboundEmail,
    analysis: mime.Analysis,
    files: list[_File],
    planned: list[_File],
    reason: str,
    written: set[str],
    *,
    auto_read: bool,
) -> None:
    """One try at storing `planned`. `written` holds the keys already put in the bucket by earlier
    rounds of this ingest; it gains the ones this round writes and is the caller's to clean up."""
    notes = []
    if len(planned) < len(files):
        notes.append(f'{len(files) - len(planned)} of {len(files)} files skipped: {reason}')
    if analysis.too_large:
        notes.append(
            f'{len(analysis.too_large)} file(s) over the {_megabytes(config.max_file_bytes)} MB '
            'limit skipped.'
        )
    unsupported = [a for a in analysis.attachments if a.skip == mime.SKIP_UNSUPPORTED]
    if unsupported:
        notes.append(f'{len(unsupported)} file(s) of another type skipped.')
    reading = auto_read and ai.reading_enabled(config)
    if not auto_read and ai.reading_enabled(config):
        notes.append(NOT_READ_NOTE)
    email.status = W9InboundEmailStatus.ACCEPTED
    email.note = ' '.join(notes)[:255]

    storage = get_storage()
    for item in planned:
        key = file_key(user.pk, item.form_id)
        if key in written:
            continue
        storage.put_object(key, item.data, content_type=item.content_type)
        written.add(key)

    with transaction.atomic():
        for _ in planned:
            try:
                take_intake_slot(
                    user,
                    config.max_files_per_user_per_day,
                    email_limit=config.max_email_files_per_day,
                )
            except DailyLimitExceededError:
                raise _SlotsChangedError from None
        email.save(force_insert=True)
        W9Form.objects.bulk_create(
            W9Form(
                id=item.form_id,
                user=user,
                source=FormSource.EMAIL,
                inbound_email=email,
                email_from=email.from_address,
                email_from_authenticated=email.sender_authenticated,
                original_filename=item.filename,
                content_type=item.content_type,
                file_key=file_key(user.pk, item.form_id),
                size_bytes=len(item.data),
                sha256=hashlib.sha256(item.data).hexdigest(),
                uploaded=True,
                # What `complete_upload` sets: this attempt is the one `processing.claim` charges
                # for (never the fallback for a row from before reading existed).
                attempt_id=uuid.uuid4(),
                status=W9Status.RECEIVED if reading else W9Status.NEEDS_REVIEW,
            )
            for item in planned
        )
        add_stored_bytes(user.pk, sum(len(item.data) for item in planned))
        if reading:
            for item in planned:
                enqueue_processing(item.form_id)


def _record_unaccepted(
    email: W9InboundEmail, user: User, config: W9Settings, source_key: str
) -> None:
    """Save the row of an email that stored nothing (rejected, nothing attached) -- unless the
    user already has `max_inbound_rows_per_day` rows from the last 24 hours, in which case it is
    only logged: a flood of junk must not fill someone's inbound list or the database. (Not saving
    it means a retry decides again, harmlessly.)"""
    recent = W9InboundEmail.objects.filter(
        user=user, created_at__gte=timezone.now() - ROWS_WINDOW
    ).count()
    if recent >= config.max_inbound_rows_per_day:
        logger.info(
            'Inbound %s: %s email for user %s not recorded (%s rows in the last 24h)',
            source_key,
            email.status,
            user.pk,
            recent,
        )
        return
    email.save(force_insert=True)


def _is_listed(allowlist: Sequence[str], address: str) -> bool:
    return bool(address) and matches_allowlist(allowlist, address)


def _authenticated(context: _Context) -> bool:
    """Whether SES authenticated the address a page will present as the sender: the `From`
    address (DMARC for its domain, else an aligned DKIM signature, or SPF when it is also the
    envelope sender). Recorded on the email and the W-9, whatever the allowlist says -- an empty
    one accepts anyone, authenticated or not, and a page must not present an unproven `From` as
    who sent it. (The allowlist decision is `_rejection`'s.)"""
    from_address = context.from_address.lower()

    def is_from(address: str) -> bool:
        return bool(from_address) and address.lower() == from_address

    return context.verdicts.vouches_for(
        from_address=context.from_address,
        envelope_sender=context.envelope_sender,
        is_listed=is_from,
    )


def _rejection(context: _Context, account: W9Account) -> tuple[str, str] | None:
    verdicts = context.verdicts
    if verdicts.spam_failed:
        return W9InboundEmailStatus.REJECTED_SPAM, 'Flagged as spam.'
    if verdicts.virus_failed:
        return W9InboundEmailStatus.REJECTED_VIRUS, 'Flagged as a virus.'
    allowlist = account.sender_allowlist
    if allowlist:

        def is_listed(address: str) -> bool:
            return _is_listed(allowlist, address)

        if not (is_listed(context.from_address) or is_listed(context.envelope_sender)):
            return W9InboundEmailStatus.REJECTED_SENDER, 'The sender is not on the accepted list.'
        if not verdicts.vouches_for(
            from_address=context.from_address,
            envelope_sender=context.envelope_sender,
            is_listed=is_listed,
        ):
            return (
                W9InboundEmailStatus.REJECTED_SENDER,
                'The sender could not be verified (no SPF pass for the envelope sender, or no '
                'DMARC or DKIM pass for the From domain).',
            )
    return None


__all__ = [
    'MAX_ATTEMPTS',
    'MAX_RAW_BYTES',
    'PermanentIngestError',
    'email_id_for',
    'form_id_for',
    'ingest',
    'ingest_message',
    'poll',
    'purge_done_messages',
    'purge_failed_messages',
    'reset_message_for_retry',
]
