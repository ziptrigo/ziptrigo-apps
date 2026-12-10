"""The jobs the Notes app registers with `apps.core.scheduler` (wired up in `apps.py`).

Idempotent (the scheduler is at-least-once). A row that can't be processed is logged and skipped by
the service itself, so one bad note can't hold up the rest of the run.
"""

import logging

from django.utils import timezone

from apps.billing.services import get_storage_price_per_gb_per_day
from apps.core.services.ip_retention import clear_old_ips

from .models import Note, NoteReport, NotesAccount
from .services import billing, images, metering, notes, shrinking

logger = logging.getLogger(__name__)


def purge_trash() -> None:
    """Daily: delete the notes trashed longer than `NotesSettings.trash_days` ago."""
    deleted = notes.purge_trash()
    if deleted:
        logger.info('Purged %d trashed note(s).', deleted)


def renew() -> None:
    """Daily: renew the paid notes that are due (locking the ones the balance can't cover), unlock
    the notes that were locked before this run if their owner can pay now, and warn the users whose
    balance won't cover the renewals coming up.

    A note this very run locks has `locked_at == run_start`, so `resume(locked_before=run_start)`
    leaves it alone (offering it a resume at once would forgive its day).
    """
    run_start = timezone.now()
    result = billing.renew_due(run_start)
    if result.renewed or result.locked_count:
        logger.info('Renewed %d note(s), locked %d.', result.renewed, result.locked_count)

    user_ids = list(
        Note.objects.filter(
            locked_at__isnull=False, locked_at__lt=run_start, deleted_at__isnull=True
        )
        .order_by('user_id')
        .values_list('user_id', flat=True)
        .distinct()
    )
    for user_id in user_ids:
        try:
            billing.resume(str(user_id), locked_before=run_start)
        except Exception:
            logger.exception('Could not resume the notes of user %s', user_id)

    warned = billing.warn_upcoming(run_start)
    if warned:
        logger.info('Warned %d user(s) about upcoming note renewals.', warned)


def purge_report_ips() -> None:
    """Daily: forget the IP address of note reports older than 90 days. Unlike the other jobs here
    an error propagates (one statement per batch, nothing to skip)."""
    cleared = clear_old_ips(NoteReport.objects.all())
    if cleared:
        logger.info('Cleared the IP address of %d note report(s).', cleared)


def meter_storage() -> None:
    """Daily: charge a day of storage to every account with images that isn't paused, then offer
    the resume to the accounts that were already paused **before** this run (one paused by this
    very run isn't unpaused again with its day forgiven)."""
    paused_before = list(
        NotesAccount.objects.filter(frozen_at__isnull=False).values_list('pk', flat=True)
    )
    price = get_storage_price_per_gb_per_day()
    for pk in list(
        NotesAccount.objects.filter(stored_bytes__gt=0, frozen_at__isnull=True).values_list(
            'pk', flat=True
        )
    ):
        try:
            metering.meter_account(pk, price)
        except Exception:
            logger.exception('Could not meter the note images of account %s', pk)
    for pk in paused_before:
        try:
            metering.resume(str(pk))
        except Exception:
            logger.exception('Could not resume the note images of account %s', pk)


def cleanup_uploads() -> None:
    """Hourly: remove the uploads never finished within a day."""
    removed = images.abandon_uploads()
    if removed:
        logger.info('Removed %d unfinished note image upload(s).', removed)


def purge_kept_originals() -> None:
    """Daily: delete the originals of shrunk images whose time is over."""
    deleted = shrinking.purge_expired_originals()
    if deleted:
        logger.info('Deleted %d kept original(s) of note images.', deleted)


def resume_shrinks() -> None:
    """Every 5 minutes: queue again the shrinks whose task was lost."""
    resumed = shrinking.resume_stale_pending()
    if resumed:
        logger.info('Queued %d note image shrink(s) again.', resumed)
