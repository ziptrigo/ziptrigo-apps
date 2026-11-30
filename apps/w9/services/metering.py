"""Storage billing and account freezing/unfreezing: the twin of Receipts' (read
`apps.receipts.services.metering` for the long reasoning).

**Daily metering** (`meter_account`, called per account by the `w9.meter_storage` job): the shared
storage price (`BillingSettings`) times the account's `stored_bytes` -- W-9 files, trashed ones
included until purged -- is added to `accrued` once per 24 hours and only the whole credits of it
are spent (`apps.billing.services.storage_charge`; the remainder is carried). `last_billed_at`
advances by one period, not to "now", so a tick landing a few seconds early never skips a day.

**Freezing.** If the owner can't cover the charge the account is *frozen* (`frozen_at`), a "storage
paused" email is queued and an in-app notice is written. Nothing is deleted. While frozen there are
no uploads, previews or downloads, and `last_billed_at` does not advance.

**Unfreezing** (`resume_account`, queued by the `credits_added` receiver in `apps/w9/apps.py` and
also run by the daily job as a fallback): once the balance covers a day of the account's storage
(`daily_storage_cost`, at least 1) the account is unfrozen with `last_billed_at = now`: the frozen
days are never billed. The daily job only offers the fallback to accounts that were *already*
frozen before its metering pass.

Then (`queue_waiting`) the user's W-9s `waiting_for_credits` -- those parked because the account
was frozen or the balance couldn't pay for the reading -- are queued for reading, oldest first,
stopping at the first the balance can't cover. This also runs for a user who is not frozen but has
W-9s waiting (the reading, not the storage, ran out of credits).
"""

import logging
from datetime import timedelta
from decimal import Decimal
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

from ..models import W9Account, W9Form, W9Settings, W9Status
from . import ai
from .emails import send_storage_paused_email
from .processing import enqueue_processing, recently_queued

logger = logging.getLogger(__name__)

#: Minimum balance to unfreeze an account, whatever it stores.
MIN_BALANCE_TO_RESUME = 1

#: `Notification.key` of the in-app "storage paused" notice: one per user is enough, and
#: unfreezing deletes it by this key.
FROZEN_NOTICE_KEY = 'w9_account:frozen'

_BILLING_PERIOD = timedelta(hours=24)


def daily_storage_cost(stored_bytes: int, price_per_gb_per_day: Decimal | None = None) -> int:
    """The whole credits one day of storing `stored_bytes` costs, rounded up, at least
    `MIN_BALANCE_TO_RESUME`: the balance an account needs to be unfrozen."""
    if price_per_gb_per_day is None:
        price_per_gb_per_day = get_storage_price_per_gb_per_day()
    return max(storage_day_cost(stored_bytes, price_per_gb_per_day), MIN_BALANCE_TO_RESUME)


def meter_account(account_pk: object, price_per_gb_per_day: Decimal | None = None) -> None:
    """Charge one day of storage for the account if it is due. Locks the account row and re-checks
    due-ness under the lock, so two runners of the at-least-once job can't both charge a day."""
    if price_per_gb_per_day is None:
        price_per_gb_per_day = get_storage_price_per_gb_per_day()
    now = timezone.now()

    with transaction.atomic():
        account = (
            W9Account.objects.select_for_update(of=('self',))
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
                    description=f'W-9 Tracker storage, day {account.billed_days + 1}',
                    source='w9',
                )
            except InsufficientCreditsError:
                freeze_account(account)
                return

        W9Account.objects.filter(pk=account.pk).update(
            accrued=remainder, last_billed_at=next_billed_at, billed_days=F('billed_days') + 1
        )


def freeze_account(account: W9Account) -> None:
    """Freeze the account (storage unpaid) and tell its owner."""
    now = timezone.now()
    frozen = W9Account.objects.filter(pk=account.pk, frozen_at__isnull=True).update(frozen_at=now)
    account.frozen_at = now
    if frozen:
        enqueue_after_commit(send_storage_paused_email, str(account.user_id))
        _notify_storage_paused(account.user_id)


def _notify_storage_paused(user_id: UUID) -> None:
    """The in-app twin of the "storage paused" email. Written in the caller's transaction, so it
    exists exactly when the freeze does; a failure to write it is logged and must not undo the
    freeze or the metering run, so the body runs in a savepoint of its own."""
    try:
        with transaction.atomic():
            notifications.notify(
                user_id,
                source='w9',
                title='W-9 Tracker storage is paused',
                body=(
                    "Your credit balance couldn't cover your W-9s' storage. Nothing was deleted; "
                    'uploads and downloads are paused until you add credits.'
                ),
                url=reverse('w9:dashboard'),
                key=FROZEN_NOTICE_KEY,
            )
    except Exception:
        logger.exception('Could not notify user %s that W-9 storage is paused', user_id)


def _clear_storage_paused_notice(user_id: UUID) -> None:
    """Delete the "storage paused" notice once the account is unfrozen: it is stale. Same
    guarantees as its creation: logged rather than raised, so it can never undo the resume."""
    try:
        with transaction.atomic():
            notifications.delete_for_key(user_id, FROZEN_NOTICE_KEY, source='w9')
    except Exception:
        logger.exception('Could not clear the W-9 storage paused notice of user %s', user_id)


def unfreeze_account(account: W9Account) -> bool:
    """Unfreeze and restart the billing clock, so the frozen stretch is never billed. Returns
    whether this call did it. Also deletes the in-app notice, in the same transaction."""
    now = timezone.now()
    with transaction.atomic():
        won = W9Account.objects.filter(pk=account.pk, frozen_at__isnull=False).update(
            frozen_at=None, last_billed_at=now
        )
        if won:
            _clear_storage_paused_notice(account.user_id)
    if won:
        account.frozen_at = None
        account.last_billed_at = now
    return bool(won)


@task
def resume_account(user_id: str) -> None:
    resume(user_id)
    queue_waiting(user_id)


def resume(user_id: str) -> bool:
    """Unfreeze the user's account if their balance covers a day of its storage. Returns whether
    it was unfrozen by this call. Does nothing for a user without an account or one not frozen."""
    try:
        user = User.objects.get(pk=UUID(user_id))
    except User.DoesNotExist, ValueError:
        return False
    account = W9Account.objects.filter(user=user, frozen_at__isnull=False).first()
    if account is None:
        return False
    if get_balance(user) < daily_storage_cost(account.stored_bytes):
        return False
    return unfreeze_account(account)


def queue_waiting(user_id: str) -> int:
    """Queue the user's `waiting_for_credits` W-9s for reading, oldest first, stopping at the first
    one the balance can't cover (one already paid for this attempt costs nothing). One queued less
    than `REQUEUE_AFTER` ago and not yet claimed is counted against the balance but not queued again.
    Returns how many were queued. Does nothing while the account is still frozen or when reading is
    off."""
    try:
        user = User.objects.get(pk=UUID(user_id))
    except User.DoesNotExist, ValueError:
        return 0
    if (
        not ai.reading_enabled()
        or W9Account.objects.filter(user=user, frozen_at__isnull=False).exists()
    ):
        return 0
    price = W9Settings.load().price_per_file
    balance = get_balance(user)
    queued = 0
    now = timezone.now()
    waiting = W9Form.objects.filter(
        user=user, status=W9Status.WAITING_FOR_CREDITS, uploaded=True, deleted_at__isnull=True
    ).order_by('created_at', 'id')
    for form in waiting:
        cost = 0 if form.charged_attempt_id == form.attempt_id else price
        if cost > balance:
            break
        balance -= cost
        if recently_queued(form, now):
            continue
        enqueue_processing(form.pk)
        queued += 1
    return queued
