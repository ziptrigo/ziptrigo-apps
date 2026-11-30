from django.db import migrations, models


class Migration(migrations.Migration):
    """Choices only (`FormSource.RECEIPTS`: a W-9 moved here from Receipts): no SQL runs."""

    dependencies = [
        ('w9', '0011_form_source_api'),
    ]

    operations = [
        migrations.AlterField(
            model_name='w9form',
            name='source',
            field=models.CharField(choices=[('upload', 'Uploaded'), ('email', 'Emailed'), ('request', 'Requested'), ('api', 'API'), ('receipts', 'Moved from Receipts')], db_default='upload', default='upload', max_length=16),
        ),
    ]
