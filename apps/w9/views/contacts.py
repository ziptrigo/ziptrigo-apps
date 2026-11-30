"""`/w9/settings/`: the accounting contacts -- the people the "Send to accounting" dialog offers.

The list is an htmx partial (every add and edit re-renders `#w9-contacts`; a refusal is a 422 in
`#w9-contact-msg`); deleting goes through the shared confirmation modal (a plain POST that
redirects with a flash message); dragging posts the new order (`ids[]`, answered 204). Every
change spends `W9_EDIT_USER`, charged after the fields were checked, so a refused form spends
nothing."""

from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core import ratelimit
from apps.core.field_errors import validation_lines
from apps.core.htmx import hx_redirect, is_htmx

from ..limits import MAX_CONTACTS_PER_USER, MAX_FORMS_PER_SHARE
from ..models import W9Contact, W9Settings
from ..services import ai, contacts
from .common import message_response, render_page
from .inbox import inbox_context

SLOT = '#w9-contact-msg'
_LABELS = {'name': 'Name', 'email': 'Email'}


def _page_url() -> str:
    return reverse('w9:settings')


def _check(name: object, email: object) -> None:
    """The cheap checks of both fields at once (no lock, no write): every refusal together."""
    errors: dict[str, list[str]] = {}
    for check, value, field in (
        (contacts.clean_name, name, 'name'),
        (contacts.clean_email, email, 'email'),
    ):
        try:
            check(value)
        except ValidationError as exc:
            errors.setdefault(field, []).extend(exc.message_dict[field])
    if errors:
        raise ValidationError(errors)


def _refuse(request: AuthenticatedHttpRequest, exc: ValidationError) -> HttpResponse:
    lines = validation_lines(exc, _LABELS)
    if is_htmx(request):
        return message_response(request, lines, retarget=SLOT)
    for line in lines:
        messages.error(request, line)
    return redirect(_page_url())


def _limited(request: AuthenticatedHttpRequest) -> HttpResponse | None:
    result = ratelimit.hit_user(request.user, 'W9_EDIT_USER')
    if result.allowed:
        return None
    return ratelimit.web_response(request, result, retarget=SLOT)


def _context(request: AuthenticatedHttpRequest, **extra) -> dict:
    rows = contacts.list_contacts(request.user)
    return {
        'contacts': rows,
        'max_contacts': MAX_CONTACTS_PER_USER,
        'full': len(rows) >= MAX_CONTACTS_PER_USER,
        **extra,
    }


def _list_response(request: AuthenticatedHttpRequest) -> HttpResponse:
    """The refreshed list for htmx; a redirect to the page otherwise."""
    if not is_htmx(request):
        return redirect(_page_url())
    return render(request, 'w9/partials/contact_list.html', _context(request, clear_msg=True))


@login_required
@require_http_methods(['GET', 'POST'])
@ensure_csrf_cookie
def settings_page(request: AuthenticatedHttpRequest) -> HttpResponse:
    """GET: the page. POST: add a contact."""
    if request.method == 'POST':
        return _create(request)
    config = W9Settings.load()
    return render_page(
        request,
        'w9/settings.html',
        _context(
            request,
            share_max=MAX_FORMS_PER_SHARE,
            max_per_day=config.max_files_per_user_per_day,
            max_email_per_day=config.max_email_files_per_day,
            max_request_per_day=config.max_request_files_per_day,
            price_per_file=config.price_per_file,
            reading_on=ai.reading_enabled(config),
            **inbox_context(request.user),
        ),
    )


def _create(request: AuthenticatedHttpRequest) -> HttpResponse:
    name, email = request.POST.get('name', ''), request.POST.get('email', '')
    try:
        _check(name, email)
    except ValidationError as exc:
        return _refuse(request, exc)
    if (response := _limited(request)) is not None:
        return response
    try:
        contacts.create_contact(request.user, name, email)
    except ValidationError as exc:
        return _refuse(request, exc)
    return _list_response(request)


@login_required
@require_POST
def contact_edit(request: AuthenticatedHttpRequest, contact_id: UUID) -> HttpResponse:
    """Change a contact's name and email (the inline form posts both)."""
    contact = get_object_or_404(W9Contact, pk=contact_id, user=request.user)
    name, email = request.POST.get('name', ''), request.POST.get('email', '')
    try:
        _check(name, email)
    except ValidationError as exc:
        return _refuse(request, exc)
    if (response := _limited(request)) is not None:
        return response
    try:
        contacts.update_contact(contact, name=name, email=email)
    except ValidationError as exc:
        return _refuse(request, exc)
    return _list_response(request)


@login_required
@require_POST
def contact_delete(request: AuthenticatedHttpRequest, contact_id: UUID) -> HttpResponse:
    contact = get_object_or_404(W9Contact, pk=contact_id, user=request.user)
    if (response := _limited(request)) is not None:
        return response
    name = contact.name
    contacts.delete_contact(contact)
    messages.success(request, f'Deleted {name}. W-9s already sent to them are unchanged.')
    return hx_redirect(request, _page_url())


@login_required
@require_POST
def contact_reorder(request: AuthenticatedHttpRequest) -> HttpResponse:
    """Write the order SortableJS posts (`ids[]`). Answers 204."""
    ids: list[UUID] = []
    for raw in request.POST.getlist('ids[]'):
        try:
            ids.append(UUID(raw))
        except ValueError:
            return message_response(request, 'Could not read the new order.', retarget=SLOT)
    if len(ids) > MAX_CONTACTS_PER_USER:
        return message_response(request, 'Could not read the new order.', retarget=SLOT)
    if not ids:
        return HttpResponse(status=204)
    if (response := _limited(request)) is not None:
        return response
    contacts.reorder_contacts(request.user, ids)
    return HttpResponse(status=204)
