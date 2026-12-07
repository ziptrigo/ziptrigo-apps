"""How long the originals of shrunk files are kept is the site's setting, edited on the Receipts
settings page of the admin (issue #391), with a warning and a box to tick before it goes to 0."""

from datetime import timedelta

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from ..admin import NO_UNDO_WARNING
from ..models import Receipt, ReceiptsSettings, ReceiptStatus
from ..services import shrinking
from . import shrink_samples
from .conftest import keep_originals


def change_url() -> str:
    return reverse('custom_admin:receipts_receiptssettings_change', args=[1])


def form_data(**changes) -> dict:
    """Every field of the settings page as it is now, with `changes`."""
    row = ReceiptsSettings.load()
    data = {
        field.name: getattr(row, field.name)
        for field in ReceiptsSettings._meta.fields  # ty: ignore[missing-attribute]
        if field.name != 'id'
    }
    data['auto_merge_enabled'] = 'on' if row.auto_merge_enabled else ''
    data.update(changes)
    return {key: value for key, value in data.items() if value != ''}


def warnings(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request) if m.level_tag == 'warning']


@pytest.fixture
def staff(db, client, admin_user):
    ReceiptsSettings.load()  # The changelist creates the row; these tests open the form directly.
    client.force_login(admin_user)
    return client


@pytest.fixture
def kept(make_receipt):
    """A receipt whose file was shrunk, its original kept for 30 days."""
    receipt = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
    shrinking.shrink_page(receipt.pk, 1)
    receipt.refresh_from_db()
    assert receipt.kept_file_key
    return receipt


class TestThePage:
    def test_the_field_is_on_the_settings_page_with_its_warning(self, staff):
        content = staff.get(change_url()).content.decode()
        assert 'name="original_retention_days"' in content
        assert 'Keep originals for (days)' in content
        assert 'Confirm deleting originals' in content
        assert 'WARNING: 0 deletes each original as soon as its file is shrunk' in content
        # The box sits right under the field it confirms.
        assert content.index('name="original_retention_days"') < content.index(
            'name="confirm_no_undo"'
        )

    def test_no_warning_while_originals_are_kept(self, staff):
        assert warnings(staff.get(change_url())) == []

    def test_the_page_warns_while_it_is_0(self, staff):
        keep_originals(0)
        assert warnings(staff.get(change_url())) == [NO_UNDO_WARNING]


class TestChangingIt:
    def test_a_new_number_moves_the_kept_originals(self, staff, kept):
        before = kept.kept_until
        response = staff.post(change_url(), form_data(original_retention_days=10))
        assert response.status_code == 302
        assert ReceiptsSettings.load().original_retention_days == 10
        kept.refresh_from_db()
        assert kept.kept_until == before - timedelta(days=20)
        infos = [str(m) for m in get_messages(response.wsgi_request)]
        assert (
            'The 1 original kept now is kept for 10 days from when each file was shrunk.' in infos
        )

    def test_fewer_days_that_expire_originals_need_the_box(self, staff, kept):
        # Shrunk 20 days ago: 10 days would put it past its date.
        Receipt.objects.filter(pk=kept.pk).update(kept_until=timezone.now() + timedelta(days=10))
        response = staff.post(change_url(), form_data(original_retention_days=10))
        assert response.status_code == 200
        assert 'Keep originals for 10 days deletes originals. The 1 original' in (
            response.content.decode()
        )
        assert ReceiptsSettings.load().original_retention_days == 30
        response = staff.post(
            change_url(), form_data(original_retention_days=10, confirm_no_undo='on')
        )
        assert response.status_code == 302
        infos = [str(m) for m in get_messages(response.wsgi_request)]
        assert any(
            '1 of them is past that and is deleted at the next daily run' in m for m in infos
        )

    def test_fewer_days_that_expire_nothing_need_no_box(self, staff, kept):
        response = staff.post(change_url(), form_data(original_retention_days=20))
        assert response.status_code == 302
        assert ReceiptsSettings.load().original_retention_days == 20

    def test_saving_other_fields_leaves_the_dates_alone(self, staff, kept):
        before = kept.kept_until
        response = staff.post(change_url(), form_data(trash_days=7))
        assert response.status_code == 302
        assert ReceiptsSettings.load().trash_days == 7
        kept.refresh_from_db()
        assert kept.kept_until == before

    def test_0_needs_the_box_ticked(self, staff, kept):
        response = staff.post(change_url(), form_data(original_retention_days=0))
        assert response.status_code == 200
        content = response.content.decode()
        assert (
            'The 1 original kept now that is then past its date is deleted at the next daily run'
            in content
        )
        assert 'Tick this box to save it anyway.' in content
        assert ReceiptsSettings.load().original_retention_days == 30

    def test_0_with_the_box_ticked_is_saved_and_warned_about(self, staff, kept):
        response = staff.post(
            change_url(), form_data(original_retention_days=0, confirm_no_undo='on')
        )
        assert response.status_code == 302
        assert ReceiptsSettings.load().original_retention_days == 0
        kept.refresh_from_db()
        # Shrunk moments ago: its date is now that moment, so the next daily run deletes it.
        assert kept.kept_until is not None and kept.kept_until <= timezone.now()
        # The page it goes back to warns.
        followed = staff.get(change_url())
        assert warnings(followed) == [NO_UNDO_WARNING]

    def test_saving_again_at_0_needs_no_box(self, staff):
        keep_originals(0)
        response = staff.post(change_url(), form_data(trash_days=9))
        assert response.status_code == 302
        assert ReceiptsSettings.load().trash_days == 9

    def test_more_than_365_is_refused(self, staff):
        response = staff.post(change_url(), form_data(original_retention_days=400))
        assert response.status_code == 200
        assert ReceiptsSettings.load().original_retention_days == 30

    def test_only_superusers_see_the_page(self, client, django_user_model):
        staff_only = django_user_model.objects.create_user(
            email='staff@example.com', password='x-Password-123', is_staff=True
        )
        client.force_login(staff_only)
        keep_originals(0)
        response = client.get(change_url())
        assert response.status_code == 403
        # The warning is not left over for the next page they open.
        next_page = client.get(reverse('custom_admin:index'))
        assert warnings(next_page) == []


class TestTheMigration:
    def test_kept_dates_are_reset_to_shrunk_at_plus_30_days(self, kept):
        """Migration 0014 dates every kept original by the site's 30 days, whatever its account
        had chosen (the suite runs with `--no-migrations`, so the function is called directly)."""
        from importlib import import_module

        from django.apps import apps

        migration = import_module('apps.receipts.migrations.0014_retention_in_settings')
        shrunk_at = timezone.now() - timedelta(days=5)
        Receipt.objects.filter(pk=kept.pk).update(
            kept_until=shrunk_at + timedelta(days=365),
            shrink={**kept.shrink, 'at': shrunk_at.isoformat()},
        )
        migration.reset_kept_until(apps, None)
        kept.refresh_from_db()
        assert kept.kept_until == shrunk_at + timedelta(days=30)

    def test_0015_drops_the_old_account_column(self):
        """Migration 0015 is exactly the drop of the account's unused column, and the model no
        longer has the field (the suite runs with `--no-migrations`, so the migration's operations
        are checked directly)."""
        from importlib import import_module

        from django.core.exceptions import FieldDoesNotExist
        from django.db import migrations

        from ..models import ReceiptsAccount

        migration = import_module('apps.receipts.migrations.0015_drop_account_retention').Migration
        assert migration.dependencies == [('receipts', '0014_retention_in_settings')]
        [operation] = migration.operations
        assert isinstance(operation, migrations.RemoveField)
        assert (operation.model_name, operation.name) == (
            'receiptsaccount',
            'original_retention_days',
        )
        with pytest.raises(FieldDoesNotExist):
            ReceiptsAccount._meta.get_field('original_retention_days')  # ty: ignore[missing-attribute]
