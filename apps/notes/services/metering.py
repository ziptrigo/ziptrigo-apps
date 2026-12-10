"""Billing the images of notes by storage, and pausing it when the credits run out (issue #407),
the twin of `apps.todo.services.metering`. On top of a note's creation price and renewals
(`services.billing`), and apart from them: **storage paused** is about the account's images, a
**locked** note about one note's unpaid renewal.

**Daily metering** (`meter_account`, called per account by the `notes.meter_storage` job): the
shared storage price (`BillingSettings`) times the account's `stored_bytes` -- every uploaded
image, the kept originals of shrunk ones and those of trashed notes included -- is added to
`accrued` once per 24 hours, and only the whole credits of it are spent.

**Freezing.** If the owner can't cover the charge the account is *frozen* (`frozen_at`), a "storage
paused" email is queued and an in-app notice written. Nothing is deleted. While frozen, images
can't be added, downloaded, copied or shown (a note shows their alt text) and `last_billed_at`
does not advance. Shrinking still runs: it only lowers what is stored.

**Unfreezing** (`resume`, the `resume_storage` task queued when credits arrive, and run by the
daily job as a fallback): once the balance covers at least one day of the account's storage the
account is unfrozen with `last_billed_at = now`, so the frozen days are never billed. The daily
job only offers the fallback to accounts that were already frozen before its metering pass.

An account that is deactivated or deleted gets no email and no notice.
"""

import logging
from datetime import timedelta
from decimal import Decimal
from typing import cast
from uuid import UUID

from django.db import transaction
from django.db.models import F
from django.tasks import task
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.billing.services import (
    InsufficientCreditsError,
    get_balance,
    get_storage_price_per_gb_per_day,
    spend_credits,
    storage_charge,
    storage_day_cost,
)
from apps.core.services import notifications
from apps.core.services.queue import enqueue_after_commit

from ..models import NotesAccount
from . import emails, notices

logger = logging.getLogger(__name__)

#: Minimum balance to unfreeze an account, whatever it stores.
MIN_BALANCE_TO_RESUME = 1

_BILLING_PERIOD = timedelta(hours=24)

#: `Notification.key` of the in-app "storage paused" notice: one per user is enough.
FROZEN_NOTICE_KEY = 'notes_account:frozen'
FROZEN_NOTICE_TITLE = 'Your note images are paused'


def daily_storage_cost(stored_bytes: int, price_per_gb_per_day: Decimal | None = None) -> int:
    """The whole credits one day of storing `stored_bytes` costs, rounded up, at least
    `MIN_BALANCE_TO_RESUME`: the balance an account needs to be unfrozen."""
    if price_per_gb_per_day is None:
        price_per_gb_per_day = get_storage_price_per_gb_per_day()
    return max(storage_day_cost(stored_bytes, price_per_gb_per_day), MIN_BALANCE_TO_RESUME)


def meter_account(account_pk: object, price_per_gb_per_day: Decimal | None = None) -> None:
    """Charge one day of storage for the account if it is due. Locks the account row (the lock
    every Notes write takes) and re-checks due-ness under it."""
    if price_per_gb_per_day is None:
        price_per_gb_per_day = get_storage_price_per_gb_per_day()
    now = timezone.now()

    with transaction.atomic():
        account = (
            NotesAccount.objects.select_for_update(of=('self',))
            .select_related('user')
            .get(pk=account_pk)
        )
        if account.frozen_at is not None:
            return
        if account.last_billed_at and now - account.last_billed_at < _BILLING_PERIOD:
            return

        next_billed_at = (account.last_billed_at or now) + _BILLING_PERIOD
        whole_credits, remainder = storage_charge(
            account.accrued, account.stored_bytes, price_per_gb_per_day
        )

        if whole_credits >= 1:
            try:
                spend_credits(
                    account.user,
                    whole_credits,
                    description=f'Notes storage, day {account.billed_days + 1}',
                    source=notices.SOURCE,
                )
            except InsufficientCreditsError:
                freeze_account(account)
                return

        NotesAccount.objects.filter(pk=account.pk).update(
            accrued=remainder, last_billed_at=next_billed_at, billed_days=F('billed_days') + 1
        )


def _user_id(account: NotesAccount) -> UUID:
    return cast(UUID, account.pk)  # the account's primary key is the user's


def freeze_account(account: NotesAccount) -> None:
    """Freeze the account (storage unpaid) and tell its owner, by email and in the app."""
    now = timezone.now()
    frozen = NotesAccount.objects.filter(pk=account.pk, frozen_at__isnull=True).update(
        frozen_at=now
    )
    account.frozen_at = now
    if frozen and notices.can_notify(account.user):
        enqueue_after_commit(emails.send_storage_paused_email, str(account.pk))
        _notify_storage_paused(_user_id(account))


def _notify_storage_paused(user_id: UUID) -> None:
    """The in-app twin of the email, in a savepoint of its own and logged, never raised, so it
    can't undo the freeze."""
    try:
        with transaction.atomic():
            notifications.notify(
                user_id,
                source=notices.SOURCE,
                title=FROZEN_NOTICE_TITLE,
                body=(
                    "Your credit balance couldn't cover the storage for the images in your notes. "
                    'Nothing was deleted; the images are hidden until you add credits.'
                ),
                url=reverse('notes:settings'),
                key=FROZEN_NOTICE_KEY,
            )
    except Exception:
        logger.exception('Could not notify user %s that note images are paused', user_id)


def _clear_storage_paused_notice(user_id: UUID) -> None:
    try:
        with transaction.atomic():
            notifications.delete_for_key(user_id, FROZEN_NOTICE_KEY, source=notices.SOURCE)
    except Exception:
        logger.exception('Could not clear the storage paused notice of user %s', user_id)


def unfreeze_account(account: NotesAccount) -> bool:
    """Unfreeze and restart the billing clock, so the frozen stretch is never billed. Returns
    whether this call did it. Also deletes the in-app notice, in the same transaction."""
    now = timezone.now()
    with transaction.atomic():
        won = NotesAccount.objects.filter(pk=account.pk, frozen_at__isnull=False).update(
            frozen_at=None, last_billed_at=now
        )
        if won:
            _clear_storage_paused_notice(_user_id(account))
    if won:
        account.frozen_at = None
        account.last_billed_at = now
    return bool(won)


@task(queue_name='default')
def resume_storage(user_id: str) -> None:
    resume(user_id)


def resume(user_id: str) -> bool:
    """Unfreeze the user's account if their balance covers a day of its storage. Returns whether
    this call did it."""
    try:
        user = User.objects.get(pk=UUID(str(user_id)))
    except User.DoesNotExist, ValueError:
        return False
    account = NotesAccount.objects.filter(user=user).first()
    if account is None or account.frozen_at is None:
        return False
    if get_balance(user) < daily_storage_cost(account.stored_bytes):
        return False
    return unfreeze_account(account)


def on_credits_added(user: User) -> None:
    """The `billing.credits_added` receiver's work: queue the resume for a user whose images are
    paused. Only queues (the task runs after the commit, with the credits visible)."""
    if NotesAccount.objects.filter(user=user, frozen_at__isnull=False).exists():
        enqueue_after_commit(resume_storage, str(user.pk))
