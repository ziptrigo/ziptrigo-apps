"""Sending W-9s to accounting (issue #360, phase 4): a share is a link, `<BASE_URL>/w9s/<code>`,
emailed to the people the owner chose. **The email carries a link, never the files** (W-9s hold
taxpayer IDs): the public page (`services.share_public`) emails each reader a code before it lists
anything.

`send_share` makes **every refusal before it charges**, so a refused request spends no budget, in
this order: the owner's email is confirmed ("an unconfirmed account must not email strangers"),
W-9 storage is set up and the account is not paused, the W-9s (1 to `MAX_FORMS_PER_SHARE`, all the
user's, finished, out of the Trash, and **ready**: a vendor and a legal name), the addresses (valid,
de-duplicated ignoring case, 1 to `MAX_RECIPIENTS_PER_SHARE`) and the message (cleaned, at most
`SHARE_MESSAGE_MAX`, no whole taxpayer ID). Then `charge(n)` spends one hit of `W9_SEND_USER` per
email about to be queued (peeked first: a request that does not fit emails nobody), then one
transaction creates the share, its recipients, links the W-9s and stamps each W-9's `sent_at` (and
`sent_note`) when it has none, and queues one `send_share_email` task per recipient on commit.

The task re-reads everything and sends nothing for a share that is gone, revoked or expired, an
owner who can't sign in or has an unconfirmed email, a recipient no longer on it, or when
`claimed_at` (the `last_sent_at` the request claimed) is no longer the person's: tasks run at
least once, so a duplicate run, or one after a newer resend, finds a different value and stays
quiet. The owner's message is **stored on the share**, so a resend repeats it.

Revoking is final, idempotent, always allowed and never rate limited; it also deletes the zip.
Refusals are `ValidationError`s keyed by field (`forms`, `emails`, `message`; `__all__` for none).
"""

import logging
import math
import re
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from uuid import UUID

from django.conf import settings
from django.contrib.auth.base_user import BaseUserManager
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Count, Q, QuerySet
from django.tasks import task
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core import ratelimit
from apps.core.datetime_format import format_utc
from apps.core.services.email import send_email
from apps.core.services.queue import enqueue_after_commit

from ..limits import (
    MAX_FORMS_PER_SHARE,
    MAX_RECIPIENTS_PER_SHARE,
    RESEND_COOLDOWN,
    SENT_NOTE_MAX,
    SHARE_MESSAGE_MAX,
)
from ..models import (
    W9Form,
    W9Settings,
    W9Share,
    W9ShareRecipient,
    W9Status,
)
from .accounts import is_frozen
from .errors import AccountFrozenError, StorageNotConfiguredError
from .storage import is_configured
from .text import clean_message
from .tin import contains_full_tin, redact_full_tin

logger = logging.getLogger(__name__)

#: Spends `n` hits of the per-user budget (one per email about to be queued); raises
#: `ratelimit.RateLimitExceeded` at the first one over the limit.
ChargeEmails = Callable[[int], None]

SUBJECT = 'W-9 forms were shared with you'
NOT_WORKING_MESSAGE = 'This link no longer works.'
UNCONFIRMED_MESSAGE = 'Confirm your email address to send W-9s.'
NO_FORMS_MESSAGE = 'Choose at least one W-9 to send.'
TOO_MANY_FORMS_MESSAGE = f'You can send at most {MAX_FORMS_PER_SHARE} W-9s at once.'
FORMS_GONE_MESSAGE = "Some of those W-9s can't be found."
NOT_READY_MESSAGE = 'Only W-9s that are filled in can be sent.'
NO_ADDRESS_MESSAGE = 'Add at least one email address.'
CAP_MESSAGE = f'W-9s can be sent to at most {MAX_RECIPIENTS_PER_SHARE} people at once.'
TIN_IN_MESSAGE = (
    "Don't put a taxpayer ID in the message. The W-9s are in the link, and only their last 4 "
    'digits are kept here.'
)
NO_LONGER_MESSAGE = 'This person is no longer on the list.'

#: Names listed in the email, and "and N more" after them.
EMAIL_LIST_MAX = 30

_SPLIT = re.compile(r'[,;\s]+')


def charge_share_emails(user: User, count: int) -> None:
    """Spend `count` hits (one per email about to be queued) of the per-user `W9_SEND_USER` budget.
    The remaining budget is read first: a request that does not fit raises
    `ratelimit.RateLimitExceeded` (with how long to wait) **before any hit**, so it spends nothing.
    Only a race with another request can still pass the check and then run out part way, which
    leaves the hits already made spent. Bind it to the user (`functools.partial`) and pass it as
    `charge`: `send_share` and `resend` call it only once nothing else can refuse the request."""
    peeked = ratelimit.peek_user(user, 'W9_SEND_USER')
    # `remaining` is -1 when nothing is counted (limiting off, storage failure): always allowed.
    if not peeked.allowed or 0 <= peeked.remaining < count:
        raise ratelimit.RateLimitExceeded(
            retry_after=peeked.retry_after, message=ratelimit.retry_message(peeked.retry_after)
        )
    for _ in range(count):
        result = ratelimit.hit_user(user, 'W9_SEND_USER')
        if not result.allowed:
            raise ratelimit.RateLimitExceeded(
                retry_after=result.retry_after, message=ratelimit.retry_message(result.retry_after)
            )


def _error(field: str, message: str) -> ValidationError:
    return ValidationError({field: message})


# -- Availability --------------------------------------------------------------------------------


def owner_can_sign_in(user: User) -> bool:
    return bool(user.is_active and user.status == User.STATUS_ACTIVE)


def _is_live(share: W9Share, now: datetime | None = None) -> bool:
    """Not revoked, not expired, and the owner's account can still sign in."""
    if share.revoked_at is not None or share.expires_at <= (now or timezone.now()):
        return False
    return owner_can_sign_in(share.user)


def is_available(share: W9Share, now: datetime | None = None) -> bool:
    """The share works: not revoked, not expired, its owner's account can still sign in **and
    their email is confirmed** (`share.user` is read: load it with `select_related('user')`).

    An owner whose address changed (so is unconfirmed) has the link read as unavailable, like an
    inactive owner's: the code email (and the files) are only for a share that may email people,
    so the public page never promises a code the task would refuse to send."""
    return _is_live(share, now) and bool(share.user.email_confirmed)


def get_available(code: str) -> W9Share | None:
    """The share with this code if it works now, else `None` -- for every reason alike (unknown or
    over-long code, revoked, expired, owner inactive)."""
    if not code or len(code) > 64:
        return None
    share = W9Share.objects.select_related('user').filter(code=code).first()
    if share is None or not is_available(share):
        return None
    return share


def link_url(share: W9Share) -> str:
    """The address emailed to the recipients (`BASE_URL`, never read from a request)."""
    return f'{settings.BASE_URL.rstrip("/")}{reverse("w9s:page", args=[share.code])}'


def live_forms_of(share: W9Share) -> QuerySet:
    """The W-9s of a share that are still on file (one trashed or deleted since was dropped), the
    vendor loaded, in the order a recipient reads them."""
    return (
        share.forms.filter(uploaded=True, deleted_at__isnull=True)
        .select_related('vendor')
        .order_by('vendor__name', 'legal_name', 'pk')
    )


def form_label(form: W9Form) -> str:
    """`Vendor (Legal name)`, or just one when they are the same or only one exists. Never a
    taxpayer ID: anything shaped like one (in a vendor's name or a file's name) is masked."""
    vendor = form.safe_vendor_name
    legal = form.legal_name
    if vendor and legal and vendor.lower() != legal.lower():
        return redact_full_tin(f'{vendor} ({legal})')
    return redact_full_tin(vendor or legal or form.display_name)


def owner_name(owner: User) -> str:
    """The owner as a recipient reads them: the account name, never the email."""
    return (owner.name or '').strip() or 'Someone'


# -- Checking ------------------------------------------------------------------------------------


def normalize_email(email: str) -> str:
    return BaseUserManager.normalize_email(email.strip())


def split_addresses(text: object) -> list[str]:
    """The addresses typed in a box: separated by commas, semicolons, spaces or new lines."""
    return [part for part in _SPLIT.split(str(text or '')) if part]


def clean_addresses(emails: Iterable[object]) -> list[str]:
    """The addresses as a list of valid ones: blanks skipped, repeats (ignoring case) dropped, the
    first spelling kept, the domain lower-cased.

    Raises:
        ValidationError: no address, one that is not valid (named, cut to 80 characters) or more
            than `MAX_RECIPIENTS_PER_SHARE` different ones (checked as it goes, so a huge list is
            refused without validating all of it).
    """
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in emails:
        candidate = str(raw or '').strip()
        key = candidate.lower()
        if not candidate or key in seen:
            continue
        seen.add(key)
        try:
            validate_email(candidate)
        except ValidationError:
            raise _error('emails', f'"{candidate[:80]}" is not a valid email address.') from None
        cleaned.append(normalize_email(candidate))
        if len(cleaned) > MAX_RECIPIENTS_PER_SHARE:
            raise _error('emails', CAP_MESSAGE)
    if not cleaned:
        raise _error('emails', NO_ADDRESS_MESSAGE)
    return cleaned


def clean_share_message(message: object) -> str:
    cleaned = clean_message(message)
    if len(cleaned) > SHARE_MESSAGE_MAX:
        raise _error('message', f'Keep the message to {SHARE_MESSAGE_MAX} characters or fewer.')
    if contains_full_tin(cleaned):
        raise _error('message', TIN_IN_MESSAGE)
    return cleaned


def clean_form_ids(form_ids: Iterable[object]) -> list[UUID]:
    """The ids as UUIDs, repeats dropped (first order kept), 1 to `MAX_FORMS_PER_SHARE`."""
    ids: dict[UUID, None] = {}
    for raw in form_ids:
        try:
            ids[UUID(str(raw))] = None
        except ValueError:
            raise _error('forms', FORMS_GONE_MESSAGE) from None
        if len(ids) > MAX_FORMS_PER_SHARE:
            raise _error('forms', TOO_MANY_FORMS_MESSAGE)
    if not ids:
        raise _error('forms', NO_FORMS_MESSAGE)
    return list(ids)


def require_sendable(user: User) -> None:
    """The owner can send: email confirmed, W-9 storage set up and not paused.

    Raises:
        ValidationError: `UNCONFIRMED_MESSAGE` (on no field).
        StorageNotConfiguredError, AccountFrozenError: as everywhere W-9 files are touched.
    """
    if not user.email_confirmed:
        raise ValidationError(UNCONFIRMED_MESSAGE)
    if not is_configured():
        raise StorageNotConfiguredError()
    if is_frozen(user):
        raise AccountFrozenError('Your W-9s are paused until you add credits.')


def load_forms(user: User, ids: list[UUID], *, lock: bool = False) -> list[W9Form]:
    """The user's W-9s with these ids, in the order given: finished, out of the Trash and ready.
    `lock` locks the rows (`FOR UPDATE`, in pk order, inside the caller's transaction).

    Raises:
        ValidationError: one is not the user's (or not finished, or trashed): `FORMS_GONE_MESSAGE`;
            one is not ready: `NOT_READY_MESSAGE`.
    """
    queryset = W9Form.objects.filter(
        user=user, pk__in=ids, uploaded=True, deleted_at__isnull=True
    ).select_related('vendor')
    if lock:
        queryset = queryset.select_for_update(of=('self',)).order_by('pk')
    found = {form.pk: form for form in queryset}
    if len(found) != len(ids):
        raise _error('forms', FORMS_GONE_MESSAGE)
    if any(form.status != W9Status.READY for form in found.values()):
        raise _error('forms', NOT_READY_MESSAGE)
    return [found[i] for i in ids]


def _sent_note(addresses: list[str]) -> str:
    note = f'Shared with {", ".join(addresses)}'
    return note if len(note) <= SENT_NOTE_MAX else note[: SENT_NOTE_MAX - 1] + '…'


# -- Sending -------------------------------------------------------------------------------------


def send_share(
    user: User,
    form_ids: Iterable[object],
    addresses: Iterable[object],
    message: object = '',
    *,
    charge: ChargeEmails | None = None,
) -> W9Share:
    """Send these W-9s to accounting: make the share, remember who it goes to, stamp the W-9s as
    sent and queue one email per person. `charge(n)` is called once with the number of emails,
    after every check that needs no write.

    Raises:
        ValidationError: see the module docstring for the checks and their order.
        ratelimit.RateLimitExceeded: from `charge`.
    """
    require_sendable(user)
    ids = clean_form_ids(form_ids)
    load_forms(user, ids)
    people = clean_addresses(addresses)
    text = clean_share_message(message)
    if charge is not None:
        charge(len(people))
    return _write(user, ids, people, text)


def _write(user: User, ids: list[UUID], addresses: list[str], message: str) -> W9Share:
    """The transaction of `send_share`: lock the W-9s, check again what can have changed since the
    unlocked read (a W-9 trashed, edited, or the storage paused meanwhile), create the share, its
    recipients and links, mark the W-9s as sent and queue the emails on commit."""
    with transaction.atomic():
        require_sendable(user)
        forms = load_forms(user, ids, lock=True)
        now = timezone.now()
        days = W9Settings.load().share_days
        share = W9Share.objects.create(
            user=user, message=message, expires_at=now + timedelta(days=days)
        )
        share.forms.add(*forms)
        W9ShareRecipient.objects.bulk_create(
            [
                W9ShareRecipient(share=share, email=address, last_sent_at=now)
                for address in addresses
            ]
        )
        W9Form.objects.filter(pk__in=ids, sent_at__isnull=True).update(
            sent_at=now, sent_note=_sent_note(addresses), updated_at=now
        )
        for address in addresses:
            enqueue_after_commit(send_share_email, str(share.pk), address, now.isoformat())
    return share


def cooldown_wait(recipient: W9ShareRecipient, now: datetime | None = None) -> timedelta | None:
    """How long until `recipient` may be emailed again, or `None` when it may be now."""
    if recipient.last_sent_at is None:
        return None
    wait = recipient.last_sent_at + RESEND_COOLDOWN - (now or timezone.now())
    return wait if wait > timedelta(0) else None


def _cooldown_error(wait: timedelta) -> ValidationError:
    minutes = max(1, math.ceil(wait.total_seconds() / 60))
    unit = 'minute' if minutes == 1 else 'minutes'
    return ValidationError(f'This person was emailed recently; you can resend in {minutes} {unit}.')


def require_resendable(share: W9Share) -> None:
    """The share works and its owner's email is confirmed (`share.user` is read). An unconfirmed
    owner is told so (not that the link no longer works)."""
    if not _is_live(share):
        raise ValidationError(NOT_WORKING_MESSAGE)
    if not share.user.email_confirmed:
        raise ValidationError(UNCONFIRMED_MESSAGE)


def resend(recipient: W9ShareRecipient, *, charge: ChargeEmails | None = None) -> W9ShareRecipient:
    """Email one person the link again (with the share's message). The same refusals as
    `send_share`, in order, all before `charge`: the share works, the owner's email is confirmed,
    and the person was not emailed within `RESEND_COOLDOWN`. The claim is one conditional
    `UPDATE`, so two quick clicks email the person once.

    Raises:
        ValidationError: as above, with the cooldown on no field.
        ratelimit.RateLimitExceeded: from `charge`.
    """
    share = W9Share.objects.select_related('user').get(pk=recipient.share_id)
    require_resendable(share)
    wait = cooldown_wait(recipient)
    if wait is not None:
        raise _cooldown_error(wait)
    if charge is not None:
        charge(1)
    with transaction.atomic():
        fresh = (
            W9Share.objects.select_for_update(of=('self',)).select_related('user').get(pk=share.pk)
        )
        require_resendable(fresh)
        now = timezone.now()
        claimed = (
            W9ShareRecipient.objects.filter(pk=recipient.pk)
            .filter(Q(last_sent_at__isnull=True) | Q(last_sent_at__lte=now - RESEND_COOLDOWN))
            .update(last_sent_at=now)
        )
        if not claimed:
            try:
                recipient.refresh_from_db()
            except W9ShareRecipient.DoesNotExist:
                raise ValidationError(NO_LONGER_MESSAGE) from None
            raise _cooldown_error(cooldown_wait(recipient) or RESEND_COOLDOWN)
        recipient.last_sent_at = now
        enqueue_after_commit(send_share_email, str(share.pk), recipient.email, now.isoformat())
    return recipient


def remove_recipient(recipient: W9ShareRecipient) -> bool:
    """Take one person off the share (a wrong address, someone who left): a conditional delete,
    idempotent, always allowed and never rate limited (it only reduces who may open the W-9s).
    Returns whether this call removed them.

    It takes effect on the next request: every request of the public page re-reads the
    recipients (`share_public.verified_email`), so a reader already verified as this address is
    sent back to the start, and no code can be asked for or checked for it. A code already
    emailed to them is retired too. The download log keeps the address (it is a copy, not a
    link), so what they downloaded stays on record."""
    from apps.core.services.email_verification import invalidate

    from . import share_public

    email = recipient.email
    removed = bool(
        W9ShareRecipient.objects.filter(pk=recipient.pk, share_id=recipient.share_id).delete()[0]
    )
    if removed:
        try:
            invalidate(email, share_public.purpose_for(recipient.share_id))
        except Exception:
            logger.exception('Could not retire the pending code of a removed W-9 recipient')
    return removed


def revoke_share(share: W9Share) -> bool:
    """Revoke the link: final, idempotent, always allowed (whatever the state of the owner's
    account) and never rate limited. Deletes the "download all" zip too. Returns whether this call
    did it."""
    from . import share_zip

    now = timezone.now()
    won = bool(
        W9Share.objects.filter(pk=share.pk, user_id=share.user_id, revoked_at__isnull=True).update(
            revoked_at=now
        )
    )
    if won:
        share.revoked_at = now
        share_zip.discard_zip(share)
    return won


# -- Reading -------------------------------------------------------------------------------------


def list_shares(user: User) -> QuerySet:
    """The user's shares, newest first, with `recipient_count`, `form_count` (W-9s still on
    file) and `download_count`, in one query."""
    return (
        W9Share.objects.filter(user=user)
        .annotate(
            recipient_count=Count('recipients', distinct=True),
            form_count=Count(
                'forms',
                filter=Q(forms__uploaded=True, forms__deleted_at__isnull=True),
                distinct=True,
            ),
            download_count=Count('downloads', distinct=True),
        )
        .order_by('-created_at', '-pk')
    )


def attach_recipient_emails(shares: list[W9Share]) -> list[W9Share]:
    """Give each share `recipient_emails` (a list, sorted ignoring case) with one query for all
    of them. Returns `shares`."""
    by_share: dict[UUID, list[str]] = {share.pk: [] for share in shares}
    if shares:
        for share_id, email in W9ShareRecipient.objects.filter(share__in=shares).values_list(
            'share_id', 'email'
        ):
            by_share[share_id].append(email)
    for share in shares:
        setattr(share, 'recipient_emails', sorted(by_share[share.pk], key=str.lower))
    return shares


def shares_of_form(form: W9Form, limit: int = 10) -> list[W9Share]:
    """The shares a W-9 was in, newest first, each with `recipient_emails`."""
    return attach_recipient_emails(list(form.shares.order_by('-created_at', '-pk')[:limit]))


# -- The email -----------------------------------------------------------------------------------


@task
def send_share_email(share_id: str, email: str, claimed_at: str = '') -> None:
    """ "<owner> shared N W-9 forms with you" -- to one person, at the first send and on a resend.
    The subject is fixed (nothing the owner typed in it); the owner's name, the message and the
    names of the vendors and W-9s are in the body, autoescaped in the HTML. **No file and no
    taxpayer ID, not even the last four digits**: a link, and a line saying a code is emailed
    before the files open. Nothing is sent in the cases the module docstring lists. An empty
    `claimed_at` skips that check."""
    share = W9Share.objects.select_related('user').filter(pk=share_id).first()
    if share is None:
        return
    person = share.recipients.filter(email__iexact=email).first()
    if person is None:
        return
    if claimed_at:
        try:
            claimed = datetime.fromisoformat(claimed_at)
        except ValueError:
            return
        if person.last_sent_at != claimed:
            return
    try:
        require_resendable(share)
    except ValidationError:
        return
    live = list(live_forms_of(share))
    if not live:
        return
    listed = [form_label(form) for form in live[:EMAIL_LIST_MAX]]
    context = {
        'owner_name': owner_name(share.user),
        'count': len(live),
        'names': listed,
        'more': len(live) - len(listed),
        'message': share.message,
        'link': link_url(share),
        'expires_at': f'{format_utc(share.expires_at)} UTC',
    }
    send_email(
        to=person.email,
        subject=SUBJECT,
        text_body=render_to_string('w9/emails/share.txt', context),
        html_body=render_to_string('w9/emails/share.html', context),
    )
