"""How long the originals of shrunk files are kept is the site's setting on the Core settings page
(issues #391 and #403). The setting and its page are tested in `apps/core/tests/test_retention.py`
with fake apps; this is Receipts' side: its kept originals follow a change (next to another app's),
its own settings page points at the core one, and the migrations that moved the setting."""

from datetime import timedelta
from importlib import import_module

import pytest
from django.apps import apps
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from apps.core import kept_originals
from apps.core.models import CoreSettings
from apps.core.services import retention

from ..models import Receipt, ReceiptsSettings, ReceiptStatus
from ..services import shrinking
from . import shrink_samples
from .conftest import keep_originals


def core_url() -> str:
    return reverse('custom_admin:core_coresettings_change', args=[1])


def core_form(**changes) -> dict:
    row = CoreSettings.load()
    data = {
        field.name: getattr(row, field.name)
        for field in CoreSettings._meta.fields  # ty: ignore[missing-attribute]
        if field.name != 'id'
    }
    data.update(changes)
    return data


@pytest.fixture
def staff(db, client, admin_user):
    CoreSettings.load()
    client.force_login(admin_user)
    return client


@pytest.fixture
def kept(make_receipt):
    """A receipt whose file was shrunk, its original kept for 30 days."""
    receipt = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
    shrinking.shrink_page(receipt.pk, 1)
    receipt.refresh_from_db()
    assert receipt.kept_file_key
    return receipt


class TestReceiptsFollowsTheSetting:
    def test_receipts_is_registered(self):
        labels = [use.label for use in kept_originals.registered()]
        assert labels.count('receipts') == 1

    def test_the_count_and_the_expiring_count(self, kept):
        assert retention.kept_original_count() >= 1
        assert retention.originals_expiring(40) == 0
        Receipt.objects.filter(pk=kept.pk).update(kept_until=timezone.now() + timedelta(days=10))
        assert retention.originals_expiring(9) >= 1

    def test_a_change_moves_receipts_and_another_apps_originals(self, kept):
        class Other:
            dates = [timezone.now() + timedelta(days=10)]

            @classmethod
            def shift(cls, delta):
                cls.dates = [d + delta for d in cls.dates]
                return len(cls.dates)

        other = kept_originals.KeptOriginals(
            label='other',
            count_kept=lambda: len(Other.dates),
            count_expiring=lambda cutoff: sum(d <= cutoff for d in Other.dates),
            shift=Other.shift,
        )
        before = kept.kept_until
        with kept_originals.replaced(shrinking.KEPT_ORIGINALS, other):
            assert retention.set_retention(10) == 2  # one receipt file and the other app's
        kept.refresh_from_db()
        assert kept.kept_until == before - timedelta(days=20)
        assert abs(Other.dates[0] - (timezone.now() - timedelta(days=10))) < timedelta(minutes=1)

    def test_the_unused_receipts_column_follows_the_core_value(self, kept):
        ReceiptsSettings.load()
        with kept_originals.replaced(shrinking.KEPT_ORIGINALS):
            retention.set_retention(12)
        assert ReceiptsSettings.load().original_retention_days == 12

    def test_a_shrink_reads_the_days_with_the_locking_read(self, make_receipt, monkeypatch):
        seen = []
        monkeypatch.setattr(shrinking, 'locked_retention_days', lambda: seen.append(1) or 3)
        receipt = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        shrinking.shrink_page(receipt.pk, 1)
        receipt.refresh_from_db()
        assert seen
        assert receipt.kept_until - receipt.updated_at < timedelta(days=4)

    def test_the_core_page_moves_the_receipts_originals(self, staff, kept):
        before = kept.kept_until
        response = staff.post(core_url(), core_form(original_retention_days=10))
        assert response.status_code == 302
        kept.refresh_from_db()
        assert kept.kept_until == before - timedelta(days=20)
        infos = [str(m) for m in get_messages(response.wsgi_request)]
        assert (
            'The 1 original kept now is kept for 10 days from when each file was shrunk.' in infos
        )

    def test_0_with_the_box_ticked_expires_them_for_the_next_run(self, staff, kept):
        response = staff.post(
            core_url(), core_form(original_retention_days=0, confirm_no_undo='on')
        )
        assert response.status_code == 302
        kept.refresh_from_db()
        assert kept.kept_until is not None and kept.kept_until <= timezone.now()
        assert shrinking.purge_expired_originals() == 1


class TestTheReceiptsSettingsPage:
    def url(self) -> str:
        return reverse('custom_admin:receipts_receiptssettings_change', args=[1])

    def test_it_points_to_the_core_page_and_has_no_field(self, staff):
        ReceiptsSettings.load()
        keep_originals(12)
        content = staff.get(self.url()).content.decode()
        assert 'name="original_retention_days"' not in content
        assert 'name="confirm_no_undo"' not in content
        assert 'Keep originals for' in content
        assert '12 days' in content
        assert reverse('custom_admin:core_coresettings_changelist') in content

    def test_it_says_one_day_in_the_singular(self, staff):
        ReceiptsSettings.load()
        keep_originals(1)
        assert '1 day:' in staff.get(self.url()).content.decode()


class TestTheMigrations:
    def test_kept_dates_are_reset_to_shrunk_at_plus_30_days(self, kept):
        """Migration 0014 dates every kept original by the site's 30 days, whatever its account
        had chosen (the suite runs with `--no-migrations`, so the function is called directly)."""
        migration = import_module('apps.receipts.migrations.0014_retention_in_settings')
        shrunk_at = timezone.now() - timedelta(days=5)
        Receipt.objects.filter(pk=kept.pk).update(
            kept_until=shrunk_at + timedelta(days=365),
            shrink={**kept.shrink, 'at': shrunk_at.isoformat()},
        )
        migration.reset_kept_until(apps, None)
        kept.refresh_from_db()
        assert kept.kept_until == shrunk_at + timedelta(days=30)

    def test_0015_drops_the_old_account_column(self):
        """Migration 0015 is exactly the drop of the account's unused column, and the model no
        longer has the field (the suite runs with `--no-migrations`, so the migration's operations
        are checked directly)."""
        from django.core.exceptions import FieldDoesNotExist
        from django.db import migrations

        from ..models import ReceiptsAccount

        migration = import_module('apps.receipts.migrations.0015_drop_account_retention').Migration
        assert migration.dependencies == [('receipts', '0014_retention_in_settings')]
        [operation] = migration.operations
        assert isinstance(operation, migrations.RemoveField)
        assert (operation.model_name, operation.name) == (
            'receiptsaccount',
            'original_retention_days',
        )
        with pytest.raises(FieldDoesNotExist):
            ReceiptsAccount._meta.get_field('original_retention_days')  # ty: ignore[missing-attribute]

    def test_0016_depends_on_core_and_keeps_the_column_unused(self):
        from django.db import migrations

        migration = import_module('apps.receipts.migrations.0016_retention_to_core').Migration
        assert ('core', '0006_original_retention_days') in migration.dependencies
        assert ('receipts', '0015_drop_account_retention') in migration.dependencies
        alter, run = migration.operations
        assert isinstance(alter, migrations.AlterField) and isinstance(run, migrations.RunPython)
        assert alter.field.editable is False  # Unused for one release, not dropped.
        assert run.reverse_code is not None  # Reversible.

    def test_0016_copies_the_receipts_value_into_core(self, db):
        migration = import_module('apps.receipts.migrations.0016_retention_to_core')
        ReceiptsSettings.load()
        ReceiptsSettings.objects.filter(pk=1).update(original_retention_days=12)
        CoreSettings.objects.all().delete()  # No core row yet: it is created.
        migration.copy_to_core(apps, None)
        assert CoreSettings.load().original_retention_days == 12
        assert CoreSettings.objects.count() == 1

    def test_0016_overwrites_an_existing_core_row(self, db):
        migration = import_module('apps.receipts.migrations.0016_retention_to_core')
        ReceiptsSettings.load()
        ReceiptsSettings.objects.filter(pk=1).update(original_retention_days=0)
        keep_originals(30)
        migration.copy_to_core(apps, None)
        assert CoreSettings.load().original_retention_days == 0

    def test_0016_does_nothing_without_a_receipts_row(self, db):
        migration = import_module('apps.receipts.migrations.0016_retention_to_core')
        ReceiptsSettings.objects.all().delete()
        keep_originals(45)
        migration.copy_to_core(apps, None)
        assert CoreSettings.load().original_retention_days == 45

    def test_0016_copies_back_when_reversed(self, db):
        migration = import_module('apps.receipts.migrations.0016_retention_to_core')
        ReceiptsSettings.load()
        keep_originals(8)
        migration.copy_back(apps, None)
        assert ReceiptsSettings.load().original_retention_days == 8
