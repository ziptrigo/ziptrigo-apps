"""Fixtures for the vendors test suite. `user` comes from the root `conftest.py`."""

import pytest

from apps.vendors import registry


@pytest.fixture(autouse=True)
def _restore_registry():
    """No test leaves a registered app behind (nor loses Receipts', which `ready()` registered)."""
    with registry.registered():
        yield
