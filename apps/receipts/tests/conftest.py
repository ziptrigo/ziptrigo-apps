"""Fixtures for the receipts test suite. `user` comes from the root `conftest.py`.

Two are autouse so no test can reach the network by accident: the S3 storage and the AI client are
replaced with in-memory fakes. Remember that the test `TASKS` backend is `ImmediateBackend`: a task
runs inline at `.enqueue()` and its exceptions are swallowed, so assert on database state, and use
`django_capture_on_commit_callbacks(execute=True)` around anything that queues work `on_commit`.
"""

import pytest

from apps.billing.models import BillingSettings
from apps.billing.services import add_credits
from apps.core.models import CoreSettings

from ..models import Receipt, ReceiptsSettings
from ..services import ai, storage
from ..services.accounts import get_account
from .fakes import FakeAIClient, FakeReceiptsStorage


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch) -> FakeReceiptsStorage:
    fake = FakeReceiptsStorage()
    monkeypatch.setattr(storage, '_storage', fake)
    return fake


@pytest.fixture(autouse=True)
def fake_ai(monkeypatch) -> FakeAIClient:
    fake = FakeAIClient()
    monkeypatch.setattr(ai, '_client', fake)
    return fake


@pytest.fixture(autouse=True)
def _no_auto_merge(request, monkeypatch):
    """The automatic merge (issue #383) is off for every test unless it is marked
    `@pytest.mark.auto_merge`: the fake AI reads every file the same way, so receipts made side by
    side would otherwise merge and surprise tests that are about something else."""
    if request.node.get_closest_marker('auto_merge') is None:
        from ..services import auto_merge

        monkeypatch.setattr(auto_merge, 'is_enabled', lambda config: False)


@pytest.fixture(autouse=True)
def _no_auto_shrink(request, monkeypatch):
    """Shrinking a receipt's files after it has been read (issue #391) is off for every test
    unless it is marked `@pytest.mark.auto_shrink`: it changes a file's key, type and size, which
    tests that are about something else check. The shrink itself (by hand) stays available."""
    if request.node.get_closest_marker('auto_shrink') is None:
        from ..services import shrinking

        monkeypatch.setattr(shrinking, 'queue_after_reading', lambda receipt_id: None)


@pytest.fixture
def sent_emails(monkeypatch):
    """Capture what the receipts emails hand to `send_email` instead of sending anything."""
    sent: list[dict] = []
    monkeypatch.setattr(
        'apps.receipts.services.emails.send_email', lambda **kwargs: sent.append(kwargs) or (1, 0)
    )
    return sent


@pytest.fixture
def receipts_settings(db) -> ReceiptsSettings:
    return ReceiptsSettings.load()


def keep_originals(days: int) -> None:
    """Set the site's "Keep originals for" (issue #391, core's setting since #403) without moving
    the kept originals' dates, as a test's starting point (`retention.set_retention` moves them)."""
    CoreSettings.load()
    CoreSettings.objects.filter(pk=1).update(original_retention_days=days)


@pytest.fixture
def billing_settings(db) -> BillingSettings:
    return BillingSettings.load()


@pytest.fixture
def funded_user(user):
    """`user`, topped up with credits."""
    add_credits(user, 100, description='Test top-up', source='test')
    return user


@pytest.fixture
def account(funded_user):
    return get_account(funded_user)


@pytest.fixture
def make_receipt(funded_user, fake_storage):
    """Create a stored, uploaded `Receipt` for `funded_user` (status `received` unless given)
    with `data` in the fake bucket. Does not queue processing."""
    from .factories import create_receipt

    def _make(**kwargs) -> Receipt:
        return create_receipt(funded_user, fake_storage, **kwargs)

    return _make


@pytest.fixture
def web(client, funded_user):
    """A test client logged in as `funded_user`."""
    client.force_login(funded_user)
    return client


@pytest.fixture
def all_dates(client):
    """Make `client` ask the dashboard for every date unless the request names a date range.

    The dashboard opens on the last 30 days and never shows an undated receipt then, which most
    tests of the list are not about. A request that passes its own `date_range` (even an empty
    one, which means "none given") is left as it is.
    """
    from django.urls import reverse

    paths = {reverse('receipts:dashboard'), reverse('receipts:list')}
    original = client.get

    def get(path, data=None, *args, **extra):
        if path in paths:
            data = dict(data or {})
            if not {'date_range', 'date_from', 'date_to'} & data.keys():
                data['date_range'] = 'any'
        return original(path, data, *args, **extra)

    client.get = get
    return client


@pytest.fixture
def other_user(db):
    from .factories import make_user

    return make_user()


@pytest.fixture
def freeze(funded_user):
    """Freeze `funded_user`'s receipts account (storage unpaid)."""
    from django.utils import timezone

    from ..models import ReceiptsAccount
    from ..services.accounts import get_account

    get_account(funded_user)
    ReceiptsAccount.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())
