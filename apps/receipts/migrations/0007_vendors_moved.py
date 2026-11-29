"""`Vendor` and `VendorAlias` now belong to `apps.vendors` (issue #360, phase 1).

State only, like `vendors.0001_initial`: the tables keep their names, so no SQL runs. `Receipt.
vendor_ref` is pointed at `vendors.Vendor` first (the column, its foreign key constraint and its
indexes are unchanged, and so is `on_delete=RESTRICT`), then the two models leave Receipts' state.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('receipts', '0006_exports'),
        ('vendors', '0001_initial'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AlterField(
                    model_name='receipt',
                    name='vendor_ref',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.RESTRICT, related_name='receipts', to='vendors.vendor'),
                ),
                migrations.DeleteModel(name='VendorAlias'),
                migrations.DeleteModel(name='Vendor'),
            ],
        ),
    ]
