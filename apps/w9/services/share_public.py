"""What a recipient of a share does on the public page (`/w9s/<code>`, issue #360, phase 4): prove
they hold one of the addresses the share was emailed to, then list and download the W-9s.

**The link alone opens nothing**: the files carry taxpayer IDs, so the page first asks for the
reader's address and emails it a code -- **only when the address is one of the share's
recipients**, and `request_code` answers the same for every address (the email is queued for every
valid submission and the task decides, the shape of the sign-in code in
`apps.accounts.services.login_otp`). The code is `core.services.email_verification` with the
purpose `w9.share:<share id>` (so a code for one share opens nothing else, and no other code opens
this), a 30 minute validity and the shared `w9.share` daily cap per address. It is checked against
the *newest* row for the address (`confirm_latest_by_code`): the request that queued the email
never learned a row id, and a newer code replaces older ones. Every failure -- not a recipient, no
code started, wrong, expired, burned, replaced, used -- is the one neutral message.

A verified reader is remembered **in their session** (`{share id: [address, expires at]}`, at most
`MAX_VERIFIED_SHARES`) until the earlier of `VERIFIED_SESSION_MAX` and the share's own expiry, and
**every request re-checks** that the share still works and the address is still on it, so
revoking, expiring or removing a recipient takes effect at once. Nothing here stores the full
code or the verified state in the database.

**Trade-offs, accepted** (as the sign-in code's): someone who holds a share's link can supersede or
burn a recipient's pending code (a request after the cooldown, or wrong guesses), and the
recipient just asks again; the per-IP limits and the daily cap bound how often, and nothing else
about the recipient or the owner's account is touched.
"""

import logging
import re
import time
from typing import Any

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.http import HttpRequest
from django.tasks import task
from django.template.loader import render_to_string
from django.urls import reverse

from apps.core.services import notifications
from apps.core.services.client_ip import client_ip
from apps.core.services.email_verification import (
    EmailVerificationContext,
    EmailVerificationError,
    EmailVerificationRateLimited,
    EmailVerificationSendFailed,
    ResendTooSoon,
    confirm_latest_by_code,
    start,
)
from apps.core.services.queue import enqueue_after_commit

from ..limits import CODE_VALIDITY, MAX_VERIFIED_SHARES, VERIFIED_SESSION_MAX
from ..models import W9Form, W9Share, W9ShareDownload, W9ShareRecipient
from . import share_zip
from .accounts import is_frozen
from .errors import AccountFrozenError
from .shares import (
    form_label,
    live_forms_of,
    owner_name,
    require_resendable,
)
from .storage import get_storage, is_configured

logger = logging.getLogger(__name__)

#: The daily per-address cap of codes is shared by every share (one budget per address).
RATE_LIMIT_GROUP = 'w9.share'
#: Session keys: the verified readers, and the address typed last for a share (to prefill the code
#: page).
VERIFIED_KEY = 'w9s_verified'
PENDING_KEY = 'w9s_pending'

CODE_SENT_MESSAGE = (
    'If that address is one these W-9s were shared with, we emailed it a code. '
    'It works for 30 minutes.'
)
INVALID_CODE_MESSAGE = 'That code is not valid. Request a new one.'
CODE_SUBJECT = 'Your code to open the W-9 forms'
UNAVAILABLE_NOW_MESSAGE = "These files can't be downloaded right now."

_CODE_SEPARATORS = re.compile(r'[\s-]+')


def purpose(share: W9Share) -> str:
    """`core.services.email_verification`'s purpose for this share's codes."""
    return f'w9.share:{share.pk}'


def clean_code(raw: str) -> str:
    """The code as typed, without the spaces and hyphens people add when copying `123 456`."""
    return _CODE_SEPARATORS.sub('', raw or '')


def clean_email(raw: str) -> str | None:
    """The address typed, stripped and checked, or `None` when it isn't an address."""
    email = (raw or '').strip()
    if not email or len(email) > 254:
        return None
    try:
        validate_email(email)
    except ValidationError:
        return None
    return email


def recipient_for(share: W9Share, email: str) -> W9ShareRecipient | None:
    """The share's recipient with this address (ignoring case), if any."""
    return share.recipients.filter(email__iexact=email.strip()).first()


# -- Asking for a code ---------------------------------------------------------------------------


def request_code(share: W9Share, email: str) -> None:
    """Queue the code email for `email` (a valid address). Queued for every submitted address,
    whether it is a recipient or not, so the request does the same work and answers the same
    either way; the task sends nothing for a non-recipient."""
    enqueue_after_commit(send_share_code_email, str(share.pk), email)


@task
def send_share_code_email(share_id: str, email: str) -> None:
    """Start a verification and email the code to a recipient of the share; nothing for anyone
    else, or when the share no longer works, its owner's email isn't confirmed or no W-9 of it is
    left. The shared cooldown, the daily cap and a failed send are swallowed (the page already
    answered, and asking again is the recovery). The email has the code, the owner's name and a
    fixed subject, and **no link to the files**."""
    share = W9Share.objects.select_related('user').filter(pk=share_id).first()
    if share is None:
        return
    person = recipient_for(share, email)
    if person is None:
        return
    try:
        require_resendable(share)
    except ValidationError:
        return
    if not live_forms_of(share).exists():
        return

    def build_email(context: EmailVerificationContext) -> tuple[str, str, str]:
        values = {
            'owner_name': owner_name(share.user),
            'code': context.code,
            'validity_minutes': context.validity_minutes,
        }
        return (
            CODE_SUBJECT,
            render_to_string('w9/emails/share_code.txt', values),
            render_to_string('w9/emails/share_code.html', values),
        )

    try:
        start(
            person.email,
            purpose(share),
            build_email=build_email,
            validity=CODE_VALIDITY,
            rate_limit_group=RATE_LIMIT_GROUP,
        )
    except ResendTooSoon:
        pass
    except EmailVerificationRateLimited:
        logger.warning('W-9 share code rate limit hit for share %s', share.pk)
    except EmailVerificationSendFailed:
        logger.warning('A W-9 share code could not be delivered for share %s', share.pk)


# -- Checking a code and remembering who is verified ---------------------------------------------


def verify_code(share: W9Share, email: str, code: str) -> str | None:
    """The recipient address the newest code for `email` opens `share` for, or `None` for every
    reason a code can fail (see the module docstring). A correct code is consumed even when the
    address is no longer a recipient; a wrong one costs an attempt."""
    try:
        verified = confirm_latest_by_code(email, clean_code(code), purpose(share))
    except EmailVerificationError:
        return None
    person = recipient_for(share, verified)
    return person.email if person is not None else None


def _session_dict(session: Any, key: str) -> dict:
    value = session.get(key)
    return dict(value) if isinstance(value, dict) else {}


def remember_pending(session: Any, share: W9Share, email: str) -> None:
    """Keep the address typed for this share to prefill the code page (the reader's own)."""
    pending = _session_dict(session, PENDING_KEY)
    pending[str(share.pk)] = email
    session[PENDING_KEY] = dict(list(pending.items())[-MAX_VERIFIED_SHARES:])


def pending_email(session: Any, share: W9Share) -> str:
    value = _session_dict(session, PENDING_KEY).get(str(share.pk), '')
    return value if isinstance(value, str) else ''


def mark_verified(session: Any, share: W9Share, email: str) -> None:
    """Remember in the session that this reader opened the share: until the earlier of 12 hours
    from now and the share's own expiry. Expired entries and all but the newest
    `MAX_VERIFIED_SHARES` are dropped."""
    now = time.time()
    until = min(now + VERIFIED_SESSION_MAX.total_seconds(), share.expires_at.timestamp())
    verified = {
        key: entry
        for key, entry in _session_dict(session, VERIFIED_KEY).items()
        if _entry_until(entry) > now
    }
    verified.pop(str(share.pk), None)
    verified[str(share.pk)] = [email, int(until)]
    session[VERIFIED_KEY] = dict(list(verified.items())[-MAX_VERIFIED_SHARES:])
    pending = _session_dict(session, PENDING_KEY)
    if pending.pop(str(share.pk), None) is not None:
        session[PENDING_KEY] = pending


def _entry_until(entry: Any) -> float:
    try:
        return float(entry[1])
    except IndexError, TypeError, ValueError:
        return 0.0


def verified_email(session: Any, share: W9Share) -> str | None:
    """The address that opened this share in this session, if that is still true: the entry has
    not expired and the address is still one of the share's recipients (so removing a recipient,
    like revoking the share, takes effect on the next request). The caller has checked the share
    works."""
    entry = _session_dict(session, VERIFIED_KEY).get(str(share.pk))
    if entry is None or _entry_until(entry) <= time.time():
        return None
    try:
        email = str(entry[0])
    except IndexError, TypeError:
        return None
    person = recipient_for(share, email)
    return person.email if person is not None else None


def forget(session: Any, share: W9Share) -> None:
    """Drop this share's verification from the session ("Use a different address")."""
    verified = _session_dict(session, VERIFIED_KEY)
    if verified.pop(str(share.pk), None) is not None:
        session[VERIFIED_KEY] = verified


# -- The files -----------------------------------------------------------------------------------


def downloads_blocked(share: W9Share) -> bool:
    """The owner's storage is paused or not set up: nothing may be downloaded (the page says so
    without saying why)."""
    return not is_configured() or is_frozen(share.user)


def form_in_share(share: W9Share, form_id: object) -> W9Form | None:
    """One W-9 of the share that is still on file, or `None`."""
    try:
        return live_forms_of(share).filter(pk=form_id).first()
    except ValidationError, ValueError:
        return None


def file_name(form: W9Form) -> str:
    return share_zip.entry_name(form)


def file_url(form: W9Form) -> str:
    """A short-lived "Save As" URL of the W-9's file, named after its vendor and legal name.

    Raises:
        AccountFrozenError: the owner's storage is paused.
    """
    if is_frozen(form.user):
        raise AccountFrozenError()
    return get_storage().presigned_get_url(form.file_key, file_name(form), disposition='attachment')


def zip_url(share: W9Share) -> str:
    """A short-lived "Save As" URL of the share's ready zip."""
    return get_storage().presigned_get_url(
        share.zip_key, share_zip.DOWNLOAD_NAME, disposition='attachment'
    )


def record_download(
    request: HttpRequest, share: W9Share, email: str, *, form: W9Form | None = None
) -> W9ShareDownload:
    """Log one download (`form` None is the zip) with the verified address and the visitor's IP,
    and tell the owner when it is this address's first download of the share. Never raises past
    the log row: the notice is its own savepoint."""
    first = not W9ShareDownload.objects.filter(share=share, email__iexact=email).exists()
    row = W9ShareDownload.objects.create(
        share=share,
        form=form,
        is_zip=form is None,
        label=(form_label(form) if form is not None else 'All W-9s (zip)')[:255],
        email=email,
        ip=client_ip(request),
    )
    if first:
        notify_first_download(share, email)
    return row


def notify_first_download(share: W9Share, email: str) -> None:
    """One in-app notice to the owner (none for an account that can't sign in): `<email>
    downloaded W-9s you shared`, key `w9_share_downloaded:<share id>` (the latest replaces the
    earlier), in its own savepoint, logged and never raised."""
    user = share.user
    if not (user.is_active and user.status == user.STATUS_ACTIVE):
        return
    try:
        with transaction.atomic():
            key = f'w9_share_downloaded:{share.pk}'
            notifications.delete_for_key(user, key, source='w9')
            notifications.notify(
                user,
                source='w9',
                title=f'{email} downloaded W-9s you shared',
                body='Open the share to see who downloaded what.',
                url=reverse('w9:share', args=[share.pk]),
                key=key,
            )
    except Exception:
        logger.exception('Could not write the download notice of W-9 share %s', share.pk)
