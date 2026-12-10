"""Fixtures for the Notes test suite. `user` overrides the root one (no password: no slow hashing).

`ImmediateBackend` (the test `TASKS` backend) runs a task inline at `.enqueue()`.
"""

from datetime import UTC, datetime

import pytest
from django.test import Client
from django.utils import timezone as dj_timezone

from apps.billing.services import add_credits

from ..models import NotesSettings
from ..services import shrinking, storage
from .factories import make_user
from .fakes import FakeNotesStorage


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch) -> FakeNotesStorage:
    """No test reaches S3: the process-wide storage of the images is an in-memory fake."""
    fake = FakeNotesStorage()
    monkeypatch.setattr(storage, '_storage', fake)
    return fake


@pytest.fixture
def unconfigured(monkeypatch, settings):
    """A site without image storage: no storage instance and no `NOTES_*` settings."""
    monkeypatch.setattr(storage, '_storage', None)
    settings.NOTES_S3_BUCKET = ''
    settings.NOTES_AWS_ACCESS_KEY_ID = ''
    settings.NOTES_AWS_SECRET_ACCESS_KEY = ''


@pytest.fixture(autouse=True)
def _no_auto_shrink(request, monkeypatch):
    """Shrinking an image after its upload is off for every test unless it is marked
    `@pytest.mark.auto_shrink`: it changes a file's key, name, type and size, which tests about
    something else check. The shrink itself (by hand, or by calling the service) is always
    available."""
    if request.node.get_closest_marker('auto_shrink') is None:
        monkeypatch.setattr(shrinking, 'wanted', lambda requested, content_type: False)


@pytest.fixture
def user(db):
    return make_user(email='testuser@example.com', name='Test User')


@pytest.fixture
def other_user(db):
    return make_user(name='Other User')


@pytest.fixture
def config(db) -> NotesSettings:
    """The settings row with 5 free notes, a creation price of 3 and a renewal of 5 per 365 days."""
    row = NotesSettings.load()
    row.free_notes = 5
    row.creation_price = 3
    row.renewal_price = 5
    row.renewal_days = 365
    row.save()
    return row


@pytest.fixture
def funded_user(user, config):
    """`user`, topped up with 100 credits."""
    add_credits(user, 100, description='Test top-up', source='test')
    return user


@pytest.fixture
def web(funded_user):
    """A test client logged in as `funded_user`."""
    client = Client()
    client.force_login(funded_user)
    return client


@pytest.fixture
def sent_emails(monkeypatch):
    """Capture what the Notes emails hand to `send_email` instead of sending anything."""
    sent: list[dict] = []
    monkeypatch.setattr(
        'apps.notes.services.emails.send_email', lambda **kwargs: sent.append(kwargs) or (1, 0)
    )
    return sent


@pytest.fixture
def freeze_now(monkeypatch):
    """`freeze_now(2026, 10, 28, 12, 0)` makes `timezone.now()` that UTC instant."""

    def freeze(year, month, day, hour=12, minute=0):
        moment = datetime(year, month, day, hour, minute, tzinfo=UTC)
        monkeypatch.setattr(dj_timezone, 'now', lambda: moment)
        return moment

    return freeze


def balance(user) -> int:
    from apps.billing.services import get_balance

    return get_balance(user)
