"""`apps/w9/services/documents.py` is a copy of Receipts' (products may not import each other, see
its docstring). The part that must stay **identical** is the child-process runner: the resource
limits, `oom_score_adj`, the `#started` marker, the exit status and signal classification (which
failure is "this file is over the budget" and which is a transient one), the reply protocol. A fix
that lands in only one of the two copies would make the products disagree about what a hostile file
costs, so this compares them as syntax trees (comments, docstrings and the words "receipt" /
"W-9" aside).

Tests are exempt from the import-linter contract, so this reads Receipts' module. What is
*meant* to differ (what a document can be: the HTML and text handling, the PDF text shortcut, the
page limit's default, `prepare_input`) is left out on purpose: add a name to `SHARED` only when it
must not differ."""

import ast
import re
from pathlib import Path

import pytest

import apps.receipts.services.documents as receipts_documents
import apps.w9.services.documents as w9_documents

#: The module-level names (functions, classes, constants) that must be the same in both copies.
SHARED = (
    # The exceptions and what the runner raises for each outcome.
    'DocumentError',
    'UnreadableDocumentError',
    'DocumentTooComplexError',
    'UnsupportedDocumentError',
    'DocumentChildError',
    '_RenderFailedError',
    # The resource budget.
    'MAX_IMAGE_SIDE_PX',
    'MAX_IMAGE_PIXELS',
    'DOCUMENT_MEMORY_MB',
    'DOCUMENT_CPU_SECONDS',
    'DOCUMENT_TIMEOUT_SECONDS',
    '_CPU_GRACE_SECONDS',
    '_NEAR_BUDGET',
    '_OVER_MEMORY',
    '_limit_resources',
    '_peak_address_space',
    '_caused_by_memory_error',
    # `oom_score_adj`: the kernel kills the child before the worker.
    '_OOM_SCORE_ADJ_PATH',
    '_prefer_to_be_oom_killed',
    # The child's environment, user and the process itself.
    '_CHILD_ENV_KEYS',
    'CHILD_USER',
    '_unprivileged_ids',
    '_prepare_in_child',
    # The `#started` marker, the exit status and signal classification, the reply protocol.
    '_STARTED_MARKER',
    '_BUDGET_SIGNALS',
    '_BUDGET_EXIT_STATUSES',
    '_REPLY_ERRORS',
    '_LOGGED_MESSAGE_CHARS',
    '_describe_exit',
    '_split_started',
    '_parse_reply',
    '_handle_request',
    '_reply_for',
    '_child_main',
)


def _words(text: str) -> str:
    """The product's words neutralised: `RECEIPTS_DOCUMENT_...` / `W9_DOCUMENT_...` settings and
    "receipt" / "W-9" in a message."""
    text = re.sub(r'RECEIPTS?_|W9_', 'PRODUCT_', text)
    return re.sub(r'receipts?|w-9s?', 'document', text, flags=re.IGNORECASE)


class _Normalise(ast.NodeTransformer):
    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        if isinstance(node.value, str):
            node.value = _words(node.value)
        return node

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        self.generic_visit(node)
        node.attr = _words(node.attr)
        return node

    def visit_Name(self, node: ast.Name) -> ast.AST:
        node.id = _words(node.id)
        return node


def _without_docstring(node: ast.AST) -> ast.AST:
    body = getattr(node, 'body', None)
    if (
        isinstance(body, list)
        and body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body[:] = body[1:] or [ast.Pass()]
    return node


def _definitions(module) -> dict[str, str]:
    """Every module-level function, class and assignment of `module`, as a normalised syntax
    tree dump keyed by name."""
    tree = ast.parse(Path(module.__file__).read_text())
    found: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.ClassDef):
            names = [node.name]
        elif isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = [node.target.id]
        else:
            continue
        if not names:
            continue
        dumped = ast.dump(_Normalise().visit(_without_docstring(node)))
        # A function's own name and a class's are the same on both sides; an assignment's target
        # is part of the dump.
        for name in names:
            found[name] = dumped
    return found


@pytest.fixture(scope='module')
def definitions() -> tuple[dict[str, str], dict[str, str]]:
    return _definitions(receipts_documents), _definitions(w9_documents)


@pytest.mark.parametrize('name', SHARED)
def test_the_child_runner_is_the_same_in_both_copies(definitions, name):
    receipts, w9 = definitions
    assert name in receipts, f'{name} is gone from Receipts: update SHARED'
    assert name in w9, f'{name} is gone from W-9 Tracker: update SHARED'
    assert w9[name] == receipts[name], (
        f'`{name}` differs between apps/receipts/services/documents.py and '
        'apps/w9/services/documents.py. The child-process runner is a copy that must stay '
        'identical: apply the fix to both (or take the name out of SHARED if it is meant to '
        'differ).'
    )


def test_the_comparison_catches_a_difference(definitions):
    """The tool is not vacuous: a changed constant or function body is a different tree."""
    receipts, _ = definitions
    changed = ast.parse('_BUDGET_EXIT_STATUSES = frozenset({127, 1})').body[0]
    assert ast.dump(_Normalise().visit(changed)) != receipts['_BUDGET_EXIT_STATUSES']
    assert _words('RECEIPTS_DOCUMENT_CHILD_USER') == _words('W9_DOCUMENT_CHILD_USER')
