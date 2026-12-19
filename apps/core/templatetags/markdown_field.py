"""`{% markdown_field %}`: a Markdown textarea with a Write / Preview switch (issue #436).

    {% load markdown_field %}
    {% markdown_field preview_url=preview_url param='message' view_label='Message view' preview_label='Message preview' %}
        <textarea name="message">...</textarea>
        <p>Markdown help</p>
    {% end_markdown_field %}

What sits between the tags (the textarea and its help line) is the "Write" side. The markup is
`core/components/markdown_field.html` and the behaviour the `markdownField` component of
`core/js/markdown_field.js`, which the page must load as a classic script before Alpine starts. The
product gives its own preview endpoint (`preview_url`), which answers through
`apps.core.markdown_preview.markdown_preview`, and the name of the parameter it reads (`param`).
"""

from django import template
from django.template.loader import render_to_string
from django.utils.safestring import SafeString

register = template.Library()


@register.simple_block_tag(end_name='end_markdown_field')
def markdown_field(
    content: str,
    *,
    preview_url: str,
    param: str = 'text',
    view_label: str = 'Editor view',
    preview_label: str = 'Preview',
    submit_shortcut: bool = False,
) -> SafeString:
    """Wrap `content` (the textarea) in the Write / Preview switch."""
    return SafeString(
        render_to_string(
            'core/components/markdown_field.html',
            {
                'content': content,
                'preview_url': preview_url,
                'param': param,
                'view_label': view_label,
                'preview_label': preview_label,
                'submit_shortcut': submit_shortcut,
            },
        )
    )
