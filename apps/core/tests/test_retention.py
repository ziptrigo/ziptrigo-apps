"""How long the original of a shrunk file is kept is the site's setting, one number for every app
that shrinks files (issues #391 and #403): `CoreSettings.original_retention_days`, edited on the
Core settings page of the admin with a warning and a box to tick before it deletes originals, and
applied through `apps.core.services.retention` to the originals every registered app keeps.

The apps are stood in for by a fake provider (`FakeKept`); Receipts' real one is tested in
`apps/receipts/tests/test_retention_setting.py`.
"""

import pathlib
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.urls import reverse
from django.utils import timezone

from apps.core import kept_originals
from apps.core.admin import NO_UNDO_WARNING, deletion_confirmation
from apps.core.kept_originals import KeptOriginals
from apps.core.models import CoreSettings
from apps.core.services import retention

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


class FakeKept:
    """An app's kept originals: just the `kept_until` dates, in memory."""

    def __init__(self, label: str, *dates: datetime) -> None:
        self.label = label
        self.dates = list(dates)

    def provider(self) -> KeptOriginals:
        return KeptOriginals(
            label=self.label,
            count_kept=lambda: len(self.dates),
            count_expiring=lambda cutoff: sum(1 for d in self.dates if d <= cutoff),
            shift=self._shift,
        )

    def _shift(self, delta: timedelta) -> int:
        self.dates = [d + delta for d in self.dates]
        return len(self.dates)


def in_days(days: float) -> datetime:
    return timezone.now() + timedelta(days=days)


@pytest.fixture
def one(db):
    """One app keeping two originals: one shrunk 20 days ago, one 5 days ago (30 days kept)."""
    fake = FakeKept('one', in_days(10), in_days(25))
    with kept_originals.replaced(fake.provider()):
        yield fake


@pytest.fixture
def two(db):
    """Two apps keeping originals, 3 and 1."""
    first = FakeKept('first', in_days(10), in_days(25))
    second = FakeKept('second', in_days(2))
    with kept_originals.replaced(first.provider(), second.provider()):
        yield first, second


def keep_originals(days: int) -> None:
    CoreSettings.load()
    CoreSettings.objects.filter(pk=1).update(original_retention_days=days)


class TestTheSetting:
    def test_it_defaults_to_30_days_in_the_database_too(self):
        assert CoreSettings.load().original_retention_days == 30
        field = CoreSettings._meta.get_field('original_retention_days')  # ty: ignore[missing-attribute]
        assert field.default == 30 and field.db_default == 30
        assert any(
            isinstance(v, MaxValueValidator) and v.limit_value == 365 for v in field.validators
        )

    def test_retention_days_reads_it(self):
        keep_originals(7)
        assert retention.retention_days() == 7


class TestTheRegistry:
    def test_register_replaces_the_same_label(self):
        first, second = FakeKept('same', in_days(1)), FakeKept('same', in_days(1), in_days(2))
        with kept_originals.replaced(first.provider()):
            kept_originals.register(second.provider())
            assert [use.count_kept() for use in kept_originals.registered()] == [2]

    def test_replaced_puts_the_registry_back(self):
        before = kept_originals.registered()
        with kept_originals.replaced(FakeKept('x').provider()):
            assert [use.label for use in kept_originals.registered()] == ['x']
        assert kept_originals.registered() == before

    def test_core_imports_no_product(self):
        """`core` can't import a product; the registry is how products reach it."""
        for name in ('kept_originals.py', 'services/retention.py'):
            source = (pathlib.Path(kept_originals.__file__).parent / name).read_text()
            for product in ('receipts', 'todo', 'notes', 'w9', 'file_transfer', 'short_url'):
                assert f'apps.{product}' not in source, (name, product)


class TestTheService:
    def test_the_count_is_the_sum_over_the_apps(self, two):
        assert retention.kept_original_count() == 3

    def test_changing_the_days_moves_every_apps_originals(self, two):
        first, second = two
        before = [*first.dates, *second.dates]
        assert retention.set_retention(10) == 3  # 20 fewer days for every one of them
        assert [*first.dates, *second.dates] == [d - timedelta(days=20) for d in before]
        assert CoreSettings.load().original_retention_days == 10

    def test_a_provider_hears_the_new_days_in_the_same_change(self, db):
        heard = []
        fake = FakeKept('hears', in_days(10))
        provider = KeptOriginals(
            label='hears',
            count_kept=lambda: 1,
            count_expiring=lambda cutoff: 0,
            shift=fake._shift,
            days_changed=heard.append,
        )
        with kept_originals.replaced(provider):
            retention.set_retention(10)
            retention.set_retention(10)  # unchanged: nothing is told
        assert heard == [10]

    def test_the_same_days_move_nothing(self, two):
        first, _ = two
        before = list(first.dates)
        assert retention.set_retention(30) is None
        assert first.dates == before

    def test_more_days_move_them_later(self, one):
        before = list(one.dates)
        assert retention.set_retention(40) == 2
        assert one.dates == [d + timedelta(days=10) for d in before]

    @pytest.mark.parametrize('value', [-1, 366, 'ten', True, 1.5, None])
    def test_the_days_must_be_0_to_365(self, one, value):
        before = list(one.dates)
        with pytest.raises(ValidationError) as caught:
            retention.set_retention(value)
        assert retention.RETENTION_MESSAGE in str(caught.value)
        assert CoreSettings.load().original_retention_days == 30
        assert one.dates == before

    @pytest.mark.parametrize('value', [0, 365])
    def test_the_ends_are_allowed(self, one, value):
        retention.set_retention(value)
        assert CoreSettings.load().original_retention_days == value

    def test_a_missing_row_is_created(self, one):
        CoreSettings.objects.all().delete()
        assert retention.set_retention(10) == 2
        assert CoreSettings.load().original_retention_days == 10

    def test_expiring_counts_across_the_apps(self, two):
        # Kept 30 days: shrunk 20 and 5 days ago (first) and 28 days ago (second).
        assert retention.originals_expiring(40) == 0  # more days: nothing expires
        assert retention.originals_expiring(30) == 0
        assert retention.originals_expiring(27) == 1  # only the one shrunk 28 days ago
        assert retention.originals_expiring(15) == 2  # and the one shrunk 20 days ago
        assert retention.originals_expiring(0) == 3  # 0: every one of them

    def test_expiring_uses_the_given_now(self, two):
        later = timezone.now() + timedelta(days=100)
        assert retention.originals_expiring(29, now=later) == 3

    def test_the_shift_is_read_from_the_locked_row(self, one, monkeypatch):
        """Two changes at once must not both shift from the same stale value: the shift is
        computed from the row read under `select_for_update` (SQLite has no row locks, so the
        lock is checked by spying on the call)."""
        CoreSettings.load()
        locked = []
        original = CoreSettings.objects.select_for_update

        def spy(*args, **kwargs):
            locked.append(True)
            return original(*args, **kwargs)

        monkeypatch.setattr(CoreSettings.objects, 'select_for_update', spy)
        keep_originals(10)  # Another request already saved 10.
        assert retention.set_retention(10) is None
        assert locked


def change_url() -> str:
    return reverse('custom_admin:core_coresettings_change', args=[1])


def form_data(**changes) -> dict:
    """Every field of the settings page as it is now, with `changes`."""
    row = CoreSettings.load()
    data = {
        field.name: getattr(row, field.name)
        for field in CoreSettings._meta.fields  # ty: ignore[missing-attribute]
        if field.name != 'id'
    }
    data.update(changes)
    return data


def warnings(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request) if m.level_tag == 'warning']


def infos(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request) if m.level_tag == 'info']


@pytest.fixture
def staff(db, client, admin_user):
    CoreSettings.load()
    client.force_login(admin_user)
    return client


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

    def test_only_superusers_see_the_page(self, client, django_user_model):
        staff_only = django_user_model.objects.create_user(
            email='staff@example.com', password='x-Password-123', is_staff=True
        )
        client.force_login(staff_only)
        keep_originals(0)
        assert client.get(change_url()).status_code == 403
        # The warning is not left over for the next page they open.
        assert warnings(client.get(reverse('custom_admin:index'))) == []

    def test_the_confirmation_wording(self):
        assert 'The 2 originals kept now that are then past their date are deleted' in (
            deletion_confirmation(10, 2)
        )
        assert 'The 1 original kept now that is then past its date is deleted' in (
            deletion_confirmation(10, 1)
        )
        assert deletion_confirmation(10, 0).startswith('Keep originals for 10 days deletes')
        assert deletion_confirmation(0, 0).startswith(NO_UNDO_WARNING)


class TestChangingIt:
    def test_a_new_number_moves_the_kept_originals_of_every_app(self, staff):
        first = FakeKept('first', in_days(10), in_days(25))
        second = FakeKept('second', in_days(20))
        before = [*first.dates, *second.dates]
        with kept_originals.replaced(first.provider(), second.provider()):
            response = staff.post(change_url(), form_data(original_retention_days=25))
        assert response.status_code == 302
        assert CoreSettings.load().original_retention_days == 25
        assert [*first.dates, *second.dates] == [d - timedelta(days=5) for d in before]
        assert (
            'The 3 originals kept now are kept for 25 days from when each file was shrunk.'
            in infos(response)
        )

    def test_the_message_says_one_original_in_the_singular(self, staff):
        fake = FakeKept('solo', in_days(25))
        with kept_originals.replaced(fake.provider()):
            response = staff.post(change_url(), form_data(original_retention_days=29))
        assert 'The 1 original kept now is kept for 29 days from when each file was shrunk.' in (
            infos(response)
        )

    def test_fewer_days_that_expire_originals_need_the_box(self, staff, two):
        response = staff.post(change_url(), form_data(original_retention_days=10))
        assert response.status_code == 200
        # Across the apps: the one shrunk 20 days ago (first) and the one 28 days ago (second).
        assert 'Keep originals for 10 days deletes originals. The 2 originals' in (
            response.content.decode()
        )
        assert CoreSettings.load().original_retention_days == 30
        response = staff.post(
            change_url(), form_data(original_retention_days=10, confirm_no_undo='on')
        )
        assert response.status_code == 302
        assert any(
            '2 of them are past that and are deleted at the next daily run' in m
            for m in infos(response)
        )

    def test_fewer_days_that_expire_nothing_need_no_box(self, staff, one):
        response = staff.post(change_url(), form_data(original_retention_days=26))
        assert response.status_code == 302
        assert CoreSettings.load().original_retention_days == 26

    def test_saving_other_fields_leaves_the_dates_alone(self, staff, one):
        before = list(one.dates)
        response = staff.post(change_url(), form_data(email_verification_max_attempts=4))
        assert response.status_code == 302
        assert CoreSettings.load().email_verification_max_attempts == 4
        assert one.dates == before

    def test_0_needs_the_box_ticked(self, staff, one):
        response = staff.post(change_url(), form_data(original_retention_days=0))
        assert response.status_code == 200
        content = response.content.decode()
        assert (
            'The 2 originals kept now that are then past their date are deleted at the next '
            'daily run' in content
        )
        assert 'Tick this box to save it anyway.' in content
        assert CoreSettings.load().original_retention_days == 30

    def test_0_with_nothing_kept_still_needs_the_box(self, staff):
        """The days it goes to 0 matters for what is shrunk from then on, kept or not now."""
        with kept_originals.replaced():
            response = staff.post(change_url(), form_data(original_retention_days=0))
        assert response.status_code == 200
        assert NO_UNDO_WARNING in response.content.decode()

    def test_0_with_the_box_ticked_is_saved_and_warned_about(self, staff, one):
        response = staff.post(
            change_url(), form_data(original_retention_days=0, confirm_no_undo='on')
        )
        assert response.status_code == 302
        assert CoreSettings.load().original_retention_days == 0
        # Shrunk 20 and 5 days ago, kept 0 days: both are past their date for the next daily run.
        assert all(d <= timezone.now() for d in one.dates)
        # No "kept for 0 days" message (nothing is kept), and the page it goes back to warns.
        assert infos(response) == []
        assert warnings(staff.get(change_url())) == [NO_UNDO_WARNING]

    def test_saving_again_at_0_needs_no_box(self, staff, one):
        keep_originals(0)
        response = staff.post(change_url(), form_data(email_verification_max_attempts=4))
        assert response.status_code == 302
        assert CoreSettings.load().email_verification_max_attempts == 4

    def test_more_than_365_is_refused(self, staff, one):
        response = staff.post(change_url(), form_data(original_retention_days=400))
        assert response.status_code == 200
        assert CoreSettings.load().original_retention_days == 30


class TestLockedRetentionDays:
    def test_elsewhere_it_is_a_plain_read(self, db):
        CoreSettings.objects.update_or_create(pk=1, defaults={'original_retention_days': 12})
        assert retention.locked_retention_days() == 12

    def test_on_postgresql_it_reads_the_core_row_for_share(self, db, monkeypatch):
        fake = MagicMock()
        fake.vendor = 'postgresql'
        fake.ops.quote_name.side_effect = lambda name: f'"{name}"'
        cursor = MagicMock()
        cursor.fetchone.return_value = (7,)
        fake.cursor.return_value.__enter__.return_value = cursor
        monkeypatch.setattr(retention, 'connection', fake)

        assert retention.locked_retention_days() == 7

        table = CoreSettings._meta.db_table  # ty: ignore[missing-attribute]
        cursor.execute.assert_called_once_with(
            f'SELECT original_retention_days FROM "{table}" WHERE id = 1 FOR SHARE'
        )
