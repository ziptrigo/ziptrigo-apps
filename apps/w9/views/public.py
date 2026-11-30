"""The public page of a share (`/w9s/<code>`, issue #360, phase 4): what a recipient of W-9s sent
to accounting opens from the email. Read `services.share_public` first: the link alone opens
nothing (the files carry taxpayer IDs); the reader proves they hold one of the addresses it was
emailed to by typing a code emailed to them, and only then sees the W-9s.

**The code in the address is the capability to ask for that**, so every answer is `Cache-Control:
no-store, private`, `Referrer-Policy: strict-origin` (not `no-referrer`: with it a browser sends
`Origin: null` on a same-origin form POST and Django's CSRF check refuses it) and `X-Robots-Tag:
noindex, nofollow`, and the pages carry a `noindex` meta. **Every link that doesn't work** (an
unknown or over-long code, revoked, expired, an owner who can't sign in) is the same standalone
`w9/share_unavailable.html`, 404, rendered from no context, so the bodies are byte for byte the
same and a made-up code costs no session or user query. The prefix is in
`TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` (`/w9s/`): never terms-gated, rendered in UTC and the public
date wording, and the visitor may have no account at all.

Rate limits are per IP and charged *before* the code is looked up (made-up codes spend them too):
`W9_SHARE_VIEW_IP` on the pages, `W9_SHARE_CODE_IP` on asking for a code, `W9_SHARE_VERIFY_IP` on
checking one, `W9_SHARE_DOWNLOAD_IP` on a file and the zip's download, `W9_SHARE_ZIP_IP` on
starting the zip and polling it. Over any of them a plain 429 page. Checking a code also has two
failures-only caps per share, which answer as a wrong code does (`services.share_public`).

**A share with no W-9 left** (every one trashed or deleted) asks for no address and emails no code:
step 1 says so instead (a holder of the link may see that).
"""

from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.http import MaybeAuthenticatedHttpRequest as HttpRequest
from apps.core import ratelimit
from apps.core.htmx import is_htmx

from ..models import W9Share, ZipStatus
from ..services import share_public, share_zip
from ..services.shares import get_available, live_forms_of, owner_name

#: Polls of the zip's status (every 2 s) before the partial stops asking by itself.
MAX_ZIP_POLLS = 90


def private(response: HttpResponse) -> HttpResponse:
    """Mark an answer about a share as not cacheable, not to be sent as a referrer beyond the
    site's origin, and not for search engines."""
    response['Cache-Control'] = 'no-store, private'
    response['Referrer-Policy'] = 'strict-origin'
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response


def unavailable(request: HttpRequest) -> HttpResponse:
    """The one answer for every link that doesn't work, whatever the reason."""
    return private(HttpResponse(render_to_string('w9/share_unavailable.html'), status=404))


def _limited(request: HttpRequest, rule: str) -> HttpResponse | None:
    """The plain 429 page when this IP is over `rule` (charged before the lookup)."""
    result = ratelimit.hit_ip(request, rule)
    if result.allowed:
        return None
    return private(ratelimit.page_response(request, result))


def _page_url(share: W9Share) -> str:
    return reverse('w9s:page', args=[share.code])


def _context(share: W9Share, **extra) -> dict:
    return {'share': share, 'owner_name': owner_name(share.user), **extra}


def _email_step(
    request: HttpRequest, share: W9Share, *, error: str = '', typed: str = '', status: int = 200
) -> HttpResponse:
    """Step 1: the reader types their address."""
    count = live_forms_of(share).count()
    context = _context(
        share, stage='email', count=count, none_left=count == 0, error=error, typed=typed
    )
    context['has_pending'] = bool(share_public.pending_email(request.session, share))
    return private(render(request, 'w9/share_page.html', context, status=status))


def _files_context(request: HttpRequest, share: W9Share, email: str) -> dict:
    forms = list(live_forms_of(share))
    blocked = share_public.downloads_blocked(share)
    return _context(
        share,
        stage='files',
        email=email,
        forms=forms,
        count=len(forms),
        blocked=blocked,
        blocked_message=share_public.UNAVAILABLE_NOW_MESSAGE,
        **_zip_context(share, polls=0),
    )


def _zip_context(share: W9Share, *, polls: int) -> dict:
    status = share.zip_status
    return {
        'zip_status': status,
        'zip_ready': status == ZipStatus.READY and bool(share.zip_key),
        'zip_building': status == ZipStatus.BUILDING,
        'zip_failed': status == ZipStatus.FAILED,
        'zip_size': share.zip_size_bytes,
        'zip_poll_url': (
            f'{reverse("w9s:zip-status", args=[share.code])}?polls={polls + 1}'
            if status == ZipStatus.BUILDING and polls < MAX_ZIP_POLLS
            else ''
        ),
        'zip_gave_up': status == ZipStatus.BUILDING and polls >= MAX_ZIP_POLLS,
    }


def _files_step(
    request: HttpRequest, share: W9Share, email: str, *, status: int = 200
) -> HttpResponse:
    """Step 2: the W-9s, once the reader is verified."""
    context = _files_context(request, share, email)
    return private(render(request, 'w9/share_page.html', context, status=status))


def _load(request: HttpRequest, rule: str, code: str) -> tuple[W9Share | None, HttpResponse | None]:
    """The rate limit, then the share that works now: `(share, None)`, or `(None, the answer)`."""
    if (response := _limited(request, rule)) is not None:
        return None, response
    share = get_available(code)
    if share is None:
        return None, unavailable(request)
    return share, None


def _verified(request: HttpRequest, share: W9Share) -> str | None:
    return share_public.verified_email(request.session, share)


@require_GET
def share_page(request: HttpRequest, code: str) -> HttpResponse:
    share, response = _load(request, 'W9_SHARE_VIEW_IP', code)
    if share is None:
        assert response is not None
        return response
    email = _verified(request, share)
    if email is None:
        return _email_step(request, share)
    return _files_step(request, share, email)


@require_POST
def share_code(request: HttpRequest, code: str) -> HttpResponse:
    """Ask for a code (`POST /w9s/<code>/code`). The answer is the same whoever the address is: the
    redirect to the code page. `W9_SHARE_CODE_IP` is charged on every request, before the lookup."""
    share, response = _load(request, 'W9_SHARE_CODE_IP', code)
    if share is None:
        assert response is not None
        return response
    if not live_forms_of(share).exists():
        # Nothing to open: no code is queued, and the page says why instead of promising one.
        return _email_step(request, share)
    typed = request.POST.get('email', '')
    email = share_public.clean_email(typed)
    if email is None:
        return _email_step(
            request,
            share,
            error='Enter the email address these W-9s were sent to.',
            typed=typed[:254],
            status=422,
        )
    share_public.remember_pending(request.session, share, email)
    share_public.request_code(share, email)
    return private(redirect(reverse('w9s:verify', args=[share.code])))


def _code_step(
    request: HttpRequest, share: W9Share, *, error: str = '', email: str = '', status: int = 200
) -> HttpResponse:
    context = _context(
        share,
        stage='code',
        error=error,
        email=email or share_public.pending_email(request.session, share),
        sent_message=share_public.CODE_SENT_MESSAGE,
    )
    return private(render(request, 'w9/share_page.html', context, status=status))


def share_verify(request: HttpRequest, code: str) -> HttpResponse:
    """The code page (GET) and the check of a typed code (POST, `W9_SHARE_VERIFY_IP` on every
    attempt). A reader who is already verified goes to the files. Every failure is the one message."""
    if request.method == 'POST':
        share, response = _load(request, 'W9_SHARE_VERIFY_IP', code)
    elif request.method == 'GET':
        share, response = _load(request, 'W9_SHARE_VIEW_IP', code)
    else:
        return private(HttpResponse(status=405, headers={'Allow': 'GET, POST'}))
    if share is None:
        assert response is not None
        return response
    if _verified(request, share) is not None:
        return private(redirect(_page_url(share)))
    if not live_forms_of(share).exists():
        return _email_step(request, share)
    if request.method == 'GET':
        return _code_step(request, share)
    typed = request.POST.get('email', '')
    verified = None
    email = share_public.clean_email(typed)
    if email is not None:
        verified = share_public.verify_code(share, email, request.POST.get('code', ''))
    if verified is None:
        return _code_step(
            request,
            share,
            error=share_public.INVALID_CODE_MESSAGE,
            email=typed[:254],
            status=422,
        )
    # As `login()` does: the verified entry lives in a session key the browser only got after
    # proving the code (defence in depth against session fixation).
    request.session.cycle_key()
    share_public.mark_verified(request.session, share, verified)
    return private(redirect(_page_url(share)))


@require_POST
def share_leave(request: HttpRequest, code: str) -> HttpResponse:
    """ "Done": forget this browser's verification of the share."""
    share, response = _load(request, 'W9_SHARE_VIEW_IP', code)
    if share is None:
        assert response is not None
        return response
    share_public.forget(request.session, share)
    return private(redirect(_page_url(share)))


def _blocked(request: HttpRequest, share: W9Share, email: str) -> HttpResponse:
    """The owner's storage is paused: the files page, with the line, and no download."""
    return _files_step(request, share, email, status=503)


@require_GET
def share_file(request: HttpRequest, code: str, form_id: str) -> HttpResponse:
    """Download one W-9: a log row, then a redirect to a short-lived presigned URL."""
    share, response = _load(request, 'W9_SHARE_DOWNLOAD_IP', code)
    if share is None:
        assert response is not None
        return response
    email = _verified(request, share)
    if email is None:
        return private(redirect(_page_url(share)))
    form = share_public.form_in_share(share, form_id)
    if form is None:
        return unavailable(request)
    if share_public.downloads_blocked(share):
        return _blocked(request, share, email)
    form.user = share.user  # the same owner: no query for the frozen check
    share_public.record_download(request, share, email, form=form)
    return private(redirect(share_public.file_url(form)))


@require_POST
def zip_start(request: HttpRequest, code: str) -> HttpResponse:
    """Ask for the "download all" zip: claim the build (once, whoever asks) and show its state."""
    share, response = _load(request, 'W9_SHARE_ZIP_IP', code)
    if share is None:
        assert response is not None
        return response
    email = _verified(request, share)
    if email is None:
        return private(redirect(_page_url(share)))
    if share_public.downloads_blocked(share):
        return _blocked(request, share, email)
    share_zip.ensure_build_started(share)
    share.refresh_from_db()
    if not is_htmx(request):
        return private(redirect(_page_url(share)))
    return _zip_partial(request, share, polls=0)


def _zip_partial(request: HttpRequest, share: W9Share, *, polls: int) -> HttpResponse:
    context = _context(share, **_zip_context(share, polls=polls))
    return private(render(request, 'w9/partials/share_zip.html', context))


@require_GET
def zip_status(request: HttpRequest, code: str) -> HttpResponse:
    """The zip's state as a partial, polled while it is being built (opened without htmx it goes
    to the page)."""
    share, response = _load(request, 'W9_SHARE_ZIP_IP', code)
    if share is None:
        assert response is not None
        return response
    if _verified(request, share) is None or not is_htmx(request):
        return private(redirect(_page_url(share)))
    try:
        polls = max(int(request.GET.get('polls', '0')), 0)
    except ValueError:
        polls = 0
    return _zip_partial(request, share, polls=polls)


@require_GET
def zip_download(request: HttpRequest, code: str) -> HttpResponse:
    """Download the ready zip: one log row, then a redirect to a short-lived presigned URL."""
    share, response = _load(request, 'W9_SHARE_DOWNLOAD_IP', code)
    if share is None:
        assert response is not None
        return response
    email = _verified(request, share)
    if email is None:
        return private(redirect(_page_url(share)))
    if share_public.downloads_blocked(share):
        return _blocked(request, share, email)
    if share.zip_status != ZipStatus.READY or not share.zip_key:
        return private(redirect(_page_url(share)))
    share_public.record_download(request, share, email, form=None)
    return private(redirect(share_public.zip_url(share)))


__all__ = [
    'share_code',
    'share_file',
    'share_leave',
    'share_page',
    'share_verify',
    'zip_download',
    'zip_start',
    'zip_status',
]
