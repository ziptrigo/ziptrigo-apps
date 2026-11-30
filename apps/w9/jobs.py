"""The three jobs `w9` registers with `apps.core.scheduler`, wired up from `apps/w9/apps.py`. The
scheduler is at-least-once, so every job is idempotent, and each does its per-row work in a
`try`/`except` that logs and carries on, so one bad row can't abort the rest of a run.

- `meter_storage` (daily): bill each account's storage; unfreeze accounts that were already frozen
  and have topped up enough for a day of storage (a fallback -- the `credits_added` receiver is the
  fast path).
- `purge_trash` (daily): delete W-9s that have been in the Trash for `trash_days`.
- `cleanup_uploads` (hourly): remove uploads never completed within 24 hours.
- `retry_due` (every 5 minutes): queue W-9s waiting for a retry, recover W-9s stuck in `processing`
  and queue ones that were never picked up (see `services.processing`).
"""

import logging

from django.db.models import Q
from django.utils import timezone

from apps.billing.services import get_storage_price_per_gb_per_day

from .models import W9Account, W9Form, W9Status
from .services import ai, lifecycle
from .services.metering import meter_account, queue_waiting, resume
from .services.processing import STUCK_AFTER, UNQUEUED_AFTER, enqueue_processing, requeue_stuck
from .services.storage import is_configured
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
    that keeps killing the worker ends up failed) and queue `received` ones nobody queued. Does
    nothing while reading is off."""
    if not ai.is_configured():
        return
    now = timezone.now()
    base = W9Form.objects.filter(uploaded=True, deleted_at__isnull=True)

    due = base.filter(status=W9Status.RECEIVED).filter(
        Q(next_attempt_at__lte=now)
        | Q(next_attempt_at__isnull=True, updated_at__lte=now - UNQUEUED_AFTER)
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
