"""Fixtures for the W-9 Tracker test suite. `user` comes from the root `conftest.py`.

`fake_storage` is autouse (and installs the process-wide storage, which also turns
`is_configured()` on), so no test can reach the network by accident. A test of the unconfigured
site uses `unconfigured`. Remember that the test `TASKS` backend is `ImmediateBackend`: a task runs
inline at `.enqueue()` and its exceptions are swallowed, so assert on database state, and use
`django_capture_on_commit_callbacks(execute=True)` around anything queued on commit.
"""

from datetime import UTC, datetime

import pytest
from django.utils import timezone as dj_timezone

from apps.billing.services import add_credits
from apps.vendors import registry

from ..models import W9Form, W9Status
from ..services import ai, storage
from .fakes import FakeW9Reader, FakeW9Storage


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch) -> FakeW9Storage:
    fake = FakeW9Storage()
    monkeypatch.setattr(storage, '_storage', fake)
    return fake


@pytest.fixture(autouse=True)
def _no_reading(monkeypatch, settings):
    """Reading is off unless a test asks (`reader`): no installed client and no key or model, so
    an upload completes to `needs_review` (the 3a flow) and nothing can reach the network, whatever
    the developer's own `.env.local` holds."""
    monkeypatch.setattr(ai, '_client', None)
    settings.OPENAI_API_KEY = ''
    settings.OPENAI_W9_MODEL = ''


@pytest.fixture
def reader(monkeypatch) -> FakeW9Reader:
    """Reading on, answered by a `FakeW9Reader` (set `.default` or fill `.queue`)."""
    fake = FakeW9Reader()
    monkeypatch.setattr(ai, '_client', fake)
    return fake


@pytest.fixture
def unconfigured(monkeypatch, settings):
    """W-9 storage as it is on a site whose bucket isn't set up."""
    monkeypatch.setattr(storage, '_storage', None)
    settings.W9_S3_BUCKET = ''
    settings.W9_AWS_ACCESS_KEY_ID = ''
    settings.W9_AWS_SECRET_ACCESS_KEY = ''


@pytest.fixture(autouse=True)
def _restore_registry():
    """No test leaves a registered app behind (nor loses the ones `ready()` registered)."""
    with registry.registered():
        yield


@pytest.fixture
def funded_user(user):
    """`user`, topped up with credits."""
    add_credits(user, 100, description='Test top-up', source='test')
    return user


@pytest.fixture
def web(client, funded_user):
    """A test client logged in as `funded_user`."""
    client.force_login(funded_user)
    return client


@pytest.fixture
def other_user(db):
    from apps.receipts.tests.factories import make_user

    return make_user()


@pytest.fixture
def make_w9(funded_user, fake_storage):
    """Create a stored, uploaded `W9Form` for `funded_user` (status `needs_review` unless given),
    with its bytes in the fake bucket."""

    def _make(**kwargs) -> W9Form:
        return create_w9(funded_user, fake_storage, **kwargs)

    return _make


def create_w9(user, fake_storage, *, data: bytes = b'%PDF-1.4 w9', **fields) -> W9Form:
    from ..services.accounts import add_stored_bytes, get_account
    from ..services.storage import file_key

    get_account(user)
    fields.setdefault('status', W9Status.NEEDS_REVIEW)
    fields.setdefault('uploaded', True)
    fields.setdefault('content_type', 'application/pdf')
    fields.setdefault('original_filename', 'w9.pdf')
    form = W9Form(user=user, size_bytes=len(data), **fields)
    form.file_key = file_key(user.pk, form.pk)
    form.save()
    fake_storage.seed(form.file_key, data)
    add_stored_bytes(user.pk, len(data))
    return form


@pytest.fixture
def freeze_now(monkeypatch):
    """`freeze_now(2026, 10, 28, 12, 0)` makes `timezone.now()` that UTC instant."""

    def freeze(year, month, day, hour=12, minute=0):
        moment = datetime(year, month, day, hour, minute, tzinfo=UTC)
        monkeypatch.setattr(dj_timezone, 'now', lambda: moment)
        return moment

    return freeze


@pytest.fixture
def make_receipt(funded_user):
    """A Receipts receipt of `funded_user` under a vendor, for the "what do we do with this
    vendor?" questions: processed, live, with an amount, by default."""
    from datetime import date
    from decimal import Decimal

    from apps.receipts.models import ReceiptStatus
    from apps.receipts.tests.factories import create_receipt
    from apps.receipts.tests.fakes import FakeReceiptsStorage

    def _make(vendor, *, amount='10.00', currency='USD', day=date(2026, 3, 1), **fields):
        fields.setdefault('status', ReceiptStatus.PROCESSED)
        return create_receipt(
            funded_user,
            FakeReceiptsStorage(),  # (unused: nothing is stored)
            store=False,
            count_bytes=False,
            vendor_ref=vendor,
            vendor=vendor.name,
            amount=Decimal(amount),
            currency=currency,
            receipt_date=day,
            **fields,
        )

    return _make


@pytest.fixture
def make_ready(funded_user, make_w9):
    """Create a *ready* W-9 of `funded_user` (a vendor and a legal name, an EIN ending in 4417),
    the kind that can be sent to accounting. `make_ready('Northwind Studio LLC', vendor='Northwind')`;
    every other field can be overridden."""
    from datetime import date

    from apps.receipts.tests.factories import create_vendor

    def _make(legal_name: str = 'Northwind Studio LLC', *, vendor: str | None = None, **fields):
        from apps.vendors.models import Vendor

        name = vendor or legal_name.removesuffix(' LLC')
        found = Vendor.objects.filter(user=funded_user, name=name).first()
        fields.setdefault('vendor', found or create_vendor(funded_user, name, vetted=True))
        fields.setdefault('status', W9Status.READY)
        fields.setdefault('tax_classification', 'llc')
        fields.setdefault('llc_tax_class', 's')
        fields.setdefault('tin_type', 'ein')
        fields.setdefault('tin_last4', '4417')
        fields.setdefault('signed_on', date(2026, 3, 4))
        return make_w9(legal_name=legal_name, **fields)

    return _make
