"""A user's To-do account: creating it, handing out task numbers, and the email address tasks can
be sent to (issue #186)."""

from collections.abc import Iterable
from datetime import time

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Value
from django.db.models.functions import Greatest
from django.utils import timezone

from apps.accounts.models import User
from apps.core.services.mail.addresses import parse_allowlist

from ..models import DefaultView, InboxCode, MutedOverdue, TodoAccount


def get_account(user: User) -> TodoAccount:
    """The user's `TodoAccount`, created on first use (re-read when a concurrent first visit won
    the insert, like `load_singleton`). `account.user` is the `user` passed in, already loaded, so
    billing and the pages that read it cost no extra query."""
    account = TodoAccount.objects.filter(user=user).first()
    if account is None:
        try:
            with transaction.atomic():
                account = TodoAccount.objects.create(user=user)
        except IntegrityError:
            account = TodoAccount.objects.get(user=user)
    account.user = user
    return account


def lock_account(user_id: object) -> None:
    """Lock the user's `TodoAccount` row (`select_for_update`), held until the caller's transaction
    ends. Call it inside a transaction, as the **first** lock it takes: every write that touches the
    blocker graph (closing, trashing, restoring, reopening, deleting a task, adding or removing a
    link, and the other writes that lock more than one task) takes this one lock first, so one
    user's graph writes take turns and their row locks can't be taken in conflicting orders (see
    `services.blockers`). A second lock of the same row by the same transaction doesn't block, so
    a call that already ran under it (`allocate_number`) may repeat it."""
    TodoAccount.objects.select_for_update().filter(pk=user_id).first()


def allocate_number(account: TodoAccount) -> int:
    """The next task number of `account`'s user, taken for good (numbers are never reused: a
    trashed or purged task keeps its number out of circulation).

    Must run inside the caller's transaction: it locks the account row (`select_for_update`) so two
    creations can't read the same number, and the lock is held until the caller commits, which is
    also what serialises the month count `billing.charge_task_creation` updates next. `account` is
    refreshed from the locked row, so what the caller then reads (`month_key`, ...) is current.
    """
    locked = TodoAccount.objects.select_for_update().get(pk=account.pk)
    number = locked.next_task_number
    TodoAccount.objects.filter(pk=account.pk).update(next_task_number=F('next_task_number') + 1)
    account.next_task_number = number + 1
    account.month_key = locked.month_key
    account.month_task_count = locked.month_task_count
    account.creation_blocked_at = locked.creation_blocked_at
    return number


def update_default_due_time(account: TodoAccount, due_time: time) -> TodoAccount:
    """Save the time a task with a date and no time is treated as due. When it changed, the unsent
    reminders of the user's date-only tasks (they are due at this time) are recomputed by a task
    queued on commit, like a time zone change: a user can have thousands of tasks, and this runs in
    the request."""
    from apps.core.services.queue import enqueue_after_commit

    from . import reminders  # `reminders` imports this module

    changed = account.default_due_time != due_time
    account.default_due_time = due_time
    with transaction.atomic():
        account.save(update_fields=['default_due_time'])
        if changed:
            enqueue_after_commit(reminders.reschedule_user_reminders, str(account.user_id), True)
    return account


def add_stored_bytes(user_id: object, delta: int) -> None:
    """Add `delta` (negative to remove) to the account's `stored_bytes`, never going below zero.

    Every attachment that lands in or leaves the bucket goes through here, so billing sees exactly
    what is stored. When an empty account gets its first bytes the billing clock restarts, so the
    empty stretch before is never billed. (The twin of `receipts.services.accounts`' function.)
    """
    if not delta:
        return
    if delta > 0:
        TodoAccount.objects.filter(pk=user_id, stored_bytes=0).update(last_billed_at=timezone.now())
    TodoAccount.objects.filter(pk=user_id).update(
        stored_bytes=Greatest(F('stored_bytes') + delta, Value(0))
    )


def is_frozen(user_id: object) -> bool:
    """Whether the user's attachment storage is paused for lack of credits."""
    return TodoAccount.objects.filter(pk=user_id, frozen_at__isnull=False).exists()


# -- The inbox address (issue #186) ---------------------------------------------------------------


def active_inbox_code(account: TodoAccount) -> InboxCode:
    """The account's active code, issued on first use (an account created before the email intake
    existed has none yet).

    Two first visits at once (two tabs) both find none and both issue one; the partial unique
    constraint lets one win and `InboxCode.issue` raises `IntegrityError` for the other, which
    re-reads the winner's code instead of failing."""
    code = InboxCode.objects.filter(account=account, active=True).first()
    if code is not None:
        return code
    try:
        return InboxCode.issue(account)
    except IntegrityError:
        code = InboxCode.objects.filter(account=account, active=True).first()
        if code is None:
            raise
        return code


def inbox_address(code: str) -> str:
    """`todo+<code>@<domain>`, from `settings.TODO_INBOUND_ADDRESS` (`todo@ziptrigo.com`)."""
    local, _, domain = settings.TODO_INBOUND_ADDRESS.partition('@')
    local = local.split('+', 1)[0]
    return f'{local}+{code}@{domain}'


def inbox_address_for(user: User) -> str:
    return inbox_address(active_inbox_code(get_account(user)).code)


def regenerate_inbox_code(user: User) -> InboxCode:
    """Retire the active address immediately and issue a new one. The old code is kept forever
    and never reissued, so mail still sent to it is dropped rather than delivered to a stranger.

    The account row is locked for the swap, so two regenerations take turns. If the unique
    constraint still refuses (SQLite has no row locks; a concurrent first issuance), the
    transaction is rolled back and the code that is active now is returned -- never an error."""
    account = get_account(user)
    try:
        with transaction.atomic():
            TodoAccount.objects.select_for_update().get(pk=account.pk)
            InboxCode.objects.filter(account=account, active=True).update(
                active=False, retired_at=timezone.now()
            )
            return InboxCode.issue(account)
    except IntegrityError:
        code = InboxCode.objects.filter(account=account, active=True).first()
        if code is None:
            raise
        return code


def update_inbox_settings(user: User, *, sender_allowlist: str | Iterable[str]) -> list[str]:
    """Set the accepted senders (a list, or the text the user typed; an empty one accepts anyone)
    and return the normalized list.

    Raises:
        ValidationError: an entry isn't an address or `*@domain`, or there are too many (keyed
            `sender_allowlist`).
    """
    account = get_account(user)
    try:
        allowlist = parse_allowlist(sender_allowlist)
    except ValidationError as exc:
        raise ValidationError({'sender_allowlist': list(exc.messages)}) from exc
    account.sender_allowlist = allowlist
    account.save(update_fields=['sender_allowlist'])
    return allowlist


def clean_muted_overdue(value: object) -> str:
    """The `MutedOverdue` value, or a `ValidationError` keyed `muted_overdue` (no database)."""
    if value not in MutedOverdue.values:
        raise ValidationError(
            {
                'muted_overdue': 'Choose Today (dimmed), Hidden from Today or On hold & blocked section.'
            }
        )
    return str(value)


def set_muted_overdue(account: TodoAccount, value: str) -> TodoAccount:
    """Choose where an overdue task that is On hold or Blocked shows on Today (`MutedOverdue`)."""
    value = clean_muted_overdue(value)
    account.muted_overdue = value
    account.save(update_fields=['muted_overdue'])
    return account


def clean_default_view(value: object) -> str:
    """The `DefaultView` value, or a `ValidationError` keyed `default_view` (no database)."""
    if value not in DefaultView.values:
        raise ValidationError({'default_view': 'Choose Today, Upcoming or All.'})
    return str(value)


def set_shrink_new_images(account: TodoAccount, value: bool) -> bool:
    """Choose whether new images are shrunk after upload (issue #403). Returns whether it changed;
    the same value writes nothing."""
    if account.shrink_new_images == value:
        return False
    account.shrink_new_images = value
    account.save(update_fields=['shrink_new_images'])
    return True


def set_default_view(account: TodoAccount, value: str) -> TodoAccount:
    """Choose the list that opens when the user goes to To-do (`DefaultView`)."""
    value = clean_default_view(value)
    account.default_view = value
    account.save(update_fields=['default_view'])
    return account
