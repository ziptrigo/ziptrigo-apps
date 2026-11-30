"""Registry of the products that can take in a document another product holds (issue #360, phase 5f).

A file that landed in the wrong product -- a W-9 emailed to Receipts, say, which Receipts calls
"not a receipt" -- can be moved to the product it belongs in in one step. Products may not import
each other, so the products that *take documents in* register a `DocumentTarget` from their
`AppConfig.ready()` (the way products fill `apps.core.products`, `apps.core.app_actions` and
`apps.core.account_menu`), and a product that *holds* documents asks `targets_for` for the ones
that would take a given file. `core` knows no product.

A target says what it takes and how:

- `accepts(content_type, size)`: whether it takes a file of that type and size at all.
- `available(user)`: whether it can take one from this user right now (storage set up, the account
  not frozen ...). Cheap: it is asked for every target on every page that offers a move.
- `quote(user)`: the credits a `receive` will cost, so the caller can say it before the user
  confirms (0 = free).
- `hint`: optional wording for the holder's panel (see the field).
- `receive(user, *, data, filename, content_type, vendor_id, source_label)`: stores the document as
  a new item of the target's own and returns the **URL of the new item**. A refusal the user can
  understand (a daily limit, paused storage, a type or size it does not take) is a
  `DocumentTargetRefused` whose message is shown as it is; anything else propagates as a bug.
**`receive` must be called outside any transaction**: it writes the object to storage first and
then owns the one transaction that creates the row, deleting the object again if that fails. Run
inside a caller's transaction, a rollback after `receive` returned would leave the object behind
with no row. `apps.core.transactions.require_no_transaction` is the guard `receive`
implementations and callers use; the caller makes its own change (a claim, a trash) in a short
transaction *before*, and undoes it if `receive` raises.

`targets_for(user, content_type, size)` returns the registered targets that are `available` and
`accepts`, in the user's app order (`apps.core.products.products_for`), **leaving out an app the
user switched off** (its pages keep working, but it is no longer offered). A hook that raises is
logged and its target left out, never a 500. `receive` is not wrapped: the caller maps
`DocumentTargetRefused` and decides what a failure means for what it does next.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ValidationError

from .products import products_for

logger = logging.getLogger(__name__)


class DocumentTargetRefused(ValidationError):
    """The target would not take the document. The message is for the user, as the target's own
    pages would say it (`message`); nothing was stored."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class DocumentTarget:
    """One product that can take in a document."""

    label: str
    """The product's app label (the key; the same as its `ProductApp.label`, which is how the
    user's app order and switched-off apps are found)."""

    name: str
    """Display name, for "Move to <name>"."""

    icon: str
    """Font Awesome icon classes."""

    accepts: Callable[[str, int], bool]
    """`(content_type, size_bytes) -> bool`: whether a file of that type and size can be taken."""

    available: Callable[[Any], bool]
    """`(user) -> bool`: whether the target can take a document from `user` right now."""

    quote: Callable[[Any], int]
    """`(user) -> int`: the credits `receive` will cost (0 when it is free)."""

    receive: Callable[..., str]
    """`(user, *, data: bytes, filename: str, content_type: str, vendor_id: UUID | None,
    source_label: str) -> str`: store the document, return the new item's URL. Raises
    `DocumentTargetRefused`. **Must be called outside any transaction** (it writes an object to
    storage and owns its own transaction: see the module docstring)."""

    hint: str = ''
    """A sentence for the holder's "this isn't what you thought" panel, in the target's own words
    ("If it's a W-9, move it to W-9 Tracker."): the holder shows it as it is and names no target
    itself. Empty: the holder says "You can move it to <name>."""


_targets: dict[str, DocumentTarget] = {}


def register(target: DocumentTarget) -> None:
    """Register a target. Registering the same label again replaces the previous entry."""
    _targets[target.label] = target


def get(label: str) -> DocumentTarget | None:
    """The registered target with this label, or `None`."""
    return _targets.get(label)


def get_targets() -> list[DocumentTarget]:
    """Every registered target, in registration order (no user, no filtering)."""
    return list(_targets.values())


def _ordered(user: object) -> list[DocumentTarget]:
    """The registered targets in `user`'s app order, without the apps they switched off. A target
    whose label is no registered product is kept, last, in registration order (nothing says it is
    switched off)."""
    remaining = dict(_targets)
    ordered: list[DocumentTarget] = []
    for product, visible in products_for(user):
        target = remaining.pop(product.label, None)
        if target is not None and visible:
            ordered.append(target)
    ordered.extend(remaining.values())
    return ordered


def targets_for(user: object, content_type: str, size: int) -> list[DocumentTarget]:
    """The targets that are available to `user` and take a file of this type and size, in the
    user's app order, switched-off apps left out. A hook that raises is logged and skipped."""
    found: list[DocumentTarget] = []
    for target in _ordered(user):
        try:
            if target.available(user) and target.accepts(content_type, size):
                found.append(target)
        except Exception:
            logger.exception('Document target %s failed while being listed', target.label)
    return found


def quote(target: DocumentTarget, user: object) -> int | None:
    """What `target.receive` will cost `user` in credits, or `None` when the hook raised (logged:
    the caller then treats the target as not offered)."""
    try:
        return max(int(target.quote(user)), 0)
    except Exception:
        logger.exception('Document target %s failed while quoting', target.label)
        return None


__all__ = [
    'DocumentTarget',
    'DocumentTargetRefused',
    'get',
    'get_targets',
    'quote',
    'register',
    'targets_for',
]
