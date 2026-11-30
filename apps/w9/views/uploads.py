"""The upload page and the JSON endpoints behind it (Receipts' pattern; see
`apps.receipts.views.uploads`).

The browser sends each file straight to S3 with a presigned PUT and only coordinates with Django
over JSON:

1. `POST /w9/upload/start/` with the file's name, size, type and base64 SHA-256 (and, when the page
   was opened for one vendor, `vendor_id`) -> a presigned URL plus the headers the signature binds.
2. The browser PUTs the file to that URL.
3. `POST /w9/upload/<id>/complete/` -> the object is verified and the W-9 is ready to fill in.

Statuses: 422 for a rejected file (type, size, checksum, a vendor that isn't yours), 402 while the
account is frozen, 503 while W-9 storage isn't set up, 429 from `W9_UPLOAD_USER` (start) or
`W9_UPLOAD_COMPLETE_USER` (complete), 404 for another user's W-9.
"""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.billing.services import get_balance
from apps.core import ratelimit
from apps.core.json_numbers import whole_number

from ..models import Vendor, W9Form, W9Settings
from ..services import (
    OWNER_UPLOAD_SOURCES,
    AccountFrozenError,
    StorageNotConfiguredError,
    ai,
    check_upload,
    complete_upload,
    start_upload,
)
from .common import credits_url, json_body, render_page


def _vendor_param(request: AuthenticatedHttpRequest) -> Vendor | None:
    """The vendor `?vendor=<id>` names, when it is one of the user's (anything else is ignored, as
    a link to a vendor that was merged away or deleted since should still open the page)."""
    raw = request.GET.get('vendor', '')
    if not raw.isdecimal():
        return None
    return Vendor.objects.filter(pk=int(raw), user=request.user).first()


@login_required
@require_GET
@ensure_csrf_cookie
def upload_page(request: AuthenticatedHttpRequest) -> HttpResponse:
    config = W9Settings.load()
    vendor = _vendor_param(request)
    return render_page(
        request,
        'w9/upload.html',
        {
            'balance': get_balance(request.user),
            'max_file_bytes': config.max_file_bytes,
            'allowed_labels': config.allowed_type_labels(),
            'allowed_types_text': config.allowed_types_text(),
            'allowed_extensions': config.allowed_extensions(),
            'allowed_browser_types': config.allowed_browser_types(),
            'start_url': reverse('w9:upload-start'),
            'complete_url_template': reverse(
                'w9:upload-complete', args=['00000000-0000-0000-0000-000000000000']
            ),
            'list_url': reverse('w9:dashboard'),
            'vendor': vendor,
            'reading_on': ai.reading_enabled(config),
            'price_per_file': config.price_per_file,
        },
    )


def _parse_size(raw: object) -> int | None:
    """The declared size as a whole number of bytes, or `None` for anything else (including a
    negative one). Whether it is within the allowed range is `start_upload`'s to say."""
    size = whole_number(raw)
    return size if size is not None and size >= 0 else None


def _start_refused(exc: ValidationError | AccountFrozenError) -> HttpResponse:
    """The JSON answer to a refused `start`: 503 storage not set up, 402 frozen, else 422."""
    if isinstance(exc, StorageNotConfiguredError):
        return JsonResponse({'error': exc.messages[0], 'unavailable': True}, status=503)
    if isinstance(exc, AccountFrozenError):
        return JsonResponse(
            {'error': exc.message, 'frozen': True, 'top_up_url': credits_url()}, status=402
        )
    return JsonResponse({'error': exc.messages[0]}, status=422)


@login_required
@require_POST
def upload_start(request: AuthenticatedHttpRequest) -> HttpResponse:
    # Validated first, charged after: a refused request (storage not set up, a frozen account, a
    # bad vendor, size, type or checksum) spends none of the user's upload budget.
    body = json_body(request)
    name = str(body.get('name', ''))
    content_type = str(body.get('content_type', ''))
    checksum = str(body.get('checksum_sha256', ''))
    size = _parse_size(body.get('size', 0))
    if size is None:
        return JsonResponse({'error': 'The file size must be a whole number of bytes.'}, status=422)
    if not name.strip():
        return JsonResponse({'error': 'The file needs a name.'}, status=422)

    vendor = None
    raw_vendor = body.get('vendor_id')
    if raw_vendor not in (None, ''):
        vendor_id = whole_number(raw_vendor)
        vendor = (
            Vendor.objects.filter(pk=vendor_id, user=request.user).first()
            if vendor_id is not None
            else None
        )
        if vendor is None:
            return JsonResponse({'error': 'Unknown vendor.'}, status=422)

    try:
        check_upload(request.user, name, size, content_type, checksum, vendor=vendor)
    except (StorageNotConfiguredError, AccountFrozenError, ValidationError) as exc:
        return _start_refused(exc)

    limited = ratelimit.hit_user(request.user, 'W9_UPLOAD_USER')
    if not limited.allowed:
        return ratelimit.json_response(limited)

    try:
        ticket = start_upload(request.user, name, size, content_type, checksum, vendor=vendor)
    except (StorageNotConfiguredError, AccountFrozenError, ValidationError) as exc:
        return _start_refused(exc)

    return JsonResponse(
        {
            'w9_id': str(ticket.form.pk),
            'url': ticket.url,
            'headers': ticket.headers,
            'expires_in': ticket.expires_in,
        },
        status=201,
    )


@login_required
@require_POST
def upload_complete(request: AuthenticatedHttpRequest, form_id: str) -> HttpResponse:
    # Each call is an S3 HEAD, and a W-9 whose object never arrived stays `uploaded=False`, so
    # `complete` is not bounded by `start`: it has its own (looser) per-user rule, charged first.
    limited = ratelimit.hit_user(request.user, 'W9_UPLOAD_COMPLETE_USER')
    if not limited.allowed:
        return ratelimit.json_response(limited)

    form = get_object_or_404(W9Form, pk=form_id, user=request.user, source__in=OWNER_UPLOAD_SOURCES)
    try:
        form = complete_upload(form)
    except StorageNotConfiguredError as exc:
        return JsonResponse({'error': exc.messages[0], 'unavailable': True}, status=503)
    except ValidationError as exc:
        return JsonResponse({'error': exc.messages[0]}, status=422)
    return JsonResponse(
        {'ok': True, 'w9_id': str(form.pk), 'url': reverse('w9:detail', args=[form.pk])}
    )
