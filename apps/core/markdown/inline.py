"""One line of Markdown, such as a title: `render_inline` and `inline_plain_text`.

Only *inline* syntax means anything here: emphasis, code spans, links, bare URLs, entities and
backslash escapes. Block syntax is never read, so a title like `1. Buy milk`, `# ideas`, `- x`,
`> y`, `---` or `[ ] call` shows exactly as typed instead of becoming a list, a heading, a quote, a
rule or a checkbox. As in a document, raw HTML is escaped, an image is a link with its alt text and
a destination that is not safe to link (`javascript:` ...) is only its text. Task references
(`#1234`) are not read: they stay text.

A title is often inside a link already (a list row), and links cannot nest, so `render_inline`
writes a link's text only unless the caller says anchors are fine (`links=True`).

Lists render many titles, so a text with nothing the parser could act on is only escaped, and the
rest is remembered.
"""

import functools
import re

import nh3
from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe
from markdown_it.token import Token

from .inline_text import inline_text
from .limits import check_length
from .parser import get_inline_parser
from .render import ALLOWED_URL_SCHEMES

INLINE_TAGS = frozenset({'strong', 'em', 'code'})
INLINE_LINK_ATTRIBUTES = {'a': {'href', 'target', 'rel'}}

#: What the inline parser could act on: emphasis, code, links and images, `<autolinks>`, entities,
#: escapes, line breaks, and what linkify turns into a link (`scheme://`, `www.`, e-mail
#: addresses). A text without any of these means exactly itself.
#:
#: This restates the grammar of `parser._base_parser`: a rule or option added there that is
#: triggered by anything else (`~` for strikethrough, the typographer, linkify's `fuzzy_link`)
#: has to be added here too, or titles skip it. `test_the_fast_path_agrees_with_the_parser` fails
#: until it is.
_MAY_BE_MARKUP = re.compile(r'[*_`\[<&\\@\r\n]|//|www\.|mailto:', re.IGNORECASE)
_LINE_BREAKS = re.compile(r'[\r\n]+')

#: Only short texts are remembered, so the cache cannot grow large.
_CACHE_MAX_CHARS = 1_000
_CACHE_SIZE = 2_048


def _parse(markdown: str, env: dict) -> list[Token]:
    return get_inline_parser().parseInline(_LINE_BREAKS.sub(' ', markdown), env)


def _text_of(tokens: list[Token]) -> str:
    return ''.join(inline_text(token.children or []) for token in tokens).strip()


def _html(markdown: str, links: bool) -> str:
    env: dict = {}
    tokens = _parse(markdown, env)
    if not _text_of(tokens):
        # `[](https://example.com)` would show nothing at all: show what was typed.
        return str(escape(markdown))
    md = get_inline_parser()
    return nh3.clean(
        md.renderer.render(tokens, md.options, env),
        # A tag that is not allowed is dropped and its text kept: no `a`, no anchors.
        tags=set(INLINE_TAGS | {'a'} if links else INLINE_TAGS),
        attributes=INLINE_LINK_ATTRIBUTES if links else {},
        url_schemes=ALLOWED_URL_SCHEMES,
        link_rel=None,
    )


def _plain(markdown: str) -> str:
    return _text_of(_parse(markdown, {})) or markdown


# With anchors the HTML also depends on `settings.BASE_URL` (which links are this site's), so only
# the form without them is remembered. That form still goes through `links.classify_href`, which
# reads `BASE_URL`, but its answer only decides whether there is an anchor and with which
# attributes, and `nh3` drops every anchor and keeps its text. A change that makes the *text* of a
# link depend on a setting would leave this cache stale.
_cached_html_without_links = functools.lru_cache(maxsize=_CACHE_SIZE)(
    functools.partial(_html, links=False)
)
_cached_plain = functools.lru_cache(maxsize=_CACHE_SIZE)(_plain)


def render_inline(markdown: str, *, links: bool = False) -> SafeString:
    """The HTML for one line of `markdown`, safe to put in a page, with no block element around it.

    The only tags are `strong`, `em`, `code` and, with `links=True`, `a`. Leave `links` off
    wherever the result goes inside a link or a button: a link then shows as its text. Raises
    `ValueError('Document too long')` over `MAX_MARKDOWN_CHARS` characters.
    """
    check_length(markdown)
    if not _MAY_BE_MARKUP.search(markdown):
        return escape(markdown)
    if not links and len(markdown) <= _CACHE_MAX_CHARS:
        html = _cached_html_without_links(markdown)
    else:
        html = _html(markdown, links)
    # Safe: either escaped, or through `nh3.clean` with the allow-list above.
    return mark_safe(html)


def inline_plain_text(markdown: str) -> str:
    """One line of `markdown` without its marks, for where only text can go (a tab title, an
    `aria-label`, a tooltip): ``Set up `ntfy` `` is `Set up ntfy`. Block syntax is kept, as
    `render_inline` keeps it (unlike `to_plain_text`, which reads a whole document). The result is
    **not** escaped. A text that would come out empty is returned as typed. Raises
    `ValueError('Document too long')` like `render_inline`.
    """
    check_length(markdown)
    if not _MAY_BE_MARKUP.search(markdown):
        return markdown
    if len(markdown) <= _CACHE_MAX_CHARS:
        return _cached_plain(markdown)
    return _plain(markdown)
