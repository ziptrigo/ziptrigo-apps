"""The live preview of the Markdown message (issue #356): the send pages, the request pages and a
request's settings form post the text here and get it back rendered, the way Notes' editor does.

Two endpoints, the same answer: `message_preview` for a signed-in user (`FT_PREVIEW_USER`, per
user) and `anon_message_preview` for the anonymous send page, which has no user (`FT_PREVIEW_ANON_IP`,
per IP, and only while anonymous sending is on, like the page itself). Over the limit both answer
204, which the page turns into "The preview is busy..." in its pane (the script fetches the
preview once each time Preview is chosen). The text is rendered by the same filter the
recipient's page uses (`ft_ui.render_message`), so what is previewed is what is shown. Nothing is
stored or logged.
"""

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core import ratelimit

from ..forms import MessagePreviewForm
from ..models import FileTransferSettings


def _preview(request: HttpRequest) -> HttpResponse:
    form = MessagePreviewForm(request.POST)
    context = {'message': ''}
    if form.is_valid():
        context['message'] = form.cleaned_data['message']
    else:
        context['error'] = ' '.join(form.errors.get('message', ['Could not read the message.']))
    response = render(request, 'file_transfer/partials/message_preview.html', context)
    response['Cache-Control'] = 'no-store, private'
    return response


@login_required
@require_POST
def message_preview(request: AuthenticatedHttpRequest) -> HttpResponse:
    """The preview for a signed-in sender (send page, request page, a request's settings)."""
    if not ratelimit.hit_user(request.user, 'FT_PREVIEW_USER').allowed:
        return HttpResponse(status=204)
    return _preview(request)


@require_POST
def anon_message_preview(request: HttpRequest) -> HttpResponse:
    """The preview for the anonymous send page: no account, so it is limited per IP. A 404 while
    anonymous sending is off, like the page."""
    if not FileTransferSettings.load().anonymous_enabled:
        raise Http404
    if not ratelimit.hit_ip(request, 'FT_PREVIEW_ANON_IP').allowed:
        return HttpResponse(status=204)
    return _preview(request)
