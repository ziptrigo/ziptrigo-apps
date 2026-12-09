"""One line of Markdown (`render_inline`, `inline_plain_text` and their filters, issue #402)."""

import re
import string
from html import unescape

import pytest
from django.template import Context, Template
from django.utils.html import escape
from django.utils.safestring import SafeString

from apps.core.markdown import MAX_MARKDOWN_CHARS, inline, inline_plain_text, render_inline
from apps.core.markdown.parser import get_inline_parser
from apps.core.templatetags.core_markdown import (
    markdown_inline,
    markdown_inline_links,
    markdown_inline_text,
)

EXTERNAL = 'target="_blank" rel="noopener noreferrer nofollow ugc"'


def tags(html: str) -> set[str]:
    return set(re.findall(r'<\s*/?\s*([a-zA-Z0-9]+)', html))


@pytest.mark.parametrize(
    ('source', 'html', 'plain'),
    [
        ('Set up `ntfy` today', 'Set up <code>ntfy</code> today', 'Set up ntfy today'),
        ('**Pay** the rent', '<strong>Pay</strong> the rent', 'Pay the rent'),
        ('*Call* _Bob_', '<em>Call</em> <em>Bob</em>', 'Call Bob'),
        ('***both***', '<em><strong>both</strong></em>', 'both'),
        ('`**not bold**`', '<code>**not bold**</code>', '**not bold**'),
        (r'\*literal\*', '*literal*', '*literal*'),
        ('Fish &amp; chips', 'Fish &amp; chips', 'Fish & chips'),
    ],
)
def test_inline_syntax(source, html, plain):
    assert render_inline(source) == html
    assert render_inline(source, links=True) == html
    assert inline_plain_text(source) == plain


@pytest.mark.parametrize(
    'source',
    [
        '1. Buy milk',
        '12) Buy milk',
        '# ideas',
        '## ideas #',
        '- call Bob',
        '+ call Bob',
        '* call Bob',
        '> quoted',
        '---',
        '***',
        '___',
        '===',
        '```',
        '~~~',
        '| a | b |',
        '[ ] call Bob',
        '[x] call Bob',
        '[ref]: /somewhere',
        '~~not struck~~',
        '#1234 follow up',
        '2 * 3 * 4',
        'snake_case_name and manage.py',
    ],
)
def test_block_syntax_and_look_alikes_show_as_typed(source):
    assert render_inline(source) == escape(source)
    assert render_inline(source, links=True) == escape(source)
    assert inline_plain_text(source) == source


def test_block_syntax_around_inline_syntax():
    assert render_inline('# a **bold** idea') == '# a <strong>bold</strong> idea'
    assert render_inline('1. run `make`') == '1. run <code>make</code>'
    assert inline_plain_text('- run `make`') == '- run make'


@pytest.mark.parametrize('breaks', ['\n', '\r\n', '\r', '\n\n'])
def test_stays_on_one_line(breaks):
    assert render_inline(f'one{breaks}two') == 'one two'
    assert inline_plain_text(f'one{breaks}two') == 'one two'


@pytest.mark.parametrize(
    'source',
    [
        '<script>alert(1)</script>',
        '<img src=x onerror=alert(1)>',
        '<a href="https://example.com" onclick="alert(1)">x</a>',
        '**<iframe src=//example.com>**',
        '`<script>alert(1)</script>`',
        '"><svg onload=alert(1)>',
        '<div x-data x-init="alert(1)">*hi*</div>',
        '[x](https://example.com/"onmouseover="alert(1))',
        '![<script>alert(1)</script>](https://example.com/a.png)',
    ],
)
@pytest.mark.parametrize('links', [False, True])
def test_raw_html_is_escaped(source, links):
    html = render_inline(source, links=links)
    assert tags(html) <= {'strong', 'em', 'code', 'a'}
    # No attribute but the ones a link may have: a quote in the text is escaped, so it cannot
    # open one.
    for attributes in re.findall(r'<[a-z]+((?:\s[^<>]*)?)>', html):
        assert set(re.findall(r'\s([a-z-]+)="', attributes)) <= {'href', 'target', 'rel'}


@pytest.mark.parametrize(
    'source',
    [
        '[click](javascript:alert(1))',
        '[click](JavaScript:alert(1))',
        '[click](&#106;avascript:alert(1))',
        '[click](data:text/html;base64,PHNjcmlwdD4=)',
        '[click](vbscript:x)',
        '[click](//evil.example)',
        '![click](javascript:alert(1))',
    ],
)
@pytest.mark.parametrize('links', [False, True])
def test_unsafe_destinations_are_only_text(source, links):
    assert render_inline(source, links=links) == 'click'
    assert inline_plain_text(source) == 'click'


def test_unsafe_autolink_is_only_text():
    assert render_inline('<javascript:alert(1)>', links=True) == 'javascript:alert(1)'


@pytest.mark.parametrize(
    ('source', 'text'),
    [
        ('Read [the docs](https://example.com/a)', 'Read the docs'),
        ('Read https://example.com/a?b=1&c=2', 'Read https://example.com/a?b=1&c=2'),
        ('Read HTTPS://EXAMPLE.COM', 'Read HTTPS://EXAMPLE.COM'),
        ('Read www.example.com', 'Read www.example.com'),
        ('Read <https://example.com>', 'Read https://example.com'),
        ('Write to someone@example.com', 'Write to someone@example.com'),
        ('See [the task](/todo/1000/)', 'See the task'),
        ('See ![a chart](https://example.com/a.png)', 'See a chart'),
    ],
)
def test_without_links_a_link_is_its_text(source, text):
    assert render_inline(source) == escape(text)
    assert inline_plain_text(source) == text


def test_with_links_they_are_anchors_like_a_documents():
    assert render_inline('[the **docs**](https://example.com/a)', links=True) == (
        f'<a href="https://example.com/a" {EXTERNAL}>the <strong>docs</strong></a>'
    )
    assert render_inline('www.example.com', links=True) == (
        f'<a href="http://www.example.com" {EXTERNAL}>www.example.com</a>'
    )
    assert render_inline('[task](/todo/1000/)', links=True) == '<a href="/todo/1000/">task</a>'
    assert render_inline('a@example.com', links=True) == (
        '<a href="mailto:a@example.com" rel="nofollow ugc">a@example.com</a>'
    )


def test_a_link_to_this_site_opens_in_place(settings):
    settings.BASE_URL = 'https://app.example.test'
    assert render_inline('https://app.example.test/todo/', links=True) == (
        '<a href="https://app.example.test/todo/">https://app.example.test/todo/</a>'
    )
    # With anchors nothing is remembered, so the setting is read every time.
    settings.BASE_URL = 'https://elsewhere.example.test'
    assert EXTERNAL in render_inline('https://app.example.test/todo/', links=True)


@pytest.mark.parametrize(
    'source',
    ['[](https://example.com)', '[ ](https://example.com)', '![](https://example.com/a.png)'],
)
def test_a_text_that_would_show_nothing_shows_as_typed(source):
    assert render_inline(source) == escape(source)
    assert render_inline(source, links=True) == escape(source)
    assert inline_plain_text(source) == source


def test_the_result_is_safe_and_plain_text_is_not():
    assert isinstance(render_inline('<b> & `x`'), SafeString)
    assert isinstance(render_inline('<b>'), SafeString)
    assert not isinstance(inline_plain_text('`<b>`'), SafeString)
    assert not isinstance(inline_plain_text('<b>'), SafeString)


def test_a_text_without_markup_is_only_escaped(monkeypatch):
    def parsed(*args):
        raise AssertionError('the parser was asked')

    monkeypatch.setattr(inline, 'get_inline_parser', parsed)
    source = 'Pay the rent: 1/2 of "May" (#1234), it\'s due!'
    assert render_inline(source) == escape(source)
    assert inline_plain_text(source) == source


def _probes():
    """Texts a Markdown rule might act on: every visible ASCII character in the places rules look
    for one (alone, around a word, doubled, tripled), and what a few options would rewrite."""
    for char in string.ascii_letters + string.digits + string.punctuation:
        yield from (
            f'a{char}b',
            f'a {char} b',
            f'{char}word{char}',
            f'a {char}{char}word{char}{char} b',
            f'{char}{char}{char}',
        )
    yield from (
        'see example.com now',  # linkify's `fuzzy_link`
        'manage.py and README.md',
        '(c) (r) (tm) +- ... -- --- "double" \'single\'',  # the typographer
        ':smile: ~~struck~~ ==marked== ++inserted++ H~2~O x^2^ $x$',  # plugins
        'localhost:8000 192.168.0.1 +1 555 123 4567 #1234',
    )


def test_the_fast_path_agrees_with_the_parser():
    """A text `_MAY_BE_MARKUP` does not match is never parsed, so the parser itself must have
    nothing to do with it. A rule added to the parser with a new trigger fails here."""
    parser = get_inline_parser()
    skipped = [text for text in _probes() if not inline._MAY_BE_MARKUP.search(text)]
    assert {'a ~~word~~ b', 'see example.com now', 'a ""word"" b'} <= set(skipped)

    # The parser's own output, not `render_inline`'s (which would take the shortcut).
    changed = {text: out for text in skipped if unescape(out := parser.renderInline(text)) != text}

    assert not changed, f'Add what triggers these to `inline._MAY_BE_MARKUP`: {changed}'


@pytest.mark.parametrize(
    'source',
    [
        'https://app.example.test/todo/',
        '[here](https://app.example.test/todo/)',
        '![there](https://app.example.test/a.png)',
        '[bad](javascript:x) and a@example.com',
    ],
)
def test_without_links_the_html_does_not_depend_on_the_site_address(settings, source):
    """What lets that form be cached."""
    settings.BASE_URL = 'https://app.example.test'
    here = inline._html(source, links=False)
    settings.BASE_URL = 'https://elsewhere.example.test'
    assert inline._html(source, links=False) == here


def test_a_repeated_text_is_parsed_once(monkeypatch):
    source = 'a text only this test renders: `cached`'
    first = render_inline(source), inline_plain_text(source)

    def parsed(*args):
        raise AssertionError('the parser was asked again')

    monkeypatch.setattr(inline, 'get_inline_parser', parsed)
    assert (render_inline(source), inline_plain_text(source)) == first


def test_document_rendering_is_not_changed_by_it():
    from apps.core.markdown import render

    render_inline('`x`')
    assert render('- [ ] a\nb') == (
        '<ul>\n<li class="task-list-item"><input class="task-list-item-checkbox" type="checkbox" '
        'disabled="" data-index="0"> a<br>\nb</li>\n</ul>\n'
    )


@pytest.mark.parametrize('call', [render_inline, inline_plain_text])
def test_too_long_is_refused(call):
    with pytest.raises(ValueError, match='Document too long'):
        call('a' * (MAX_MARKDOWN_CHARS + 1))


def test_a_long_text_is_rendered_but_not_remembered():
    source = '**a** ' + 'b' * 2_000
    assert render_inline(source).startswith('<strong>a</strong> bbb')
    assert inline_plain_text(source).startswith('a bbb')


def test_filters_never_raise():
    source = '<' + 'a' * MAX_MARKDOWN_CHARS
    assert markdown_inline(source) == escape(source)
    assert markdown_inline_links(source) == escape(source)
    assert markdown_inline_text(source) == source
    assert markdown_inline(None) == markdown_inline_links(None) == markdown_inline_text(None) == ''


@pytest.mark.parametrize('filter_', [markdown_inline, markdown_inline_links, markdown_inline_text])
def test_a_filter_that_gives_up_says_so_without_the_text(filter_, caplog):
    filter_('<' + 'z' * MAX_MARKDOWN_CHARS)

    [record] = caplog.records
    assert record.levelname == 'WARNING'
    assert str(MAX_MARKDOWN_CHARS + 1) in record.getMessage()
    assert 'zzz' not in record.getMessage()


def test_filters_in_a_template():
    template = Template(
        '{% load core_markdown %}<a title="{{ t|markdown_inline_text }}">{{ t|markdown_inline }}</a>'
        '<h1>{{ t|markdown_inline_links }}</h1>'
    )
    html = template.render(Context({'t': '`"<x>"` at www.example.com'}))
    assert html == (
        '<a title="&quot;&lt;x&gt;&quot; at www.example.com">'
        '<code>"&lt;x&gt;"</code> at www.example.com</a>'
        f'<h1><code>"&lt;x&gt;"</code> at <a href="http://www.example.com" {EXTERNAL}>'
        'www.example.com</a></h1>'
    )
