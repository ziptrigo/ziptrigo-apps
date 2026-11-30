"""A user's W-9 Tracker account: creating it, the lock every counting write takes, and the
stored-bytes counter that storage billing reads."""

from django.db import IntegrityError, transaction
from django.db.models import F, Value
from django.db.models.functions import Greatest
from django.utils import timezone

from apps.accounts.models import User

from ..models import W9Account


def get_account(user: User) -> W9Account:
    """The user's `W9Account`, created on first use. The billing clock starts at creation
    (`last_billed_at`), and again whenever the account goes from empty to holding bytes
    (`add_stored_bytes`), so nobody is billed for time before anything was stored."""
    account = W9Account.objects.filter(user=user).first()
    if account is not None:
        return account
    try:
        with transaction.atomic():
            return W9Account.objects.create(user=user, last_billed_at=timezone.now())
    except IntegrityError:  # a concurrent first visit created it
        return W9Account.objects.get(user=user)


def lock_account(user: User) -> W9Account:
    """The account row locked `FOR UPDATE` (inside the caller's transaction): the lock every write
    that counts something takes first."""
    get_account(user)
    return W9Account.objects.select_for_update().get(pk=user.pk)


def is_frozen(user: User) -> bool:
    return W9Account.objects.filter(user=user, frozen_at__isnull=False).exists()


def add_stored_bytes(user_id: object, delta: int) -> None:
    """Add `delta` (negative to remove) to the account's `stored_bytes`, never going below zero.

    Every object written or deleted for an account goes through here, so billing sees exactly what
    is stored. When an empty account gets its first bytes the billing clock restarts, so the empty
    stretch before is never billed."""
    if not delta:
        return
    if delta > 0:
        W9Account.objects.filter(pk=user_id, stored_bytes=0).update(last_billed_at=timezone.now())
    W9Account.objects.filter(pk=user_id).update(
        stored_bytes=Greatest(F('stored_bytes') + delta, Value(0))
    )
