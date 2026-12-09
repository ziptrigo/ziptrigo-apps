"""The one Markdown parser behind rendering, plain text and checklist editing.

CommonMark with the `tasklists` plugin, bare-URL linkify (only `http://`, `https://`, `www.` and
e-mail addresses: scheme-less `manage.py` or `README.md` stay text) and `breaks`, without
strikethrough or raw HTML (`html=False`: HTML in the source is escaped, never rendered). The
`basic` profile has no tables; `extended` adds them (and Pygments colouring, in the renderer).
Sharing it is what keeps `render`, `to_plain_text` and `toggle_checklist_item` agreeing on what the
text means.

`get_inline_parser` is its sibling for one line of text such as a title (`inline.py`): the same
links and escaping, and only the inline syntax.
"""

import threading
from collections.abc import Callable

from linkify_it import LinkifyIt
from linkify_it.main import Match
from markdown_it import MarkdownIt
from mdit_py_plugins.tasklists import tasklists_plugin

from .references import install_references
from .renderer import install_extended_renderer, install_renderer
from .tasklist import install_bare_checkboxes, install_checkbox_numbering

#: The prefix of a `www.` link, which linkify-it only knows as one kind of its "fuzzy" links.
_WWW = 'www.'


class _WwwNormalizer:
    """linkify-it wants a bound method to normalise a custom schema's match."""

    def normalize(self, match: Match) -> None:
        match.url = f'http://{match.url}'


def _configure_linkify(linkify: LinkifyIt) -> None:
    """Link only what names its scheme or starts with `www.`.

    linkify-it's `fuzzy_link` also links any `name.tld` with a known top-level domain, which turns
    developer file names into links (`manage.py` is Paraguay's, `README.md` Moldova's, and `.sh`,
    `.rs`, `.io` are all countries). It cannot tell those from `www.`-less hosts, and `www.` is not
    a separate option, so `fuzzy_link` goes off and `www.` is added back as a schema of its own:
    after `www.` at least one more label and a top-level one, as for any host.

    What can become a link is also listed in `inline._MAY_BE_MARKUP`: keep the two in step.
    """
    linkify.set({'fuzzy_link': False})
    pattern = (
        '^(?:(?:'
        + linkify.re['src_domain']
        + r')\.)+'
        + linkify.re['src_domain_root']
        + linkify.re['src_port']
        + linkify.re['src_host_terminator']
        + linkify.re['src_path']
    )
    linkify.add(_WWW, {'validate': pattern, 'normalize': _WwwNormalizer().normalize})


class _Parser(MarkdownIt):
    def validateLink(self, url: str) -> bool:
        # markdown-it refuses `javascript:`, `data:` ... as link destinations, which leaves
        # `[text](javascript:x)` as literal source. Accept everything here instead and let the
        # renderer decide (`links.classify_href`): such a link renders as its text, no anchor.
        return True


#: The profiles a document can be read with. `basic` is the original subset (To-do's descriptions
#: and comments); `extended` adds tables and syntax colouring of fenced code (Notes).
BASIC = 'basic'
EXTENDED = 'extended'
PROFILES = (BASIC, EXTENDED)


def check_profile(profile: str) -> str:
    if profile not in PROFILES:
        raise ValueError(f'Unknown Markdown profile {profile!r}')
    return profile


def _base_parser(*, breaks: bool) -> MarkdownIt:
    """CommonMark with no raw HTML, our link handling and the renderer rules.

    `inline.py` skips the parser for a text with none of the characters in its `_MAY_BE_MARKUP`:
    a rule or option enabled here (or in `_configure_linkify`) that acts on anything else has to
    be added to that pattern too.
    """
    md = _Parser(
        'commonmark', {'html': False, 'linkify': True, 'typographer': False, 'breaks': breaks}
    )
    # The commonmark preset leaves the `linkify` rules off even with the option set.
    md.enable('linkify')
    # `linkify-it-py` is installed (a declared dependency), so `md.linkify` is set.
    assert md.linkify is not None
    _configure_linkify(md.linkify)
    return md


def build_parser(profile: str = BASIC) -> MarkdownIt:
    check_profile(profile)
    md = _base_parser(breaks=True)
    # Boxes render disabled: toggling goes through the caller's own endpoint.
    md.use(tasklists_plugin, enabled=False, label=False)
    install_bare_checkboxes(md)
    install_references(md)
    install_checkbox_numbering(md)
    install_renderer(md)
    if profile == EXTENDED:
        # GFM tables (the commonmark preset leaves the rule off); strikethrough stays off.
        md.enable('table')
        install_extended_renderer(md)
    return md


def build_inline_parser() -> MarkdownIt:
    """The parser for one line, used with `parseInline`: no block rule ever runs, and nothing that
    only makes sense in a document (checklists, task references, a newline as `<br>`) is added."""
    md = _base_parser(breaks=False)
    install_renderer(md)
    return md


_local = threading.local()


def _thread_parser(key: str, build: Callable[[], MarkdownIt]) -> MarkdownIt:
    """This thread's parser called `key`. `linkify-it-py` keeps match state on the instance, so
    parsers are not shared between threads."""
    parsers = getattr(_local, 'parsers', None)
    if parsers is None:
        parsers = _local.parsers = {}
    md = parsers.get(key)
    if md is None:
        md = parsers[key] = build()
    return md


def get_parser(profile: str = BASIC) -> MarkdownIt:
    """This thread's parser for `profile`; each thread has one per profile."""
    return _thread_parser(profile, lambda: build_parser(profile))


def get_inline_parser() -> MarkdownIt:
    """This thread's one-line parser."""
    return _thread_parser('inline', build_inline_parser)
