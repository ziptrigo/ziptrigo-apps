"""Move the `ContentType` rows of `Vendor` and `VendorAlias` from `receipts` to `vendors` (#360).

Admin permissions (`view_vendor`, ...) and the admin's history hang off a content type; renaming the
row in place keeps its id, so every permission and group assignment keeps working. On a fresh
database there are no rows yet (they are created after the last migration) and nothing happens.

If both the old and the new row exist (the rows were created between the two migrations), the
permissions of the old row that the new one doesn't have are moved to it and the old row goes.
"""

from django.db import migrations

MODELS = ('vendor', 'vendoralias')


def move(apps, from_label: str, to_label: str) -> None:
    ContentType = apps.get_model('contenttypes', 'ContentType')
    Permission = apps.get_model('auth', 'Permission')
    for model in MODELS:
        old = ContentType.objects.filter(app_label=from_label, model=model).first()
        if old is None:
            continue
        new = ContentType.objects.filter(app_label=to_label, model=model).first()
        if new is None:
            ContentType.objects.filter(pk=old.pk).update(app_label=to_label)
            continue
        have = Permission.objects.filter(content_type=new).values_list('codename', flat=True)
        Permission.objects.filter(content_type=old).exclude(codename__in=list(have)).update(
            content_type=new
        )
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
    ]

    operations = [migrations.RunPython(to_vendors, to_receipts)]
