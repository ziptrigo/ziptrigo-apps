"""Moving the vendor models out of Receipts (#360, phase 1): the tables stay, the data stays, the
content types follow. The suite runs with `--no-migrations`, so the migration pieces are called
directly with the real app registry, like Receipts' backfill test does, and the migration graph is
checked against the models with the autodetector."""

import subprocess
import sys
from importlib import import_module
from pathlib import Path

import pytest
from django.apps import apps
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.migrations.autodetector import MigrationAutodetector
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.state import ProjectState
from django.test import override_settings

from apps.receipts.models import Receipt
from apps.vendors.models import Vendor, VendorAlias

from .support import make_vendor

content_types = import_module('apps.vendors.migrations.0002_move_content_types')


def meta(model):
    return model._meta


pytestmark = [pytest.mark.django_db, pytest.mark.unit]


class TestTables:
    def test_the_models_keep_the_tables_and_constraints_receipts_made(self):
        assert meta(Vendor).db_table == 'receipts_vendor'
        assert meta(VendorAlias).db_table == 'receipts_vendoralias'
        assert {c.name for c in meta(Vendor).constraints} == {'receipts_vendor_user_name_ci'}
        assert {c.name for c in meta(VendorAlias).constraints} == {'receipts_vendor_alias_user_key'}
        assert {i.name for i in meta(Vendor).indexes} == {'receipts_ve_user_id_2e4a71_idx'}

    def test_a_vendor_and_alias_are_in_the_old_tables(self, user):
        vendor = make_vendor(user, 'ACME', vetted=True)

        with connection.cursor() as cursor:
            cursor.execute('SELECT name FROM receipts_vendor WHERE id = %s', [vendor.pk])
            assert cursor.fetchone() == ('ACME',)
            cursor.execute('SELECT key FROM receipts_vendoralias WHERE vendor_id = %s', [vendor.pk])
            assert cursor.fetchone() == ('acme',)

    def test_a_vendor_in_the_old_table_reads_through_the_new_models(self, user):
        """Rows written by the previous release (plain SQL on the same tables) are still there."""
        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO receipts_vendor (name, vetted_at, created_at, updated_at, user_id) '
                "VALUES ('Old Vendor', NULL, '2026-01-01', '2026-01-01', %s)",
                [user.pk.hex],
            )
            cursor.execute('SELECT id FROM receipts_vendor')
            (vendor_id,) = cursor.fetchone()
            cursor.execute(
                'INSERT INTO receipts_vendoralias (key, name, source, created_at, user_id, '
                "vendor_id) VALUES ('old vendor', 'Old Vendor', 'extracted', '2026-01-01', %s, %s)",
                [user.pk.hex, vendor_id],
            )

        vendor = Vendor.objects.get(pk=vendor_id)

        assert vendor.name == 'Old Vendor' and vendor.user_id == user.pk
        assert [alias.key for alias in vendor.aliases.all()] == ['old vendor']

    def test_a_receipts_vendor_reference_points_at_the_vendors_app(self):
        field = meta(Receipt).get_field('vendor_ref')

        assert field.related_model is Vendor
        assert field.remote_field.on_delete.__name__ == 'RESTRICT'
        assert field.column == 'vendor_ref_id'


def test_the_migrations_match_the_models():
    """`makemigrations --check`, in-process: nothing is left for the autodetector to add."""
    with override_settings(MIGRATION_MODULES={}):
        loader = MigrationLoader(None, ignore_no_migrations=True)
        changes = MigrationAutodetector(loader.project_state(), ProjectState.from_apps(apps))
        assert not changes.changes(graph=loader.graph)


class TestContentTypes:
    def make(self, app_label: str, model: str) -> ContentType:
        return ContentType.objects.create(app_label=app_label, model=model)

    def test_the_rows_move_keeping_their_ids_and_permissions(self):
        for model in ('vendor', 'vendoralias'):
            ContentType.objects.filter(model=model).delete()
        old = self.make('receipts', 'vendor')
        permission = Permission.objects.create(
            content_type=old, codename='view_vendor', name='Can view vendor'
        )

        content_types.to_vendors(apps, None)

        old.refresh_from_db()
        permission.refresh_from_db()
        assert (old.app_label, old.model) == ('vendors', 'vendor')
        assert permission.content_type_id == old.pk

    def test_it_reverses(self):
        ContentType.objects.filter(model='vendor').delete()
        row = self.make('vendors', 'vendor')

        content_types.to_receipts(apps, None)

        row.refresh_from_db()
        assert row.app_label == 'receipts'

    def test_a_fresh_database_has_nothing_to_move(self):
        ContentType.objects.filter(model__in=['vendor', 'vendoralias']).delete()

        content_types.to_vendors(apps, None)

        assert not ContentType.objects.filter(model__in=['vendor', 'vendoralias']).exists()

    def test_when_both_rows_exist_the_missing_permissions_move_and_the_old_row_goes(self):
        ContentType.objects.filter(model='vendor').delete()
        old, new = self.make('receipts', 'vendor'), self.make('vendors', 'vendor')
        Permission.objects.create(content_type=new, codename='view_vendor', name='Can view vendor')
        Permission.objects.create(content_type=old, codename='view_vendor', name='Can view vendor')
        Permission.objects.create(content_type=old, codename='custom', name='A custom one')

        content_types.to_vendors(apps, None)

        assert not ContentType.objects.filter(pk=old.pk).exists()
        assert set(
            Permission.objects.filter(content_type=new).values_list('codename', flat=True)
        ) == {
            'view_vendor',
            'custom',
        }


class TestContentTypesWhenBothRowsExist:
    """The old container recreated its rows between the two migrations: nothing is lost."""

    def setup_rows(self, from_label='receipts', to_label='vendors'):
        ContentType.objects.filter(model='vendor').delete()
        old = ContentType.objects.create(app_label=from_label, model='vendor')
        new = ContentType.objects.create(app_label=to_label, model='vendor')
        old_view = Permission.objects.create(
            content_type=old, codename='view_vendor', name='Can view vendor'
        )
        new_view = Permission.objects.create(
            content_type=new, codename='view_vendor', name='Can view vendor'
        )
        return old, new, old_view, new_view

    def test_a_group_with_the_old_permission_keeps_a_vendor_permission(self):
        old, new, old_view, new_view = self.setup_rows()
        group = Group.objects.create(name='Support')
        group.permissions.add(old_view)

        content_types.to_vendors(apps, None)

        assert list(group.permissions.all()) == [new_view]

    def test_a_user_with_the_old_permission_keeps_a_vendor_permission(self, user):
        old, new, old_view, new_view = self.setup_rows()
        user.user_permissions.add(old_view)

        content_types.to_vendors(apps, None)

        assert list(user.user_permissions.all()) == [new_view]

    def test_someone_who_had_both_has_the_new_one_once(self, user):
        old, new, old_view, new_view = self.setup_rows()
        group = Group.objects.create(name='Support')
        group.permissions.add(old_view, new_view)
        user.user_permissions.add(old_view, new_view)

        content_types.to_vendors(apps, None)

        assert list(group.permissions.all()) == [new_view]
        assert list(user.user_permissions.all()) == [new_view]

    def test_a_permission_only_the_old_row_has_moves_with_its_holders(self, user):
        old, new, old_view, new_view = self.setup_rows()
        custom = Permission.objects.create(content_type=old, codename='custom', name='Custom')
        user.user_permissions.add(custom)

        content_types.to_vendors(apps, None)

        custom.refresh_from_db()
        assert custom.content_type_id == new.pk
        assert list(user.user_permissions.all()) == [custom]

    def test_a_history_entry_keeps_a_content_type(self, user):
        old, new, *_ = self.setup_rows()
        entry = LogEntry.objects.create(
            user=user, content_type=old, object_id='1', object_repr='ACME', action_flag=CHANGE
        )

        content_types.to_vendors(apps, None)

        entry.refresh_from_db()
        assert entry.content_type_id == new.pk
        assert not ContentType.objects.filter(pk=old.pk).exists()

    def test_the_reverse_does_the_same_the_other_way_round(self, user):
        old, new, old_view, new_view = self.setup_rows(from_label='vendors', to_label='receipts')
        group = Group.objects.create(name='Support')
        group.permissions.add(old_view)
        entry = LogEntry.objects.create(
            user=user, content_type=old, object_id='1', object_repr='ACME', action_flag=CHANGE
        )

        content_types.to_receipts(apps, None)

        entry.refresh_from_db()
        assert list(group.permissions.all()) == [new_view]
        assert entry.content_type_id == new.pk
        assert not ContentType.objects.filter(pk=old.pk).exists()


def test_vendors_is_not_a_product():
    from apps.core.products import get_products

    assert 'vendors' not in [product.label for product in get_products()]
    assert apps.get_app_config('vendors').name == 'apps.vendors'


def test_the_import_contract_holds():
    """`lint-imports` (CI runs it through `inv lint all`): vendors sits below the products and
    above accounts."""
    binary = Path(sys.executable).parent / 'lint-imports'
    if not binary.exists():
        pytest.skip('lint-imports is not installed next to this interpreter')

    result = subprocess.run(
        [str(binary)],
        cwd=Path(__file__).resolve().parents[3],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
