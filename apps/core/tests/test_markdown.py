"""`apps.core.markdown`: rendering, search text and checklist editing (issue #176)."""

import re
import threading
import time
from pathlib import Path

import pytest
from django.contrib.staticfiles import finders
from django.template import Context, Template
from django.utils.safestring import SafeString

from apps.core.markdown import (
    MAX_MARKDOWN_CHARS,
    count_checklist_items,
    extract_references,
    normalize_for_search,
    render,
    search_text,
    task_number_from_href,
    to_plain_text,
    toggle_checklist_item,
)
from apps.core.markdown.links import LinkKind, classify_href
from apps.core.templatetags.core_markdown import markdown_filter

EXTERNAL = 'target="_blank" rel="noopener noreferrer nofollow ugc"'
#: What the TODO app passes: the site-relative path of a task page.
TASK_PATH = re.compile(r'^/todo/(?P<number>[0-9]{1,9})/?$')


def resolver(known: dict[int, str]):
    """A resolver that records its calls and knows `known`."""
    calls: list[list[int]] = []

    def resolve(numbers: list[int]) -> dict[int, str]:
        calls.append(list(numbers))
        return {n: known[n] for n in numbers if n in known}

    resolve.calls = calls  # ty: ignore[missing-attribute]
    return resolve


# --- Supported syntax ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('source', 'html'),
    [
        ('plain text', '<p>plain text</p>'),
        ('*italic* and _italic_', '<p><em>italic</em> and <em>italic</em></p>'),
        ('**bold** and __bold__', '<p><strong>bold</strong> and <strong>bold</strong></p>'),
        ('some `code` here', '<p>some <code>code</code> here</p>'),
        ('> quoted', '<blockquote>\n<p>quoted</p>\n</blockquote>'),
        ('---', '<hr>'),
        ('    indented code', '<pre><code>indented code\n</code></pre>'),
        ('- a\n- b', '<ul>\n<li>a</li>\n<li>b</li>\n</ul>'),
        ('1. a\n2. b', '<ol>\n<li>a</li>\n<li>b</li>\n</ol>'),
        ('3. a\n4. b', '<ol start="3">\n<li>a</li>\n<li>b</li>\n</ol>'),
    ],
)
def test_block_and_inline_syntax(source, html):
    assert render(source).strip() == html


@pytest.mark.parametrize('level', range(1, 7))
def test_headings_have_no_id(level):
    assert render(f'{"#" * level} Title').strip() == f'<h{level}>Title</h{level}>'


def test_seven_hashes_is_not_a_heading():
    assert '<h' not in render('####### Title')


def test_nested_lists():
    html = render('- a\n  - b\n    1. c\n- d')
    assert html.count('<ul>') == 2
    assert '<ol>' in html
    assert '<li>c</li>' in html


def test_single_newline_is_a_line_break():
    assert render('one\ntwo').strip() == '<p>one<br>\ntwo</p>'


def test_blockquote_can_hold_other_blocks():
    html = render('> # Title\n> - item')
    assert '<blockquote>' in html and '<h1>Title</h1>' in html and '<li>item</li>' in html


def test_returns_safe_string_and_empty_input():
    assert isinstance(render('x'), SafeString)
    assert render('') == ''


# --- Fenced code --------------------------------------------------------------------------------


def test_fence_with_language_class():
    assert render('```python\nx = 1 < 2\n```').strip() == (
        '<pre><code class="language-python">x = 1 &lt; 2\n</code></pre>'
    )


def test_fence_language_is_lower_cased_and_filtered():
    assert 'class="language-c++"' in render('```C++\nx\n```')
    assert 'class="language-c"' in render('```c#\nx\n```')
    assert 'class="language-ab"' in render('```a"><b\nx\n```')


def test_fence_language_is_cut_to_twenty_characters():
    assert f'class="language-{"a" * 20}"' in render(f'```{"a" * 40}\nx\n```')


def test_fence_without_usable_language_has_no_class():
    for fence in ('```\nx\n```', '```!!!\nx\n```', '```  \nx\n```'):
        assert render(fence).strip() == '<pre><code>x\n</code></pre>'


def test_fence_uses_the_first_word_of_the_info_string():
    assert 'class="language-js"' in render('```js title="x"\nx\n```')


def test_code_is_not_interpreted():
    html = render('```\n**no** #1234 <b>\n```', reference_resolver=resolver({1234: '/todo/1234/'}))
    assert '**no** #1234 &lt;b&gt;' in html
    assert 'task-ref' not in html


# --- Unsupported syntax stays literal -----------------------------------------------------------


def test_raw_html_is_escaped():
    html = render('<script>alert(1)</script> <b onclick="x">hi</b>')
    assert '<script' not in html and '<b ' not in html
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in html


def test_html_block_is_escaped():
    html = render('<div>\nhello\n</div>')
    assert '<div' not in html
    assert '&lt;div&gt;' in html


def test_tables_strikethrough_and_footnotes_are_literal():
    html = render('| a | b |\n|---|---|\n| 1 | 2 |')
    assert '<table' not in html and '| a | b |' in html
    assert '<s>' not in render('~~gone~~') and '~~gone~~' in render('~~gone~~')
    assert render('text[^1]').strip() == '<p>text[^1]</p>'
    assert 'footnote' not in render('text[^1]\n\n[^1]: note')


def test_attribute_injection_is_neutralised():
    html = render('[x](https://a.com/"onmouseover="alert(1))')
    assert '" onmouseover=' not in html
    assert re.findall(r'\s(on\w+)=', html) == []


# --- Links --------------------------------------------------------------------------------------


def test_external_links_open_in_a_new_tab():
    assert render('[site](https://example.com/a?b=1)').strip() == (
        f'<p><a href="https://example.com/a?b=1" {EXTERNAL}>site</a></p>'
    )
    assert f'<a href="http://example.com" {EXTERNAL}>x</a>' in render('[x](http://example.com)')


def test_site_relative_links_have_no_target_or_rel():
    assert render('[page](/account/)').strip() == '<p><a href="/account/">page</a></p>'


def test_mailto_links_have_rel_only():
    assert render('[mail](mailto:a@example.com)').strip() == (
        '<p><a href="mailto:a@example.com" rel="nofollow ugc">mail</a></p>'
    )


def test_bare_urls_become_links():
    html = render('see https://example.com/x and www.example.org')
    assert f'<a href="https://example.com/x" {EXTERNAL}>https://example.com/x</a>' in html
    assert f'<a href="http://www.example.org" {EXTERNAL}>www.example.org</a>' in html


@pytest.mark.parametrize(
    ('source', 'href', 'text'),
    [
        ('http://example.com', 'http://example.com', 'http://example.com'),
        ('(www.example.org/a_(b)?x=1).', 'http://www.example.org/a_(b)?x=1', None),
        ('WWW.Example.ORG:8080/x', 'http://WWW.Example.ORG:8080/x', 'WWW.Example.ORG:8080/x'),
        ('http://manage.py', 'http://manage.py', 'http://manage.py'),
    ],
)
def test_bare_urls_with_a_scheme_or_www_still_link(source, href, text):
    html = render(source)
    assert f'<a href="{href}" {EXTERNAL}>' in html
    if text:
        assert f'>{text}</a>' in html


@pytest.mark.parametrize(
    'source',
    [
        'edit manage.py and settings.py',
        'read README.md or run deploy.sh',
        'see example.com and foo.io/bar',
        'wwwexample.org and xwww.example.org',
        'www.localhost and www.com',
    ],
)
def test_scheme_less_names_stay_text(source):
    html = render(source)
    assert '<a' not in html
    assert html.strip() == f'<p>{source}</p>'


def test_email_addresses_still_link():
    assert '<a href="mailto:a@example.com" rel="nofollow ugc">a@example.com</a>' in render(
        'write a@example.com'
    )


@pytest.mark.parametrize(
    'href',
    [
        'javascript:alert(1)',
        'JaVaScRiPt:alert(1)',
        'data:text/html;base64,PHNjcmlwdD4=',
        'vbscript:msgbox(1)',
        '//evil.example.com/x',
        'file:///etc/passwd',
        'ftp://example.com/x',
        'relative/path',
        '#fragment',
    ],
)
def test_other_destinations_render_the_text_without_an_anchor(href):
    html = render(f'[click me]({href}) end')
    assert '<a' not in html
    assert 'href' not in html
    assert html.strip() == '<p>click me end</p>'


def test_backslash_is_not_a_site_relative_destination():
    # markdown-it percent-encodes it, so the browser never reads `/\\host` as `//host`; the
    # classifier refuses the raw form too.
    assert 'href="/%5Cevil.example.com"' in render('[x](/\\evil.example.com)')
    assert classify_href('/\\evil.example.com') is None
    assert classify_href('//evil.example.com') is None
    assert classify_href('/ok') is LinkKind.RELATIVE


def test_unsafe_autolink_is_text():
    html = render('<javascript:alert(1)> <https://example.com>')
    assert 'href="javascript' not in html
    assert f'<a href="https://example.com" {EXTERNAL}>' in html


# --- Images -------------------------------------------------------------------------------------


def test_image_is_a_link_with_its_alt_text():
    assert render('![a cat](https://img.example.com/cat.png)').strip() == (
        f'<p><a href="https://img.example.com/cat.png" {EXTERNAL}>a cat</a></p>'
    )
    assert '<img' not in render('![a cat](https://img.example.com/cat.png)')


def test_image_without_alt_uses_the_url():
    html = render('![](https://img.example.com/cat.png)')
    assert f'{EXTERNAL}>https://img.example.com/cat.png</a>' in html


def test_image_with_an_unsafe_source_is_text_only():
    html = render('![pic](data:image/png;base64,AAAA) ![](javascript:x)')
    assert '<a' not in html and '<img' not in html
    assert 'pic' in html


def test_site_relative_image_is_a_plain_link():
    assert render('![logo](/static/logo.png)').strip() == (
        '<p><a href="/static/logo.png">logo</a></p>'
    )


def test_image_label_keeps_code_spans_and_references():
    html = render('![see #1234 and `x` **b**](https://a.example.com/i.png)')
    assert f'{EXTERNAL}>see #1234 and x b</a>' in html
    # The same text the plain-text export (and so search) has.
    assert to_plain_text('![see #1234 and `x` **b**](https://a.example.com/i.png)') == (
        'see #1234 and x b'
    )


def test_image_label_in_an_image_and_with_a_resolver():
    html = render(
        '![a ![inner `c`](https://b.example.com/i.png) #1234](https://a.example.com/i.png)',
        reference_resolver=resolver(TASKS),
    )
    assert 'a inner c #1234</a>' in html
    assert 'task-ref' not in html


def test_image_inside_a_link_does_not_nest_anchors():
    html = render('[![alt](https://img.example.com/a.png)](https://example.com)')
    assert html.count('<a ') == 1
    assert 'alt' in html


# --- Task references ----------------------------------------------------------------------------

TASKS = {1234: '/todo/1234/', 2000: '/todo/2000/'}


def test_reference_links_through_the_resolver():
    resolve = resolver(TASKS)
    html = render('Do #1234 first', reference_resolver=resolve)
    assert html.strip() == '<p>Do <a href="/todo/1234/" class="task-ref">#1234</a> first</p>'
    assert resolve.calls == [[1234]]


def test_resolver_is_called_once_with_deduplicated_numbers_in_order():
    resolve = resolver(TASKS)
    html = render(
        '#2000 then #1234, and again #2000 and `#3000` and [x](/todo/1234/)\n\n- #1234',
        reference_resolver=resolve,
        task_url_path=TASK_PATH,
    )
    assert resolve.calls == [[2000, 1234]]
    assert html.count('class="task-ref"') == 5


def test_resolver_is_not_called_without_references():
    resolve = resolver(TASKS)
    render('nothing to see, #12 and #999', reference_resolver=resolve)
    assert resolve.calls == []


@pytest.mark.parametrize('source', ['#999', '#1', '#12', '#0', '#99999999999', 'ticket#1234'])
def test_these_are_not_references(source):
    resolve = resolver({n: f'/todo/{n}/' for n in (1, 12, 999, 1234, 99999999999)})
    html = render(source, reference_resolver=resolve)
    assert 'task-ref' not in html
    assert resolve.calls == []


@pytest.mark.parametrize(
    'source',
    [
        '#1234',
        '(#1234)',
        '[#1234]',
        '{#1234}',
        '"#1234"',
        "'#1234'",
        'see,#1234',
        '#1234.',
        '#1234, ok',
        '#1234; ok',
        '#1234: ok',
        '#1234! #1234?',
        'a\n#1234',
        '- #1234',
        '# Heading #1234',
    ],
)
def test_these_are_references(source):
    html = render(source, reference_resolver=resolver(TASKS | {1234: '/todo/1234/'}))
    assert '<a href="/todo/1234/" class="task-ref">#1234</a>' in html


@pytest.mark.parametrize('source', ['#1234abc', '#1234x', '#1234-5', '#1234/', '+#1234'])
def test_neighbouring_characters_prevent_a_reference(source):
    html = render(source, reference_resolver=resolver(TASKS))
    assert 'task-ref' not in html


@pytest.mark.parametrize(
    ('source', 'html'),
    [
        ('**#1234**', '<strong>{ref}</strong>'),
        ('*#1234*', '<em>{ref}</em>'),
        ('_#1234_', '<em>{ref}</em>'),
        ('__#1234__', '<strong>{ref}</strong>'),
        ('see **#1234**.', 'see <strong>{ref}</strong>.'),
        ('**done:** #1234', '<strong>done:</strong> {ref}'),
        ('***#1234***', '<em><strong>{ref}</strong></em>'),
    ],
)
def test_reference_wrapped_in_emphasis(source, html):
    ref = '<a href="/todo/1234/" class="task-ref">#1234</a>'
    resolve = resolver(TASKS)
    rendered = render(source, reference_resolver=resolve)
    assert rendered.strip() == f'<p>{html.format(ref=ref)}</p>'
    assert resolve.calls == [[1234]]


def test_unbalanced_emphasis_marks_next_to_a_reference_stay_text():
    html = render('*#1234 and _#1234', reference_resolver=resolver(TASKS))
    assert html.count('class="task-ref"') == 2
    assert html.startswith('<p>*<a ') and ' and _<a ' in html


def test_reference_in_code_span_and_in_link_text_is_text():
    resolve = resolver(TASKS)
    html = render('`#1234` and [about #1234](https://example.com)', reference_resolver=resolve)
    assert 'task-ref' not in html
    assert '<code>#1234</code>' in html
    assert resolve.calls == []


def test_reference_nine_digits_long():
    html = render('#123456789', reference_resolver=resolver({123456789: '/todo/123456789/'}))
    assert 'class="task-ref">#123456789</a>' in html


def test_reference_the_resolver_omits_stays_text():
    resolve = resolver({1234: '/todo/1234/'})
    html = render('#1234 and #1235', reference_resolver=resolve)
    assert resolve.calls == [[1234, 1235]]
    assert html.strip() == '<p><a href="/todo/1234/" class="task-ref">#1234</a> and #1235</p>'


def test_references_are_text_without_a_resolver():
    html = render('#1234 and [x](/todo/1234/)')
    assert 'task-ref' not in html
    assert '#1234' in html
    assert '<a href="/todo/1234/">x</a>' in html


def test_resolver_answers_for_numbers_not_asked_are_ignored():
    def resolve(numbers):
        return {1234: '/todo/1234/', 4321: '/todo/4321/'}

    html = render('#1234', reference_resolver=resolve)
    assert '4321' not in html


def test_resolver_cannot_produce_an_unsafe_link():
    html = render(
        '#1234 #2000',
        reference_resolver=resolver({1234: 'javascript:alert(1)', 2000: '//evil.com'}),
    )
    assert '<a' not in html
    assert 'javascript' not in html


def test_site_relative_task_url_is_a_reference():
    resolve = resolver({1234: '/todo/1234/'})
    html = render(
        '[the task](/todo/1234/) and /todo/1234 [no slash](/todo/1234)',
        reference_resolver=resolve,
        task_url_path=TASK_PATH,
    )
    assert resolve.calls == [[1234]]
    assert html.count('<a href="/todo/1234/" class="task-ref">') == 2
    assert '>the task</a>' in html and '>no slash</a>' in html


def test_bare_task_url_keeps_its_text(settings):
    settings.BASE_URL = 'https://app.example.com'
    html = render(
        'https://app.example.com/todo/1234/',
        reference_resolver=resolver({1234: '/todo/1234/'}),
        task_url_path=TASK_PATH,
    )
    assert html.strip() == (
        '<p><a href="/todo/1234/" class="task-ref">https://app.example.com/todo/1234/</a></p>'
    )


def test_absolute_task_url_of_this_site_is_a_reference(settings):
    settings.BASE_URL = 'https://app.example.com'
    resolve = resolver({1234: '/todo/1234/'})
    html = render(
        '[go](https://app.example.com/todo/1234/)',
        reference_resolver=resolve,
        task_url_path=TASK_PATH,
    )
    assert resolve.calls == [[1234]]
    assert html.strip() == '<p><a href="/todo/1234/" class="task-ref">go</a></p>'


@pytest.mark.parametrize(
    'url',
    [
        'https://app.example.com/todo/1234/?x=1',
        'https://app.example.com/todo/1234/#c',
        'https://app.example.com/todo/1234/edit',
        'https://app.example.com/other/1234/',
    ],
)
def test_other_paths_on_this_site_are_ordinary_same_site_links(settings, url):
    settings.BASE_URL = 'https://app.example.com'
    resolve = resolver({1234: '/todo/1234/'})
    html = render(f'[go]({url})', reference_resolver=resolve, task_url_path=TASK_PATH)
    assert resolve.calls == []
    assert html.strip() == f'<p><a href="{url}">go</a></p>'


@pytest.mark.parametrize(
    'url',
    [
        'https://other.example.com/todo/1234/',
        'https://app.example.com.evil.com/todo/1234/',
        'https://app.example.com@evil.com/todo/1234/',
        'https://app.example.com:8443/todo/1234/',
    ],
)
def test_other_hosts_are_ordinary_external_links(settings, url):
    settings.BASE_URL = 'https://app.example.com'
    resolve = resolver({1234: '/todo/1234/'})
    html = render(f'[go]({url})', reference_resolver=resolve, task_url_path=TASK_PATH)
    assert resolve.calls == []
    assert 'task-ref' not in html
    assert f'<a href="{url}" {EXTERNAL}>go</a>' in html


def test_task_url_the_resolver_omits_stays_an_ordinary_link(settings):
    settings.BASE_URL = 'https://app.example.com'
    html = render(
        '[go](https://app.example.com/todo/1234/)',
        reference_resolver=resolver({}),
        task_url_path=TASK_PATH,
    )
    assert 'task-ref' not in html
    assert html.strip() == '<p><a href="https://app.example.com/todo/1234/">go</a></p>'


def test_task_url_without_a_resolver_is_an_ordinary_link(settings):
    settings.BASE_URL = 'https://app.example.com'
    html = render('[go](https://app.example.com/todo/1234/)', task_url_path=TASK_PATH)
    assert 'task-ref' not in html
    assert html.strip() == '<p><a href="https://app.example.com/todo/1234/">go</a></p>'


def test_without_a_task_url_path_urls_are_never_task_references(settings):
    settings.BASE_URL = 'https://app.example.com'
    resolve = resolver({1234: '/todo/1234/'})
    html = render(
        '[a](/todo/1234/) [b](https://app.example.com/todo/1234/) /todo/1234/',
        reference_resolver=resolve,
    )
    assert resolve.calls == []
    assert 'task-ref' not in html
    assert '<a href="/todo/1234/">a</a>' in html


def test_the_task_url_path_is_the_callers_to_choose(settings):
    settings.BASE_URL = 'https://app.example.com'
    pattern = re.compile(r'^/tasks/(?P<number>[0-9]+)$')
    resolve = resolver({4321: '/tasks/4321'})
    html = render(
        '[a](/tasks/4321) [b](/todo/4321/) [c](/tasks/4321/)',
        reference_resolver=resolve,
        task_url_path=pattern,
    )
    assert resolve.calls == [[4321]]
    assert html.count('class="task-ref"') == 1
    assert '<a href="/tasks/4321" class="task-ref">a</a>' in html


def test_task_url_path_needs_a_number_group():
    with pytest.raises(ValueError, match='number'):
        render('x', task_url_path=re.compile(r'^/todo/([0-9]+)/?$'))


def test_task_number_from_href_is_exported(settings):
    settings.BASE_URL = 'https://app.example.com'
    assert task_number_from_href('/todo/1234/', TASK_PATH) == 1234
    assert task_number_from_href('/todo/1234', TASK_PATH) == 1234
    assert task_number_from_href('https://app.example.com/todo/1234/', TASK_PATH) == 1234
    assert task_number_from_href('https://other.example.com/todo/1234/', TASK_PATH) is None
    assert task_number_from_href('https://app.example.com/todo/1234/?x=1', TASK_PATH) is None
    assert task_number_from_href('/todo/1234/edit', TASK_PATH) is None
    assert task_number_from_href('/todo/12345678901/', TASK_PATH) is None
    assert task_number_from_href('/todo/1234/', None) is None


# --- Same-site absolute links -------------------------------------------------------------------


def test_absolute_links_to_this_site_render_like_relative_ones(settings):
    settings.BASE_URL = 'https://app.example.com'
    html = render('[a](https://app.example.com/account/) [b](HTTP://APP.example.com/x)')
    assert '<a href="https://app.example.com/account/">a</a>' in html
    assert '<a href="HTTP://APP.example.com/x">b</a>' in html
    assert 'target' not in html and 'rel=' not in html


def test_same_site_bare_url_and_image_have_no_target(settings):
    settings.BASE_URL = 'https://app.example.com'
    html = render('https://app.example.com/a ![pic](https://app.example.com/i.png)')
    assert 'target' not in html and 'rel=' not in html
    assert html.count('<a href=') == 2


def test_classify_href_same_site(settings):
    settings.BASE_URL = 'https://app.example.com'
    assert classify_href('https://app.example.com/x') is LinkKind.SAME_SITE
    assert classify_href('http://app.example.com') is LinkKind.SAME_SITE
    assert classify_href('https://app.example.com:8443/x') is LinkKind.EXTERNAL
    assert classify_href('https://app.example.com.evil.com/x') is LinkKind.EXTERNAL
    assert classify_href('https://other.example.com/x') is LinkKind.EXTERNAL
    assert classify_href('mailto:a@app.example.com') is LinkKind.MAIL


# --- Checklists ---------------------------------------------------------------------------------


def test_checkboxes_render_disabled_with_increasing_data_index():
    html = render('- [ ] one\n  - [x] two\n- plain\n- [X] three')
    boxes = re.findall(r'<input[^>]*>', html)
    assert len(boxes) == 3
    assert [re.findall(r'data-index="(\d+)"', box) for box in boxes] == [['0'], ['1'], ['2']]
    assert all('disabled' in box and 'type="checkbox"' in box for box in boxes)
    assert ['checked' in box for box in boxes] == [False, True, True]
    assert html.count('<li class="task-list-item">') == 3


def test_checkboxes_inside_quotes_and_after_other_lists_keep_counting():
    html = render('- [ ] a\n\ntext\n\n> - [ ] b\n\n1. [x] c')
    assert re.findall(r'data-index="(\d+)"', html) == ['0', '1', '2']


def test_data_index_is_the_index_toggle_uses():
    doc = '- [ ] a\n  - [ ] b\n> - [ ] c\n- [ ] d'
    html = render(doc)
    for index, letter in enumerate('abcd'):
        assert re.search(rf'data-index="{index}"[^<]*> {letter}', html)
        lines = toggle_checklist_item(doc, index, True).split('\n')
        assert ['[x]' in line for line in lines].count(True) == 1
        assert f'[x] {letter}' in lines['abcd'.index(letter)]


def test_only_real_checklist_items_get_a_box():
    html = render('- [ ]\n- [ ]x\n- [] y\n- text [ ] more\n```\n- [ ] code\n```')
    assert '<input' not in html


def test_checkbox_text_is_kept():
    html = render('- [ ] buy **milk**')
    assert '> buy <strong>milk</strong></li>' in html


def test_every_page_loads_the_shared_markdown_stylesheet():
    """Issue #368: the checklist look lives in core/css/markdown.css, not in each app's CSS."""
    css = Path(finders.find('core/css/markdown.css')).read_text()
    assert 'li.task-list-item' in css and 'input.task-list-item-checkbox' in css
    template = Template("{% extends 'core/base.html' %}").render(Context({}))
    assert 'core/css/markdown.css' in template
    apps_dir = Path(__file__).resolve().parents[2]
    others = [
        *apps_dir.glob('*/static/**/*.css'),
        *apps_dir.glob('*/templates/**/*.html'),
    ]
    assert others
    for path in others:
        if path.name != 'markdown.css':
            assert 'task-list-item' not in path.read_text(), path


def test_bare_checkbox_lines_are_checklist_items():
    """Issue #368: `[x] Power` without a `- ` renders as a box, like `- [x] Power`."""
    doc = 'Check:\n\n[x] Power\n[ ] Car'
    html = render(doc)
    assert re.findall(r'data-index="(\d+)"', html) == ['0', '1']
    assert html.count('<li class="task-list-item">') == 2
    assert count_checklist_items(doc) == 2
    assert toggle_checklist_item(doc, 1, True).split('\n')[3] == '[x] Car'
    assert to_plain_text(doc).count('[') == 0


def test_bare_checkbox_lines_in_code_or_without_text_stay_text():
    html = render('```\n[ ] code\n```\n\n    [ ] indented code\n\n[ ]\n\n[x]: https://example.com')
    assert '<input' not in html


@pytest.mark.parametrize('sep', ['\u2028', '\u2029', '\x0c', '\x0b', '\x85'])
def test_bare_checkbox_rule_splits_lines_like_markdown_it(sep):
    """Only \\n, \\r\\n and \\r end a line: `foo<sep>[ ] bar` is one line, no `- ` inserted."""
    html = render(f'foo{sep}[ ] bar')
    assert '<input' not in html and '<li' not in html
    assert count_checklist_items(f'foo{sep}[ ] bar') == 0


def test_bare_checkbox_in_a_longer_fence_stays_code():
    doc = '````\n```\n[ ] still code\n```\n[ ] also code\n````\n\n[ ] real'
    html = render(doc)
    assert html.count('<input') == 1
    assert count_checklist_items(doc) == 1
    assert '- [ ]' not in render('~~~\n[ ] a\n```\n[ ] b\n~~~')


def test_a_fence_with_text_after_it_does_not_close():
    html = render('```\n[ ] a\n``` not a closer\n[ ] b\n```\n\n[ ] c')
    assert html.count('<input') == 1


@pytest.mark.parametrize('eol', ['\r\n', '\r'])
def test_bare_checkboxes_with_other_line_endings(eol):
    doc = eol.join(['Check:', '', '[x] Power', '[ ] Car'])
    assert count_checklist_items(doc) == 2
    assert toggle_checklist_item(doc, 1, True) == doc.replace('[ ] Car', '[x] Car')
    assert toggle_checklist_item(doc, 0, False) == doc.replace('[x] Power', '[ ] Power')


def test_bare_checkbox_continuing_a_list_item_nests():
    doc = '- a\n  [ ] b'
    assert count_checklist_items(doc) == 1
    assert '<ul>' in render(doc).split('<li>', 1)[1]


def test_bare_checkbox_edge_cases():
    assert count_checklist_items('[x]\tTab') == 1
    assert count_checklist_items('[X] Upper') == 1
    html = render('- [ ] one\n[x] two\n- [x] three')
    assert re.findall(r'data-index="(\d+)"', html) == ['0', '1', '2']
    assert [m for m in re.findall(r'(checked)', html)] == ['checked', 'checked']
    # `\[ ]` keeps the brackets literal.
    assert '<input' not in render('\\[ ] literal')


# --- Sanitising ---------------------------------------------------------------------------------


def test_output_only_has_allowed_tags_and_attributes():
    html = render(
        '# h\n\n*a* **b** `c` [d](https://e.com)\n\n> q\n\n- [ ] x\n\n```py\nz\n```\n\n---\n\n1. y'
    )
    tags = set(re.findall(r'<(\w+)', html))
    assert tags <= set('p br strong em code pre h1 ul ol li input blockquote hr a'.split())
    attributes = set(re.findall(r'\s([\w-]+)=', html))
    assert attributes <= {
        'href',
        'target',
        'rel',
        'class',
        'type',
        'checked',
        'disabled',
        'data-index',
        'start',
    }


# --- Length guard -------------------------------------------------------------------------------


def test_document_length_limit():
    assert MAX_MARKDOWN_CHARS == 50_000
    assert render('a' * MAX_MARKDOWN_CHARS)
    with pytest.raises(ValueError, match='Document too long'):
        render('a' * (MAX_MARKDOWN_CHARS + 1))


def test_plain_text_and_search_text_have_the_same_length_limit():
    assert to_plain_text('a' * MAX_MARKDOWN_CHARS) == 'a' * MAX_MARKDOWN_CHARS
    assert search_text('a' * MAX_MARKDOWN_CHARS) == 'a' * MAX_MARKDOWN_CHARS
    with pytest.raises(ValueError, match='Document too long'):
        to_plain_text('a' * (MAX_MARKDOWN_CHARS + 1))
    with pytest.raises(ValueError, match='Document too long'):
        search_text('a' * (MAX_MARKDOWN_CHARS + 1))


def test_many_images_render_in_linear_time():
    source = '![](a) ' * (MAX_MARKDOWN_CHARS // 7)
    assert len(source) >= MAX_MARKDOWN_CHARS - 7
    start = time.perf_counter()
    html = render(source)
    assert time.perf_counter() - start < 1
    assert html.count('a') >= MAX_MARKDOWN_CHARS // 7


def test_many_links_and_images_in_links_render_in_linear_time():
    source = '[![x](https://a.example.com/i.png)](https://b.example.com) ' * 800
    start = time.perf_counter()
    html = render(source)
    assert time.perf_counter() - start < 1
    assert html.count('<a ') == 800


# --- Template filter ----------------------------------------------------------------------------


def test_markdown_filter():
    html = Template('{% load core_markdown %}{{ text|markdown }}').render(
        Context({'text': '**hi** <b>there</b> #1234'})
    )
    assert html.strip() == '<p><strong>hi</strong> &lt;b&gt;there&lt;/b&gt; #1234</p>'


def test_markdown_filter_never_raises_and_shows_a_too_long_text_escaped():
    text = '<b>x</b> & y\n' + 'a' * MAX_MARKDOWN_CHARS
    html = Template('{% load core_markdown %}{{ text|markdown }}').render(Context({'text': text}))
    assert html.startswith('<p>&lt;b&gt;x&lt;/b&gt; &amp; y<br>a')
    assert html.endswith('a</p>')
    assert '<b>' not in html and '<strong>' not in html
    assert isinstance(markdown_filter(text), SafeString)


def test_markdown_filter_at_the_limit_still_renders():
    html = markdown_filter('**x**' + 'a' * (MAX_MARKDOWN_CHARS - 5))
    assert html.startswith('<p><strong>x</strong>')


def test_markdown_filter_accepts_none():
    assert (
        Template('{% load core_markdown %}[{{ text|markdown }}]').render(Context({'text': None}))
        == '[]'
    )


def test_parser_works_from_other_threads():
    results: list[str] = []
    errors: list[BaseException] = []

    def work():
        try:
            for _ in range(20):
                results.append(render('see https://example.com **x**').strip())
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert len(set(results)) == 1


# --- toggle_checklist_item / count_checklist_items ----------------------------------------------

NESTED = """# Plan

- [ ] first
  - [x] nested done
  - [ ] nested open
    1. [ ] deep
- not a task
- [X] last   with  spaces

> - [ ] quoted

```
- [ ] in a fence
```
"""


def test_count_checklist_items():
    assert count_checklist_items(NESTED) == 6
    assert count_checklist_items('nothing here') == 0
    assert count_checklist_items('') == 0


@pytest.mark.parametrize(
    ('index', 'before', 'after'),
    [
        (0, '- [ ] first', '- [x] first'),
        (2, '  - [ ] nested open', '  - [x] nested open'),
        (3, '    1. [ ] deep', '    1. [x] deep'),
        (5, '> - [ ] quoted', '> - [x] quoted'),
    ],
)
def test_toggle_flips_only_the_chosen_item(index, before, after):
    assert toggle_checklist_item(NESTED, index, True) == NESTED.replace(before, after)


def test_toggle_changes_exactly_one_marker_byte_for_byte():
    result = toggle_checklist_item(NESTED, 2, True)
    assert result == NESTED.replace('  - [ ] nested open', '  - [x] nested open')
    assert toggle_checklist_item(result, 2, False) == NESTED


def test_toggle_unchecks_and_normalises_the_capital_x():
    assert toggle_checklist_item(NESTED, 4, False) == NESTED.replace('- [X] last', '- [ ] last')
    assert toggle_checklist_item(NESTED, 1, False) == NESTED.replace('- [x] nested', '- [ ] nested')


def test_toggle_to_the_same_state_is_a_no_op():
    assert toggle_checklist_item(NESTED, 0, False) == NESTED
    assert toggle_checklist_item(NESTED, 1, True) == NESTED


def test_toggle_inside_a_block_quote_and_ignores_code_fences():
    result = toggle_checklist_item(NESTED, 5, True)
    assert '> - [x] quoted' in result
    assert '- [ ] in a fence' in result


def test_toggle_preserves_crlf_and_other_line_endings():
    doc = '- [ ] a\r\n- [ ] b\r\n\r\ntext\r\n'
    assert toggle_checklist_item(doc, 1, True) == '- [ ] a\r\n- [x] b\r\n\r\ntext\r\n'
    assert toggle_checklist_item('x\r- [ ] a\r- [ ] b', 1, True) == 'x\r- [ ] a\r- [x] b'
    assert toggle_checklist_item('- [ ] a\n- [ ] b', 1, True) == '- [ ] a\n- [x] b'


def test_toggle_item_whose_text_starts_on_the_next_line():
    doc = '-\n  [ ] later\n- [ ] now'
    assert count_checklist_items(doc) == 2
    assert toggle_checklist_item(doc, 0, True) == '-\n  [x] later\n- [ ] now'


def test_toggle_without_a_trailing_newline_and_with_unicode():
    assert toggle_checklist_item('- [ ] ação ✓', 0, True) == '- [x] ação ✓'


@pytest.mark.parametrize('index', [-1, 6, 100])
def test_toggle_out_of_range_raises(index):
    with pytest.raises(IndexError):
        toggle_checklist_item(NESTED, index, True)


def test_toggle_on_a_document_without_items_raises():
    with pytest.raises(IndexError):
        toggle_checklist_item('just text', 0, True)


@pytest.mark.parametrize('source', ['- [ ]', '- [ ]x', '- [] a', '-[ ] a', '* text [ ] more'])
def test_not_checklist_items(source):
    assert count_checklist_items(source) == 0


# --- to_plain_text / normalize_for_search / search_text -----------------------------------------


def test_plain_text_drops_markup():
    source = '**Pay** the _rent_, see [the lease](https://example.com/lease) and `code`'
    assert to_plain_text(source) == 'Pay the rent, see the lease and code'


def test_plain_text_keeps_bare_urls_and_references():
    assert to_plain_text('go to https://example.com/x for #1234.') == (
        'go to https://example.com/x for #1234.'
    )


def test_plain_text_of_images_is_their_alt_text():
    assert to_plain_text('a ![cat **photo**](https://img.example.com/c.png) b') == 'a cat photo b'
    assert to_plain_text('![](https://img.example.com/c.png)') == ''


def test_plain_text_drops_checklist_markers_heading_marks_and_fences():
    assert to_plain_text('- [ ] buy milk\n- [x] pay rent') == 'buy milk\npay rent'
    assert to_plain_text('## Title') == 'Title'
    assert to_plain_text('```python\nx = 1\n```') == 'x = 1'


def test_plain_text_separators():
    assert to_plain_text('one\n\ntwo') == 'one\ntwo'
    assert to_plain_text('- a\n  - b\n- c') == 'a\nb\nc'
    assert to_plain_text('# Title\n\nbody') == 'Title body'
    assert to_plain_text('before\n\n```\ncode\n```\n\nafter') == 'before\ncode after'
    assert to_plain_text('> quoted\n\nafter') == 'quoted\nafter'
    assert to_plain_text('a\nb') == 'a\nb'


def test_plain_text_keeps_literal_characters():
    assert to_plain_text('a &amp; b \\*not bold\\* <b>x</b>') == 'a & b *not bold* <b>x</b>'
    assert to_plain_text('') == ''


def test_normalize_for_search_examples():
    assert normalize_for_search('Cão, Ação & Coração!') == 'cao acao coracao'
    assert normalize_for_search('  Hello,\n\tWORLD  ') == 'hello world'
    assert normalize_for_search('Straße') == 'strasse'
    assert normalize_for_search('') == ''
    assert normalize_for_search('!!! ... ???') == ''


def test_normalize_for_search_keeps_digits_and_letters_of_every_script():
    assert normalize_for_search('Привет, МИР! 東京 ١٢٣ Ünï-cøde ﬁne 3.14') == (
        'привет мир 東京 ١٢٣ uni cøde fine 3 14'
    )


def test_normalize_for_search_keeps_abugida_words_whole():
    # Devanagari vowel signs have combining class 0 (category Mc/Mn): they are part of the word.
    assert normalize_for_search('किताब') == 'किताब'
    # The nukta of ढ़ (combining class 7) is dropped like an accent, on the stored text and the
    # query alike; the word stays in one piece.
    assert search_text('**किताब** पढ़ो!') == 'किताब पढो'
    assert normalize_for_search('ภาษาไทย বাংলা') == 'ภาษาไทย বাংলা'
    # A virama (class 9) goes too, but a word is never cut into pieces.
    assert len(normalize_for_search('தமிழ்').split()) == 1
    # The same word typed precomposed (U+095D) or as ढ + nukta normalises identically.
    assert normalize_for_search('\u095d') == normalize_for_search('\u0922\u093c')


def test_normalize_for_search_still_strips_accents_around_other_scripts():
    assert normalize_for_search('cão') == 'cao'
    assert normalize_for_search('Ação किताब Ünï') == 'acao किताब uni'
    assert normalize_for_search('e\u0301') == 'e'


def test_normalize_for_search_is_idempotent():
    once = normalize_for_search('Crème brûlée — 50% off!')
    assert once == 'creme brulee 50 off'
    assert normalize_for_search(once) == once


def test_search_text_runs_both_steps():
    assert search_text('**Pay** the RENT') == 'pay the rent'
    assert search_text('- [ ] Café [menu](https://example.com/Menu?x=1) #1234') == 'cafe menu 1234'
    assert search_text('Cão, Ação & Coração!') == 'cao acao coracao'
    assert search_text('') == ''


def test_plain_text_goes_through_normalize_as_the_spec_example():
    assert normalize_for_search(to_plain_text('**Pay** the RENT')) == 'pay the rent'


# -- extract_references --------------------------------------------------------------------------


def test_extract_references_lists_each_number_once_in_order():
    assert extract_references('see #1002, #1001 and #1002 again; also #1003') == [1002, 1001, 1003]
    assert extract_references('nothing here') == []
    assert extract_references('') == []


@pytest.mark.parametrize(
    'source',
    [
        '#999',
        '#12',
        '`#1234`',
        '```\n#1234\n```',
        '[#1234](https://example.com)',
        'a#1234',
        '#12345678901',
    ],
)
def test_extract_references_ignores_what_render_leaves_as_text(source):
    assert extract_references(source) == []


def test_extract_references_sees_task_urls_only_with_a_pattern(settings):
    settings.BASE_URL = 'https://app.example.com'
    source = (
        '#1001 [a](/todo/1002/) https://app.example.com/todo/1003/ [b](https://x.com/todo/1004/) '
        '[c](/todo/1005/?x=1)'
    )

    assert extract_references(source) == [1001]
    assert extract_references(source, task_url_path=TASK_PATH) == [1001, 1002, 1003]


def test_extract_references_agrees_with_what_render_hands_the_resolver():
    source = '**#1234** _#1235_ [x](/todo/1236/) `#1237`\n\n- #1234\n> #1238'
    resolve = resolver({})
    render(source, reference_resolver=resolve, task_url_path=TASK_PATH)

    assert resolve.calls == [extract_references(source, task_url_path=TASK_PATH)]


def test_extract_references_has_the_size_guard_and_checks_the_pattern():
    with pytest.raises(ValueError, match='Document too long'):
        extract_references('x' * (MAX_MARKDOWN_CHARS + 1))
    with pytest.raises(ValueError, match='number'):
        extract_references('x', task_url_path=re.compile(r'^/todo/([0-9]+)/?$'))


# -- The `extended` profile (issue #260): tables and syntax colouring ---------------------------

TABLE = '| a | b | c |\n|:--|:-:|--:|\n| 1 | 2 | 3 |\n'


def extended(source: str, **kwargs):
    return render(source, profile='extended', **kwargs)


def test_an_unknown_profile_is_refused_everywhere():
    for call in (
        lambda: render('x', profile='nope'),
        lambda: to_plain_text('x', profile='nope'),
        lambda: search_text('x', profile='nope'),
        lambda: extract_references('x', profile='nope'),
        lambda: count_checklist_items('x', profile='nope'),
        lambda: toggle_checklist_item('- [ ] x', 0, True, profile='nope'),
    ):
        with pytest.raises(ValueError, match='profile'):
            call()


def test_basic_output_is_unchanged_for_a_table_and_a_fenced_block():
    source = f'{TABLE}\n```python\nx = 1\n```\n'

    assert render(source) == render(source, profile='basic')
    assert render(source) == (
        '<p>| a | b | c |<br>\n|:--|:-:|--:|<br>\n| 1 | 2 | 3 |</p>\n'
        '<pre><code class="language-python">x = 1\n</code></pre>\n'
    )


def test_tables_render_with_alignment_classes_in_a_scroll_wrapper():
    html = extended(TABLE)

    assert html.startswith('<div class="md-table"><table>')
    assert html.rstrip().endswith('</table></div>')
    for tag in ('th', 'td'):
        assert f'<{tag} class="text-left">' in html
        assert f'<{tag} class="text-center">' in html
        assert f'<{tag} class="text-right">' in html
    assert 'style=' not in html


def test_a_table_without_alignment_has_plain_cells():
    html = extended('| a |\n|---|\n| 1 |\n')

    assert '<th>a</th>' in html and '<td>1</td>' in html


def test_html_in_a_table_cell_is_escaped():
    html = extended('| a |\n|---|\n| <script>alert(1)</script> |\n')

    assert '<script>' not in html and '&lt;script&gt;' in html


@pytest.mark.parametrize(
    'language', ['python', 'py', 'typescript', 'ts', 'javascript', 'js', 'sh', 'bash', 'shell']
)
def test_these_languages_are_coloured(language):
    html = extended(f'```{language}\nx = 1\n```')

    assert f'<pre class="hl"><code class="language-{language}">' in html
    assert '<span class="hl-' in html


def test_coloured_code_is_still_escaped():
    html = extended('```html\n<script>alert(1)</script>\n```')

    assert '<script>' not in html


def test_an_unknown_language_a_missing_one_and_indented_code_stay_plain():
    assert extended('```nosuchlanguage\nx\n```') == render('```nosuchlanguage\nx\n```')
    assert extended('```\nx = 1\n```') == render('```\nx = 1\n```')
    assert extended('    x = 1\n') == render('    x = 1\n')
    assert 'class="hl"' not in extended('```nosuchlanguage\nx\n```')


def test_every_allow_listed_tag_resolves_to_a_lexer_and_is_coloured():
    from apps.core.markdown.highlight import _LEXERS, HIGHLIGHT_LANGUAGES

    assert set(_LEXERS) == set(HIGHLIGHT_LANGUAGES)
    for tag in HIGHLIGHT_LANGUAGES:
        assert f'<code class="language-{tag}">' in extended(f'```{tag}\nx = 1\n```'), tag


def test_the_required_languages_are_on_the_allow_list():
    from apps.core.markdown.highlight import HIGHLIGHT_LANGUAGES

    required = 'python py typescript ts javascript js sh bash shell json yaml sql html css'.split()
    assert set(required) <= set(HIGHLIGHT_LANGUAGES)


def test_a_real_pygments_language_off_the_allow_list_stays_plain():
    from pygments.lexers import get_lexer_by_name

    get_lexer_by_name('brainfuck')  # Pygments does know it

    assert extended('```brainfuck\n+++\n```') == render('```brainfuck\n+++\n```')
    assert 'class="hl"' not in extended('```brainfuck\n+++\n```')


def test_the_lexer_is_not_looked_up_by_name_at_render_time(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError('looked up at render time')

    monkeypatch.setattr('pygments.lexers.get_lexer_by_name', boom)
    monkeypatch.setattr('pygments.lexers.find_lexer_class_by_name', boom)

    assert 'class="hl"' in extended('```python\nx = 1\n```')


def test_a_document_has_a_highlight_budget_and_later_fences_stay_plain():
    from apps.core.markdown.highlight import MAX_HIGHLIGHT_CHARS_PER_DOCUMENT

    block = 'x' * 7_999
    fits = MAX_HIGHLIGHT_CHARS_PER_DOCUMENT // len(block)
    source = '\n\n'.join(f'```python\n{block}\n```' for _ in range(fits + 1))
    html = extended(source)

    assert html.count('<pre class="hl">') == fits
    assert html.count('<pre><code class="language-python">') == 1
    assert fits == 5


def test_the_budget_is_per_render():
    block = 'x' * 19_000
    source = '\n\n'.join(f'```python\n{block}\n```' for _ in range(2))

    assert extended(source).count('<pre class="hl">') == 2
    assert extended(source).count('<pre class="hl">') == 2


def test_code_over_the_highlight_cap_stays_plain():
    from apps.core.markdown.highlight import MAX_HIGHLIGHT_CHARS

    at_cap = 'x' * (MAX_HIGHLIGHT_CHARS - 1)
    over = 'x' * (MAX_HIGHLIGHT_CHARS + 1)

    assert '<pre class="hl">' in extended(f'```python\n{at_cap}\n```')
    assert '<pre class="hl">' not in extended(f'```python\n{over}\n```')


def test_a_pygments_failure_falls_back_to_plain(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError('lexer blew up')

    monkeypatch.setattr('apps.core.markdown.highlight.pygments.highlight', boom)

    assert extended('```python\nx = 1\n```') == render('```python\nx = 1\n```')


def test_the_extended_sanitiser_keeps_table_and_span_classes_only():
    from apps.core.markdown.render import EXTENDED_ATTRIBUTES, EXTENDED_TAGS

    assert {'table', 'thead', 'tbody', 'tr', 'th', 'td', 'span', 'div'} <= EXTENDED_TAGS
    assert EXTENDED_ATTRIBUTES['td'] == {'class'} and EXTENDED_ATTRIBUTES['pre'] == {'class'}
    # raw HTML never gets this far, but a style attribute would not survive anyway
    assert 'style' not in extended('| a |\n|---|\n| 1 |\n')


def test_parsers_are_kept_per_thread_and_profile():
    from apps.core.markdown.parser import get_parser

    seen: list[object] = []
    thread = threading.Thread(target=lambda: seen.append(get_parser('extended')))
    thread.start()
    thread.join()

    assert get_parser('extended') is get_parser('extended')
    assert get_parser('extended') is not get_parser('basic')
    assert seen[0] is not get_parser('extended')


def test_plain_text_separates_cells_by_a_space_and_ends_rows_in_a_newline():
    source = 'Before\n\n| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n\nAfter'

    assert to_plain_text(source, profile='extended') == 'Before\na b\n1 2\n3 4\nAfter'
    assert search_text(source, profile='extended') == 'before a b 1 2 3 4 after'


def test_a_table_is_a_paragraph_for_the_basic_plain_text():
    assert to_plain_text('| a |\n|---|\n| 1 |') == '| a |\n|---|\n| 1 |'


def test_checklist_indexes_agree_across_a_table():
    source = '- [ ] one\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n- [x] two\n- [ ] three\n'
    html = extended(source)

    assert re.findall(r'data-index="(\d+)"', html) == ['0', '1', '2']
    assert count_checklist_items(source, profile='extended') == 3
    toggled = toggle_checklist_item(source, 2, True, profile='extended')
    assert toggled == source.replace('- [ ] three', '- [x] three')
    assert toggle_checklist_item(source, 0, True, profile='extended').startswith('- [x] one')
    with pytest.raises(IndexError):
        toggle_checklist_item(source, 3, True, profile='extended')


def test_extended_references_are_found_in_a_table_cell():
    assert extract_references('| a |\n|---|\n| #1234 |', profile='extended') == [1234]
    assert extract_references('| a |\n|---|\n| #1234 |') == [1234]
