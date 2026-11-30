"""Sending W-9s to accounting, from the owner's side (issue #360, phase 4): the dialog that makes a
share (`share_new`), the list of shares and one share's page, resending to a person and revoking.
The public side is `views.public`.

The dialog is fetched into `#w9-share-modal` (core's `fragmentModal`) from the dashboard's bulk bar
(the ticked W-9s) and from a W-9's page, and posts back to the same URL. A refusal is a 422 into
`#w9-share-msg` with the `Label: message` lines (field errors under the fields: `contacts`,
`emails`, `message`), a refused request spends none of the `W9_SEND_USER` budget (one hit per
email queued, charged by `services.shares.send_share` once nothing else can refuse), and success
is a flash and a redirect to the share's page. Resending, removing a person and revoking are plain
POSTs that flash and redirect: removing and revoking are never rate limited.
"""

import functools
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core import ratelimit
from apps.core.field_errors import validation_lines
from apps.core.htmx import hx_redirect, is_htmx

from ..limits import MAX_FORMS_PER_SHARE, MAX_RECIPIENTS_PER_SHARE, SHARE_MESSAGE_MAX
from ..models import W9Form, W9Settings, W9Share, W9ShareDownload, W9ShareRecipient, W9Status
from ..services import AccountFrozenError, StorageNotConfiguredError, contacts, shares
from ..services.shares import attach_recipient_emails, charge_share_emails, link_url
from .common import message_response, render_page

SLOT = '#w9-share-msg'
PAGE_SIZE = 25
_LABELS = {
    'forms': 'W-9s',
    'emails': 'Email addresses',
    'message': 'Message',
    'contacts': 'Contacts',
}
#: The dialog's input for a refusal keyed `forms`: the list's hidden ids.
_NAMES = {'forms': 'ids'}


def _dashboard_url() -> str:
    return reverse('w9:dashboard')


def _form_ids(values: list[str]) -> list[UUID]:
    """The ids that parse as UUIDs, repeats dropped, at most `MAX_FORMS_PER_SHARE`."""
    ids: dict[UUID, None] = {}
    for raw in values:
        try:
            ids[UUID(raw)] = None
        except ValueError:
            continue
        if len(ids) >= MAX_FORMS_PER_SHARE:
            break
    return list(ids)


def _blocked_reason(request: AuthenticatedHttpRequest) -> str:
    """Why the dialog offers no form (an unconfirmed email, W-9 storage off or paused), or `''`."""
    try:
        shares.require_sendable(request.user)
    except AccountFrozenError as exc:
        return exc.message
    except ValidationError as exc:
        return exc.messages[0]
    return ''


@login_required
@require_http_methods(['GET', 'POST'])
@ensure_csrf_cookie
def share_new(request: AuthenticatedHttpRequest) -> HttpResponse:
    """GET: the dialog for the W-9s in `ids`. POST: send them."""
    if request.method == 'POST':
        return _create(request)
    if not is_htmx(request):
        return redirect(_dashboard_url())
    ids = _form_ids(request.GET.getlist('ids'))
    ready = list(
        W9Form.objects.filter(
            user=request.user,
            pk__in=ids,
            uploaded=True,
            deleted_at__isnull=True,
            status=W9Status.READY,
        )
        .select_related('vendor')
        .order_by('vendor__name', 'legal_name', 'pk')
    )
    config = W9Settings.load()
    context = {
        'forms': ready,
        'skipped': len(ids) - len(ready),
        'contacts': contacts.list_contacts(request.user),
        'blocked_reason': _blocked_reason(request),
        'share_days': config.share_days,
        'message_max': SHARE_MESSAGE_MAX,
        'max_recipients': MAX_RECIPIENTS_PER_SHARE,
        'settings_url': reverse('w9:settings'),
        'create_url': reverse('w9:share-new'),
    }
    return render(request, 'w9/partials/share_modal.html', context)


def _refuse(request: AuthenticatedHttpRequest, lines, *, status: int = 422, top_up=False):
    if is_htmx(request):
        return message_response(request, lines, retarget=SLOT, status=status, top_up=top_up)
    for line in [lines] if isinstance(lines, str) else lines:
        messages.error(request, line)
    return redirect(_dashboard_url())


def _create(request: AuthenticatedHttpRequest) -> HttpResponse:
    post = request.POST
    try:
        chosen = contacts.contacts_by_id(request.user, post.getlist('contacts'))
    except ValidationError as exc:
        return _refuse(request, validation_lines(exc, _LABELS, _NAMES))
    addresses = [c.email for c in chosen] + shares.split_addresses(post.get('emails', ''))
    try:
        share = shares.send_share(
            request.user,
            post.getlist('ids'),
            addresses,
            post.get('message', ''),
            charge=functools.partial(charge_share_emails, request.user),
        )
    except AccountFrozenError as exc:
        return _refuse(request, exc.message, top_up=True)
    except StorageNotConfiguredError as exc:
        return _refuse(request, exc.messages[0])
    except ValidationError as exc:
        return _refuse(request, validation_lines(exc, _LABELS, _NAMES))
    except ratelimit.RateLimitExceeded as exc:
        response = _refuse(request, exc.message, status=429)
        response['Retry-After'] = str(exc.retry_after)
        return response
    count = share.forms.count()
    people = share.recipients.count()
    messages.success(
        request,
        f'Sent {count} W-9{"" if count == 1 else "s"} to {people} '
        f'{"person" if people == 1 else "people"}. They get a link, not the files.',
    )
    return hx_redirect(request, reverse('w9:share', args=[share.pk]))


# -- The list and one share ----------------------------------------------------------------------


@login_required
@require_GET
def shares_page(request: AuthenticatedHttpRequest) -> HttpResponse:
    page = Paginator(shares.list_shares(request.user), PAGE_SIZE).get_page(request.GET.get('page'))
    rows = attach_recipient_emails(list(page.object_list))
    return render_page(request, 'w9/shares.html', {'shares': rows, 'page_obj': page})


def _owned_share(request: AuthenticatedHttpRequest, share_id: UUID) -> W9Share:
    return get_object_or_404(W9Share.objects.select_related('user'), pk=share_id, user=request.user)


@login_required
@require_GET
@ensure_csrf_cookie
def share_detail(request: AuthenticatedHttpRequest, share_id: UUID) -> HttpResponse:
    share = _owned_share(request, share_id)
    recipients = list(share.recipients.all())
    for person in recipients:
        wait = shares.cooldown_wait(person)
        setattr(person, 'resend_wait', wait)
    forms = list(share.forms.select_related('vendor').order_by('vendor__name', 'legal_name', 'pk'))
    downloads = list(W9ShareDownload.objects.filter(share=share).select_related('form')[:100])
    can_resend = shares.is_available(share) and request.user.email_confirmed
    return render_page(
        request,
        'w9/share.html',
        {
            'share': share,
            'link': link_url(share),
            'recipients': recipients,
            'forms': forms,
            'downloads': downloads,
            'can_resend': can_resend,
        },
    )


@login_required
@require_POST
def share_resend(
    request: AuthenticatedHttpRequest, share_id: UUID, recipient_id: UUID
) -> HttpResponse:
    """Email one person the link again (the share's message included)."""
    share = _owned_share(request, share_id)
    person = get_object_or_404(W9ShareRecipient, pk=recipient_id, share=share)
    try:
        shares.resend(person, charge=functools.partial(charge_share_emails, request.user))
    except ValidationError as exc:
        for line in exc.messages:
            messages.error(request, line)
    except ratelimit.RateLimitExceeded as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, f'Sent the email to {person.email} again.')
    return redirect('w9:share', share_id=share.pk)


@login_required
@require_POST
def share_recipient_remove(
    request: AuthenticatedHttpRequest, share_id: UUID, recipient_id: UUID
) -> HttpResponse:
    """Take one person off the share (a wrong address): a plain POST from the confirmation modal,
    idempotent, never rate limited. A reader already verified as them is sent back to the start on
    their next request; the download log keeps their address."""
    share = _owned_share(request, share_id)
    person = get_object_or_404(W9ShareRecipient, pk=recipient_id, share=share)
    if shares.remove_recipient(person):
        messages.success(request, f'Removed {person.email}. They can no longer open the W-9s.')
    return redirect('w9:share', share_id=share.pk)


@login_required
@require_POST
def share_revoke(request: AuthenticatedHttpRequest, share_id: UUID) -> HttpResponse:
    """Revoke the link: final, idempotent, never rate limited, always allowed."""
    share = _owned_share(request, share_id)
    if shares.revoke_share(share):
        messages.success(request, 'Link revoked. It no longer opens anything.')
    return redirect('w9:share', share_id=share.pk)
