"""Remove the stale `receipts | vendor` and `receipts | vendoralias` content types (#360, phase 2).

`vendors.0002` moved those rows to the `vendors` app, but a container still running the previous
release may have recreated them afterwards (it creates the content type of a model it knows when
it needs one). They are harmless, and this removes them, but **only a row nothing hangs off**: one
that has permissions is left alone (somebody may hold them, and a row that is in use is not
stale). The admin's history entries of a removed row are re-pointed to the `vendors` row first (a
row that has history and no `vendors` row to take it is kept, so no entry loses its model).

Reversible as a no-op: the stale rows are not wanted back.
"""

from django.conf import settings
from django.db import migrations

MODELS = ('vendor', 'vendoralias')


def drop_stale(apps, schema_editor) -> None:
    ContentType = apps.get_model('contenttypes', 'ContentType')
    Permission = apps.get_model('auth', 'Permission')
    try:
        LogEntry = apps.get_model('admin', 'LogEntry')
    except LookupError:  # the admin isn't installed: no history
        LogEntry = None
    for model in MODELS:
        stale = ContentType.objects.filter(app_label='receipts', model=model).first()
        if stale is None or Permission.objects.filter(content_type=stale).exists():
            continue
        if LogEntry is not None and LogEntry.objects.filter(content_type=stale).exists():
            current = ContentType.objects.filter(app_label='vendors', model=model).first()
            if current is None:
                continue
            LogEntry.objects.filter(content_type=stale).update(content_type=current)
        stale.delete()


class Migration(migrations.Migration):
    dependencies = [
        ('vendors', '0002_move_content_types'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('auth', '0001_initial'),
        ('admin', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [migrations.RunPython(drop_stale, migrations.RunPython.noop)]
