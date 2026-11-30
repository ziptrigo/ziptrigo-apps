"""The page a vendor opens to send a W-9 (`/w9r/<code>`, issue #360, phase 5b): no account, one
file, straight into the owner's W-9 Tracker. Read `services.vendor_requests` first.

**The code in the address is the capability to upload**, so every answer is `Cache-Control:
no-store, private`, `Referrer-Policy: strict-origin` (not `no-referrer`: with it a browser sends
`Origin: null` on a same-origin form POST and Django's CSRF check refuses it) and `X-Robots-Tag:
noindex, nofollow`, and the pages carry a `noindex` meta. **Every link that doesn't work** (an
unknown or over-long code, revoked, expired, an owner who can't sign in or whose email is
unconfirmed, W-9 storage off or paused) is the same standalone `w9/request_unavailable.html`, 404,
rendered from no context, so the bodies are byte for byte the same and a made-up code costs no
session or user query. The prefix is in `TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` (`/w9r/`): never
terms-gated, rendered in UTC and the public date wording.

The page shows the owner's account name (never an email), the vendor's name as the owner wrote it,
the owner's message and the way to upload. Uploading is two JSON endpoints around a direct S3 PUT
(the owner's own upload engine, `services.uploads`, with the request's rules). They are CSRF
protected: the page sets the cookie. A request that has its W-9 says thank you; a second upload is
refused.

Rate limits are per IP and charged *before* the code is looked up (made-up codes spend them too):
`W9_REQUEST_VIEW_IP` on the page and both endpoints; `W9_REQUEST_UPLOAD_IP` is charged on starting
an upload, once the code is found and the file passed the checks that need no write. Over the
first, a plain 429 page (JSON for the endpoints).
"""

from django.core.exceptions import ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.http import MaybeAuthenticatedHttpRequest as HttpRequest
from apps.core import ratelimit
from apps.core.json_numbers import whole_number

from ..limits import IRS_W9_URL
from ..models import W9Request, W9Settings
from ..services import StorageNotConfiguredError, vendor_requests
from ..services.shares import owner_name
from .common import json_body
from .public import private

NOT_AVAILABLE_ERROR = 'This link is not available.'


def unavailable(request: HttpRequest) -> HttpResponse:
    """The one answer for every link that doesn't work, whatever the reason."""
    return private(HttpResponse(render_to_string('w9/request_unavailable.html'), status=404))


def _unavailable_json() -> JsonResponse:
    return private(JsonResponse({'error': NOT_AVAILABLE_ERROR}, status=404))  # ty: ignore[invalid-return-type]


def _page_limited(request: HttpRequest) -> HttpResponse | None:
    result = ratelimit.hit_ip(request, 'W9_REQUEST_VIEW_IP')
    return None if result.allowed else private(ratelimit.page_response(request, result))


def _json_limited(request: HttpRequest, rule: str) -> HttpResponse | None:
    result = ratelimit.hit_ip(request, rule)
    return None if result.allowed else private(ratelimit.json_response(result))


@require_GET
@ensure_csrf_cookie
def request_page(request: HttpRequest, code: str) -> HttpResponse:
    if (response := _page_limited(request)) is not None:
        return response
    found = vendor_requests.get_available(code)
    if found is None:
        return unavailable(request)
    config = W9Settings.load()
    context = {
        'req': found,
        'owner_name': owner_name(found.user),
        'fulfilled': found.is_fulfilled,
        'irs_url': IRS_W9_URL,
        'max_file_bytes': config.max_file_bytes,
        'allowed_labels': config.allowed_type_labels(),
        'allowed_types_text': config.allowed_types_text(),
        'allowed_extensions': config.allowed_extensions(),
        'allowed_browser_types': config.allowed_browser_types(),
        'start_url': reverse('w9r:upload-start', args=[found.code]),
        'complete_url': reverse('w9r:upload-complete', args=[found.code]),
    }
    return private(render(request, 'w9/request_page.html', context))


def _parse_size(raw: object) -> int | None:
    size = whole_number(raw)
    return size if size is not None and size >= 0 else None


@require_POST
def upload_start(request: HttpRequest, code: str) -> HttpResponse:
    """Register the vendor's file and answer a presigned PUT (`201 {upload_id, url, headers,
    expires_in}`); 422 for a file or request refusal, 404 for a link that doesn't work, 429."""
    if (response := _json_limited(request, 'W9_REQUEST_VIEW_IP')) is not None:
        return response
    found = vendor_requests.get_available(code)
    if found is None:
        return _unavailable_json()
    body = json_body(request)
    name = str(body.get('name', ''))
    size = _parse_size(body.get('size', 0))
    if size is None:
        return private(
            JsonResponse({'error': 'The file size must be a whole number of bytes.'}, status=422)
        )
    if not name.strip():
        return private(JsonResponse({'error': 'The file needs a name.'}, status=422))
    content_type = str(body.get('content_type', ''))
    checksum = str(body.get('checksum_sha256', ''))
    # Validated first, charged after: a refused file spends none of the per-IP upload budget.
    try:
        vendor_requests.check_request_upload(found, name, size, content_type, checksum)
    except ValidationError as exc:
        return private(JsonResponse({'error': exc.messages[0]}, status=422))
    if (response := _json_limited(request, 'W9_REQUEST_UPLOAD_IP')) is not None:
        return response
    try:
        ticket = vendor_requests.start_request_upload(found, name, size, content_type, checksum)
    except StorageNotConfiguredError:
        return _unavailable_json()
    except ValidationError as exc:
        return private(JsonResponse({'error': exc.messages[0]}, status=422))
    return private(
        JsonResponse(
            {
                'upload_id': str(ticket.form.pk),
                'url': ticket.url,
                'headers': ticket.headers,
                'expires_in': ticket.expires_in,
            },
            status=201,
        )
    )


@require_POST
def upload_complete(request: HttpRequest, code: str) -> HttpResponse:
    """Finish the vendor's upload (`{upload_id}`): `200 {ok: true}`, 422 for a refused one (deleted),
    404 for a link that doesn't exist or doesn't work. A request revoked or expired meanwhile is
    looked up all the same when the call names its unfinished upload, so that upload is refused and
    deleted."""
    if (response := _json_limited(request, 'W9_REQUEST_VIEW_IP')) is not None:
        return response
    found = (
        W9Request.objects.select_related('user', 'vendor').filter(code=code).first()
        if code and len(code) <= 64
        else None
    )
    if found is None:
        return _unavailable_json()
    body = json_body(request)
    upload_id = body.get('upload_id')
    # A link that doesn't work answers like one that doesn't exist, unless the caller names the
    # upload in flight (only the vendor who started it knows its id): that one is refused below.
    if not vendor_requests.is_available(found) and str(found.form_id) != str(upload_id):
        return _unavailable_json()
    try:
        vendor_requests.complete_request_upload(found, upload_id)
    except StorageNotConfiguredError:
        return _unavailable_json()
    except ValidationError as exc:
        return private(JsonResponse({'error': exc.messages[0]}, status=422))
    return private(JsonResponse({'ok': True}))
