"""Registry of the apps that keep the original of a file they shrank (issues #391 and #403).

An app that makes a stored file smaller keeps the original for
`CoreSettings.original_retention_days` so the owner can undo the shrink. That number is one
site-wide setting, and changing it has to move the date of every original kept now, in every app. `core` can't import a product, so each app that
shrinks registers a `KeptOriginals` from its `AppConfig.ready()` (the way products fill
`apps.core.products`, `apps.core.app_actions` and `apps.core.document_targets`), and
`apps.core.services.retention` walks the registry.

A provider says three things about its kept originals (each is a row with a `kept_until`):

- `count_kept()`: how many it keeps now, for every user.
- `count_expiring(cutoff)`: how many have `kept_until <= cutoff`.
- `shift(delta)`: move every `kept_until` by `delta`; returns how many rows it moved.
- `days_changed(days)` (optional): called with the new days, inside the same transaction, once the
  setting changed (an app that still mirrors the number in a column of its own uses it).

`core` knows no product (a test reads this module's source).
"""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True, slots=True)
class KeptOriginals:
    """One app's kept originals."""

    label: str
    """The app label (the registry key)."""

    count_kept: Callable[[], int]
    """`() -> int`: how many originals the app keeps now, for every user."""

    count_expiring: Callable[[datetime], int]
    """`(cutoff) -> int`: how many kept originals have `kept_until <= cutoff`."""

    shift: Callable[[timedelta], int]
    """`(delta) -> int`: move every kept original's `kept_until` by `delta`; how many it moved."""

    days_changed: Callable[[int], None] | None = None
    """`(days) -> None`, optional: told the new days inside the transaction that changed them."""


_registry: dict[str, KeptOriginals] = {}


def register(provider: KeptOriginals) -> None:
    """Register an app's kept originals. Registering the same label again replaces the entry."""
    _registry[provider.label] = provider


def registered() -> list[KeptOriginals]:
    """Every registered provider, in registration (i.e. ``INSTALLED_APPS``) order."""
    return list(_registry.values())


@contextmanager
def replaced(*providers: KeptOriginals) -> Generator[None]:
    """Make the registry hold exactly `providers` for the block (for tests), then put it back."""
    saved = dict(_registry)
    _registry.clear()
    try:
        for provider in providers:
            register(provider)
        yield
    finally:
        _registry.clear()
        _registry.update(saved)
