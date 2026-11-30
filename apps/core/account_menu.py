"""Registry of extra items in the account menu (the header's person icon), after Settings.

`core` renders the menu but can't know which apps add to it: an app registers an
`AccountMenuItem` from its `AppConfig.ready()`, the way products fill `apps.core.products` and
`apps.core.app_actions`, and `{% account_menu_items %}` (`core/templatetags/account_menu.py`)
renders the ones that are visible to the signed-in user. Registering the same `url_name` again
replaces the item.

An item is shown when its `visible(user)` says so; a `visible` that raises is logged and the item
is hidden (a broken app never takes the menu down). The item is marked `aria-current="page"` on
the pages of the URL namespace `active_app_name` (a view's `request.resolver_match.app_name`).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


def _always(user: Any) -> bool:
    return True


@dataclass(frozen=True, slots=True)
class AccountMenuItem:
    """One link of the account menu."""

    label: str
    url_name: str
    """Name of the URL the item links to, suitable for ``reverse()``; also the registry key."""
    icon: str
    """Font Awesome icon classes, e.g. ``'fas fa-store'``."""
    visible: Callable[[Any], bool] = _always
    """Called with the signed-in user; the item is shown only when it returns true."""
    active_app_name: str | None = None
    """The URL namespace whose pages mark the item as the current one."""


_items: dict[str, AccountMenuItem] = {}


def register(item: AccountMenuItem) -> None:
    """Register (or replace, by `url_name`) a menu item. Called from `AppConfig.ready()`."""
    _items[item.url_name] = item


def items_for(user: Any) -> list[AccountMenuItem]:
    """The items to show `user`, in registration order. Nothing for an anonymous visitor."""
    if not getattr(user, 'is_authenticated', False):
        return []
    shown: list[AccountMenuItem] = []
    for item in _items.values():
        try:
            if item.visible(user):
                shown.append(item)
        except Exception:
            logger.exception('Account menu item %s failed', item.url_name)
    return shown
