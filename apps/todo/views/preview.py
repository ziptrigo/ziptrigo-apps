"""The preview of the Markdown boxes of the task page (issue #436): the description editor and the
comment forms post their text here when the user chooses Preview and get it back rendered, the
way File transfer's message box and Notes' editor do.

Two URLs, one view each kind (`description` and `comment`: the length rule differs), the same
answer. The component (`markdownField`, `core/js/markdown_field.js`) and the shape of the answer
(`apps.core.markdown_preview`) are core's; what is To-do's is the rate limit, the length rule and the
renderer. The text goes through `services.references.render_markdown` with the requester's resolver,
which is how the saved description and comments are shown, so `#1234` and task URLs link exactly the
tasks they will link once saved, and only the user's own (another user's task is never offered). The
text is validated and cut like the service does (stripped, the same cap and wording), so a preview never
renders more than the field can hold. Nothing is stored. Over `TODO_PREVIEW_USER` the answer is a 204,
which the page turns into "The preview is busy...".
"""

from collections.abc import Callable

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.views.decorators.http import require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core import ratelimit
from apps.core.markdown_preview import markdown_preview

from ..services import render_markdown, resolver_for_request
from ..services.comments import clean_comment_body
from ..services.tasks import clean_description

#: The name of the posted text, which `{% markdown_field %}` is given too (`param`).
TEXT_PARAM = 'text'


def _comment(text: str) -> str:
    """The comment as it would be stored; a blank one is fine here (the pane says there is nothing
    to preview) though saving it is refused."""
    return clean_comment_body(text) if text.strip() else ''


def _preview(request: AuthenticatedHttpRequest, validate: Callable[[str], str]) -> HttpResponse:
    text = str(request.POST.get(TEXT_PARAM, ''))  # parsed first: a malformed request spends nothing
    return markdown_preview(
        request,
        allowed=ratelimit.hit_user(request.user, 'TODO_PREVIEW_USER').allowed,
        text=text,
        render=lambda text: render_markdown(text, resolver_for_request(request)),
        validate=validate,
        body_template='todo/partials/markdown_body.html',
    )


@login_required
@require_POST
def description_preview(request: AuthenticatedHttpRequest) -> HttpResponse:
    """The preview of a task's description (up to 20,000 characters)."""
    return _preview(request, clean_description)


@login_required
@require_POST
def comment_preview(request: AuthenticatedHttpRequest) -> HttpResponse:
    """The preview of a comment (up to 10,000 characters)."""
    return _preview(request, _comment)
