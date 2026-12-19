"""The server side of a Markdown text box's "Preview" (issue #436).

The `markdownField` component (`core/js/markdown_field.js`, `{% markdown_field %}`) posts the text of
a textarea to a preview endpoint each time the user chooses Preview, and shows the HTML that comes
back. The endpoint is the product's (its references, its Markdown profile, its rate limit and its
length rule are the product's, and `core` imports no product), but the answer is the same shape
everywhere, so it is written once, here:

    @login_required
    @require_POST
    def my_preview(request):
        return markdown_preview(
            request,
            allowed=ratelimit.hit_user(request.user, 'MY_PREVIEW_USER').allowed,
            text=request.POST.get('text', ''),
            render=lambda text: render_my_markdown(text, request),
            validate=check_length,
            css_class='my-markdown',
        )

- Over the rate limit (`allowed` false) the answer is a 204, which the component turns into "The
  preview is busy..." in its pane.
- `validate(text)` returns the text as it would be stored (stripped, line breaks normalised) or raises
  a `ValidationError` whose first message is shown instead of a preview, so a preview never renders
  more than the field can hold.
- A blank text is "Nothing to preview yet.".
- `render(text)` returns sanitised HTML. It must be the code the saved text is shown with, so that what
  is previewed is what is shown.
- Every answer is `Cache-Control: no-store, private`, and nothing is stored or logged.
"""

from collections.abc import Callable

from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render as render_template

TEMPLATE = 'core/partials/markdown_preview.html'


def markdown_preview(
    request: HttpRequest,
    *,
    allowed: bool,
    text: str,
    render: Callable[[str], object],
    validate: Callable[[str], str] | None = None,
    css_class: str = '',
    body_template: str = '',
) -> HttpResponse:
    """The answer of a preview endpoint for `text`, see the module docstring."""
    if not allowed:
        return HttpResponse(status=204)
    context: dict[str, object] = {'css_class': css_class, 'body_template': body_template}
    try:
        cleaned = validate(text) if validate is not None else text.strip()
    except ValidationError as exc:
        context['error'] = exc.messages[0] if exc.messages else 'Could not read the text.'
    else:
        if cleaned.strip():
            context['html'] = render(cleaned)
        else:
            context['empty'] = True
    response = render_template(request, TEMPLATE, context)
    response['Cache-Control'] = 'no-store, private'
    return response
