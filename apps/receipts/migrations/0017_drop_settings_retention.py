"""Drop `ReceiptsSettings.original_retention_days` (issue #403): unused since `0016` moved how long
originals are kept to `CoreSettings.original_retention_days`. `0016`'s release kept the column so
its previous container could read it during that deploy; this one must therefore deploy only after
`0016`'s release is live.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('receipts', '0016_retention_to_core'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='receiptssettings',
            name='original_retention_days',
        ),
    ]
