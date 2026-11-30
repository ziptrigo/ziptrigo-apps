"""Checklist items in the token stream, shared by the renderer and `checklist.py`.

markdown-it's `tasklists` plugin marks a list item that starts with `[ ]`, `[x]` or `[X]` followed
by whitespace with the class `task-list-item` and puts an `html_inline` checkbox first in its
paragraph. Everything that has to agree on "the Nth checklist item" (the `data-index` of a rendered
box, `toggle_checklist_item`, `count_checklist_items`) goes through `checklist_inlines`, so they
count the same items in the same order.
"""

import re
from collections.abc import Sequence

from markdown_it import MarkdownIt
from markdown_it.rules_core import StateCore
from markdown_it.token import Token

#: The plugin's own core rule; ours has to run after it.
_PLUGIN_RULE = 'github-tasklists'


def checklist_inlines(tokens: Sequence[Token]) -> list[Token]:
    """The `inline` token of each checklist item's first paragraph, in document order."""
    found: list[Token] = []
    for i, token in enumerate(tokens):
        if token.type != 'list_item_open':
            continue
        if 'task-list-item' not in str(token.attrGet('class') or '').split():
            continue
        if (
            i + 2 < len(tokens)
            and tokens[i + 1].type == 'paragraph_open'
            and tokens[i + 2].type == 'inline'
        ):
            found.append(tokens[i + 2])
    return found


def number_checkboxes(state: StateCore) -> None:
    """Core rule: replace the plugin's raw `html_inline` checkbox with a `task_checkbox` token.

    The token carries `meta['index']` (the item's position in the document, from 0) and
    `meta['checked']`, and the renderer writes the `<input>` from them, so no HTML is rewritten.
    """
    for index, inline in enumerate(checklist_inlines(state.tokens)):
        children = inline.children
        if not children or children[0].type != 'html_inline':
            continue
        box = Token('task_checkbox', 'input', 0)
        box.meta = {'index': index, 'checked': 'checked="checked"' in children[0].content}
        children[0] = box


def install_checkbox_numbering(md: MarkdownIt) -> None:
    md.core.ruler.after(_PLUGIN_RULE, 'task_checkbox_index', number_checkboxes)


#: Source lines with their terminators (`\r\n`, `\r` or `\n`: exactly what markdown-it counts as a
#: line end, unlike `str.splitlines()`, which also breaks on U+2028, form feeds and so on).
LINES = re.compile(r'[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+')
#: A line that is only a checkbox and its text, with no list marker (`[x] Power`).
_BARE_ITEM = re.compile(r'^( {0,3})(\[[ xX]\][ \t]+\S)')
#: A fence line: up to 3 spaces, 3+ backticks or tildes, then the rest of the line.
_FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})([^\r\n]*)')


def bare_checkboxes_to_items(state: StateCore) -> None:
    """Core rule (before `normalize`): `[ ] text` on a line of its own is a checklist item.

    People type `[x] Power` and `[ ] Car` without the `- ` CommonMark needs, so they got the raw
    brackets. The source is rewritten to `- [x] Power`: only a `- ` is inserted, lines stay lines
    (so token maps and `toggle_checklist_item`, which finds the first `[ ]` on a source line, keep
    working). Lines inside a fenced block are left alone (a fence closes only on the same character,
    at least as long as the opener, with nothing after it), as are indented (code) and quoted lines.
    Lines are split as markdown-it splits them, so U+2028 and the like never start a "line".
    """
    src = state.src
    if '[' not in src:
        return
    out: list[str] = []
    fence: str | None = None
    for line in LINES.findall(src):
        m = _FENCE.match(line)
        if fence is not None:
            if (
                m
                and m.group(1)[0] == fence[0]
                and len(m.group(1)) >= len(fence)
                and not m.group(2).strip(' \t')
            ):
                fence = None
        elif m and not (m.group(1)[0] == '`' and '`' in m.group(2)):
            fence = m.group(1)
        else:
            line = _BARE_ITEM.sub(r'\1- \2', line, count=1)
        out.append(line)
    state.src = ''.join(out)


def install_bare_checkboxes(md: MarkdownIt) -> None:
    md.core.ruler.before('normalize', 'bare_checkboxes', bare_checkboxes_to_items)
