"""`{{ text|markdown }}`: Markdown rendered by `apps.core.markdown`.

    {% load core_markdown %}
    {{ comment.body|markdown }}

For one line, such as a title (`apps.core.markdown.render_inline`: bold, italic, code; block syntax
shows as typed):

    <a class="md-inline" href="...">{{ task.title|markdown_inline }}</a>   links show as their text
    <h1 class="md-inline">{{ task.title|markdown_inline_links }}</h1>      links are clickable
    <title>{{ task.title|markdown_inline_text }}</title>                   no marks, for plain text

`md-inline` (core/css/markdown.css) styles the code spans and links.

The `markdown` filter is for text without task references: it renders with no resolver, so
`#1234` stays text. The TODO app renders through its own tag that passes one.

The filters never raise: a template that renders a field must not fail with a 500 because the
value is too long. A text over `MAX_MARKDOWN_CHARS` is shown unrendered instead, escaped (the
`markdown` filter keeps its line breaks, in one `<p>`). (Callers are still expected to cap their
fields.)
"""

import logging

from django import template
from django.template.defaultfilters import linebreaksbr
from django.utils.html import escape, format_html
from django.utils.safestring import SafeString

from apps.core.markdown import inline_plain_text, render, render_inline

logger = logging.getLogger(__name__)

register = template.Library()


@register.filter(name='markdown')
def markdown_filter(text: object) -> SafeString:
    source = '' if text is None else str(text)
    try:
        return render(source)
    except ValueError:
        logger.warning('Markdown filter: document of %d characters shown unrendered', len(source))
        return format_html('<p>{}</p>', linebreaksbr(source, autoescape=True))


def _one_line(text: object, links: bool) -> SafeString:
    source = '' if text is None else str(text)
    try:
        return render_inline(source, links=links)
    except ValueError:
        logger.warning('Inline Markdown: text of %d characters shown unrendered', len(source))
        return escape(source)


@register.filter
def markdown_inline(text: object) -> SafeString:
    """One line of Markdown with no anchors, so it can go inside a link."""
    return _one_line(text, links=False)


@register.filter
def markdown_inline_links(text: object) -> SafeString:
    """One line of Markdown with clickable links: never inside a link or a button."""
    return _one_line(text, links=True)


@register.filter
def markdown_inline_text(text: object) -> str:
    """One line of Markdown as plain text (the template escapes it)."""
    source = '' if text is None else str(text)
    try:
        return inline_plain_text(source)
    except ValueError:
        logger.warning('Inline Markdown: text of %d characters shown as typed', len(source))
        return source
