"""A user's Notes account: creating it, the lock every note write takes first, and what it stores
(the images of its notes, issue #407)."""

from django.db import IntegrityError, transaction
from django.db.models import F, Value
from django.db.models.functions import Greatest
from django.utils import timezone

from apps.accounts.models import User

from ..models import NotesAccount


def get_account(user: User) -> NotesAccount:
    """The user's `NotesAccount`, created on first use (re-read when a concurrent first visit won
    the insert, like `load_singleton`). `account.user` is the `user` passed in, already loaded."""
    account = NotesAccount.objects.filter(user=user).first()
    if account is None:
        try:
            with transaction.atomic():
                account = NotesAccount.objects.create(user=user)
        except IntegrityError:
            account = NotesAccount.objects.get(user=user)
    account.user = user
    return account


def lock_account(user_id: object) -> None:
    """Lock the user's `NotesAccount` row (`select_for_update`), held until the caller's
    transaction ends. Call it inside a transaction as the **first** lock it takes: every write that
    counts notes or free slots (creating, restoring, trashing, saving) takes this one lock before
    the note's own row, so one user's writes take turns and can't both take the last free slot.
    The row must exist (`get_account` first); a second lock of it by the same transaction doesn't
    block."""
    NotesAccount.objects.select_for_update().filter(pk=user_id).first()


def add_stored_bytes(user_id: object, delta: int) -> None:
    """Add `delta` (negative to remove) to the account's `stored_bytes`, never going below zero.

    Every image that lands in or leaves the bucket goes through here, so billing sees exactly what
    is stored. When an empty account gets its first bytes the billing clock restarts, so the empty
    stretch before is never billed. (The twin of To-do's.) Callers hold the account's lock.
    """
    if not delta:
        return
    if delta > 0:
        NotesAccount.objects.filter(pk=user_id, stored_bytes=0).update(
            last_billed_at=timezone.now()
        )
    NotesAccount.objects.filter(pk=user_id).update(
        stored_bytes=Greatest(F('stored_bytes') + delta, Value(0))
    )


def is_frozen(user_id: object) -> bool:
    """Whether the user's image storage is paused for lack of credits."""
    return NotesAccount.objects.filter(pk=user_id, frozen_at__isnull=False).exists()


def shrinks_new_images(user_id: object) -> bool:
    """The "Shrink new images" setting, without creating an account (on by default)."""
    value = (
        NotesAccount.objects.filter(pk=user_id).values_list('shrink_new_images', flat=True).first()
    )
    return True if value is None else value


def set_shrink_new_images(account: NotesAccount, value: bool) -> NotesAccount:
    """Save the "Shrink new images" setting (the Settings page and `PATCH /api/notes/settings`)."""
    account.shrink_new_images = bool(value)
    account.save(update_fields=['shrink_new_images'])
    return account
