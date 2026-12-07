"""Drop `ReceiptsAccount.original_retention_days` (issue #391): unused since `0014` made how long
originals are kept the site's setting (`ReceiptsSettings.original_retention_days`). `0014`'s
release kept the field so its previous container could read it during that deploy; this one must
therefore deploy only after `0014`'s release is live.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('receipts', '0014_retention_in_settings'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='receiptsaccount',
            name='original_retention_days',
        ),
    ]
