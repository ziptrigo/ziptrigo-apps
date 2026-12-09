"""No To-do template can bring back a task title with its Markdown marks (issue #402).

A title is shown through `|markdown_inline` or `|markdown_inline_links` (formatted), or
`|markdown_inline_text` (attributes, dialogs, the tab title). A template that writes `.title` (or a
delivery's `.task_title`) without one of them fails here, unless it is in `ALLOW_LIST` with a
reason. The emails are given a title already without its marks, as `{{ title }}`.
"""

import re
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parents[1] / 'templates'

#: A `{{ ... }}` or `{% ... %}` of a template.
EXPRESSION = re.compile(r'\{\{.*?\}\}|\{%.*?%\}')
#: A title read off an object and not handed straight to one of the three filters.
RAW_TITLE = re.compile(r'\.(?:task_)?title\b(?!\s*\|\s*markdown_inline(?:_links|_text)?\b)')

#: (path under `templates/`, the line's text that makes it right) -> why.
ALLOW_LIST = {
    (
        'todo/partials/task_panel.html',
        'name="title" type="text" value="{{ task.title }}"',
    ): "the title's edit box holds the source, marks included",
}


def raw_titles_in(text: str) -> list[tuple[int, str]]:
    """`(line number, line)` for each template expression that shows a title as typed."""
    return [
        (number, line.strip())
        for number, line in enumerate(text.splitlines(), start=1)
        for expression in EXPRESSION.findall(line)
        if RAW_TITLE.search(expression)
    ]


def _findings() -> list[tuple[str, int, str]]:
    return [
        (path.relative_to(TEMPLATES).as_posix(), number, line)
        for path in sorted(TEMPLATES.rglob('*'))
        if path.suffix in {'.html', '.txt'}
        for number, line in raw_titles_in(path.read_text())
    ]


def _allows(entry: tuple[str, str], path: str, line: str) -> bool:
    allowed_path, fragment = entry
    # The fragment is the only raw title on its line: a second one is not covered by it.
    return (
        path == allowed_path and fragment in line and not raw_titles_in(line.replace(fragment, ''))
    )


def test_no_template_shows_a_title_with_its_marks():
    problems = [
        f'{path} line {number}: {line}'
        for path, number, line in _findings()
        if not any(_allows(entry, path, line) for entry in ALLOW_LIST)
    ]
    assert not problems, (
        'Show a title with |markdown_inline, |markdown_inline_links or |markdown_inline_text '
        '(core_markdown):\n' + '\n'.join(problems)
    )


def test_the_allow_list_has_no_stale_entries():
    found = _findings()
    for entry in ALLOW_LIST:
        assert any(_allows(entry, path, line) for path, _number, line in found), entry


@pytest.mark.parametrize(
    'source',
    [
        '{{ task.title }}',
        '<button aria-label="Complete {{ x.title }}">',
        '{{task.parent.title}}',
        '{{ task.title|truncatechars:40 }}',
        '{{ task.title|default:"x"|markdown_inline }}',
        '{{ delivery.task_title }}',
        "{% include 'x.html' with name=task.title %}",
        '{{ a.title|markdown_inline }} {{ b.title }}',
    ],
)
def test_the_guard_catches_a_raw_title(source):
    assert raw_titles_in(source)


@pytest.mark.parametrize(
    'source',
    [
        '{{ task.title|markdown_inline }}',
        '{{ task.title|markdown_inline_links }}',
        '<span title="{{ blocker.title|markdown_inline_text }}">',
        '{{ delivery.task_title|markdown_inline }}',
        "{% include 'x.html' with title='Nothing due' %}",
        '{% block title %}To-do{% endblock %}',
        '<li x-text="item.title"></li>',
    ],
)
def test_the_guard_allows_the_filters_and_other_titles(source):
    assert not raw_titles_in(source)
