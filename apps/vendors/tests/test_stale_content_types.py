"""`vendors.0003`: the stale `receipts | vendor` / `vendoralias` content types the previous release
may recreate are removed, but never one that has permissions. The suite runs with `--no-migrations`,
so the function is called directly with the real app registry."""

from importlib import import_module

import pytest
from django.apps import apps
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType

migration = import_module('apps.vendors.migrations.0003_drop_stale_content_types')

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def stale_exists(model='vendor') -> bool:
    return ContentType.objects.filter(app_label='receipts', model=model).exists()


@pytest.fixture
def stale():
    ContentType.objects.filter(model__in=['vendor', 'vendoralias']).delete()
    return {
        model: ContentType.objects.create(app_label='receipts', model=model)
        for model in ('vendor', 'vendoralias')
    }


def test_both_stale_rows_are_removed(stale):
    migration.drop_stale(apps, None)

    assert not stale_exists('vendor') and not stale_exists('vendoralias')


def test_a_row_with_permissions_stays(stale):
    Permission.objects.create(content_type=stale['vendor'], codename='view_vendor', name='View')

    migration.drop_stale(apps, None)

    assert stale_exists('vendor')
    assert not stale_exists('vendoralias')


def test_the_vendors_rows_are_never_touched(stale):
    current = ContentType.objects.create(app_label='vendors', model='vendor')
    Permission.objects.create(content_type=current, codename='view_vendor', name='View')

    migration.drop_stale(apps, None)

    assert ContentType.objects.filter(pk=current.pk).exists()
    assert Permission.objects.filter(content_type=current).exists()


def test_history_moves_to_the_vendors_row_before_the_stale_one_goes(stale, user):
    current = ContentType.objects.create(app_label='vendors', model='vendor')
    entry = LogEntry.objects.create(
        user=user,
        content_type=stale['vendor'],
        object_id='1',
        object_repr='ACME',
        action_flag=CHANGE,
    )

    migration.drop_stale(apps, None)

    entry.refresh_from_db()
    assert entry.content_type_id == current.pk
    assert not stale_exists('vendor')


def test_a_row_with_history_and_nowhere_to_move_it_stays(stale, user):
    entry = LogEntry.objects.create(
        user=user,
        content_type=stale['vendor'],
        object_id='1',
        object_repr='ACME',
        action_flag=CHANGE,
    )

    migration.drop_stale(apps, None)

    entry.refresh_from_db()
    assert entry.content_type_id == stale['vendor'].pk
    assert stale_exists('vendor')


def test_running_it_twice_or_on_a_clean_database_is_fine():
    ContentType.objects.filter(app_label='receipts', model__in=['vendor', 'vendoralias']).delete()

    migration.drop_stale(apps, None)
    migration.drop_stale(apps, None)


def test_the_reverse_is_a_no_op(stale):
    operation = migration.Migration.operations[0]

    assert operation.reverse_code is migration.migrations.RunPython.noop
