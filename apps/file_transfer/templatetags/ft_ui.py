"""Template helpers of the file transfer pages (issue #306)."""

import logging
import math
import re
from html import unescape
from urllib.parse import urlsplit

from django import template
from django.template.defaultfilters import linebreaksbr
from django.utils.html import format_html
from django.utils.safestring import SafeString, mark_safe

from apps.core.markdown import render

from ..models import Transfer, UploadAudience
from ..services import album_choices
from ..services.limits import MAX_MESSAGE_LENGTH, TITLE_MAX_LENGTH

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


@register.filter
def album_summary(transfer: Transfer) -> album_choices.AlbumSummary | None:
    """What a sent photo album holds (issue #491); `None` for any other transfer."""
    return album_choices.summary(transfer)


@register.simple_tag
def message_max_length() -> int:
    """The most characters a message holds, for the `maxlength` of a hand-built message box."""
    return MAX_MESSAGE_LENGTH


@register.simple_tag
def title_max_length() -> int:
    """The most characters a title holds, for the `maxlength` of a hand-built title box."""
    return TITLE_MAX_LENGTH


@register.simple_tag
def audience_choices() -> list[tuple[str, str]]:
    """The "Who can upload" choices of a file request, as `(value, label)` pairs."""
    return list(UploadAudience.choices)


HEADING_SHIFT = 2

_HEADING_TAG = re.compile(r'<(/?)h([1-6])>')
# What core's sanitised output looks like for a link: `href` first, then at most `target` and
# `rel` with fixed values, an inline-only body (no nested anchor: markdown-it has none).
_ANCHOR = re.compile(
    r'<a href="(?P<href>[^"]*)"(?P<attrs>(?: (?:target|rel)="[^"]*")*)>(?P<body>.*?)</a>', re.DOTALL
)
_TAG = re.compile(r'<[^>]*>')


def _demote_headings(html: str) -> str:
    """h1..h6 become h3..h6 (never past h6): the page's own `<h1>` stays the only one."""
    return _HEADING_TAG.sub(lambda m: f'<{m[1]}h{min(int(m[2]) + HEADING_SHIFT, 6)}>', html)


def _bare(value: str) -> str:
    value = value.strip().lower()
    for scheme in ('https://', 'http://'):
        if value.startswith(scheme):
            value = value[len(scheme) :]
    return value.rstrip('/')


def _link_destination(href: str, attrs: str, text: str) -> str:
    """What to show next to a link to another site: the host of an `http(s)` link (the ones core
    opens in a new tab), the address of a `mailto:` one; empty for a link that already shows it
    (a bare URL, a text equal to the host) or one on this site."""
    href = unescape(href)
    lowered = href.lower()
    if lowered.startswith('mailto:'):
        address = href[len('mailto:') :].split('?', 1)[0]
        return '' if not address or text.strip().lower() == address.lower() else address
    if 'target="_blank"' not in attrs or not lowered.startswith(('http://', 'https://')):
        return ''
    host = urlsplit(href).netloc.rsplit('@', 1)[-1]
    if not host or _bare(text) in (_bare(href), host.lower()):
        return ''
    return host


def _show_link_hosts(html: str) -> str:
    """Put the destination of every link to another site after its text (accepted risk of
    issue #356: a sender can still word a link misleadingly, the host next to it is what shows
    where it goes). A post-process of core's already sanitised HTML; the value is escaped."""

    def add(match: re.Match[str]) -> str:
        text = unescape(_TAG.sub('', match['body']))
        destination = _link_destination(match['href'], match['attrs'], text)
        if not destination:
            return match[0]
        return match[0] + format_html(' <span class="ft-link-host">({})</span>', destination)

    return _ANCHOR.sub(add, html)


@register.filter
def render_message(text: str) -> SafeString:
    """A transfer's or request's message (issue #356) as sanitised HTML: Markdown in the
    `extended` profile (tables, coloured code), no task references. The one place the message is
    rendered, for the recipient's pages and the sender's preview, so what is previewed is what is
    shown. Headings are demoted two levels (`#` is an `h3`) so they never repeat the page's `h1`,
    and every link to another site is followed by where it goes (`<span class="ft-link-host">`).
    A text over the Markdown size guard (the message limit is far below it, so only a damaged
    row) is shown escaped, with its line breaks, instead of failing the page."""
    text = str(text or '')
    try:
        html = render(text, profile='extended')
    except ValueError:
        logger.warning('Message of %d characters shown unrendered', len(text))
        return format_html('<p>{}</p>', linebreaksbr(text, autoescape=True))
    return mark_safe(_show_link_hosts(_demote_headings(str(html))))
