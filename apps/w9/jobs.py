"""The three jobs `w9` registers with `apps.core.scheduler`, wired up from `apps/w9/apps.py`. The
scheduler is at-least-once, so every job is idempotent, and each does its per-row work in a
`try`/`except` that logs and carries on, so one bad row can't abort the rest of a run.

- `meter_storage` (daily): bill each account's storage; unfreeze accounts that were already frozen
  and have topped up enough for a day of storage (a fallback -- the `credits_added` receiver is the
  fast path).
- `purge_trash` (daily): delete W-9s that have been in the Trash for `trash_days`.
- `cleanup_uploads` (hourly): remove uploads never completed within 24 hours.
- `purge_shares` (daily): delete the zips of shares that are over, and shares expired for 90 days.
- `purge_share_ips` (daily): forget the IP of share downloads and of request reports after 90 days.
- `purge_requests` (daily): delete the W-9 requests that were revoked or expired 90 days ago and never fulfilled, and ones answered over 90 days ago whose W-9 has been deleted.
- `poll_inbound` (every minute) and `purge_inbound_messages` (daily: old `done` bookkeeping and old `failed`
  parked emails): the email intake (`services.inbound`),
  both doing nothing while W-9 storage isn't set up.
- `purge_exports` (daily) and `retry_exports` (every 5 minutes): the zip files of "Download files"
  (`services.exports`); while W-9 storage isn't set up the first only marks expired exports and the
  second fails and refunds the builds still running.
- `retry_due` (every 5 minutes): queue W-9s waiting for a retry, recover W-9s stuck in `processing`
  and queue ones that were never picked up (see `services.processing`).
"""

import logging

from django.db.models import Q
from django.utils import timezone

from apps.billing.services import get_storage_price_per_gb_per_day
from apps.core.services.ip_retention import clear_old_ips

from .limits import SHARE_RETENTION_AFTER_EXPIRY
from .models import (
    W9Account,
    W9Form,
    W9RequestReport,
    W9Share,
    W9ShareDownload,
    W9Status,
    ZipStatus,
)
from .services import ai, exports, inbound, lifecycle, share_zip, vendor_requests
from .services.metering import meter_account, queue_waiting, resume
from .services.processing import (
    REQUEUE_AFTER,
    STUCK_AFTER,
    UNQUEUED_AFTER,
    enqueue_processing,
    give_up_reading,
    requeue_stuck,
)
from .services.storage import get_storage, is_configured
from .services.uploads import ABANDONED_AFTER, abandon_upload

logger = logging.getLogger(__name__)


def meter_storage() -> None:
    """Daily: charge each account with stored bytes one day of storage, and give frozen accounts
    a chance to resume."""
    price = get_storage_price_per_gb_per_day()
    # Snapshot who is frozen *before* metering: an account this run freezes must not be offered
    # a resume in the same run (it would be unfrozen at once, its day forgiven).
    already_frozen = list(
        W9Account.objects.filter(frozen_at__isnull=False).values_list('pk', flat=True)
    )
    for account_pk in list(
        W9Account.objects.filter(stored_bytes__gt=0, frozen_at__isnull=True).values_list(
            'pk', flat=True
        )
    ):
        try:
            meter_account(account_pk, price)
        except Exception:
            logger.exception('meter_account failed for W-9 account %s', account_pk)

    for account_pk in already_frozen:
        try:
            resume(str(account_pk))
            queue_waiting(str(account_pk))
        except Exception:
            logger.exception('resume failed for W-9 account %s', account_pk)


def purge_trash() -> None:
    """Daily: delete the S3 objects and rows of W-9s trashed more than `trash_days` ago."""
    if not is_configured():
        return
    lifecycle.purge_trash()


def cleanup_uploads() -> None:
    """Hourly: remove W-9 uploads that were started but never completed within 24 hours."""
    if not is_configured():
        return
    cutoff = timezone.now() - ABANDONED_AFTER
    for form in list(W9Form.objects.filter(uploaded=False, created_at__lt=cutoff)[:500]):
        try:
            abandon_upload(form)
        except Exception:
            logger.exception('Could not remove the abandoned W-9 upload %s', form.pk)


def retry_due() -> None:
    """Every 5 minutes: queue W-9s waiting for a retry (a transient failure's backoff has passed),
    recover W-9s stuck in `processing` (their worker died: counted as a failed try, so an input
    that keeps killing the worker ends up failed), queue `received` ones nobody queued and the
    `waiting_for_credits` ones the balance now covers (the sweep behind the top-up receiver).
    A W-9 already queued and not yet claimed is queued again at most every `REQUEUE_AFTER`.

    **While reading is off** (switched off, or the AI is not configured) it queues nothing and
    instead moves the W-9s that were waiting to be read -- `received`, `waiting_for_credits`, and
    `processing` ones whose worker is gone -- to where the user fills them in, returning what any
    of them was charged (`processing.give_up_reading`)."""
    now = timezone.now()
    base = W9Form.objects.filter(uploaded=True, deleted_at__isnull=True)

    if not ai.reading_enabled():
        _give_up_reading(base, now)
        return

    not_just_queued = Q(queued_at__isnull=True) | Q(queued_at__lte=now - REQUEUE_AFTER)
    due = (
        base.filter(status=W9Status.RECEIVED)
        .filter(
            Q(next_attempt_at__lte=now)
            | Q(next_attempt_at__isnull=True, updated_at__lte=now - UNQUEUED_AFTER)
        )
        .filter(not_just_queued)
    )
    for form_id in list(due.values_list('pk', flat=True)):
        try:
            enqueue_processing(form_id)
        except Exception:
            logger.exception('Failed to queue W-9 %s', form_id)

    stuck = base.filter(
        status=W9Status.PROCESSING, processing_started_at__lt=now - STUCK_AFTER
    ).values_list('pk', flat=True)
    for form_id in list(stuck):
        try:
            if requeue_stuck(form_id, STUCK_AFTER):
                logger.warning('W-9 %s was stuck being read; counted as a failed try', form_id)
        except Exception:
            logger.exception('Failed to recover stuck W-9 %s', form_id)

    # `waiting_for_credits`: the top-up receiver queues these at once; this is the net under it
    # (a failed enqueue, a balance that rose another way). Frozen accounts are skipped by
    # `queue_waiting` itself; it stops at the first W-9 the balance can't cover.
    waiting_users = list(
        base.filter(status=W9Status.WAITING_FOR_CREDITS)
        .order_by()  # the model's ordering would make `distinct` distinct per row
        .values_list('user_id', flat=True)
        .distinct()
    )
    for user_id in waiting_users:
        try:
            queue_waiting(str(user_id))
        except Exception:
            logger.exception('Failed to queue the waiting W-9s of user %s', user_id)


def _give_up_reading(base, now) -> None:
    waiting = base.filter(
        Q(status__in=[W9Status.RECEIVED, W9Status.WAITING_FOR_CREDITS])
        | Q(status=W9Status.PROCESSING, processing_started_at__lt=now - STUCK_AFTER)
    )
    for form_id in list(waiting.values_list('pk', flat=True)[:500]):
        try:
            if give_up_reading(form_id):
                logger.info('Reading is off: W-9 %s was left for its owner to fill in', form_id)
        except Exception:
            logger.exception('Failed to give up reading W-9 %s', form_id)


def purge_shares() -> None:
    """Daily: delete the "download all" zip of every share that is over (expired or revoked) and
    still has one, and the shares that expired more than `SHARE_RETENTION_AFTER_EXPIRY` ago (their
    download log and recipients go with them, the zip object first). Per-share `try`/`except`, so
    one bad row doesn't stop the rest."""
    now = timezone.now()
    over = Q(revoked_at__isnull=False) | Q(expires_at__lte=now)
    if is_configured():
        leftover = W9Share.objects.filter(over).exclude(zip_status=ZipStatus.NONE, zip_key='')
        for share in list(leftover.select_related('user')[:500]):
            try:
                share_zip.discard_zip(share)
            except Exception:
                logger.exception('Could not delete the zip of share %s', share.pk)
            else:
                # A build in flight when the share ended is left to finish (and delete itself);
                # a stuck one has lost its lease: forget it so the row can go.
                W9Share.objects.filter(
                    pk=share.pk,
                    zip_status=ZipStatus.BUILDING,
                    zip_build_started_at__lte=now - share_zip.BUILD_LEASE,
                ).update(zip_status=ZipStatus.NONE, zip_key='', zip_size_bytes=0)
    cutoff = now - SHARE_RETENTION_AFTER_EXPIRY
    for share in list(W9Share.objects.filter(expires_at__lte=cutoff)[:500]):
        try:
            if is_configured():
                # Every object under the share's zip prefix: each build had a key of its own.
                get_storage().delete_prefix(share_zip.zip_prefix(share))
            share.delete()
        except Exception:
            logger.exception('Could not delete the expired share %s', share.pk)


def purge_requests() -> None:
    """Daily: delete the requests for a W-9 that were revoked or expired more than 90 days ago and
    never fulfilled, and ones answered more than 90 days ago whose W-9 has been deleted for good (a
    fulfilled one with its W-9 is kept), in batches. Errors propagate to
    `ScheduledJob.last_error`."""
    while vendor_requests.purge_ended():
        pass


def purge_share_ips() -> None:
    """Daily: set `ip` to `NULL` on download log rows older than 90 days, and `reporter_ip` on
    reports of requests older than that (the rows stay). Both always run; the first error is
    raised afterwards, so it reaches `ScheduledJob.last_error` without one starving the other."""
    error: Exception | None = None
    for queryset, field in (
        (W9ShareDownload.objects.all(), 'ip'),
        (W9RequestReport.objects.all(), 'reporter_ip'),
    ):
        try:
            clear_old_ips(queryset, field=field)
        except Exception as exc:
            logger.exception('Could not clear the old IPs of %s', queryset.model.__name__)
            error = error or exc
    if error is not None:
        raise error


def poll_inbound() -> None:
    """Every minute: look for new messages under `w9/inbound/` and queue them (see
    `services.inbound`). Errors propagate to `ScheduledJob.last_error`."""
    if not is_configured():
        return
    inbound.poll()


def purge_inbound_messages() -> None:
    """Daily: delete the bookkeeping rows (and objects) of old `done` messages that produced no
    email line, and the parked objects and rows of messages that failed more than 30 days ago (raw
    emails that may hold taxpayer IDs). Both always run; the first error is raised afterwards, so
    it reaches `ScheduledJob.last_error` without one purge starving the other."""
    if not is_configured():
        return
    error: Exception | None = None
    for purge in (inbound.purge_done_messages, inbound.purge_failed_messages):
        try:
            purge()
        except Exception as exc:
            logger.exception('%s failed', purge.__name__)
            error = error or exc
    if error is not None:
        raise error


def purge_exports() -> None:
    """Daily: expire exports past `expires_at` (their zip files are deleted) and finish deleting
    ended ones whose files are still there (issue #360, phase 5c). See
    `services.exports.expire_exports`. Without W-9 storage it only marks the expired ones, so they
    stop offering downloads; their files are deleted once storage is back."""
    if not is_configured():
        exports.expire_without_storage()
        return
    expired = exports.expire_exports()
    if expired:
        logger.info('Expired %d W-9 export(s).', expired)


def retry_exports() -> None:
    """Every 5 minutes: resume the export builds nobody is working on (a dead worker, a part whose
    backoff has passed, a task that was never queued). See `services.exports.resume_stalled`.
    Without W-9 storage nothing can be built, so the builds still running are failed and refunded
    (`services.exports.fail_without_storage`)."""
    if not is_configured():
        exports.fail_without_storage()
        return
    exports.resume_stalled()
