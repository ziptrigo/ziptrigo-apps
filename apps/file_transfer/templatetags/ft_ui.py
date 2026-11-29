"""Template helpers of the file transfer pages (issue #306)."""

import logging
import math

from django import template
from django.template.defaultfilters import linebreaksbr
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.core.markdown import render

from ..models import Transfer, UploadAudience

logger = logging.getLogger(__name__)

register = template.Library()


@register.simple_tag
def transfer_qr_data_uri(transfer: Transfer) -> str:
    """The `data:` URI of the PNG QR code of a transfer's (or request's) link, the one the
    download page shows (`views.download.download_qr_data_uri`)."""
    from ..views.download import download_qr_data_uri

    return download_qr_data_uri(transfer)


@register.filter
def gb_input(num_bytes: int | None) -> str:
    """A byte limit as the settings form's "Max total size (GB)" field shows it: rounded *up* to
    two decimals (so posting the form unchanged never lowers it below what is already uploaded),
    without trailing zeros; empty for "the site maximum"."""
    if not num_bytes:
        return ''
    gb = math.ceil(num_bytes / 1024**3 * 100) / 100
    return f'{gb:.2f}'.rstrip('0').rstrip('.')


@register.simple_tag
def audience_choices() -> list[tuple[str, str]]:
    """The "Who can upload" choices of a file request, as `(value, label)` pairs."""
    return list(UploadAudience.choices)


@register.filter
def render_message(text: str) -> SafeString:
    """A transfer's or request's message (issue #356) as sanitised HTML: Markdown in the
    `extended` profile (tables, coloured code), no task references. The one place the message is
    rendered, for the recipient's pages, the sender's preview and the invite email, so what is
    previewed is what is shown. A text over the Markdown size guard (the message limit is far
    below it, so only a damaged row) is shown escaped, with its line breaks, instead of failing
    the page."""
    text = str(text or '')
    try:
        return render(text, profile='extended')
    except ValueError:
        logger.warning('Message of %d characters shown unrendered', len(text))
        return format_html('<p>{}</p>', linebreaksbr(text, autoescape=True))
