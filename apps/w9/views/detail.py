"""A W-9's page: the file on the left, the form on the right, and the actions on it.

`GET /w9/<id>/` renders the page; `POST` to the same URL is the form (an HTMX form view: a 422 puts
the messages in the page's message slot, success redirects back with a flash message). The other
actions -- mark as sent, move to the trash, download -- are small POST/GET endpoints on the same
services.

The file is never proxied through Django: it is shown through a short-lived presigned S3 URL
(`services.files`), and downloaded through a view that redirects to a fresh one.
"""

import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import F
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.billing.services import InsufficientCreditsError
from apps.core import ratelimit
from apps.core.field_errors import message_lines, validation_lines
from apps.core.htmx import hx_redirect, is_htmx
from apps.vendors.services import lookup_vendor

from ..forms import W9Form as W9PageForm
from ..models import (
    MAX_NOTES_LENGTH,
    NOT_REPROCESSABLE,
    Decision,
    LlcTaxClass,
    TaxClassification,
    TinType,
    W9Form,
    W9Settings,
    W9Status,
)
from ..services import (
    AccountFrozenError,
    StorageNotConfiguredError,
    ai,
    can_preview,
    check_reprocess,
    current_tax_year,
    decisions_for,
    download_url,
    fill_in_myself,
    get_account,
    mark_sent,
    mark_unsent,
    preview_url,
    reprocess,
    trash,
    update_w9,
)
from ..services.actions import FILL_IN_GONE, may_take_over
from ..services.listing import live_forms
from ..services.shares import shares_of_form
from ..services.storage import is_configured
from .common import form_error_lines, message_response, owned_form, render_page

logger = logging.getLogger(__name__)

#: The message slot of the form, and where a refused "mark as sent" says why.
FORM_SLOT = '#w9-form-msg'

#: Polls of the in-progress page for its result, every 3 s, before it stops asking.
_MAX_AUTO_POLLS = 40

_LABELS = {
    'vendor': 'Vendor',
    'vendor_id': 'Vendor',
    'legal_name': 'Legal name',
    'business_name': 'Business name',
    'tax_classification': 'Tax classification',
    'llc_tax_class': 'LLC tax class',
    'other_classification': 'Other classification',
    'exempt_payee_code': 'Exempt payee code',
    'fatca_code': 'FATCA code',
    'address': 'Address',
    'tin_type': 'Taxpayer ID type',
    'tin_last4': 'Last 4 digits',
    'signed_on': 'Signed on',
    'form_revision': 'Form revision',
    'notes': 'Notes',
    'sent_note': 'Note',
}
_NAMES = {'vendor_id': 'vendor'}


def _preview(form: W9Form, frozen: bool, unconfigured: bool) -> dict:
    """What the preview well shows: `kind` is `image`, `pdf`, `frozen`, `unconfigured` or `none`,
    with the `url` to load or a `message` saying why there is nothing."""
    if frozen:
        return {'kind': 'frozen'}
    if unconfigured:
        return {'kind': 'unconfigured'}
    if not can_preview(form):
        message = 'There is no preview for this kind of file. Download it to open it.'
        if form.in_progress:
            message = 'The preview appears once the W-9 has been read.'
        return {'kind': 'none', 'message': message}
    try:
        url = preview_url(form)
    except AccountFrozenError:
        return {'kind': 'frozen'}
    except ValidationError as exc:
        return {'kind': 'none', 'message': exc.messages[0]}
    return {'kind': 'pdf' if form.content_type == 'application/pdf' else 'image', 'url': url}


def _vendor_suggestion(request: AuthenticatedHttpRequest, form: W9Form):
    """The existing vendor the names on a W-9 with no vendor point at (the business name first,
    then the legal name), to *offer* in the vendor field: nothing is filed until the user saves.
    Reads only; creates nothing."""
    if form.vendor_id is not None or form.deleted_at is not None:
        return None
    for name in (form.business_name, form.legal_name):
        vendor = lookup_vendor(request.user, name)
        if vendor is not None:
            return vendor
    return None


def detail_context(request: AuthenticatedHttpRequest, form: W9Form) -> dict:
    user = request.user
    account = get_account(user)
    frozen = account.is_frozen

    unconfigured = not is_configured()
    year = current_tax_year(user)
    suggestion = _vendor_suggestion(request, form)
    decision = None
    if form.vendor_id is not None:
        decision = decisions_for(user, [form.vendor_id], [year]).get((form.vendor_id, year))
    earlier = []
    if form.vendor_id is not None:
        earlier = list(
            live_forms(user)
            .filter(vendor_id=form.vendor_id)
            .exclude(pk=form.pk)
            .order_by(F('signed_on').desc(nulls_last=True), '-created_at')
        )
    config = W9Settings.load()
    reading = ai.reading_enabled(config)
    in_progress = form.in_progress
    trashed = form.deleted_at is not None
    try:
        polls = max(int(request.GET.get('polls', '0')), 0)
    except ValueError:
        polls = 0
    poll_url = ''
    # A W-9 the user may fill in meanwhile keeps its form: a poll would replace it under their hands.
    show_form = not in_progress or may_take_over(form)
    if (
        not show_form
        and form.status in (W9Status.RECEIVED, W9Status.PROCESSING)
        and not form.retry_scheduled
        and polls < _MAX_AUTO_POLLS
    ):
        poll_url = f'{reverse("w9:detail", args=[form.pk])}?polls={polls + 1}'
    return {
        'w9': form,
        'in_progress': in_progress,
        'waiting': form.status == W9Status.WAITING_FOR_CREDITS,
        'reading_off': not reading,
        'failed': form.status == W9Status.FAILED,
        # A W-9 being read right now has no form; one waiting for credits, one failed and one
        # nothing is reading (reading off) keep it (see `detail.html`).
        'show_form': show_form,
        'poll_url': poll_url,
        'refunded': form.refunded_at is not None,
        'price_per_file': config.price_per_file,
        'can_reprocess': (
            reading
            and not trashed
            and not in_progress
            and form.uploaded
            and bool(form.file_key)
            and form.failure_reason not in NOT_REPROCESSABLE
        ),
        # An emailed W-9 stored without being read (no accepted senders): the page offers "Read it".
        'unread_email': (
            form.is_from_email
            and form.never_read
            and reading
            and not trashed
            and form.status in (W9Status.NEEDS_REVIEW, W9Status.READY)
        ),
        'preview': _preview(form, frozen, unconfigured),
        'frozen': frozen,
        'trashed': form.deleted_at is not None,
        'can_download': bool(form.file_key and form.uploaded) and not frozen and not unconfigured,
        'vendor_suggestion': suggestion,
        'vendor_name': suggestion.name if suggestion else (form.vendor.name if form.vendor else ''),
        'vendor_pk': suggestion.pk if suggestion else form.vendor_id,
        'classifications': TaxClassification.choices,
        'llc_classes': LlcTaxClass.choices,
        'tin_types': TinType.choices,
        'decision': decision,
        'decision_year': year,
        'decision_choices': Decision.choices,
        'earlier': earlier,
        'dashboard_url': reverse('w9:dashboard'),
        'self_url': reverse('w9:detail', args=[form.pk]),
        'notes_max': MAX_NOTES_LENGTH,
        'missing': form.missing_required_fields,
        'trash_days': config.trash_days,
        'can_mark_sent': form.status == W9Status.READY,
        'shares': shares_of_form(form),
        'show_other': form.tax_classification == TaxClassification.OTHER,
        'show_llc': form.tax_classification == TaxClassification.LLC,
    }


@login_required
@require_http_methods(['GET', 'POST'])
@ensure_csrf_cookie
@sensitive_post_parameters('tin_last4')  # a refused whole number never reaches an error report
def detail(request: AuthenticatedHttpRequest, form_id: str) -> HttpResponse:
    form = owned_form(request, form_id)
    if request.method == 'POST':
        response = _save(request, form)
    else:
        response = render_page(request, 'w9/detail.html', detail_context(request, form))
    # The page embeds a presigned URL of a document that carries a taxpayer ID, and the typed
    # details: no shared or back-button cache keeps it.
    response['Cache-Control'] = 'private, no-store'
    return response


def _fail(
    request: AuthenticatedHttpRequest,
    form: W9Form,
    lines: list[str] | str,
    *,
    slot: str = FORM_SLOT,
    top_up: bool = False,
) -> HttpResponse:
    """A refused action: the message slot for htmx (422), a flash message and a redirect back
    otherwise. `top_up` adds a link to the credits page."""
    if is_htmx(request):
        return message_response(request, lines, retarget=slot, top_up=top_up)
    for line in [lines] if isinstance(lines, str) else lines:
        messages.error(request, line)
    return redirect('w9:detail', form_id=form.pk)


def _save(request: AuthenticatedHttpRequest, form: W9Form) -> HttpResponse:
    page_form = W9PageForm(request.POST, user=request.user)
    if not page_form.is_valid():
        return _fail(request, form, form_error_lines(page_form))
    try:
        saved = update_w9(form, page_form.cleaned_data)
    except ValidationError as exc:
        return _fail(request, form, validation_lines(exc, _LABELS, _NAMES))
    messages.success(request, 'Saved.')
    typed = ' '.join((page_form.cleaned_data.get('vendor') or '').split())
    if typed and saved.vendor is not None and typed != saved.vendor.name:
        # A name that is one of the user's vendors spelled differently (`Staples Inc` for
        # `Staples`) files the W-9 under that vendor, which keeps its own name.
        messages.info(
            request,
            f"Filed under your vendor {saved.vendor.name}. To change a vendor's name, use "
            'Rename on the vendor page.',
        )
    return hx_redirect(request, reverse('w9:detail', args=[form.pk]))


# -- Actions ------------------------------------------------------------------------------------


@login_required
@require_POST
def send_mark(request: AuthenticatedHttpRequest, form_id: str) -> HttpResponse:
    """ "Mark as sent": accounting has this W-9 (it went another way); an optional note."""
    form = owned_form(request, form_id)
    try:
        done = mark_sent(form, request.POST.get('sent_note', ''))
    except ValidationError as exc:
        return _fail(request, form, message_lines(exc), slot='#w9-sent-msg')
    if done:
        messages.success(request, 'Marked as sent.')
    return hx_redirect(request, reverse('w9:detail', args=[form.pk]))


@login_required
@require_POST
def send_unmark(request: AuthenticatedHttpRequest, form_id: str) -> HttpResponse:
    form = owned_form(request, form_id)
    try:
        done = mark_unsent(form)
    except ValidationError as exc:
        return _fail(request, form, message_lines(exc), slot='#w9-sent-msg')
    if done:
        messages.success(request, 'Marked as not sent.')
    return hx_redirect(request, reverse('w9:detail', args=[form.pk]))


def _reprocess_refusal(request: AuthenticatedHttpRequest, form: W9Form, exc: Exception):
    if isinstance(exc, AccountFrozenError):
        return _fail(request, form, exc.message, top_up=True)
    if isinstance(exc, InsufficientCreditsError):
        return _fail(
            request, form, "You don't have enough credits to read this W-9 again.", top_up=True
        )
    if isinstance(exc, ValidationError):
        return _fail(request, form, exc.messages)
    raise exc


@login_required
@require_POST
def reprocess_form(request: AuthenticatedHttpRequest, form_id: str) -> HttpResponse:
    """Read the W-9 again (another `price_per_file` credits; what the user typed and the notes are
    kept). Every refusal that needs no write is told *before* the rate limit is charged, so a
    refused request spends none of it."""
    form = owned_form(request, form_id)
    try:
        check_reprocess(form)
    except (AccountFrozenError, InsufficientCreditsError, ValidationError) as exc:
        return _reprocess_refusal(request, form, exc)
    limited = ratelimit.hit_user(request.user, 'W9_REPROCESS_USER')
    if not limited.allowed:
        return ratelimit.web_response(request, limited, retarget=FORM_SLOT)
    first_reading = form.never_read
    try:
        reprocess(form)
    except (AccountFrozenError, InsufficientCreditsError, ValidationError) as exc:
        return _reprocess_refusal(request, form, exc)
    messages.success(
        request,
        ('Reading the W-9.' if first_reading else 'Reading the W-9 again.')
        + ' This usually takes a few seconds.',
    )
    return hx_redirect(request, reverse('w9:detail', args=[form.pk]))


@login_required
@require_POST
def fill_in_form(request: AuthenticatedHttpRequest, form_id: str) -> HttpResponse:
    """ "Fill it in yourself instead": cancel the pending reading of a W-9 waiting for credits and
    show its form. Nothing was charged while it waited, so nothing is refunded; a W-9 a worker
    claimed meanwhile is simply read (the page says so). No rate limit: one owner-only write."""
    form = owned_form(request, form_id)
    try:
        done = fill_in_myself(form)
    except ValidationError as exc:
        return _fail(request, form, exc.messages)
    if done:
        messages.success(request, 'Fill in the details below. Nothing was charged.')
    else:
        messages.info(request, FILL_IN_GONE)
    return hx_redirect(request, reverse('w9:detail', args=[form.pk]))


@login_required
@require_POST
def trash_form(request: AuthenticatedHttpRequest, form_id: str) -> HttpResponse:
    form = owned_form(request, form_id)
    trash(form)
    days = W9Settings.load().trash_days
    messages.success(request, f'Moved to the trash. You can restore it from there for {days} days.')
    return hx_redirect(request, reverse('w9:dashboard'))


@login_required
@require_GET
def download(request: AuthenticatedHttpRequest, form_id: str) -> HttpResponse:
    """Redirect to a short-lived "Save As" URL of the original file."""
    form = owned_form(request, form_id)
    limited = ratelimit.hit_user(request.user, 'W9_DOWNLOAD_USER')
    if not limited.allowed:
        return ratelimit.page_response(request, limited)
    try:
        url = download_url(form)
    except AccountFrozenError as exc:
        messages.error(request, exc.message)
        return redirect('w9:detail', form_id=form.pk)
    except StorageNotConfiguredError as exc:
        messages.error(request, exc.messages[0])
        return redirect('w9:detail', form_id=form.pk)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect('w9:detail', form_id=form.pk)
    response = redirect(url)
    response['Cache-Control'] = 'private, no-store'
    return response
