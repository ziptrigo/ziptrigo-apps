"""How long the originals of shrunk files are kept becomes one site-wide setting (issue #391):
`ReceiptsSettings.original_retention_days`, edited in the admin, instead of a choice on each
account.

`ReceiptsAccount.original_retention_days` leaves the model's state only: its column stays in the
database (it has a database default, so new rows still insert) because the previous release's
container reads it while this deploy migrates (the #102 lesson). A later migration drops it.
"""

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('receipts', '0013_shrink'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField(
                    model_name='receiptsaccount',
                    name='original_retention_days',
                ),
            ],
            database_operations=[],
        ),
        migrations.AddField(
            model_name='receiptssettings',
            name='original_retention_days',
            field=models.PositiveSmallIntegerField(db_default=30, default=30, help_text='How long the original of a shrunk file is kept so its owner can undo the shrink, for every user (issue #391; 0 to 365). WARNING: 0 deletes each original as soon as its file is shrunk, with no undo. A change also moves the date of every original kept now, so lowering it deletes the ones whose new date has passed at the next daily run.', validators=[django.core.validators.MaxValueValidator(365)], verbose_name='Keep originals for (days)'),
        ),
    ]
