"""How long the originals of shrunk files are kept becomes one site-wide setting (issue #391):
`ReceiptsSettings.original_retention_days`, edited in the admin, instead of a choice on each
account.

`ReceiptsAccount.original_retention_days` stays (unused, not editable) for one release: the
previous container reads it while this deploy migrates (the #102 lesson); a later migration drops
it with a normal `RemoveField`.

The originals kept now were dated by their account's own choice, so their `kept_until` is reset to
"when the page was shrunk + 30 days" (the new setting's default): from here on a change of the
setting moves every one of them by the same difference.
"""

import django.core.validators
from datetime import datetime, timedelta

from django.db import migrations, models

#: The new setting's default, which every kept original is dated by.
DAYS = 30


def reset_kept_until(apps, schema_editor):
    for name in ('Receipt', 'ReceiptPage'):
        model = apps.get_model('receipts', name)
        rows = model.objects.filter(kept_until__isnull=False).exclude(kept_file_key='')
        changed = []
        for row in rows.only('pk', 'shrink', 'kept_until').iterator(chunk_size=500):
            try:
                shrunk_at = datetime.fromisoformat((row.shrink or {})['at'])
            except KeyError, TypeError, ValueError:
                continue
            row.kept_until = shrunk_at + timedelta(days=DAYS)
            changed.append(row)
            if len(changed) >= 500:
                model.objects.bulk_update(changed, ['kept_until'])
                changed = []
        if changed:
            model.objects.bulk_update(changed, ['kept_until'])


class Migration(migrations.Migration):

    dependencies = [
        ('receipts', '0013_shrink'),
    ]

    operations = [
        migrations.AddField(
            model_name='receiptssettings',
            name='original_retention_days',
            field=models.PositiveSmallIntegerField(db_default=30, default=30, help_text='How long the original of a shrunk file is kept so its owner can undo the shrink, for every user (issue #391; 0 to 365). WARNING: 0 deletes each original as soon as its file is shrunk, with no undo. A change also moves the date of every original kept now, so lowering it deletes the ones whose new date has passed at the next daily run.', validators=[django.core.validators.MaxValueValidator(365)], verbose_name='Keep originals for (days)'),
        ),
        migrations.AlterField(
            model_name='receipt',
            name='kept_until',
            field=models.DateTimeField(blank=True, db_index=True, help_text='When the kept original is deleted: when the page was shrunk plus the site\'s "keep originals for" days (ReceiptsSettings).', null=True),
        ),
        migrations.AlterField(
            model_name='receiptpage',
            name='kept_until',
            field=models.DateTimeField(blank=True, db_index=True, help_text='When the kept original is deleted: when the page was shrunk plus the site\'s "keep originals for" days (ReceiptsSettings).', null=True),
        ),
        migrations.AlterField(
            model_name='receiptsaccount',
            name='original_retention_days',
            field=models.PositiveSmallIntegerField(db_default=30, default=30, editable=False, help_text='Unused: how long originals are kept is ReceiptsSettings.original_retention_days. Dropped in a later migration.'),
        ),
        migrations.RunPython(reset_kept_until, migrations.RunPython.noop),
    ]
