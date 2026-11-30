"""Fixtures for the vendors test suite. `user` comes from the root `conftest.py`."""

import pytest

from apps.receipts.tests.conftest import (  # noqa: F401 -- fixtures for the page tests
    fake_ai,
    fake_storage,
    funded_user,
    make_receipt,
    other_user,
    web,
)
from apps.vendors import registry


@pytest.fixture(autouse=True)
def _restore_registry():
    """No test leaves a registered app behind (nor loses Receipts', which `ready()` registered)."""
    with registry.registered():
        yield
