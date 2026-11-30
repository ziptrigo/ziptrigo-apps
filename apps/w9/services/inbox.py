"""The address W-9s can be emailed to (issue #360, phase 5a): each user's is
`w9+<code>@<domain of W9_INBOUND_ADDRESS>`, its accepted senders, and the latest emails it got.
To-do's (`apps.todo.services.accounts`) for a W-9 account."""

from collections.abc import Iterable

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.utils import timezone

from apps.accounts.models import User
from apps.core.services.mail.addresses import parse_allowlist

from ..models import W9Account, W9Form, W9InboundEmail, W9InboundEmailStatus, W9InboxCode
from .accounts import get_account
from .inbound import FROZEN_NOTE
from .tin import redact_full_tin

#: How many of the latest emails the Settings page lists.
RECENT_EMAILS = 20
#: How many of an email's W-9s are linked from its line.
LINKED_FORMS = 5

#: The words for a rejection (the Settings page's "outcome").
OUTCOMES = {
    W9InboundEmailStatus.REJECTED_SENDER: 'sender not allowed',
    W9InboundEmailStatus.REJECTED_SPAM: 'flagged as spam',
    W9InboundEmailStatus.REJECTED_VIRUS: 'flagged as a virus',
    W9InboundEmailStatus.REJECTED_CAP: 'daily limit reached',
    W9InboundEmailStatus.REJECTED_TOO_LARGE: 'too large',
    W9InboundEmailStatus.NO_ATTACHMENT: 'no W-9 attached',
}
#: The outcome of an email that was accepted but stored nothing (the account's storage was paused).
NOTHING_STORED = 'nothing stored'


def active_inbox_code(account: W9Account) -> W9InboxCode:
    """The account's active code, issued on first use (an account made before the email intake
    existed has none yet).

    Two first visits at once (two tabs) both find none and both issue one; the partial unique
    constraint lets one win and `W9InboxCode.issue` raises `IntegrityError` for the other, which
    re-reads the winner's code instead of failing."""
    code = W9InboxCode.objects.filter(account=account, active=True).first()
    if code is not None:
        return code
    try:
        return W9InboxCode.issue(account)
    except IntegrityError:
        code = W9InboxCode.objects.filter(account=account, active=True).first()
        if code is None:
            raise
        return code


def inbox_address(code: str) -> str:
    """`w9+<code>@<domain>`, from `settings.W9_INBOUND_ADDRESS` (`w9@ziptrigo.com`)."""
    local, _, domain = settings.W9_INBOUND_ADDRESS.partition('@')
    local = local.split('+', 1)[0]
    return f'{local}+{code}@{domain}'


def inbox_address_for(user: User) -> str:
    return inbox_address(active_inbox_code(get_account(user)).code)


def regenerate_inbox_code(user: User) -> W9InboxCode:
    """Retire the active address immediately and issue a new one. The old code is kept forever
    and never reissued, so mail still sent to it is dropped rather than delivered to a stranger.

    The account row is locked for the swap, so two regenerations take turns. If the unique
    constraint still refuses (SQLite has no row locks; a concurrent first issuance), the
    transaction is rolled back and the code that is active now is returned -- never an error."""
    account = get_account(user)
    try:
        with transaction.atomic():
            W9Account.objects.select_for_update().get(pk=account.pk)
            W9InboxCode.objects.filter(account=account, active=True).update(
                active=False, retired_at=timezone.now()
            )
            return W9InboxCode.issue(account)
    except IntegrityError:
        code = W9InboxCode.objects.filter(account=account, active=True).first()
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


def recent_emails(user: User) -> list[W9InboundEmail]:
    """The user's latest `RECENT_EMAILS` inbound emails, newest first, each with `accepted`,
    `outcome` (the words for a rejection), `linked_forms` (its first `LINKED_FORMS` W-9s) and
    `more_forms` for the template. Two queries: the emails, and the W-9s of those that were
    accepted."""
    emails = list(
        W9InboundEmail.objects.filter(user=user)
        .prefetch_related(
            Prefetch(
                'forms',
                queryset=W9Form.objects.filter(uploaded=True)
                .select_related('vendor')
                .order_by('created_at', 'pk'),
                to_attr='all_forms',
            )
        )
        .order_by('-created_at')[:RECENT_EMAILS]
    )
    for email in emails:
        paused = email.status == W9InboundEmailStatus.ACCEPTED and email.note == FROZEN_NOTE
        email.accepted = email.status == W9InboundEmailStatus.ACCEPTED and not paused
        email.outcome = NOTHING_STORED if paused else OUTCOMES.get(email.status, '')
        # The subject and the note are the sender's words: a whole taxpayer ID in them is masked.
        email.safe_subject = redact_full_tin(email.subject)
        email.safe_note = redact_full_tin(email.note)
        forms = email.all_forms
        email.linked_forms = forms[:LINKED_FORMS]
        email.more_forms = max(len(forms) - LINKED_FORMS, 0)
    return emails
