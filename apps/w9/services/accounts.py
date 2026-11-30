"""A user's W-9 Tracker account: creating it, the lock every counting write takes, and the
stored-bytes counter that storage billing reads."""

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F, Value
from django.db.models.functions import Greatest
from django.utils import timezone

from apps.accounts.models import User

from ..models import W9Account
from .errors import DailyLimitExceededError

#: The window the daily cap counts over.
INTAKE_WINDOW = timedelta(hours=24)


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


def _window_counts(account: W9Account, now) -> tuple[int, int, int]:
    """`(intake_count, email_intake_count, request_intake_count)` of the account's current window
    (zeros once it ended)."""
    started = account.intake_window_started_at
    if started is None or now - started >= INTAKE_WINDOW:
        return 0, 0, 0
    return account.intake_count, account.email_intake_count, account.request_intake_count


def intake_slots_remaining(
    user: User,
    limit: int,
    email_limit: int | None = None,
    request_limit: int | None = None,
) -> int:
    """How many more W-9s the account may add right now, by an unlocked read -- a plan, not a
    reservation (`take_intake_slot` is the one that counts, under the row lock). With
    `email_limit` (the plan of an emailed file) it is also bounded by what email may still take,
    and with `request_limit` (a vendor's upload through a request link) by what request links may
    still take."""
    used, emailed, requested = _window_counts(get_account(user), timezone.now())
    remaining = max(limit - used, 0)
    if email_limit is not None:
        remaining = min(remaining, max(email_limit - emailed, 0))
    if request_limit is not None:
        remaining = min(remaining, max(request_limit - requested, 0))
    return remaining


def email_slots_remaining(user: User, email_limit: int) -> int:
    """How many more W-9s email may add right now by the email sub-cap alone (an unlocked read)."""
    _, emailed, _ = _window_counts(get_account(user), timezone.now())
    return max(email_limit - emailed, 0)


def take_intake_slot(
    user: User,
    limit: int,
    *,
    email_limit: int | None = None,
    request_limit: int | None = None,
) -> None:
    """Count one more W-9 against the account's daily cap, or raise `DailyLimitExceededError`.

    Receipts' cap, for every way a W-9 comes in (a web upload, an email and a vendor's upload
    through a request link: one budget). It is a counter on the account (`intake_count`, over a
    24-hour window that starts with the first W-9: `intake_window_started_at`), read and
    incremented under a row lock on the account, not a count of `W9Form` rows. So two concurrent
    starts can't both take the last slot, and deleting a W-9 (forever, even) doesn't hand its slot
    back. Like any fixed window it allows up to twice the cap across a window boundary. Call it in
    the same transaction that creates the W-9, so a failed creation gives the slot back.

    `email_limit` marks the slot as an emailed W-9's: it is also counted in `email_intake_count`,
    and refused once email has taken `email_limit` of the window's slots (so a flood of mail can
    never use up the slots web uploads need). `request_limit` is the same for a vendor's upload
    through a request link (`request_intake_count`): whoever holds a link can start uploads, and
    must not be able to use up the owner's own. A web upload passes neither.
    """
    now = timezone.now()
    with transaction.atomic():
        account = W9Account.objects.select_for_update().get(pk=get_account(user).pk)
        started = account.intake_window_started_at
        if started is None or now - started >= INTAKE_WINDOW:
            started = now
        count, emailed, requested = _window_counts(account, now)
        if count >= limit:
            raise DailyLimitExceededError(f'You can add up to {limit} W-9s per day.')
        if email_limit is not None:
            if emailed >= email_limit:
                raise DailyLimitExceededError(
                    f'Up to {email_limit} W-9s a day can be received by email.'
                )
            emailed += 1
        if request_limit is not None:
            if requested >= request_limit:
                raise DailyLimitExceededError(
                    f'Up to {request_limit} W-9s a day can be received through request links.'
                )
            requested += 1
        W9Account.objects.filter(pk=account.pk).update(
            intake_window_started_at=started,
            intake_count=count + 1,
            email_intake_count=emailed,
            request_intake_count=requested,
        )
