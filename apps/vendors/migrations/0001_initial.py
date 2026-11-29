"""`Vendor` and `VendorAlias` move here from Receipts (issue #360, phase 1) **in state only**.

The tables stay `receipts_vendor` and `receipts_vendoralias` (`db_table`), with their constraints and
index names, so no SQL runs and the previous release's container, which still reads and writes those
tables as Receipts' models, keeps working while this deploys. `receipts.0007` takes the models out of
Receipts' state and points `Receipt.vendor_ref` at these.
"""

import django.db.models.deletion
import django.db.models.functions.text
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        # The tables must exist before these models claim them.
        ('receipts', '0006_exports'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='Vendor',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('name', models.CharField(max_length=255)),
                        ('vetted_at', models.DateTimeField(blank=True, help_text='When the user confirmed this vendor; empty while it is only what the AI read.', null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='receipt_vendors', to=settings.AUTH_USER_MODEL)),
                    ],
                    options={
                        'db_table': 'receipts_vendor',
                        'ordering': ['name'],
                    },
                ),
                migrations.CreateModel(
                    name='VendorAlias',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('key', models.CharField(max_length=255)),
                        ('name', models.CharField(help_text='The spelling first seen, for display.', max_length=255)),
                        ('source', models.CharField(choices=[('extracted', 'Read by the AI'), ('user', 'Set by the user'), ('merge', 'Merged')], max_length=16)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('vendor', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='aliases', to='vendors.vendor')),
                    ],
                    options={
                        'db_table': 'receipts_vendoralias',
                        'verbose_name_plural': 'vendor aliases',
                    },
                ),
                migrations.AddIndex(
                    model_name='vendor',
                    index=models.Index(fields=['user', 'vetted_at'], name='receipts_ve_user_id_2e4a71_idx'),
                ),
                migrations.AddConstraint(
                    model_name='vendor',
                    constraint=models.UniqueConstraint(django.db.models.functions.text.Lower('name'), models.F('user'), name='receipts_vendor_user_name_ci'),
                ),
                migrations.AddConstraint(
                    model_name='vendoralias',
                    constraint=models.UniqueConstraint(fields=('user', 'key'), name='receipts_vendor_alias_user_key'),
                ),
            ],
        ),
    ]
