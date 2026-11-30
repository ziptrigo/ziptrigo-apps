"""Asking a vendor for a W-9 (issue #360, phase 5b): a request is a link, `<BASE_URL>/w9r/<code>`,
the vendor opens to upload their W-9 straight into the owner's W-9 Tracker, with no account. The
owner emails it from here (optional) or copies it.

**The owner's side.** `create_request` makes **every refusal before it charges**, so a refused
request spends no budget, in this order: W-9 storage is set up and not paused, and the owner's
email is confirmed **whether or not an address was given** (`is_available` needs it for the link to
work at all, so a link-only request of an unconfirmed owner would be a dead link, and an
unconfirmed account must not email strangers); the vendor (a picked one, one the typed name matches, or a new one: see below); the
address and the message (cleaned, at most `REQUEST_MESSAGE_MAX`, no whole taxpayer ID); no open
request for that vendor yet (the existing one is offered instead); and at most `MAX_OPEN_REQUESTS`
open requests. Then `charge(n)` spends one hit of `W9_REQUEST_USER` for the request plus one per
email queued (peeked first: a request that does not fit creates nothing), and one transaction (the
vendor locked first, then the account, as everywhere vendors are involved) creates the request,
remembers the address for the vendor (`W9VendorEmail`) and queues `send_request_email` on commit.

**The vendor.** A request is always for a vendor of the owner's: a picked one (`vendor_id`), the one
a typed name matches exactly (by name or by the key its aliases hold), else a new one created
**vetted** (the owner confirmed it by asking, as saving a W-9 under a typed name does). A typed name
that is only *near* a vendor (`lookup_vendor`) is refused with `NearVendorMatchError` unless
`confirm_new` is set: the dialog offers that vendor and asks. The request keeps a copy of the name
(`vendor_name`, at most `REQUEST_VENDOR_NAME_MAX`). An **open** request is a use of its vendor (it
blocks deleting the vendor, and a merge moves it); an ended one (revoked, expired or fulfilled) is
not: `W9Request.vendor` is `SET_NULL`, so the vendor can be deleted and the request keeps
`vendor_name`. A merge of two vendors that each have an open request leaves the kept vendor with
both (allowed: `open_request_for_vendor` answers the newest).

**The email.** `send_request_email(request_id, claimed_at)` (a task, queued on commit) re-reads
everything and sends nothing for a request that is gone, no longer open (revoked, fulfilled,
expired), whose owner can't sign in, has an unconfirmed email or whose storage is off or paused, a
request with no address left (it was edited away) or when `claimed_at` (the `last_sent_at` the
request claimed) is no longer the request's: tasks run at least once, so a duplicate run, or one
after a newer resend, finds a different value and stays quiet. It is sent to the request's address
*now*, so an address edited before it runs is the one emailed. **The subject is fixed**: nothing
the owner typed goes in it. **The cooldown is the request's, not the address's**: editing the
address does not forget the last send (an A -> B -> A edit would otherwise skip the 10-minute wait
before A is emailed again), so a corrected address can be resent once the cooldown is over.

**The vendor's side** (`start_request_upload`, `complete_request_upload`; the page and endpoints are
`views.request_public`). The vendor uploads **one** file. Whoever holds the link can start uploads,
so there are two bounds on what a link can use of the owner's daily cap: the link itself allows at
most `MAX_STARTS_PER_REQUEST` starts in all (`W9Request.upload_starts`, bumped in the start's
transaction; past it "This link has been used too many times. Ask <owner> for a new one."), and
all request links together take at most `W9Settings.max_request_files_per_day` of the owner's
shared slots in 24 hours (`take_intake_slot(request_limit=)`, the email sub-cap's twin: web uploads
are never limited by it). A start takes one daily slot, links the new upload as `request.form` and
**leaves the replaced unfinished upload alone, row and object**: its presigned PUT stays valid for
a while, so deleting at once could leave an object nothing finds. The hourly `w9.cleanup_uploads`
removes it (object and row) after 24 hours, and a PUT that lands later is collected the same way.
A `complete` for a replaced upload is refused ("This upload was replaced by a newer one.") and
touches nothing. The completion verifies the object like any upload and, in one transaction with
the request row locked first, marks the request fulfilled by a conditional write: a second upload
of a fulfilled request is refused ("This request already has a W-9. Thank you."), one of a request
revoked or expired meanwhile is refused and deleted. The W-9 is filed under the request's vendor
(not confirmed until the owner saves the form), its source is `request`, and it is **read
automatically** like any upload: the owner asked for it, so the usual reading price is charged to
them (parked in `waiting for credits` when they can't pay, "Needs review" when reading is off). The
owner gets one in-app notice. **Lock order**: the request row first, then the W-9 rows, then the
account; a vendor merge (`services.vendors.reassign_w9`) moves the requests before the W-9 rows, so
it takes the same order.
"""

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Case, F, IntegerField, Q, QuerySet, Value, When
from django.tasks import task
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core import ratelimit
from apps.core.datetime_format import format_utc
from apps.core.services import notifications
from apps.core.services.email import send_email
from apps.core.services.queue import enqueue_after_commit
from apps.vendors.services import (
    check_name,
    clean_name,
    create_with_alias,
    lock_vendor,
    lookup_vendor,
    normalize_key,
    vet_vendor,
)

from ..limits import (
    IRS_W9_URL,
    MAX_OPEN_REQUESTS,
    MAX_STARTS_PER_REQUEST,
    REQUEST_MESSAGE_MAX,
    REQUEST_RETENTION_AFTER_END,
    REQUEST_VENDOR_NAME_MAX,
    RESEND_COOLDOWN,
)
from ..models import (
    FormSource,
    Vendor,
    VendorAliasSource,
    W9Form,
    W9Request,
    W9Settings,
    W9Status,
    W9VendorEmail,
)
from . import uploads
from .accounts import is_frozen, lock_account, take_intake_slot
from .actions import resolve_vendor
from .errors import AccountFrozenError, DailyLimitExceededError, StorageNotConfiguredError
from .shares import normalize_email, owner_can_sign_in, owner_name
from .storage import file_key, get_storage, is_configured
from .text import clean_message
from .tin import contains_full_tin

logger = logging.getLogger(__name__)

#: Spends `n` hits of the per-user budget; raises `ratelimit.RateLimitExceeded` at the first one
#: over the limit.
ChargeHits = Callable[[int], None]

SUBJECT = 'A W-9 form was requested from you'
NOTICE_KEY_PREFIX = 'w9_request_fulfilled:'

UNCONFIRMED_MESSAGE = 'Confirm your email address to request W-9s.'
LINK_USED_UP_MESSAGE = 'This link has been used too many times. Ask {owner} for a new one.'
NOT_OPEN_MESSAGE = 'This request is no longer open.'
NO_ADDRESS_MESSAGE = 'This request has no email address to send to.'
TIN_IN_MESSAGE = (
    "Don't put a taxpayer ID in the message. The vendor sends it on their W-9, and only its last "
    '4 digits are kept here.'
)
TOO_MANY_MESSAGE = (
    f'You can have at most {MAX_OPEN_REQUESTS} open W-9 requests. Revoke some you no longer need.'
)
ALREADY_FULFILLED_MESSAGE = 'This request already has a W-9. Thank you.'
NOT_ACCEPTING_MESSAGE = "This link isn't accepting a W-9 right now."
REPLACED_MESSAGE = 'This upload was replaced by a newer one. Upload the file again.'
CANT_ACCEPT_NOW_MESSAGE = "This W-9 can't be accepted right now. Try again later."
VENDOR_GONE_MESSAGE = 'That vendor no longer exists. Choose another.'

#: What the owner's fields say to a field that was not sent (`edit_request`).
UNCHANGED: Any = object()


class UnconfirmedEmailError(ValidationError):
    """The owner's email is not confirmed, so a request would be a dead link (the page is neutral
    for it) and could email a stranger. Its own class so the pages can offer the confirmation
    link without comparing message text."""

    def __init__(self) -> None:
        super().__init__(UNCONFIRMED_MESSAGE)


class OpenRequestExistsError(ValidationError):
    """The vendor already has an open request: offered instead of a second one (`request`)."""

    def __init__(self, existing: W9Request) -> None:
        super().__init__(
            {
                'vendor': f'A W-9 was already requested from {existing.vendor_name} and is still open.'
            }
        )
        self.existing = existing


class NearVendorMatchError(ValidationError):
    """The typed name is not a vendor of the owner's but looks like one (`vendor`): the dialog
    offers it and asks, and `confirm_new` says "no, a new vendor"."""

    def __init__(self, typed: str, vendor: Vendor) -> None:
        super().__init__(
            {
                'vendor': (
                    f'"{typed}" looks like your vendor "{vendor.name}". Choose it from the '
                    'suggestions, or confirm that it is a new vendor.'
                )
            }
        )
        self.typed = typed
        self.vendor = vendor


def _error(field: str, message: str) -> ValidationError:
    return ValidationError({field: message})


# -- Charging ------------------------------------------------------------------------------------


def charge_request_hits(user: User, count: int) -> None:
    """Spend `count` hits of the per-user `W9_REQUEST_USER` budget (one for a request, one more
    per email about to be queued). The remaining budget is read first: a request that does not fit
    raises `ratelimit.RateLimitExceeded` (with how long to wait) **before any hit**, so it spends
    nothing. Only a race with another request can still pass the check and then run out part way.
    Bind it to the user (`functools.partial`) and pass it as `charge`."""
    peeked = ratelimit.peek_user(user, 'W9_REQUEST_USER')
    # `remaining` is -1 when nothing is counted (limiting off, storage failure): always allowed.
    if not peeked.allowed or 0 <= peeked.remaining < count:
        raise ratelimit.RateLimitExceeded(
            retry_after=peeked.retry_after, message=ratelimit.retry_message(peeked.retry_after)
        )
    for _ in range(count):
        result = ratelimit.hit_user(user, 'W9_REQUEST_USER')
        if not result.allowed:
            raise ratelimit.RateLimitExceeded(
                retry_after=result.retry_after, message=ratelimit.retry_message(result.retry_after)
            )


# -- Availability --------------------------------------------------------------------------------


def link_url(request: W9Request) -> str:
    """The address emailed to the vendor (`BASE_URL`, never read from a request)."""
    return f'{settings.BASE_URL.rstrip("/")}{reverse("w9r:page", args=[request.code])}'


@lru_cache(maxsize=256)
def qr_data_uri(url: str) -> str:
    """The `data:` URI of a black-on-white PNG QR code of `url`, rendered in memory and stored
    nowhere. Cached per address: a code never changes what it encodes."""
    import base64

    from apps.core.services.qr_image import render_png

    png = render_png(url, scale=6, border=2)
    return f'data:image/png;base64,{base64.b64encode(png).decode("ascii")}'


def open_filter(now: datetime) -> Q:
    """The `Q` of the requests that are open at `now`."""
    return Q(revoked_at__isnull=True, fulfilled_at__isnull=True, expires_at__gt=now)


def is_available(request: W9Request, now: datetime | None = None) -> bool:
    """The link works: not revoked, not expired, its owner's account can sign in **and their email
    is confirmed**, and W-9 storage is set up and not paused (`request.user` is read: load it with
    `select_related('user')`). A *fulfilled* request still works: its page says thank you."""
    if request.revoked_at is not None or request.expires_at <= (now or timezone.now()):
        return False
    owner = request.user
    if not (owner_can_sign_in(owner) and owner.email_confirmed):
        return False
    return is_configured() and not is_frozen(owner)


def get_available(code: str) -> W9Request | None:
    """The request with this code if its link works now, else `None` -- for every reason alike
    (unknown or over-long code, revoked, expired, owner unusable, storage off or paused)."""
    if not code or len(code) > 64:
        return None
    found = W9Request.objects.select_related('user', 'vendor').filter(code=code).first()
    if found is None or not is_available(found):
        return None
    return found


def accepting(request: W9Request, now: datetime | None = None) -> bool:
    """The request takes an upload now: open (not fulfilled, revoked or expired) and its link works
    (`is_available`)."""
    return request.is_open and is_available(request, now)


def open_requests(user: User) -> QuerySet:
    """The user's requests that are open now."""
    return W9Request.objects.filter(open_filter(timezone.now()), user=user)


def open_request_for_vendor(user: User, vendor: Vendor | int | None) -> W9Request | None:
    if vendor is None:
        return None
    return open_requests(user).filter(vendor=vendor).order_by('-created_at').first()


def require_requestable(user: User) -> None:
    """The owner can ask: W-9 storage set up and not paused and their email confirmed -- whether
    or not an address is given, because the link of an unconfirmed owner doesn't work
    (`is_available`) and an unconfirmed account must not email strangers.

    Raises:
        StorageNotConfiguredError, AccountFrozenError: as everywhere W-9 files are touched.
        UnconfirmedEmailError: `UNCONFIRMED_MESSAGE` (on no field).
    """
    if not is_configured():
        raise StorageNotConfiguredError()
    if is_frozen(user):
        raise AccountFrozenError('Your W-9s are paused until you add credits.')
    if not user.email_confirmed:
        raise UnconfirmedEmailError()


# -- Checking ------------------------------------------------------------------------------------


def clean_request_email(value: object) -> str:
    """The address typed, validated and normalised, or `''` for none."""
    candidate = str(value or '').strip()
    if not candidate:
        return ''
    try:
        validate_email(candidate)
    except ValidationError:
        raise _error('email', f'"{candidate[:80]}" is not a valid email address.') from None
    return normalize_email(candidate)


def clean_request_message(value: object) -> str:
    cleaned = clean_message(value)
    if len(cleaned) > REQUEST_MESSAGE_MAX:
        raise _error('message', f'Keep the message to {REQUEST_MESSAGE_MAX} characters or fewer.')
    if contains_full_tin(cleaned):
        raise _error('message', TIN_IN_MESSAGE)
    return cleaned


@dataclass(slots=True)
class Plan:
    """What `plan_request` decided, with nothing written."""

    vendor: Vendor | None
    """The owner's existing vendor, or `None` when a new one is to be made (`new_name`)."""
    vendor_name: str
    email: str
    message: str


def _vendor_gone() -> ValidationError:
    return _error('vendor_id', VENDOR_GONE_MESSAGE)


def plan_request(
    user: User,
    *,
    vendor_name: object = '',
    vendor_id: object = None,
    email: object = '',
    message: object = '',
    confirm_new: bool = False,
) -> Plan:
    """Every refusal `create_request` can make before it charges, with no writes and no locks (the
    dialog's POST runs it first so a refused request spends no budget; `create_request` decides
    again under the locks).

    Raises:
        StorageNotConfiguredError, AccountFrozenError: see `require_requestable`.
        NearVendorMatchError: the name only looks like a vendor and `confirm_new` is not set.
        OpenRequestExistsError: the vendor has an open request.
        ValidationError: keyed `vendor`, `vendor_id`, `email` or `message`, or on no field.
    """
    cleaned_email = clean_request_email(email)
    require_requestable(user)
    text = clean_name(str(vendor_name or ''))
    if not text and vendor_id in (None, ''):
        raise _error('vendor', "Enter the vendor's name.")
    try:
        vendor = resolve_vendor(user, text, vendor_id)
    except ValidationError as exc:
        if hasattr(exc, 'error_dict') and 'vendor_id' in exc.error_dict:
            raise
        raise _error('vendor', exc.messages[0]) from None
    if vendor is None and vendor_id not in (None, ''):
        # A picked vendor with no name typed: the id alone is the vendor.
        try:
            vendor = Vendor.objects.filter(pk=int(str(vendor_id)), user=user).first()
        except ValueError:
            vendor = None
        if vendor is None:
            raise _vendor_gone()
    if vendor is None:
        try:
            check_name(text)
        except ValidationError as exc:
            raise _error('vendor', exc.messages[0]) from None
        if len(text) > REQUEST_VENDOR_NAME_MAX:
            raise _error(
                'vendor', f'Keep the vendor name to {REQUEST_VENDOR_NAME_MAX} characters or fewer.'
            )
        near = lookup_vendor(user, text)
        if near is not None and not confirm_new:
            raise NearVendorMatchError(text, near)
        name = text
    else:
        name = vendor.name[:REQUEST_VENDOR_NAME_MAX]
    cleaned_message = clean_request_message(message)
    existing = open_request_for_vendor(user, vendor)
    if existing is not None:
        raise OpenRequestExistsError(existing)
    if open_requests(user).count() >= MAX_OPEN_REQUESTS:
        raise ValidationError(TOO_MANY_MESSAGE)
    return Plan(vendor=vendor, vendor_name=name, email=cleaned_email, message=cleaned_message)


def remembered_email(user: User, vendor: Vendor | int | None) -> str:
    """The address the vendor's last request went to (`''` when none): what the dialog prefills."""
    if vendor is None:
        return ''
    row = W9VendorEmail.objects.filter(user=user, vendor=vendor).first()
    return row.email if row is not None else ''


def remember_email(user: User, vendor: Vendor, email: str) -> None:
    """Keep `email` as the vendor's W-9 address (inside the caller's transaction)."""
    if not email:
        return
    row, created = W9VendorEmail.objects.get_or_create(
        user=user, vendor=vendor, defaults={'email': email}
    )
    if not created and row.email != email:
        row.email = email
        row.save(update_fields=['email', 'updated_at'])


# -- Creating ------------------------------------------------------------------------------------


def create_request(
    user: User,
    *,
    vendor_name: object = '',
    vendor_id: object = None,
    email: object = '',
    message: object = '',
    confirm_new: bool = False,
    charge: ChargeHits | None = None,
) -> W9Request:
    """Ask a vendor for a W-9: make the request and, with an address, queue the email. `charge(n)`
    is called once (`1 + 1` with an address), after every check that needs no write.

    Raises:
        ValidationError and the others `plan_request` raises; `ratelimit.RateLimitExceeded` from
        `charge`.
    """
    plan = plan_request(
        user,
        vendor_name=vendor_name,
        vendor_id=vendor_id,
        email=email,
        message=message,
        confirm_new=confirm_new,
    )
    if charge is not None:
        charge(2 if plan.email else 1)
    return _write(user, plan, confirm_new=confirm_new)


def _write(user: User, plan: Plan, *, confirm_new: bool) -> W9Request:
    """The transaction of `create_request`: lock the vendor and then the account, check again what
    can have changed since the unlocked read, make the vendor when it is new, and create the
    request."""
    with transaction.atomic():
        vendor: Vendor | None = None
        if plan.vendor is not None:
            # The vendor first, read again under its lock (merged away or deleted since).
            vendor = lock_vendor(plan.vendor.pk)
            if vendor is None or vendor.user_id != user.pk:
                raise _vendor_gone()
        lock_account(user)
        require_requestable(user)
        if vendor is None:
            near = lookup_vendor(user, plan.vendor_name)
            if near is not None and not confirm_new:
                raise NearVendorMatchError(plan.vendor_name, near)
            vendor = create_with_alias(
                user,
                plan.vendor_name,
                normalize_key(plan.vendor_name),
                vetted=True,
                source=VendorAliasSource.USER,
            )
        else:
            vet_vendor(vendor)
        existing = open_request_for_vendor(user, vendor)
        if existing is not None:
            raise OpenRequestExistsError(existing)
        if open_requests(user).count() >= MAX_OPEN_REQUESTS:
            raise ValidationError(TOO_MANY_MESSAGE)
        now = timezone.now()
        days = W9Settings.load().request_days
        created = W9Request.objects.create(
            user=user,
            vendor=vendor,
            vendor_name=plan.vendor_name,
            email=plan.email,
            message=plan.message,
            expires_at=now + timedelta(days=days),
            last_sent_at=now if plan.email else None,
        )
        if plan.email:
            remember_email(user, vendor, plan.email)
            enqueue_after_commit(send_request_email, str(created.pk), now.isoformat())
    return created


# -- Changing, resending, revoking ---------------------------------------------------------------


def check_edit(
    request: W9Request, *, email: object = UNCHANGED, message: object = UNCHANGED
) -> tuple[str, str, bool]:
    """The values an edit would write and whether they differ, with no writes: `(email, message,
    changed)`. A request that is not open can't be edited."""
    if not request.is_open:
        raise ValidationError(NOT_OPEN_MESSAGE)
    new_email = request.email if email is UNCHANGED else clean_request_email(email)
    new_message = request.message if message is UNCHANGED else clean_request_message(message)
    return new_email, new_message, (new_email, new_message) != (request.email, request.message)


def edit_request(
    request: W9Request,
    *,
    email: object = UNCHANGED,
    message: object = UNCHANGED,
    charge: ChargeHits | None = None,
) -> bool:
    """Change the address and/or the message of an open request (nothing is emailed: **Resend**
    does that). The last send is **kept** when the address changes, so the resend cooldown can't
    be skipped by editing A -> B -> A; an email still queued is sent to the address as edited.
    Returns whether anything changed; an edit that changes nothing spends nothing.

    Raises:
        ValidationError: the request is not open, or a field is invalid (keyed `email`/`message`).
        ratelimit.RateLimitExceeded: from `charge` (one hit).
    """
    new_email, new_message, changed = check_edit(request, email=email, message=message)
    if not changed:
        return False
    if charge is not None:
        charge(1)
    with transaction.atomic():
        fresh = W9Request.objects.select_for_update(of=('self',)).get(pk=request.pk)
        if not fresh.is_open:
            raise ValidationError(NOT_OPEN_MESSAGE)
        fresh.email = new_email
        fresh.message = new_message
        fresh.save(update_fields=['email', 'message'])
        if new_email and fresh.vendor_id is not None:
            remember_email(fresh.user, fresh.vendor, new_email)
    request.email, request.message = new_email, new_message
    return True


def cooldown_wait(request: W9Request, now: datetime | None = None) -> timedelta | None:
    """How long until the vendor may be emailed again, or `None` when it may be now."""
    if request.last_sent_at is None:
        return None
    wait = request.last_sent_at + RESEND_COOLDOWN - (now or timezone.now())
    return wait if wait > timedelta(0) else None


def _cooldown_error(wait: timedelta) -> ValidationError:
    minutes = max(1, math.ceil(wait.total_seconds() / 60))
    unit = 'minute' if minutes == 1 else 'minutes'
    return ValidationError(f'The vendor was emailed recently; you can resend in {minutes} {unit}.')


def check_resend(request: W9Request) -> None:
    """The refusals of `resend`, with no writes: the request is open, it has an address, the
    owner's account can ask (email confirmed, storage set up and not paused) and the cooldown
    is over. The owner is `request.user` (load it)."""
    if not request.is_open:
        raise ValidationError(NOT_OPEN_MESSAGE)
    if not request.email:
        raise ValidationError(NO_ADDRESS_MESSAGE)
    require_requestable(request.user)
    wait = cooldown_wait(request)
    if wait is not None:
        raise _cooldown_error(wait)


def resend(request: W9Request, *, charge: ChargeHits | None = None) -> W9Request:
    """Email the vendor the link again (with the message). The refusals of `check_resend`, all
    before `charge`. The claim is one conditional `UPDATE`, so two quick clicks email once.

    Raises:
        ValidationError, StorageNotConfiguredError, AccountFrozenError: as `check_resend`.
        ratelimit.RateLimitExceeded: from `charge` (one hit).
    """
    check_resend(request)
    if charge is not None:
        charge(1)
    with transaction.atomic():
        fresh = (
            W9Request.objects.select_for_update(of=('self',))
            .select_related('user')
            .get(pk=request.pk)
        )
        if not fresh.is_open:
            raise ValidationError(NOT_OPEN_MESSAGE)
        if not fresh.email:
            raise ValidationError(NO_ADDRESS_MESSAGE)
        require_requestable(fresh.user)
        now = timezone.now()
        claimed = (
            W9Request.objects.filter(pk=fresh.pk)
            .filter(Q(last_sent_at__isnull=True) | Q(last_sent_at__lte=now - RESEND_COOLDOWN))
            .update(last_sent_at=now)
        )
        if not claimed:
            fresh.refresh_from_db()
            raise _cooldown_error(cooldown_wait(fresh) or RESEND_COOLDOWN)
        request.last_sent_at = now
        enqueue_after_commit(send_request_email, str(fresh.pk), now.isoformat())
    return request


def revoke_request(request: W9Request) -> bool:
    """Revoke the link: final, idempotent, always allowed (whatever the state of the owner's
    account) and never rate limited. A W-9 the vendor was uploading when it was revoked is refused
    at its completion. Returns whether this call did it."""
    now = timezone.now()
    won = bool(
        W9Request.objects.filter(
            pk=request.pk, user_id=request.user_id, revoked_at__isnull=True
        ).update(revoked_at=now)
    )
    if won:
        request.revoked_at = now
    return won


# -- Reading -------------------------------------------------------------------------------------


def list_requests(user: User) -> QuerySet:
    """The user's requests: open ones first, then the others, newest first in each; the W-9 and
    the vendor loaded."""
    now = timezone.now()
    return (
        W9Request.objects.filter(user=user)
        .select_related('vendor', 'form')
        .annotate(
            rank=Case(
                When(open_filter(now), then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            )
        )
        .order_by('rank', '-created_at', '-pk')
    )


# -- The email -----------------------------------------------------------------------------------


@task
def send_request_email(request_id: str, claimed_at: str = '') -> None:
    """ "<owner> asked you for a W-9" -- to the request's address, at the first send and on a
    resend. The subject is fixed (nothing the owner typed in it); the owner's name, the vendor's
    name and the message are in the body, autoescaped in the HTML. The body has the link and the
    IRS's blank form. Nothing is sent in the cases the module docstring lists. An empty
    `claimed_at` skips that check."""
    found = W9Request.objects.select_related('user').filter(pk=request_id).first()
    if found is None or not found.email:
        return
    if claimed_at:
        try:
            claimed = datetime.fromisoformat(claimed_at)
        except ValueError:
            return
        if found.last_sent_at != claimed:
            return
    if not found.is_open:
        return
    owner = found.user
    if not (owner_can_sign_in(owner) and owner.email_confirmed):
        return
    if not is_configured() or is_frozen(owner):
        return
    context = {
        'owner_name': owner_name(owner),
        'vendor_name': found.vendor_name,
        'message': found.message,
        'link': link_url(found),
        'expires_at': f'{format_utc(found.expires_at)} UTC',
        'irs_url': IRS_W9_URL,
    }
    send_email(
        to=found.email,
        subject=SUBJECT,
        text_body=render_to_string('w9/emails/request.txt', context),
        html_body=render_to_string('w9/emails/request.html', context),
    )


# -- The vendor's upload -------------------------------------------------------------------------


def check_request_upload(
    request: W9Request, filename: str, size: int, content_type: str, checksum_sha256: str
) -> tuple[str, str, str]:
    """Every refusal `start_request_upload` can make for the file itself, with no writes (the view
    runs it before it charges the per-IP upload budget): the request takes a W-9 (not fulfilled),
    the link has not been used too many times, storage is set up and not paused, the owner's daily
    cap (and the request links' sub-cap) has room, and the file's size, type and checksum are
    fine. Returns the cleaned `(filename, declared type, checksum)`.

    Raises:
        ValidationError: `ALREADY_FULFILLED_MESSAGE`, `NOT_ACCEPTING_MESSAGE`, `LINK_USED_UP_MESSAGE`
            (`MAX_STARTS_PER_REQUEST` starts used), a file problem, or `CANT_ACCEPT_NOW_MESSAGE`
            (storage, a paused account or a daily cap: the vendor is told nothing about the
            owner's account).
    """
    if request.fulfilled_at is not None:
        raise ValidationError(ALREADY_FULFILLED_MESSAGE)
    if not accepting(request):
        raise ValidationError(NOT_ACCEPTING_MESSAGE)
    if request.upload_starts >= MAX_STARTS_PER_REQUEST:
        raise ValidationError(LINK_USED_UP_MESSAGE.format(owner=owner_name(request.user)))
    try:
        return uploads.check_upload(
            request.user,
            filename,
            size,
            content_type,
            checksum_sha256,
            vendor=request.vendor,
            request_limit=W9Settings.load().max_request_files_per_day,
        )
    except StorageNotConfiguredError, AccountFrozenError, DailyLimitExceededError:
        raise ValidationError(CANT_ACCEPT_NOW_MESSAGE) from None


def start_request_upload(
    request: W9Request, filename: str, size: int, content_type: str, checksum_sha256: str
) -> uploads.UploadTicket:
    """Register the vendor's upload and presign its PUT: the owner's `W9Form`, filed under the
    request's vendor (read from the locked row), source `request`, linked as `request.form` and
    taking one of the owner's daily slots (and one of the request links' sub-cap) and one of the
    link's `MAX_STARTS_PER_REQUEST` starts. An earlier unfinished upload of the request is
    **detached, not deleted**: its row and object stay for the hourly cleanup of abandoned uploads
    (see the module docstring).

    Raises:
        ValidationError: see `check_request_upload`; also a request fulfilled, revoked or expired
            between the check and the lock, or a link whose starts were used up meanwhile.
    """
    filename, declared, checksum_sha256 = check_request_upload(
        request, filename, size, content_type, checksum_sha256
    )
    owner = request.user
    form = W9Form(
        user=owner,
        source=FormSource.REQUEST,
        original_filename=filename,
        content_type=declared,
        size_bytes=size,
        upload_checksum_sha256=checksum_sha256,
        uploaded=False,
        status=W9Status.RECEIVED,
    )
    form.file_key = file_key(owner.pk, form.pk)
    with transaction.atomic():
        # The request row first (the lock order of the module docstring).
        locked = (
            W9Request.objects.select_for_update(of=('self',))
            .select_related('user')
            .get(pk=request.pk)
        )
        if locked.fulfilled_at is not None:
            raise ValidationError(ALREADY_FULFILLED_MESSAGE)
        if not accepting(locked):
            raise ValidationError(NOT_ACCEPTING_MESSAGE)
        if locked.upload_starts >= MAX_STARTS_PER_REQUEST:
            raise ValidationError(LINK_USED_UP_MESSAGE.format(owner=owner_name(locked.user)))
        config = W9Settings.load()
        try:
            take_intake_slot(
                owner,
                config.max_files_per_user_per_day,
                request_limit=config.max_request_files_per_day,
            )
        except DailyLimitExceededError:
            raise ValidationError(CANT_ACCEPT_NOW_MESSAGE) from None
        # The vendor of the locked row: a merge that moved the request since the view read it
        # must not leave the new W-9 under the vendor that was merged away.
        form.vendor_id = locked.vendor_id
        form.save()
        W9Request.objects.filter(pk=locked.pk).update(
            form=form, upload_starts=F('upload_starts') + 1
        )
    url = get_storage().presigned_put_url(
        form.file_key, content_length=size, checksum_sha256=checksum_sha256
    )
    return uploads.UploadTicket(
        form=form,
        url=url,
        headers={'x-amz-checksum-sha256': checksum_sha256},
        expires_in=uploads.PUT_URL_EXPIRES_SECONDS,
    )


def _notify_fulfilled(request: W9Request, form: W9Form) -> None:
    """One in-app notice for the owner (not for an account that can't sign in), in a savepoint of
    its own: a failure to write it is logged and never undoes the upload."""
    if not owner_can_sign_in(request.user):
        return
    try:
        with transaction.atomic():
            key = f'{NOTICE_KEY_PREFIX}{request.pk}'
            notifications.delete_for_key(request.user_id, key, source='w9')
            notifications.notify(
                request.user_id,
                source='w9',
                title=f'{request.vendor_name} sent a W-9'[:140],
                body=(
                    'It is being read now: open it to check the details.'
                    if form.status == W9Status.RECEIVED
                    else 'Open it to fill in the details.'
                ),
                url=reverse('w9:detail', args=[form.pk]),
                key=key,
            )
    except Exception:
        logger.exception(
            'Could not notify user %s about W-9 request %s', request.user_id, request.pk
        )


def complete_request_upload(request: W9Request, form_id: object) -> W9Request:
    """Finish the vendor's upload after their PUT: verify the object like any upload, then, in one
    transaction with the request row locked first, mark the request fulfilled and the W-9 uploaded
    (and queue its reading). Idempotent for the W-9 that already fulfilled the request. A refused
    upload (the request revoked, expired or fulfilled meanwhile, a bad file) is deleted; one that
    was replaced by a newer upload is refused and left to the hourly cleanup.

    Raises:
        ValidationError: as above (`REPLACED_MESSAGE`, `NOT_ACCEPTING_MESSAGE`, a file problem).
        StorageNotConfiguredError: W-9 storage is not set up on this site.
    """
    try:
        wanted = UUID(str(form_id))
    except ValueError:
        raise ValidationError(REPLACED_MESSAGE) from None
    if request.fulfilled_at is not None and request.form_id == wanted:
        return request
    if request.fulfilled_at is not None:
        raise ValidationError(ALREADY_FULFILLED_MESSAGE)
    form = W9Form.objects.filter(pk=wanted, user_id=request.user_id).first()
    if form is None or request.form_id != wanted or form.source != FormSource.REQUEST:
        # A replaced upload (or an id that is none of this request's): refused and left alone. A
        # replaced one keeps its row, so the hourly cleanup of abandoned uploads removes it and
        # any object that lands late.
        raise ValidationError(REPLACED_MESSAGE)
    if form.uploaded:
        return request
    if not accepting(request):
        uploads.reject_upload(form, NOT_ACCEPTING_MESSAGE)
    verified = uploads.verify_upload(form)

    refusal = ''
    with transaction.atomic():
        locked = (
            W9Request.objects.select_for_update(of=('self',))
            .select_related('user')
            .get(pk=request.pk)
        )
        if locked.form_id != form.pk:
            refusal = REPLACED_MESSAGE
        elif locked.fulfilled_at is not None:
            # Fulfilled between our check and the lock. By this very upload (a second completion
            # of it raced us and won: the W-9 is theirs and must not be touched, object included)
            # that is success; by another, this one is refused.
            form.refresh_from_db(fields=['uploaded'])
            if not form.uploaded:
                refusal = ALREADY_FULFILLED_MESSAGE
        elif not accepting(locked):
            refusal = NOT_ACCEPTING_MESSAGE
        elif uploads.mark_uploaded(form, verified):
            now = timezone.now()
            W9Request.objects.filter(pk=locked.pk).update(fulfilled_at=now)
            locked.fulfilled_at = now
            form.status = W9Status.RECEIVED if verified.reading else W9Status.NEEDS_REVIEW
            _notify_fulfilled(locked, form)
    if refusal == REPLACED_MESSAGE:
        # Replaced between our check and the lock: left for the cleanup of abandoned uploads, like
        # every replaced upload (its row is what lets that find the object).
        raise ValidationError(refusal)
    if refusal:
        uploads.reject_upload(form, refusal)
    request.refresh_from_db()
    return request


# -- Purging -------------------------------------------------------------------------------------


def purge_ended(now: datetime | None = None, limit: int = 500) -> int:
    """Delete the requests that are over and of no use any more: ones revoked or expired more than
    `REQUEST_RETENTION_AFTER_END` ago that never got a W-9, and **fulfilled ones that were answered
    more than that long ago and whose W-9 is deleted for good** (`form` is `NULL` again; counted
    from when the request was answered, not from the deletion, so such a request goes at the next
    run after its W-9 does). A fulfilled request with its W-9 is kept with the link to it. Returns
    how many were deleted."""
    cutoff = (now or timezone.now()) - REQUEST_RETENTION_AFTER_END
    ended = Q(fulfilled_at__isnull=True) & (
        Q(revoked_at__lte=cutoff) | Q(revoked_at__isnull=True, expires_at__lte=cutoff)
    )
    orphaned = Q(fulfilled_at__lte=cutoff, form__isnull=True)
    ids = list(
        W9Request.objects.filter(ended | orphaned).order_by().values_list('pk', flat=True)[:limit]
    )
    if not ids:
        return 0
    # An unfinished upload of one of them is left to the hourly cleanup of abandoned uploads.
    return W9Request.objects.filter(pk__in=ids).delete()[1].get('w9.W9Request', 0)
