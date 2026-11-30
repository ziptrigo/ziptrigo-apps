"""What the W-9 views share: the page renderer that adds the "storage is paused" and "uploads aren't
set up" banners, ownership lookups, and the 422 message responses.

Ownership: a W-9 that is not the requester's (or never finished uploading) is a 404, never a 403,
so an id can't be probed.
"""

import json

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render

from apps.accounts.http import AuthenticatedHttpRequest
from apps.billing.services import credits_url as billing_credits_url
from apps.core.field_errors import ErrorLines, form_lines

from ..models import Vendor, W9Form
from ..services import get_account
from ..services.storage import is_configured


def render_page(
    request: AuthenticatedHttpRequest, template: str, context: dict | None = None, status: int = 200
) -> HttpResponse:
    """Render a full W-9 Tracker page. Makes sure the user's account exists (created on first
    visit) and adds `w9_frozen` (the "storage is paused" banner) and `w9_unconfigured` (the "uploads
    aren't set up" notice) to what every page shows."""
    account = get_account(request.user)
    page_context = {
        'w9_frozen': account.is_frozen,
        'w9_account': account,
        'w9_unconfigured': not is_configured(),
    }
    page_context.update(context or {})
    return render(request, template, page_context, status=status)


def owned_form(
    request: AuthenticatedHttpRequest, form_id: object, *, trashed: bool | None = None
) -> W9Form:
    """The requester's W-9, or a 404. `trashed=True` / `False` additionally requires it to be in /
    out of the Trash; `None` accepts either."""
    queryset = W9Form.objects.select_related('user', 'vendor')
    form = get_object_or_404(queryset, pk=form_id, user=request.user, uploaded=True)
    if trashed is not None and (form.deleted_at is not None) != trashed:
        raise Http404('W-9 not found')
    return form


def owned_vendor(request: AuthenticatedHttpRequest, vendor_id: object) -> Vendor:
    """The requester's vendor, or a 404 (a malformed id too)."""
    try:
        pk = int(str(vendor_id))
    except ValueError:
        raise Http404('Vendor not found') from None
    return get_object_or_404(Vendor, pk=pk, user=request.user)


def message_response(
    request: HttpRequest,
    messages: list[str] | str,
    *,
    retarget: str,
    status: int = 422,
    top_up: bool = False,
    extra: dict | None = None,
) -> HttpResponse:
    """A 422 whose body is the message slot's content (one line per message), sent to `retarget`
    (a selector) whatever the request's own target was. `top_up` adds a link to the credits page;
    `extra` is more context for the partial (`link_url` and `link_label`: a link after the
    lines; `offer_new_vendor`: the "new vendor" checkbox the request dialog swaps in)."""
    if isinstance(messages, str):
        messages = [messages]
    response = render(
        request,
        'w9/partials/form_errors.html',
        {'messages_list': messages, 'top_up': top_up, **(extra or {})},
        status=status,
    )
    response['HX-Retarget'] = retarget
    response['HX-Reswap'] = 'innerHTML'
    return response


def form_error_lines(form) -> ErrorLines:
    """`Label: message` per error, non-field errors first (the design system's error format). The
    lines also carry each field's messages, which the slot's partial hands to the page."""
    return form_lines(form)


def credits_url() -> str:
    """Where "Top up" goes: the credits page's History tab, where the promo form is."""
    return billing_credits_url('history')


def json_body(request: HttpRequest) -> dict:
    try:
        body = json.loads(request.body or b'{}')
    except json.JSONDecodeError, UnicodeDecodeError:
        return {}
    return body if isinstance(body, dict) else {}
