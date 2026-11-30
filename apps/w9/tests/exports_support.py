"""Helpers the export tests share (`test_exports.py`, `test_views_exports.py`)."""

import io
import zipfile

import pytest
from django.utils import timezone

from apps.vendors.models import Vendor

from ..models import ExportStatus, W9Account, W9Export, W9Settings
from ..services import exports as svc
from ..services import get_account

PRICE = 3

#: Where `three`'s W-9s go in the zips.
PATHS = {
    'Acme/Acme Inc - undated.pdf',
    'No vendor/Loose LLC - undated.pdf',
    'Northwind/Northwind Studio LLC - 2026-03-04.pdf',
}


@pytest.fixture(autouse=True)
def price(db):
    config = W9Settings.load()
    config.export_price_per_file = PRICE
    config.save()
    return config


@pytest.fixture
def freeze(funded_user):
    """Freeze `funded_user`'s W-9 account (storage unpaid)."""
    get_account(funded_user)
    W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())


@pytest.fixture
def sent_emails(monkeypatch):
    """Capture what the W-9 emails hand to `send_email` instead of sending anything."""
    sent: list[dict] = []
    monkeypatch.setattr(
        'apps.w9.services.emails.send_email', lambda **kwargs: sent.append(kwargs) or (1, 0)
    )
    return sent


@pytest.fixture
def three(make_ready, make_w9):
    """Three live W-9s: a ready one under Northwind, one that needs review under Acme (no signing
    date) and one filed under no vendor."""
    return [
        make_ready('Northwind Studio LLC', vendor='Northwind', data=b'north-' * 5),
        make_ready(
            'Acme Inc',
            vendor='Acme',
            status='needs_review',
            signed_on=None,
            tin_last4='0921',
            tin_type='ssn',
            data=b'acme-' * 5,
        ),
        make_w9(
            legal_name='Loose LLC',
            tin_last4='',
            tax_classification='',
            llc_tax_class='',
            data=b'loose-' * 5,
        ),
    ]


def build_all(export: W9Export) -> None:
    """Run every part, in the order the service chooses (what the chain of tasks does)."""
    while (number := svc.next_part_to_build(export)) is not None:
        W9Export.objects.filter(pk=export.pk).update(lease_until=None)
        svc.build_part.call(str(export.pk), number)
        export.refresh_from_db()
        if export.status != ExportStatus.BUILDING:
            break


def zip_of(fake_storage, export: W9Export, number: int) -> zipfile.ZipFile:
    part = export.parts.get(number=number)
    return zipfile.ZipFile(io.BytesIO(fake_storage.objects[part.key]))


def csv_rows(fake_storage, export: W9Export, name: str = 'w9s.csv') -> list[list[str]]:
    import csv

    text = zip_of(fake_storage, export, 1).read(name).decode('utf-8')
    return list(csv.reader(io.StringIO(text, newline='')))


def make_export(user, export_range=None, **kwargs) -> W9Export:
    return svc.create_export(user, export_range, expected_cost=kwargs.pop('cost', None))


def vendor_named(user, name: str) -> Vendor:
    return Vendor.objects.get(user=user, name=name)
