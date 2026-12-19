"""The live preview of the Markdown message (issue #356): the send pages, the request pages and a
request's settings form post the text here and get it back rendered, the way Notes' editor does.

Two endpoints, the same answer: `message_preview` for a signed-in user (`FT_PREVIEW_USER`, per
user) and `anon_message_preview` for the anonymous send page, which has no user (`FT_PREVIEW_ANON_IP`,
per IP, and only while anonymous sending is on, like the page itself). Over the limit both answer
204, which the page turns into "The preview is busy..." in its pane (the script fetches the
preview once each time Preview is chosen). The text is rendered by the same filter the
recipient's page uses (`ft_ui.render_message`), so what is previewed is what is shown. Nothing is
stored or logged. The component and the shape of the answer are core's (issue #436: `markdownField`,
`apps.core.markdown_preview`); what is File transfer's is the limit, the length rule and the filter.
"""

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.views.decorators.http import require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core import ratelimit
from apps.core.markdown_preview import markdown_preview

from ..models import FileTransferSettings
from ..services import limits
from ..templatetags.ft_ui import render_message


def _validate(message: str) -> str:
    """The message as the send and request forms read it (stripped, as stored), refused with the
    service's own wording over the limit, so the preview never renders more than a transfer holds."""
    message = message.strip()
    limits.validate_message(message)
    return message


def _preview(request: HttpRequest, *, allowed: bool) -> HttpResponse:
    return markdown_preview(
        request,
        allowed=allowed,
        text=str(request.POST.get('message', '')),
        render=render_message,
        validate=_validate,
        css_class='ft-message',
    )


@login_required
@require_POST
def message_preview(request: AuthenticatedHttpRequest) -> HttpResponse:
    """The preview for a signed-in sender (send page, request page, a request's settings)."""
    return _preview(request, allowed=ratelimit.hit_user(request.user, 'FT_PREVIEW_USER').allowed)


@require_POST
def anon_message_preview(request: HttpRequest) -> HttpResponse:
    """The preview for the anonymous send page: no account, so it is limited per IP. A 404 while
    anonymous sending is off, like the page."""
    if not FileTransferSettings.load().anonymous_enabled:
        raise Http404
    return _preview(request, allowed=ratelimit.hit_ip(request, 'FT_PREVIEW_ANON_IP').allowed)
