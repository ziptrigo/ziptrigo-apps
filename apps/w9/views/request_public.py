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

**Reporting** (`report_request`, `POST /w9r/<code>/report`): the page ends with a collapsed "Report
this request" (reason, details, optional email), for anyone with the link, no login. The page
shows only the owner's account name, so this is how a recipient says a request is not legitimate;
staff revoke it from the admin. `W9_REQUEST_REPORT_IP` (strict, every submission) is charged first;
the request is looked up; `W9_REQUEST_REPORT_CODE` (per request) is *peeked* and *hit* only once a
report was created. htmx gets the box back (a 422 with the errors, or the thank-you); a plain POST
the whole page. A link that stopped working is the neutral page (htmx: `HX-Refresh`). The owner is
never told.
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
from apps.core.htmx import is_htmx
from apps.core.json_numbers import whole_number
from apps.core.services.client_ip import client_ip

from ..forms import RequestReportForm
from ..limits import IRS_W9_URL
from ..models import W9Request, W9Settings
from ..services import StorageNotConfiguredError, request_reports, vendor_requests
from ..services.shares import owner_name
from .common import json_body
from .public import private

NOT_AVAILABLE_ERROR = 'This link is not available.'


def unavailable(request: HttpRequest) -> HttpResponse:
    """The one answer for every link that doesn't work, whatever the reason."""
    return private(HttpResponse(render_to_string('w9/request_unavailable.html'), status=404))


def _unavailable_json() -> JsonResponse:
    return private(JsonResponse({'error': NOT_AVAILABLE_ERROR}, status=404))  # ty: ignore[invalid-explicit-return]


def _page_limited(request: HttpRequest) -> HttpResponse | None:
    result = ratelimit.hit_ip(request, 'W9_REQUEST_VIEW_IP')
    return None if result.allowed else private(ratelimit.page_response(request, result))


def _json_limited(request: HttpRequest, rule: str) -> HttpResponse | None:
    result = ratelimit.hit_ip(request, rule)
    return None if result.allowed else private(ratelimit.json_response(result))


def render_page(
    request: HttpRequest,
    found: W9Request,
    *,
    report_form: RequestReportForm | None = None,
    reported: bool = False,
    status: int = 200,
) -> HttpResponse:
    """The page of a request that works, with the report box in the given state."""
    config = W9Settings.load()
    context = {
        'report_form': report_form or RequestReportForm(),
        'reported': reported,
        'report_open': reported or report_form is not None,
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
    return private(render(request, 'w9/request_page.html', context, status=status))


@require_GET
@ensure_csrf_cookie
def request_page(request: HttpRequest, code: str) -> HttpResponse:
    if (response := _page_limited(request)) is not None:
        return response
    found = vendor_requests.get_available(code)
    if found is None:
        return unavailable(request)
    return render_page(request, found)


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
    # Both ids must be there to match: with no upload in flight and none named, a revoked or
    # expired code answers exactly as an unknown one does.
    names_the_upload = (
        found.form_id is not None and upload_id is not None and str(found.form_id) == str(upload_id)
    )
    if not names_the_upload and not vendor_requests.is_available(found):
        return _unavailable_json()
    try:
        vendor_requests.complete_request_upload(found, upload_id)
    except StorageNotConfiguredError:
        return _unavailable_json()
    except ValidationError as exc:
        return private(JsonResponse({'error': exc.messages[0]}, status=422))
    return private(JsonResponse({'ok': True}))


# -- Reports -------------------------------------------------------------------------------------


def _became_unavailable(request: HttpRequest) -> HttpResponse:
    """For a POST: an htmx request can't swap a full page into a box sized for a form (and htmx
    doesn't swap a 404), so it reloads the page, which then renders the neutral answer."""
    if not is_htmx(request):
        return unavailable(request)
    response = HttpResponse(status=204)
    response['HX-Refresh'] = 'true'
    return private(response)


def _report_answer(
    request: HttpRequest,
    found: W9Request,
    *,
    form: RequestReportForm | None = None,
    reported: bool = False,
    status: int = 200,
) -> HttpResponse:
    if not is_htmx(request):
        return render_page(request, found, report_form=form, reported=reported, status=status)
    response = render(
        request,
        'w9/partials/request_report_box.html',
        {
            'req': found,
            'report_form': form or RequestReportForm(),
            'reported': reported,
        },
        status=status,
    )
    return private(response)


@require_POST
def report_request(request: HttpRequest, code: str) -> HttpResponse:
    """Report a request (`POST /w9r/<code>/report`): no login. Only for a link that works now.

    `W9_REQUEST_REPORT_IP` is strict and counts every submission; `W9_REQUEST_REPORT_CODE` is a
    looser per-request ceiling that is *peeked* first and *hit* only once a report was actually
    created (counting it up front would let a few addresses spend a request's whole budget on
    attempts that never become a report and lock every genuine reporter out behind them). The
    request is looked up before that per-request key is touched, so a made-up code creates none.
    """
    limited = ratelimit.hit_ip(request, 'W9_REQUEST_REPORT_IP')
    if not limited.allowed:
        return private(ratelimit.web_response(request, limited, retarget='#report-msg'))

    found = vendor_requests.get_available(code)
    if found is None:
        return _became_unavailable(request)

    code_key = str(found.pk)
    limited = ratelimit.peek_value(code_key, 'W9_REQUEST_REPORT_CODE')
    if not limited.allowed:
        return private(ratelimit.web_response(request, limited, retarget='#report-msg'))

    form = RequestReportForm(request.POST)
    if form.is_valid():
        try:
            request_reports.create_report(
                found,
                reason=form.cleaned_data['reason'],
                details=form.cleaned_data['details'],
                reporter_email=form.cleaned_data['reporter_email'],
                reporter_ip=client_ip(request),
            )
        except request_reports.ReportUnavailableError:
            return _became_unavailable(request)
        except ValidationError as exc:
            form.add_error(None, exc.messages[0])
        else:
            # Only a report that was actually created counts against the per-request ceiling.
            ratelimit.hit_value(code_key, 'W9_REQUEST_REPORT_CODE')
            return _report_answer(request, found, reported=True)
    return _report_answer(request, found, form=form, status=422)
