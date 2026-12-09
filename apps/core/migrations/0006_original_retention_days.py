"""`CoreSettings.original_retention_days` (issue #403): how long the original of a shrunk file is
kept, one site-wide setting for every app that shrinks files. Receipts had its own
(`ReceiptsSettings.original_retention_days`, issue #391); `receipts.0016` copies it here.
"""

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0005_push'),
    ]

    operations = [
        migrations.AddField(
            model_name='coresettings',
            name='original_retention_days',
            field=models.PositiveSmallIntegerField(db_default=30, default=30, help_text='How long the original of a shrunk file is kept so its owner can undo the shrink, in every app that shrinks files (Receipts now, To-do next; 0 to 365). WARNING: 0 deletes each original as soon as its file is shrunk, with no undo. A change also moves the date of every original kept now, so lowering it deletes the ones whose new date has passed at the next daily run.', validators=[django.core.validators.MaxValueValidator(365)], verbose_name='Keep originals for (days)'),
        ),
    ]
