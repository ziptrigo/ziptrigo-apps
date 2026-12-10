"""What happens to a user's stored images when the user goes away (issue #407).

`delete_user_storage` is queued by the `pre_delete(User)` hook in `apps.notes.apps`: deleting a
user cascades their rows, and every object of theirs sits under one prefix
(`services.storage.user_prefix`), so one `delete_prefix` removes them all.
"""

import logging
from datetime import timedelta
from uuid import UUID

from django.tasks import task
from django.utils import timezone

from .storage import get_storage, is_configured, user_prefix

logger = logging.getLogger(__name__)

#: How long to wait before each retry of `delete_user_storage`. The `User` row is gone by then, so
#: nothing else records that the objects are still there: the task itself has to keep trying.
USER_STORAGE_RETRY_DELAYS = (
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
    timedelta(hours=6),
)


@task(queue_name='default')
def delete_user_storage(user_id: str, attempt: int = 1) -> None:
    """Delete every object stored for a (deleted) user, in one `delete_prefix`. A failure queues
    this task again after the next of `USER_STORAGE_RETRY_DELAYS` (the queue never retries by
    itself), and only after the last try gives up, logging the prefix."""
    if not is_configured():  # nothing was ever stored without a bucket
        return
    prefix = user_prefix(UUID(user_id))
    try:
        deleted = get_storage().delete_prefix(prefix)
    except Exception:
        if attempt > len(USER_STORAGE_RETRY_DELAYS):
            logger.exception(
                'Giving up deleting the note images under %s after %s attempts: '
                'they remain in the bucket',
                prefix,
                attempt,
            )
            return
        delay = USER_STORAGE_RETRY_DELAYS[attempt - 1]
        logger.warning(
            'Deleting the note images under %s failed (attempt %s); retrying in %s',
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
    logger.info('Deleted %s note images under %s', deleted, prefix)
