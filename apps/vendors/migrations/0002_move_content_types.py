"""Move the `ContentType` rows of `Vendor` and `VendorAlias` from `receipts` to `vendors` (#360).

Admin permissions (`view_vendor`, ...) and the admin's history hang off a content type; renaming the
row in place keeps its id, so every permission, group and user assignment and history entry keeps
working. On a fresh database there are no rows yet (they are created after the last migration) and
nothing happens.

If both the old and the new row exist (the rows were created between the two migrations, say by a
container still running the previous release), nothing may be lost when the old row goes:

* a permission of the old row that the new row lacks moves to it;
* a permission both have is the new row's: every group and user that had the old one gets the new
  one (no duplicates), then the old one goes;
* the admin's history entries of the old row are re-pointed to the new one.

The reverse does the same the other way round.
"""

from django.conf import settings
from django.db import migrations

MODELS = ('vendor', 'vendoralias')


def _repoint_assignments(through, old_permission, new_permission) -> None:
    """Whoever holds `old_permission` through `through` (groups' or users' permissions) holds
    `new_permission` instead, once."""
    owner = next(
        field.attname
        for field in through._meta.fields
        if field.is_relation and field.name != 'permission'
    )
    owner_ids = list(
        through.objects.filter(permission=old_permission).values_list(owner, flat=True)
    )
    for owner_id in owner_ids:
        through.objects.get_or_create(**{owner: owner_id, 'permission': new_permission})
    through.objects.filter(permission=old_permission).delete()


def _assignment_tables(apps) -> list:
    Group = apps.get_model('auth', 'Group')
    User = apps.get_model(*settings.AUTH_USER_MODEL.split('.'))
    return [
        Group._meta.get_field('permissions').remote_field.through,
        User._meta.get_field('user_permissions').remote_field.through,
    ]


def move(apps, from_label: str, to_label: str) -> None:
    ContentType = apps.get_model('contenttypes', 'ContentType')
    Permission = apps.get_model('auth', 'Permission')
    try:
        LogEntry = apps.get_model('admin', 'LogEntry')
    except LookupError:  # the admin isn't installed: no history to move
        LogEntry = None
    for model in MODELS:
        old = ContentType.objects.filter(app_label=from_label, model=model).first()
        if old is None:
            continue
        new = ContentType.objects.filter(app_label=to_label, model=model).first()
        if new is None:
            ContentType.objects.filter(pk=old.pk).update(app_label=to_label)
            continue
        by_codename = {
            permission.codename: permission for permission in Permission.objects.filter(content_type=new)
        }
        tables = _assignment_tables(apps)
        for permission in Permission.objects.filter(content_type=old):
            kept = by_codename.get(permission.codename)
            if kept is None:
                Permission.objects.filter(pk=permission.pk).update(content_type=new)
                continue
            for through in tables:
                _repoint_assignments(through, permission, kept)
            permission.delete()
        if LogEntry is not None:
            LogEntry.objects.filter(content_type=old).update(content_type=new)
        old.delete()


def to_vendors(apps, schema_editor) -> None:
    move(apps, 'receipts', 'vendors')


def to_receipts(apps, schema_editor) -> None:
    move(apps, 'vendors', 'receipts')


class Migration(migrations.Migration):
    dependencies = [
        ('vendors', '0001_initial'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('auth', '0001_initial'),
        ('admin', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [migrations.RunPython(to_vendors, to_receipts)]
