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
    """No test leaves a registered app behind (nor loses Receipts', which `ready()` registered).

    These tests are about the vendors machinery with Receipts (and the fake apps they register
    next to it) as the apps that use vendors; W-9 Tracker's own use of vendors, and the pages with
    both apps on, are tested in `apps/w9/tests`, so it is taken out here."""
    with registry.registered():
        registry.unregister('w9')
        yield
