"""How long originals of shrunk files are kept moves to `CoreSettings.original_retention_days`
(issue #403), one site-wide setting shared with the other apps that shrink files.

The value `ReceiptsSettings.original_retention_days` holds is copied there. The Receipts column
stays (unused, not editable) for one release: the previous container still reads it while this
deploy migrates (the #102 lesson); a later migration drops it with a normal `RemoveField`.
"""

import django.core.validators
from django.db import migrations, models


def copy_to_core(apps, schema_editor):
    """Copy the Receipts value into the core row, creating that row if it is missing. Nothing to
    do when there is no Receipts row (a fresh database: core's default, 30, is Receipts' too)."""
    receipts = apps.get_model('receipts', 'ReceiptsSettings').objects.filter(pk=1).first()
    if receipts is None:
        return
    core = apps.get_model('core', 'CoreSettings')
    row, _ = core.objects.get_or_create(pk=1)
    row.original_retention_days = receipts.original_retention_days
    row.save(update_fields=['original_retention_days'])


def copy_back(apps, schema_editor):
    core = apps.get_model('core', 'CoreSettings').objects.filter(pk=1).first()
    if core is None:
        return
    receipts = apps.get_model('receipts', 'ReceiptsSettings')
    receipts.objects.filter(pk=1).update(original_retention_days=core.original_retention_days)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0006_original_retention_days'),
        ('receipts', '0015_drop_account_retention'),
    ]

    operations = [
        migrations.AlterField(
            model_name='receiptssettings',
            name='original_retention_days',
            field=models.PositiveSmallIntegerField(db_default=30, default=30, editable=False, help_text='Unused: how long originals are kept is CoreSettings.original_retention_days. Dropped in a later release.', validators=[django.core.validators.MaxValueValidator(365)], verbose_name='Keep originals for (days)'),
        ),
        migrations.RunPython(copy_to_core, copy_back),
    ]
