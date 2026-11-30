"""Asking a vendor for a W-9, from the owner's side (issue #360, phase 5b): the dialog that makes a
request (`request_new`), the list of requests and one request's page, editing the address and the
message, resending and revoking. The vendor's side is `views.request_public`.

The dialog is fetched into a modal host (core's `fragmentModal`): `#w9-request-modal` on the
dashboard (the header's button and the Missing W-9 rows) and `#vendor-modal` on a vendor's page. It
posts back to the same URL. A refusal is a 422 into `#w9-request-msg` with the `Label: message`
lines (field errors under the fields: `vendor`, `email`, `message`); a refused request spends none
of the `W9_REQUEST_USER` budget (one hit for the request plus one per email queued, charged by
`services.vendor_requests.create_request` once nothing else can refuse), and success is a flash and
a redirect to the request's page. Resending, editing and revoking spend that budget too (one hit
each, except revoking, which is never rate limited and always allowed).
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

from ..limits import REQUEST_MESSAGE_MAX
from ..models import Vendor, W9Request, W9Settings
from ..services import AccountFrozenError, StorageNotConfiguredError, vendor_requests
from ..services.vendor_requests import (
    NearVendorMatchError,
    OpenRequestExistsError,
    UnconfirmedEmailError,
    charge_request_hits,
    link_url,
    qr_data_uri,
)
from .common import message_response, render_page

SLOT = '#w9-request-msg'
EDIT_SLOT = '#w9-request-edit-msg'
PAGE_SIZE = 25
_LABELS = {
    'vendor': 'Vendor',
    'vendor_id': 'Vendor',
    'email': 'Email address',
    'message': 'Message',
}
#: The dialog's input for a refusal keyed `vendor_id`: the vendor's name box.
_NAMES = {'vendor_id': 'vendor'}


def _dashboard_url() -> str:
    return reverse('w9:dashboard')


def _vendor_param(request: AuthenticatedHttpRequest) -> Vendor | None:
    """The vendor `?vendor=<id>` names, when it is one of the user's."""
    raw = request.GET.get('vendor', '')
    if not raw.isdecimal():
        return None
    return Vendor.objects.filter(pk=int(raw), user=request.user).first()


def _blocked_reason(request: AuthenticatedHttpRequest) -> tuple[str, bool]:
    """`(why the dialog offers no form, whether the cure is confirming the email)`: W-9 storage
    off or paused, or the owner's email unconfirmed; `('', False)` when it can be asked."""
    try:
        vendor_requests.require_requestable(request.user)
    except AccountFrozenError as exc:
        return exc.message, False
    except UnconfirmedEmailError as exc:
        return exc.messages[0], True
    except ValidationError as exc:
        return exc.messages[0], False
    return '', False


@login_required
@require_http_methods(['GET', 'POST'])
@ensure_csrf_cookie
def request_new(request: AuthenticatedHttpRequest) -> HttpResponse:
    """GET: the dialog (for the vendor in `?vendor=`, else with a vendor box). POST: make the
    request."""
    if request.method == 'POST':
        return _create(request)
    if not is_htmx(request):
        return redirect(_dashboard_url())
    vendor = _vendor_param(request)
    existing = vendor_requests.open_request_for_vendor(request.user, vendor)
    config = W9Settings.load()
    blocked_reason, needs_confirmation = _blocked_reason(request)
    context = {
        'vendor': vendor,
        'existing': existing,
        'blocked_reason': blocked_reason,
        'needs_confirmation': needs_confirmation,
        'email': vendor_requests.remembered_email(request.user, vendor),
        'request_days': config.request_days,
        'message_max': REQUEST_MESSAGE_MAX,
        'create_url': reverse('w9:request-new'),
        'irs_url': vendor_requests.IRS_W9_URL,
    }
    return render(request, 'w9/partials/request_modal.html', context)


def _refuse(
    request: AuthenticatedHttpRequest,
    lines,
    *,
    slot: str = SLOT,
    status: int = 422,
    top_up: bool = False,
    extra: dict | None = None,
    back: str = '',
):
    if is_htmx(request):
        return message_response(
            request, lines, retarget=slot, status=status, top_up=top_up, extra=extra
        )
    for line in [lines] if isinstance(lines, str) else lines:
        messages.error(request, line)
    return redirect(back or _dashboard_url())


def _create(request: AuthenticatedHttpRequest) -> HttpResponse:
    post = request.POST
    try:
        created = vendor_requests.create_request(
            request.user,
            vendor_name=post.get('vendor', ''),
            vendor_id=post.get('vendor_id'),
            email=post.get('email', ''),
            message=post.get('message', ''),
            confirm_new=post.get('confirm_new') == '1',
            charge=functools.partial(charge_request_hits, request.user),
        )
    except AccountFrozenError as exc:
        return _refuse(request, exc.message, top_up=True)
    except StorageNotConfiguredError as exc:
        return _refuse(request, exc.messages[0])
    except UnconfirmedEmailError as exc:
        return _refuse(
            request,
            exc.messages[0],
            extra={
                'link_url': reverse('accounts:resend-confirmation'),
                'link_label': 'Resend the confirmation email',
            },
        )
    except OpenRequestExistsError as exc:
        return _refuse(
            request,
            validation_lines(exc, _LABELS, _NAMES),
            extra={
                'link_url': reverse('w9:request', args=[exc.existing.pk]),
                'link_label': 'Open that request',
            },
        )
    except NearVendorMatchError as exc:
        return _refuse(
            request,
            validation_lines(exc, _LABELS, _NAMES),
            extra={'offer_new_vendor': exc.typed, 'offer_existing_vendor': exc.vendor.name},
        )
    except ValidationError as exc:
        return _refuse(request, validation_lines(exc, _LABELS, _NAMES))
    except ratelimit.RateLimitExceeded as exc:
        response = _refuse(request, exc.message, status=429)
        response['Retry-After'] = str(exc.retry_after)
        return response
    if created.email:
        notice = f'Asked {created.vendor_name} for a W-9 and emailed {created.email}.'
    else:
        notice = f'Request made for {created.vendor_name}. Copy the link below and send it.'
    messages.success(request, notice)
    return hx_redirect(request, reverse('w9:request', args=[created.pk]))


# -- The list and one request --------------------------------------------------------------------


@login_required
@require_GET
def requests_page(request: AuthenticatedHttpRequest) -> HttpResponse:
    page = Paginator(vendor_requests.list_requests(request.user), PAGE_SIZE).get_page(
        request.GET.get('page')
    )
    return render_page(
        request,
        'w9/requests.html',
        {
            'requests': list(page.object_list),
            'page_obj': page,
            'new_url': reverse('w9:request-new'),
        },
    )


def _owned_request(request: AuthenticatedHttpRequest, request_id: UUID) -> W9Request:
    return get_object_or_404(
        W9Request.objects.select_related('user', 'vendor', 'form'),
        pk=request_id,
        user=request.user,
    )


def _page_url(found: W9Request) -> str:
    return reverse('w9:request', args=[found.pk])


@login_required
@require_GET
@ensure_csrf_cookie
def request_detail(request: AuthenticatedHttpRequest, request_id: UUID) -> HttpResponse:
    found = _owned_request(request, request_id)
    url = link_url(found)
    wait = vendor_requests.cooldown_wait(found)
    needs_confirmation = False
    try:
        vendor_requests.check_resend(found)
        can_resend, resend_blocked = True, ''
    except AccountFrozenError as exc:
        can_resend, resend_blocked = False, exc.message
    except UnconfirmedEmailError as exc:
        can_resend, resend_blocked, needs_confirmation = False, exc.messages[0], True
    except ValidationError as exc:
        can_resend, resend_blocked = False, exc.messages[0]
    context = {
        'req': found,
        'link': url,
        'qr_uri': qr_data_uri(url) if found.is_open else '',
        'can_resend': can_resend,
        # A request that is open and has an address always says why it can't be resent (the cooldown
        # included); one with no address or no longer open just has no button.
        'resend_blocked': resend_blocked if found.is_open and found.email else '',
        # The cure for that message is confirming the owner's email (a flag, not a text match).
        'needs_confirmation': needs_confirmation,
        'resend_wait': wait,
        'message_max': REQUEST_MESSAGE_MAX,
        'w9': found.form if found.is_fulfilled and found.form_id else None,
    }
    return render_page(request, 'w9/request.html', context)


@login_required
@require_POST
def request_edit(request: AuthenticatedHttpRequest, request_id: UUID) -> HttpResponse:
    """Change the address and the message of an open request (nothing is emailed: Resend does)."""
    found = _owned_request(request, request_id)
    back = _page_url(found)
    try:
        changed = vendor_requests.edit_request(
            found,
            email=request.POST.get('email', ''),
            message=request.POST.get('message', ''),
            charge=functools.partial(charge_request_hits, request.user),
        )
    except ValidationError as exc:
        return _refuse(request, validation_lines(exc, _LABELS), slot=EDIT_SLOT, back=back)
    except ratelimit.RateLimitExceeded as exc:
        response = _refuse(request, exc.message, slot=EDIT_SLOT, status=429, back=back)
        response['Retry-After'] = str(exc.retry_after)
        return response
    if changed:
        messages.success(request, 'Saved. Use Resend to email the vendor the new details.')
    return hx_redirect(request, back)


@login_required
@require_POST
def request_resend(request: AuthenticatedHttpRequest, request_id: UUID) -> HttpResponse:
    """Email the vendor the link again (the message included)."""
    found = _owned_request(request, request_id)
    try:
        vendor_requests.resend(found, charge=functools.partial(charge_request_hits, request.user))
    except (ValidationError, AccountFrozenError) as exc:
        for line in exc.messages if isinstance(exc, ValidationError) else [exc.message]:
            messages.error(request, line)
    except ratelimit.RateLimitExceeded as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, f'Sent the email to {found.email} again.')
    return redirect(_page_url(found))


@login_required
@require_POST
def request_revoke(request: AuthenticatedHttpRequest, request_id: UUID) -> HttpResponse:
    """Revoke the link: final, idempotent, never rate limited, always allowed."""
    found = _owned_request(request, request_id)
    if vendor_requests.revoke_request(found):
        messages.success(request, 'Link revoked. The vendor can no longer send a W-9 through it.')
    return redirect(_page_url(found))
