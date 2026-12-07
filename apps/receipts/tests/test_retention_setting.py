"""How long the originals of shrunk files are kept is the site's setting, edited on the Receipts
settings page of the admin (issue #391), with a warning and a box to tick before it goes to 0."""

from datetime import timedelta

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from ..admin import NO_UNDO_WARNING
from ..models import ReceiptsSettings, ReceiptStatus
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
        assert any('The 1 original kept now is kept for 10 days' in m for m in infos)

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
        assert 'The 1 original kept now is deleted at the next daily run.' in content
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
        assert client.get(change_url()).status_code == 403
