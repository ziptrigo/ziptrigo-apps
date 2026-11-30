"""Template helpers shared by the W-9 Tracker pages: the status and decision pills, money, sizes.

Load with `{% load w9_ui %}`.
"""

from decimal import Decimal

from django import template
from django.utils.safestring import SafeString

from apps.core.datetime_format import format_date
from apps.core.templatetags.core_ui import pill_html
from apps.vendors.templatetags.vendors_ui import vendor_chip

from ..models import Decision, FailureReason, W9Form, W9Status
from ..services.tin import redact_full_tin

register = template.Library()

# The vendor chip is shared with the Vendors pages; registered here so templates load it from here.
register.simple_tag(vendor_chip)

_STATUS_PILLS = {
    W9Status.READY: ('To send', 'fas fa-paper-plane', 'blue'),
    W9Status.NEEDS_REVIEW: ('Needs review', 'fas fa-triangle-exclamation', 'amber'),
    W9Status.RECEIVED: ('Reading', 'fas fa-spinner fa-spin', 'blue'),
    W9Status.PROCESSING: ('Reading', 'fas fa-spinner fa-spin', 'blue'),
    W9Status.WAITING_FOR_CREDITS: ('Waiting for credits', 'fas fa-coins', 'gray'),
    W9Status.FAILED: ('Failed', 'fas fa-circle-xmark', 'red'),
}


@register.simple_tag
def w9_status_pill(form: W9Form) -> SafeString:
    """The pill for a W-9: `Sent 11/05/2026` once accounting has it, else its status (To send,
    Needs review, ...)."""
    if form.sent_at is not None:
        return pill_html(
            'green',
            # The datetime itself, not `.date()` (the UTC day): it is converted to the user's zone.
            f'Sent {format_date(form.sent_at, "full")}',
            icon='fas fa-check',
        )
    label, icon, tone = _STATUS_PILLS.get(
        form.status, (str(form.status).replace('_', ' ').capitalize(), '', 'gray')
    )
    return pill_html(tone, label, icon=icon)


#: What to tell the user about a W-9 that could not be read, and the next step. All of them but the
#: first two mean no AI answer was paid for (see `services.processing`), so the credits came back.
FAILURE_HELP = {
    FailureReason.NOT_A_W9: (
        "This doesn't look like a W-9.",
        'If it is one, read it again. Otherwise move it to the trash.',
    ),
    FailureReason.MULTIPLE_FORMS: (
        'This file seems to contain more than one W-9.',
        'Upload each W-9 as its own file.',
    ),
    FailureReason.UNREADABLE: (
        "We couldn't read this file.",
        'Try a sharper photo or scan and upload it again.',
    ),
    FailureReason.TOO_LARGE: (
        'This file is too large or too complex to read.',
        'Upload a smaller or simpler version of it, or a photo or scan of the form.',
    ),
    FailureReason.EXTRACTION_ERROR: (
        "We couldn't read this W-9.",
        'Read it again in a moment.',
    ),
}


@register.filter
def tin_safe(text: object) -> str:
    """`text` with anything shaped like a whole taxpayer ID masked to `••` and its last 4 digits
    (for words somebody else wrote: a file's name, an email's subject, a download's label)."""
    return redact_full_tin(str(text or ''))


@register.filter
def failure_reason_text(reason: str) -> str:
    """The first sentence of the explanation for a `failure_reason`."""
    return FAILURE_HELP.get(reason, ("We couldn't read this W-9.", ''))[0]


@register.filter
def failure_next_step(reason: str) -> str:
    """The next step for a `failure_reason`."""
    return FAILURE_HELP.get(reason, ('', 'Read it again in a moment.'))[1]


@register.simple_tag
def decision_pill(decision: str, year: int | str = '') -> SafeString:
    """The pill of a 1099 decision (nothing for "not decided"), with the year when given."""
    suffix = f' {year}' if year else ''
    if decision == Decision.NEEDED:
        return pill_html('amber', f'1099 needed{suffix}', icon='fas fa-file-invoice-dollar')
    if decision == Decision.NOT_NEEDED:
        return pill_html('gray', f'No 1099{suffix}', icon='fas fa-ban')
    return SafeString('')


@register.filter
def decision_label(decision: str) -> str:
    return str(Decision(decision).label) if decision in Decision.values else 'Not decided'


@register.filter
def money_lines(totals) -> list[tuple[str, str]]:
    """`{'USD': Decimal('12900')}` as `[('USD', '12,900.00')]`, currencies in order with "no
    currency" last. Never added together."""
    lines = []
    for currency, amount in sorted(dict(totals).items(), key=lambda pair: (pair[0] == '', pair[0])):
        value = Decimal(amount).quantize(Decimal('0.01'))
        lines.append((currency, f'{value:,.2f}'))
    return lines


@register.filter
def human_size(num_bytes: int) -> str:
    """ "340 KB", "2.1 MB" (binary units, like the other products)."""
    kb, mb = 1024, 1024**2
    if num_bytes >= mb:
        return f'{num_bytes / mb:.1f}'.removesuffix('.0') + ' MB'
    return f'{max(round(num_bytes / kb), 1) if num_bytes else 0} KB'


@register.simple_tag
def w9_request_pill(req) -> SafeString:
    """The state of a request for a W-9: Waiting for the vendor, Received, Expired or Revoked."""
    state = req.state
    if state == 'revoked':
        return pill_html('red', 'Revoked', icon='fas fa-ban')
    if state == 'fulfilled':
        return pill_html('green', 'Received', icon='fas fa-check')
    if state == 'expired':
        return pill_html('gray', 'Expired', icon='fas fa-clock')
    return pill_html('blue', 'Waiting', icon='fas fa-hourglass-half')


@register.simple_tag
def w9_share_pill(share) -> SafeString:
    """The state of a share: Active, Expired or Revoked."""
    state = share.state
    if state == 'revoked':
        return pill_html('red', 'Revoked', icon='fas fa-ban')
    if state == 'expired':
        return pill_html('gray', 'Expired', icon='fas fa-clock')
    return pill_html('green', 'Active', icon='fas fa-link')
