"""The vendors migrations run for real: unapplied and applied again with the data in place.

The suite runs with `--no-migrations`, so the test database has the final schema and no migration
history. This test writes the history (every migration applied, like a deployed database), migrates
`vendors` and `receipts.0007` back and forth with `MigrationExecutor` and checks that a vendor, its
alias, a receipt linked to it and a group's `view_vendor` permission survive each way. The two
migrations only move state and content types, so they change no schema (going back past `receipts.0007`
also undoes the later receipts migrations, which do, so the receipt is read back with the old model);
whatever happens, the test leaves the database migrated to the latest and without the history it wrote."""

import pytest
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings

from apps.receipts.models import Receipt
from apps.vendors.models import Vendor, VendorAlias

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.unit]

BEFORE = [('receipts', '0006_exports'), ('vendors', None)]


def migrate(targets) -> MigrationExecutor:
    """Migrate to `targets` (an executor built afresh, so it reads what is recorded now)."""
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return MigrationExecutor(connection)


def to_latest() -> None:
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def test_the_data_survives_migrating_back_and_forward(user):
    with override_settings(MIGRATION_MODULES={}):
        recorder = MigrationExecutor(connection).recorder
        recorder.ensure_schema()
        wrote_history = not recorder.applied_migrations()
        if wrote_history:
            for key in MigrationExecutor(connection).loader.graph.nodes:
                recorder.record_applied(*key)
        try:
            executor = migrate(BEFORE)
            applied = set(executor.recorder.applied_migrations())
            assert not any(app == 'vendors' for app, _ in applied)
            assert ('receipts', '0007_vendors_moved') not in applied

            old = executor.loader.project_state(BEFORE[:1]).apps
            OldVendor, OldAlias = (
                old.get_model('receipts', 'Vendor'),
                old.get_model('receipts', 'VendorAlias'),
            )
            OldReceipt = old.get_model('receipts', 'Receipt')
            vendor = OldVendor.objects.create(user_id=user.pk, name='ACME')
            OldAlias.objects.create(
                user_id=user.pk, vendor=vendor, key='acme', name='ACME', source='user'
            )
            receipt = OldReceipt.objects.create(user_id=user.pk, vendor='ACME', vendor_ref=vendor)
            # The old release's content type, with the permission a group was given.
            content_type, _ = ContentType.objects.get_or_create(
                app_label='receipts', model='vendor'
            )
            permission, _ = Permission.objects.get_or_create(
                content_type=content_type,
                codename='view_vendor',
                defaults={'name': 'Can view vendor'},
            )
            group = Group.objects.create(name='Support')
            group.permissions.add(permission)

            migrate(executor.loader.graph.leaf_nodes())

            assert Vendor.objects.get(pk=vendor.pk).name == 'ACME'
            assert [a.key for a in VendorAlias.objects.filter(vendor_id=vendor.pk)] == ['acme']
            assert Receipt.objects.get(pk=receipt.pk).vendor_ref_id == vendor.pk
            assert group.permissions.get(codename='view_vendor').content_type.app_label == 'vendors'

            migrate(BEFORE)

            # (The old schema: the current model has columns later migrations add.)
            assert OldReceipt.objects.get(pk=receipt.pk).vendor == 'ACME'
            with connection.cursor() as cursor:
                cursor.execute('SELECT name FROM receipts_vendor WHERE id = %s', [vendor.pk])
                assert cursor.fetchone() == ('ACME',)
            assert (
                group.permissions.get(codename='view_vendor').content_type.app_label == 'receipts'
            )

            to_latest()
            assert Receipt.objects.get(pk=receipt.pk).vendor_ref_id == vendor.pk
        finally:
            to_latest()
            if wrote_history:
                MigrationExecutor(connection).recorder.flush()
