"""Deleting what W-9 Tracker stores: one W-9 forever (`purge_form`), the Trash purge, and everything
a user has (`delete_user_storage`, queued when the user is deleted)."""

import logging
from datetime import datetime, timedelta
from uuid import UUID

from django.db import transaction
from django.tasks import task
from django.utils import timezone

from apps.vendors.services import drop_if_orphan

from ..models import W9Form, W9Status
from .accounts import add_stored_bytes
from .processing import refund_unread_locked
from .storage import get_storage, user_prefix

logger = logging.getLogger(__name__)


def purge_form(form: W9Form, *, trashed_before: datetime | None = None) -> bool:
    """Delete `form` for good: its file (and the preview made from a HEIC) from S3, its row, and
    its bytes from the account's storage count, and a charge for a reading that never came back (see
    `processing.refund_unread_locked`); an unvetted vendor it was the last use of goes too (a vetted one is the user's).

    `form` may be a stale instance (the `purge_trash` job loads a batch, then purges one at a
    time), so everything is decided from the row as it is *now*, under its lock: it must still be in
    the Trash, not be mid-reading and, when `trashed_before` is given (the job's retention cutoff),
    have been trashed at or before it. A W-9 restored in between is left alone. Returns whether it was purged.

    The S3 delete happens under that lock, with the database changes, in one transaction: a failure
    leaves everything in place for the next run (or the user clicking "delete forever" again). The
    delete is idempotent."""
    stale_zips: list[str] = []
    with transaction.atomic():
        # Not one being read: the run in flight would write for a ghost (and its charge would go
        # unanswered). The next run of the job, or the user a minute later, finds it settled.
        trashed = (
            W9Form.objects.select_for_update(of=('self',))
            .select_related('user')
            .filter(pk=form.pk, deleted_at__isnull=False)
            .exclude(status=W9Status.PROCESSING)
        )
        if trashed_before is not None:
            trashed = trashed.filter(deleted_at__lte=trashed_before)
        current = trashed.first()
        if current is None:
            return False
        # What was charged for a reading that never came is returned (once, before the row goes:
        # the refund's compare-and-swap is on it; an S3 failure below rolls both back).
        refund_unread_locked(current)
        if current.file_key:
            get_storage().delete_object(current.file_key)
        if current.preview_key:
            get_storage().delete_object(current.preview_key)
        freed = (current.size_bytes + current.preview_size_bytes) if current.uploaded else 0
        # The shares that hold it (their zip never does: it was dropped when the W-9 was trashed)
        # change generation first, so a build in flight can't turn ready.
        from .share_zip import invalidate_rows  # the sharing modules need not load at import

        stale_zips = invalidate_rows(current.pk)
        deleted, _ = W9Form.objects.filter(pk=current.pk, deleted_at__isnull=False).delete()
        if deleted:
            add_stored_bytes(current.user_id, -freed)
            if current.vendor_id is not None:
                drop_if_orphan(current.vendor_id)
    if stale_zips:
        from .share_zip import delete_objects

        delete_objects(stale_zips)
    return True


def purge_trash(batch: int = 200) -> int:
    """Delete every W-9 trashed more than `trash_days` ago (see `purge_form`). Returns how many.
    One that fails is logged and left for the next run."""
    from ..models import W9Settings

    cutoff = timezone.now() - timedelta(days=W9Settings.load().trash_days)
    purged = 0
    while True:
        old = list(
            W9Form.objects.filter(deleted_at__isnull=False, deleted_at__lte=cutoff).order_by(
                'deleted_at', 'pk'
            )[:batch]
        )
        if not old:
            return purged
        progressed = 0
        for form in old:
            try:
                if purge_form(form, trashed_before=cutoff):
                    purged += 1
                    progressed += 1
            except Exception:
                logger.exception('Could not purge the trashed W-9 %s', form.pk)
        if not progressed:  # everything left in this batch failed: do not loop on it
            return purged


#: How long to wait before each retry of `delete_user_storage` (so it runs at most one more time
#: than there are delays). The `User` row is gone by then, so nothing else records that the objects
#: are still there: the task itself has to keep trying.
USER_STORAGE_RETRY_DELAYS = (
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
    timedelta(hours=6),
)


@task
def delete_user_storage(user_id: str, attempt: int = 1) -> None:
    """Delete every object stored for a (deleted) user, in one `delete_prefix`. Queued by the
    `pre_delete(User)` hook in `apps.w9.apps`. A failure queues this task again after the next of
    `USER_STORAGE_RETRY_DELAYS` (the task queue never retries by itself), and only after the last
    try gives up, logging the prefix (the objects then stay in the bucket)."""
    from .storage import is_configured

    if not is_configured():  # nothing was ever stored without a bucket
        return
    prefix = user_prefix(UUID(user_id))
    try:
        deleted = get_storage().delete_prefix(prefix)
    except Exception:
        if attempt > len(USER_STORAGE_RETRY_DELAYS):
            logger.exception(
                'Giving up deleting the W-9 objects under %s after %s attempts: '
                'they remain in the bucket',
                prefix,
                attempt,
            )
            return
        delay = USER_STORAGE_RETRY_DELAYS[attempt - 1]
        logger.warning(
            'Deleting the W-9 objects under %s failed (attempt %s); retrying in %s',
            prefix,
            attempt,
            delay,
            exc_info=True,
        )
        retry = delete_user_storage
        if retry.get_backend().supports_defer:
            retry = retry.using(run_after=timezone.now() + delay)
        retry.enqueue(user_id, attempt + 1)
        return
    logger.info('Deleted %s W-9 objects under %s', deleted, prefix)
