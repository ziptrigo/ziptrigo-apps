"""Exports (`services/exports.py`, issue #360 phase 5c): what is selected, the quote, creating
(charging, every refusal), building the zips against the fake storage (what is in them, part 1
last, the two CSVs), skipped files, failures and both refunds, resuming after a dead worker,
downloading, ending (delete, expiry, the jobs) and the notification and email. The lifecycle itself
is shared with Receipts and To-do (`apps.core.services.exports`); its twin tests are
`apps/todo/tests/test_exports.py`."""

import zipfile
from datetime import UTC, date, datetime, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.billing.models import CreditTransaction, CreditTransactionType
from apps.billing.services import InsufficientCreditsError, get_balance, spend_credits
from apps.core.models import Notification
from apps.core.services import exports as engine
from apps.core.services.export_errors import ExportStillBuildingError

from .. import jobs
from ..models import (
    ExportStatus,
    W9Account,
    W9Decision,
    W9Export,
    W9ExportItem,
    W9ExportPart,
    W9Form,
    W9Settings,
    W9Status,
)
from ..services import emails, export_csv
from ..services import exports as svc
from ..services.errors import (
    EXPORT_STORAGE_MESSAGE,
    AccountFrozenError,
    StorageNotConfiguredError,
)
from ..services.export_plan import DOWNLOAD_PREFIX
from ..services.export_range import ExportRange
from ..services.exports import (
    NOTHING_TO_EXPORT,
    ExportCostChangedError,
    ExportInProgressError,
)
from ..services.storage import export_key, export_prefix, user_prefix
from .exports_support import (  # noqa: F401  (the fixtures are used by name)
    PATHS,
    PRICE,
    build_all,
    csv_rows,
    freeze,
    make_export,
    price,
    sent_emails,
    three,
    vendor_named,
    zip_of,
)

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=UTC)


def added(form: W9Form, when: datetime) -> W9Form:
    """Pretend `form` was added at `when` (`created_at` is `auto_now_add`)."""
    W9Form.objects.filter(pk=form.pk).update(created_at=when)
    form.refresh_from_db()
    return form


# -- What is selected ---------------------------------------------------------------------------


class TestSelection:
    def rows(self, user, export_range=None):
        start, end = (export_range or ExportRange()).bounds(user)
        return svc.select_rows(user, start, end)

    def test_every_live_finished_w9_whatever_its_status(self, funded_user, three, make_w9):
        for status in (W9Status.FAILED, W9Status.RECEIVED, W9Status.WAITING_FOR_CREDITS):
            make_w9(legal_name=f'S {status}', status=status)
        rows = self.rows(funded_user)
        assert len(rows) == 6
        by_name = {row.legal_name: row for row in rows}
        assert by_name['Northwind Studio LLC'].vendor == 'Northwind'
        assert by_name['Loose LLC'].vendor == ''
        assert by_name['Northwind Studio LLC'].size_bytes == 30

    def test_the_stored_file_keys_are_the_forms(self, funded_user, three):
        keys = {row.file_key for row in self.rows(funded_user)}
        assert keys == {form.file_key for form in three}

    def test_a_w9_in_the_trash_is_left_out(self, funded_user, three):
        W9Form.objects.filter(pk=three[0].pk).update(deleted_at=timezone.now())
        assert {r.legal_name for r in self.rows(funded_user)} == {'Acme Inc', 'Loose LLC'}

    def test_an_upload_still_in_flight_is_left_out(self, funded_user, three, make_w9):
        make_w9(uploaded=False, legal_name='Pending')
        assert len(self.rows(funded_user)) == 3

    def test_a_row_with_no_stored_file_is_left_out(self, funded_user, three):
        W9Form.objects.filter(pk=three[0].pk).update(file_key='')
        assert len(self.rows(funded_user)) == 2

    def test_another_users_w9s_are_left_out(self, funded_user, other_user, fake_storage):
        from .conftest import create_w9

        create_w9(other_user, fake_storage, legal_name='Theirs')
        assert self.rows(funded_user) == []

    def test_the_range_is_when_the_w9_was_added(self, funded_user, three):
        added(three[0], utc(2025, 5, 1))
        added(three[1], utc(2026, 11, 5))
        added(three[2], utc(2026, 11, 20))
        chosen = ExportRange('custom', date(2026, 11, 1), date(2026, 11, 30))
        assert {r.legal_name for r in self.rows(funded_user, chosen)} == {'Acme Inc', 'Loose LLC'}

    def test_the_range_is_read_in_the_users_time_zone(self, funded_user, three):
        funded_user.timezone = 'Pacific/Auckland'  # UTC+13 in November
        funded_user.save()
        added(three[0], utc(2026, 10, 31, 23, 30))  # 1 Nov 12:30 in Auckland
        added(three[1], utc(2026, 11, 1, 12, 0))  # already 2 Nov there
        added(three[2], utc(2026, 11, 3))
        chosen = ExportRange('custom', date(2026, 11, 1), date(2026, 11, 1))
        assert {r.legal_name for r in self.rows(funded_user, chosen)} == {'Northwind Studio LLC'}

    def test_a_preset_is_resolved_against_the_users_today(self, funded_user, three, freeze_now):
        freeze_now(2026, 11, 16, 12)
        added(three[0], utc(2026, 11, 3))
        added(three[1], utc(2026, 10, 31, 12))
        added(three[2], utc(2025, 1, 1))
        assert {r.legal_name for r in self.rows(funded_user, ExportRange('this_month'))} == {
            'Northwind Studio LLC'
        }
        assert len(self.rows(funded_user, ExportRange('last_30_days'))) == 2
        assert len(self.rows(funded_user, ExportRange())) == 3

    def test_an_open_ended_custom_range(self, funded_user, three):
        added(three[0], utc(2026, 1, 1))
        added(three[1], utc(2026, 6, 1))
        added(three[2], utc(2026, 9, 1))
        assert len(self.rows(funded_user, ExportRange('custom', date(2026, 3, 1), None))) == 2
        assert len(self.rows(funded_user, ExportRange('custom', None, date(2026, 3, 1)))) == 1


class TestRange:
    def test_params_and_description(self, funded_user):
        assert ExportRange().params == {} and ExportRange().describe(funded_user) == []
        assert ExportRange('this_year').params == {'date_range': 'this_year'}
        custom = ExportRange('custom', date(2026, 1, 2), date(2026, 3, 4))
        assert custom.params == {'date_from': '2026-01-02', 'date_to': '2026-03-04'}
        assert custom.describe(funded_user) == ['Date added: Jan 2, 2026 to Mar 4, 2026']
        assert ExportRange('custom', date(2026, 1, 2), None).describe(funded_user) == [
            'Date added: from Jan 2, 2026'
        ]
        assert ExportRange('custom', None, date(2026, 3, 4)).describe(funded_user) == [
            'Date added: until Mar 4, 2026'
        ]

    def test_bounds_are_the_local_midnights(self, funded_user):
        funded_user.timezone = 'Europe/Lisbon'
        funded_user.save()
        start, end = ExportRange('custom', date(2026, 7, 1), date(2026, 7, 31)).bounds(funded_user)
        assert (start, end) == (utc(2026, 6, 30, 23), utc(2026, 7, 31, 23))

    def test_parse_range_is_lenient(self):
        from ..forms import parse_range

        assert parse_range({}) == ExportRange('any')
        assert parse_range({'date_from': '2026-01-02'}) == ExportRange(
            'custom', date(2026, 1, 2), None
        )
        assert parse_range({'date_range': 'this_month', 'date_from': '2026-01-01'}) == (
            ExportRange('this_month')
        )
        assert parse_range({'date_range': 'nope', 'date_from': 'x'}) == ExportRange('any')


# -- Quote --------------------------------------------------------------------------------------


class TestQuote:
    def test_counts_size_parts_and_cost(self, funded_user, three):
        quote = svc.quote_export(funded_user)
        assert quote.file_count == 3 and quote.total_bytes == 30 + 25 + 30
        assert quote.part_count == 1
        assert quote.price_per_file == PRICE and quote.cost == 9
        assert quote.balance == 100 and quote.affordable and not quote.frozen
        assert quote.retention_days == 30 and quote.part_bytes == 100 * 1024**2

    def test_the_price_is_the_admin_setting(self, funded_user, three, price):
        price.export_price_per_file = 7
        price.save()
        assert svc.quote_export(funded_user).cost == 21

    def test_free_when_the_price_is_zero(self, funded_user, three, price):
        price.export_price_per_file = 0
        price.save()
        assert svc.quote_export(funded_user).cost == 0

    def test_the_defaults(self, db):
        W9Settings.objects.all().delete()
        row = W9Settings.load()
        assert row.export_price_per_file == 3 and row.export_retention_days == 30
        assert row.export_part_bytes == 100 * 1024**2
        field = W9Settings._meta.get_field('export_price_per_file')  # ty: ignore[missing-attribute]
        assert field.verbose_name == 'Export per W-9'

    def test_nothing_is_nothing(self, funded_user):
        quote = svc.quote_export(funded_user)
        assert quote.file_count == 0 and quote.part_count == 0 and quote.cost == 0

    def test_several_parts_when_the_files_are_big(self, funded_user, three, price):
        price.export_part_bytes = 40
        price.save()
        assert svc.quote_export(funded_user).part_count == 3

    def test_a_frozen_account_is_reported(self, funded_user, three, freeze):
        assert svc.quote_export(funded_user).frozen

    def test_the_settings_are_bounded(self, price):
        price.export_part_bytes = 2 * 1024**3
        with pytest.raises(ValidationError):
            price.full_clean()
        price.export_part_bytes = 1024
        with pytest.raises(ValidationError):
            price.full_clean()
        price.export_part_bytes = 1024**3
        price.full_clean()
        price.export_retention_days = 0
        with pytest.raises(ValidationError):
            price.full_clean()


# -- Creating -----------------------------------------------------------------------------------


class TestCreate:
    def test_charges_the_cost_and_writes_everything(self, funded_user, three):
        export = make_export(funded_user, cost=9)

        assert get_balance(funded_user) == 91
        tx = CreditTransaction.objects.filter(user=funded_user, source='w9').latest('created_at')
        assert tx.amount == -9 and 'W-9 export: 3 files' in tx.description
        assert export.status == ExportStatus.BUILDING
        assert (export.file_count, export.part_count, export.charged_credits) == (3, 1, 9)
        assert export.price_per_file == PRICE and export.total_bytes == 85
        assert export.parts.get().key == export_key(funded_user.pk, export.pk, 1)
        assert set(export.items.values_list('path', flat=True)) == PATHS

    def test_items_keep_the_ids_the_csv_needs(self, funded_user, three):
        export = make_export(funded_user)
        item = export.items.get(path='Northwind/Northwind Studio LLC - 2026-03-04.pdf')
        assert item.form_id == three[0].pk and item.file_key == three[0].file_key
        assert item.size_bytes == 30 and item.part_number == 1 and not item.skipped

    def test_the_range_is_recorded(self, funded_user, three):
        chosen = ExportRange('custom', date(2020, 1, 1), date(2030, 1, 31))
        export = make_export(funded_user, chosen)
        assert export.filters['params'] == {'date_from': '2020-01-01', 'date_to': '2030-01-31'}
        assert export.filters['summary'] == ['Date added: Jan 1, 2020 to Jan 31, 2030']
        assert export.filters['start'] == '2020-01-01T00:00:00+00:00'
        assert export.filters['end'] == '2030-02-01T00:00:00+00:00'

    def test_every_w9_records_no_bounds(self, funded_user, three):
        assert make_export(funded_user).filters == {
            'summary': [],
            'params': {},
            'start': None,
            'end': None,
        }

    def test_part_order_part_one_last(self):
        assert svc.build_order(3) == [2, 3, 1] and svc.first_part_to_build(3) == 2
        assert svc.build_order(1) == [1] and svc.build_order(0) == []

    def test_queues_the_first_build_on_commit(
        self, funded_user, three, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks() as callbacks:
            make_export(funded_user)
        assert len(callbacks) == 1

    def test_a_free_export_spends_nothing(self, funded_user, three, price):
        price.export_price_per_file = 0
        price.save()
        export = make_export(funded_user, cost=0)
        assert export.charged_credits == 0 and get_balance(funded_user) == 100

    def test_a_changed_cost_charges_nothing_and_says_the_new_one(self, funded_user, three):
        with pytest.raises(ExportCostChangedError) as caught:
            make_export(funded_user, cost=6)
        assert caught.value.quote == 9
        assert get_balance(funded_user) == 100 and not W9Export.objects.exists()

    def test_w9s_added_after_the_dialog_change_the_cost(self, funded_user, three, make_w9):
        make_w9(legal_name='Late LLC')
        with pytest.raises(ExportCostChangedError) as caught:
            make_export(funded_user, cost=9)
        assert caught.value.quote == 12

    def test_a_price_change_changes_the_cost(self, funded_user, three, price):
        price.export_price_per_file = 5
        price.save()
        with pytest.raises(ExportCostChangedError):
            make_export(funded_user, cost=9)

    def test_no_expected_cost_accepts_any(self, funded_user, three):
        assert make_export(funded_user).charged_credits == 9

    def test_insufficient_credits_roll_everything_back(self, funded_user, three):
        spend_credits(funded_user, 95, description='x', source='test')
        with pytest.raises(InsufficientCreditsError):
            make_export(funded_user)
        assert get_balance(funded_user) == 5
        assert not W9Export.objects.exists() and not W9ExportItem.objects.exists()

    def test_a_frozen_account_is_refused(self, funded_user, three, freeze):
        with pytest.raises(AccountFrozenError):
            make_export(funded_user)
        assert get_balance(funded_user) == 100

    def test_a_site_with_no_storage_is_refused(self, funded_user, three, unconfigured):
        with pytest.raises(StorageNotConfiguredError) as refused:
            make_export(funded_user)
        # Said for downloads, not for uploads.
        assert refused.value.messages == [EXPORT_STORAGE_MESSAGE]
        assert 'nothing to download' in EXPORT_STORAGE_MESSAGE
        with pytest.raises(StorageNotConfiguredError):
            svc.check_export(funded_user, None)
        assert get_balance(funded_user) == 100 and not W9Export.objects.exists()

    def test_one_at_a_time(self, funded_user, three):
        make_export(funded_user)
        with pytest.raises(ExportInProgressError):
            make_export(funded_user)
        assert W9Export.objects.count() == 1

    def test_a_finished_one_does_not_block_the_next(self, funded_user, three):
        first = make_export(funded_user)
        W9Export.objects.filter(pk=first.pk).update(status=ExportStatus.READY)
        assert make_export(funded_user)

    def test_nothing_to_export_is_refused_with_the_csv_hint(self, funded_user):
        with pytest.raises(ValidationError) as caught:
            make_export(funded_user)
        assert caught.value.messages == [NOTHING_TO_EXPORT]
        assert NOTHING_TO_EXPORT == 'No W-9s in this range; use Export CSV for the list.'

    def test_check_export_refuses_without_writing(self, funded_user, three):
        svc.check_export(funded_user, None, expected_cost=9)
        with pytest.raises(ExportCostChangedError):
            svc.check_export(funded_user, None, expected_cost=1)
        assert not W9Export.objects.exists() and get_balance(funded_user) == 100

    def test_check_export_notices_a_balance_that_is_too_low(self, funded_user, three):
        spend_credits(funded_user, 95, description='x', source='test')
        with pytest.raises(InsufficientCreditsError):
            svc.check_export(funded_user, None)

    def test_a_stale_plan_is_planned_again_inside_the_transaction(
        self, funded_user, three, make_w9
    ):
        prepared = svc.prepare_export(funded_user)
        make_w9(legal_name='Late LLC')
        with pytest.raises(ExportCostChangedError) as caught:
            svc.create_export(funded_user, None, expected_cost=9, prepared=prepared)
        assert caught.value.quote == 12
        assert get_balance(funded_user) == 100 and not W9Export.objects.exists()

    def test_a_stale_plan_with_no_expected_cost_exports_what_is_there_now(
        self, funded_user, three, make_w9
    ):
        prepared = svc.prepare_export(funded_user)
        make_w9(legal_name='Late LLC')
        export = svc.create_export(funded_user, None, prepared=prepared)
        assert export.file_count == 4 and export.charged_credits == 12
        assert export.items.count() == 4 and get_balance(funded_user) == 88

    def test_a_prepared_plan_is_not_read_again_when_nothing_changed(
        self, funded_user, three, monkeypatch
    ):
        prepared = svc.prepare_export(funded_user)
        calls = []
        real = svc.select_rows
        monkeypatch.setattr(svc, 'select_rows', lambda *a, **k: calls.append(1) or real(*a, **k))
        svc.check_export(funded_user, None, expected_cost=9, prepared=prepared)
        svc.create_export(funded_user, None, expected_cost=9, prepared=prepared)
        assert calls == []

    def test_a_frozen_account_is_noticed_inside_the_transaction_too(
        self, funded_user, three, freeze, monkeypatch
    ):
        monkeypatch.setattr(svc, '_refuse_early', lambda user: None)
        with pytest.raises(AccountFrozenError):
            make_export(funded_user)
        assert get_balance(funded_user) == 100 and not W9Export.objects.exists()

    def test_two_requests_racing_for_the_one_slot_leave_one_export_and_one_charge(
        self, funded_user, three, monkeypatch
    ):
        make_export(funded_user)
        monkeypatch.setattr(svc, '_refuse_early', lambda user: None)  # both passed the early check
        with pytest.raises(ExportInProgressError):
            make_export(funded_user)
        assert W9Export.objects.count() == 1 and get_balance(funded_user) == 91
        assert W9ExportItem.objects.count() == 3

    def test_the_database_allows_one_building_export_per_user(self, funded_user, three):
        make_export(funded_user)
        with pytest.raises(IntegrityError), transaction.atomic():
            W9Export.objects.create(user=funded_user)

    def test_the_account_row_is_not_locked_while_planning(self, funded_user, three, monkeypatch):
        locked = []
        real = W9Account.objects.__class__.select_for_update
        monkeypatch.setattr(
            W9Account.objects.__class__,
            'select_for_update',
            lambda self, *a, **k: locked.append(self.model) or real(self, *a, **k),
        )
        make_export(funded_user)
        assert W9Account not in locked


# -- Building -----------------------------------------------------------------------------------


class TestBuild:
    def test_one_zip_with_the_files_and_the_two_csvs(self, funded_user, three, fake_storage):
        export = make_export(funded_user)
        build_all(export)

        export.refresh_from_db()
        assert export.status == ExportStatus.READY
        archive = zip_of(fake_storage, export, 1)
        assert sorted(archive.namelist()) == sorted([*PATHS, 'w9s.csv', '1099_decisions.csv'])
        assert archive.read('Northwind/Northwind Studio LLC - 2026-03-04.pdf') == b'north-' * 5
        assert archive.read('Acme/Acme Inc - undated.pdf') == b'acme-' * 5
        assert archive.read('No vendor/Loose LLC - undated.pdf') == b'loose-' * 5
        assert all(i.compress_type == zipfile.ZIP_STORED for i in archive.infolist())
        assert archive.testzip() is None

    def test_w9s_csv_lists_every_w9_with_where_its_file_went(
        self, funded_user, three, fake_storage
    ):
        export = make_export(funded_user)
        build_all(export)

        header, *lines = csv_rows(fake_storage, export)
        assert header[-2:] == ['file', 'part']
        by_name = {dict(zip(header, line, strict=True))['legal name']: line for line in lines}
        assert set(by_name) == {'Northwind Studio LLC', 'Acme Inc', 'Loose LLC'}
        north = dict(zip(header, by_name['Northwind Studio LLC'], strict=True))
        assert north['file'] == 'Northwind/Northwind Studio LLC - 2026-03-04.pdf'
        assert north['part'] == '1' and north['taxpayer ID last 4'] == '="4417"'
        assert north['vendor'] == 'Northwind'
        acme = dict(zip(header, by_name['Acme Inc'], strict=True))
        assert acme['status'] == 'Needs review' and acme['taxpayer ID type'] == 'SSN'
        assert acme['taxpayer ID last 4'] == '="0921"'

    def test_the_csv_file_column_is_exactly_the_zip_entry(
        self, funded_user, make_ready, fake_storage
    ):
        from apps.core.services.export_names import looks_like_formula

        hostile = [
            ('=HYPERLINK("http://evil","x")', 'Eq LLC'),
            ('Store 123-45-6789', 'Store LLC'),
            ('-x', 'Dash LLC'),
            ('@home', '=cmd LLC'),
            ('12', '3456789 Inc'),
            ('+1+1', '\u200b=zero'),
        ]
        for vendor, legal in hostile:
            make_ready(legal, vendor=vendor, data=f'{vendor}{legal}'.encode())
        export = make_export(funded_user)
        build_all(export)

        header, *lines = csv_rows(fake_storage, export)
        written = {dict(zip(header, line, strict=True))['file'] for line in lines}
        entries = {
            name
            for name in zip_of(fake_storage, export, 1).namelist()
            if name not in ('w9s.csv', '1099_decisions.csv')
        }
        assert written == entries and len(entries) == len(hostile)
        for name in entries:
            assert not any(looks_like_formula(part) for part in name.split('/')), name
            assert not export_csv.redact_full_tin(name) != name, name
        assert not any('123-45-6789' in name or '123456789' in name for name in entries)

    def test_the_csv_never_holds_more_than_four_digits(self, funded_user, three, fake_storage):
        W9Form.objects.filter(pk=three[0].pk).update(tin_last4='123-45-6789', notes='123456789')
        export = make_export(funded_user)
        build_all(export)
        text = zip_of(fake_storage, export, 1).read('w9s.csv').decode()
        assert '123456789' not in text and '123-45-6789' not in text and '6789' in text

    def test_the_decisions_csv_has_the_decisions_for_the_vendors_in_the_export(
        self, funded_user, three, fake_storage
    ):
        from apps.receipts.tests.factories import create_vendor

        north, acme = vendor_named(funded_user, 'Northwind'), vendor_named(funded_user, 'Acme')
        elsewhere = create_vendor(funded_user, 'Elsewhere', vetted=True)
        W9Decision.objects.create(user=funded_user, vendor=north, tax_year=2025, decision='needed')
        W9Decision.objects.create(
            user=funded_user, vendor=north, tax_year=2024, decision='not_needed'
        )
        W9Decision.objects.create(
            user=funded_user, vendor=acme, tax_year=2025, decision='undecided', note='ask Sam'
        )
        W9Decision.objects.create(
            user=funded_user, vendor=elsewhere, tax_year=2025, decision='needed'
        )

        export = make_export(funded_user)
        build_all(export)

        header, *lines = csv_rows(fake_storage, export, '1099_decisions.csv')
        assert header == ['vendor', 'tax year', 'decision', 'note', 'decided at']
        assert [(r[0], r[1], r[2], r[3]) for r in lines] == [
            ('Acme', '2025', 'Not decided', 'ask Sam'),
            ('Northwind', '2024', 'No 1099', ''),
            ('Northwind', '2025', '1099 needed', ''),
        ]

    def test_with_no_decisions_the_file_is_just_its_header(self, funded_user, three, fake_storage):
        export = make_export(funded_user)
        build_all(export)
        assert csv_rows(fake_storage, export, '1099_decisions.csv') == [
            ['vendor', 'tax year', 'decision', 'note', 'decided at']
        ]

    def test_the_csv_is_written_from_the_database_as_of_the_build(
        self, funded_user, three, fake_storage
    ):
        export = make_export(funded_user)
        W9Form.objects.filter(pk=three[0].pk).update(legal_name='Renamed LLC')
        build_all(export)
        names = {r[1] for r in csv_rows(fake_storage, export)[1:]}
        assert 'Renamed LLC' in names and 'Northwind Studio LLC' not in names

    def test_a_w9_trashed_after_the_request_keeps_its_file_and_its_line(
        self, funded_user, three, fake_storage
    ):
        export = make_export(funded_user)
        W9Form.objects.filter(pk=three[2].pk).update(deleted_at=timezone.now())
        build_all(export)
        archive = zip_of(fake_storage, export, 1)
        assert set(archive.namelist()) == {*PATHS, 'w9s.csv', '1099_decisions.csv'}
        assert len(csv_rows(fake_storage, export)) == 4

    def test_a_file_whose_w9_row_is_gone_is_listed_by_its_path(
        self, funded_user, three, fake_storage
    ):
        export = make_export(funded_user)
        W9Form.objects.filter(pk=three[2].pk).delete()  # the row, not the object
        build_all(export)
        rows = csv_rows(fake_storage, export)
        assert len(rows) == 4
        [line] = [r for r in rows[1:] if r[-2] == 'No vendor/Loose LLC - undated.pdf']
        assert line[0] == '' and line[-1] == '1'

    def test_other_users_w9s_never_go_in(self, funded_user, other_user, three, fake_storage):
        from .conftest import create_w9

        create_w9(other_user, fake_storage, legal_name='Theirs', data=b'secret')
        export = make_export(funded_user)
        build_all(export)
        archive = zip_of(fake_storage, export, 1)
        assert not any(b'secret' in archive.read(name) for name in archive.namelist())
        assert len(csv_rows(fake_storage, export)) == 4

    def test_the_part_is_marked_built_with_its_size(self, funded_user, three, fake_storage):
        export = make_export(funded_user)
        build_all(export)
        part = export.parts.get()
        assert part.built_at is not None and part.file_count == 3
        assert part.size_bytes == len(fake_storage.objects[part.key]) > 0

    def test_several_parts_each_open_on_their_own_and_part_one_is_built_last(
        self, funded_user, three, fake_storage, price
    ):
        price.export_part_bytes = 40
        price.save()
        export = make_export(funded_user)
        assert export.part_count == 3

        build_all(export)

        built = list(export.parts.order_by('built_at').values_list('number', flat=True))
        assert built == [2, 3, 1]
        names = []
        for number in (1, 2, 3):
            archive = zip_of(fake_storage, export, number)
            assert archive.testzip() is None
            names += [n for n in archive.namelist() if not n.endswith('.csv')]
        assert len(names) == 3 and set(names) == PATHS
        assert 'w9s.csv' not in zip_of(fake_storage, export, 2).namelist()
        rows = csv_rows(fake_storage, export)[1:]
        assert {(r[-2], int(r[-1])) for r in rows} == {
            (item.path, item.part_number) for item in export.items.all()
        }

    def test_the_export_becomes_ready_with_an_expiry(self, funded_user, three, price):
        price.export_retention_days = 10
        price.save()
        export = make_export(funded_user)
        build_all(export)
        export.refresh_from_db()
        assert export.expires_at and export.ready_at
        assert export.expires_at - export.ready_at == timedelta(days=10)
        assert export.attempts == 0 and export.lease_until is None

    def test_a_file_that_is_gone_is_left_out_and_refunded(self, funded_user, three, fake_storage):
        export = make_export(funded_user)
        del fake_storage.objects[three[2].file_key]

        build_all(export)

        export.refresh_from_db()
        assert export.status == ExportStatus.READY
        assert export.skipped_count == 1 and export.refunded_credits == PRICE
        assert get_balance(funded_user) == 100 - 9 + 3
        refund = CreditTransaction.objects.get(user=funded_user, type=CreditTransactionType.REFUND)
        assert refund.amount == 3 and refund.source == 'w9'
        assert 'W-9 export: 1 file(s) no longer there' in refund.description
        archive = zip_of(fake_storage, export, 1)
        assert 'No vendor/Loose LLC - undated.pdf' not in archive.namelist()
        # ... and the CSV does not claim it.
        assert {r[1] for r in csv_rows(fake_storage, export)[1:]} == {
            'Northwind Studio LLC',
            'Acme Inc',
        }
        assert export.items.get(path='No vendor/Loose LLC - undated.pdf').skipped

    def test_everything_gone_still_finishes_and_refunds_it_all(
        self, funded_user, three, fake_storage
    ):
        export = make_export(funded_user)
        for form in three:
            del fake_storage.objects[form.file_key]
        build_all(export)
        export.refresh_from_db()
        assert export.status == ExportStatus.READY and export.refunded_credits == 9
        assert get_balance(funded_user) == 100
        assert len(csv_rows(fake_storage, export)) == 1  # the header

    def test_a_task_for_a_finished_or_unknown_export_does_nothing(self, funded_user, three):
        export = make_export(funded_user)
        build_all(export)
        svc.build_part.call(str(export.pk), 1)
        svc.build_part.call('00000000-0000-0000-0000-000000000000', 1)
        svc.build_part.call('not-a-uuid', 1)

    def test_a_held_lease_stops_a_second_worker(self, funded_user, three, fake_storage):
        export = make_export(funded_user)
        W9Export.objects.filter(pk=export.pk).update(lease_until=timezone.now() + timedelta(1))
        svc.build_part.call(str(export.pk), 1)
        assert not any(k.endswith('.zip') for k in fake_storage.objects)

    def test_a_part_out_of_order_hands_over(self, funded_user, three, price, fake_storage):
        price.export_part_bytes = 40
        price.save()
        export = make_export(funded_user)
        svc.build_part.call(str(export.pk), 1)  # 2 is next: part 1 is built last
        assert export.parts.get(number=1).built_at is None

    def test_the_export_is_not_part_of_the_stored_bytes(self, funded_user, three):
        before = W9Account.objects.get(pk=funded_user.pk).stored_bytes
        build_all(make_export(funded_user))
        assert W9Account.objects.get(pk=funded_user.pk).stored_bytes == before

    def test_a_late_duplicate_never_deletes_the_object_of_a_ready_export(
        self, funded_user, three, fake_storage
    ):
        export = make_export(funded_user)
        build_all(export)
        part = export.parts.get()
        engine.part_done(svc.KIND, export, part, 1, 1)
        assert part.key in fake_storage.objects


# -- Failures and refunds -----------------------------------------------------------------------


class TestFailure:
    def test_a_failing_part_is_counted_and_retried_later(self, funded_user, three, fake_storage):
        export = make_export(funded_user)
        fake_storage.failing_reads.add(three[0].file_key)

        svc.build_part.call(str(export.pk), 1)

        export.refresh_from_db()
        assert export.status == ExportStatus.BUILDING and export.attempts == 1
        assert export.last_error and export.lease_until > timezone.now()
        assert export.parts.get().built_at is None
        assert fake_storage.aborted_uploads
        assert not any(k.endswith('.zip') for k in fake_storage.objects)

    def test_a_later_success_resets_the_attempts(self, funded_user, three, fake_storage):
        export = make_export(funded_user)
        fake_storage.failing_reads.add(three[0].file_key)
        svc.build_part.call(str(export.pk), 1)
        fake_storage.failing_reads.clear()
        build_all(export)
        export.refresh_from_db()
        assert export.status == ExportStatus.READY and export.attempts == 0

    def test_three_failures_fail_the_export_and_refund_everything(
        self, funded_user, three, fake_storage
    ):
        export = make_export(funded_user)
        assert get_balance(funded_user) == 91
        fake_storage.failing_reads.add(three[0].file_key)

        for _ in range(svc.MAX_ATTEMPTS):
            W9Export.objects.filter(pk=export.pk).update(lease_until=None)
            svc.build_part.call(str(export.pk), 1)

        export.refresh_from_db()
        assert export.status == ExportStatus.FAILED
        assert export.refunded_credits == 9 and get_balance(funded_user) == 100
        assert not export.items.exists() and not export.parts.exists()
        note = Notification.objects.get(user=funded_user, key=svc.notice_key(export.pk))
        assert note.title == 'Your W-9 export could not be prepared'
        assert '9 credits' in note.body
        refund = CreditTransaction.objects.get(user=funded_user, type=CreditTransactionType.REFUND)
        assert refund.source == 'w9' and refund.description == 'W-9 export could not be prepared'

    def test_failing_twice_refunds_only_once(self, funded_user, three):
        export = make_export(funded_user)
        assert svc.fail_export(export.pk, 'boom') is True
        assert svc.fail_export(export.pk, 'boom') is False
        assert (
            CreditTransaction.objects.filter(
                user=funded_user, type=CreditTransactionType.REFUND
            ).count()
            == 1
        )

    def test_finishing_twice_refunds_only_once(self, funded_user, three, fake_storage):
        export = make_export(funded_user)
        del fake_storage.objects[three[0].file_key]
        build_all(export)
        assert svc.finish_export(export.pk) is False
        assert (
            CreditTransaction.objects.filter(
                user=funded_user, type=CreditTransactionType.REFUND
            ).count()
            == 1
        )

    def test_a_failed_export_cannot_then_finish(self, funded_user, three):
        export = make_export(funded_user)
        svc.fail_export(export.pk)
        assert svc.finish_export(export.pk) is False

    def test_a_free_failed_export_refunds_nothing(self, funded_user, three, price):
        price.export_price_per_file = 0
        price.save()
        export = make_export(funded_user)
        svc.fail_export(export.pk)
        assert not CreditTransaction.objects.filter(
            user=funded_user, type=CreditTransactionType.REFUND
        ).exists()

    def test_a_part_finishing_after_the_export_failed_deletes_its_object(
        self, funded_user, three, fake_storage, monkeypatch
    ):
        export = make_export(funded_user)
        real = engine.write_part

        def write_then_fail_elsewhere(kind, exp, part):
            result = real(kind, exp, part)
            svc.fail_export(exp.pk, 'failed elsewhere')
            return result

        monkeypatch.setattr(engine, 'write_part', write_then_fail_elsewhere)
        svc.build_part.call(str(export.pk), 1)
        assert not any(k.endswith('.zip') for k in fake_storage.objects)

    def test_a_worker_that_keeps_dying_fails_the_export_and_refunds_it(self, funded_user, three):
        export = make_export(funded_user)
        for _ in range(svc.MAX_ATTEMPTS):
            assert engine.claim(svc.KIND, export.pk)
            W9Export.objects.filter(pk=export.pk).update(
                lease_until=timezone.now() - timedelta(minutes=1),
                progress_at=timezone.now() - timedelta(minutes=30),
            )
        assert not engine.claim(svc.KIND, export.pk)

        assert svc.resume_stalled() == 1

        export.refresh_from_db()
        assert export.status == ExportStatus.FAILED
        assert export.refunded_credits == 9 and get_balance(funded_user) == 100


# -- Resuming ------------------------------------------------------------------------------------


class TestResume:
    def old(self, export, *, lease=None):
        W9Export.objects.filter(pk=export.pk).update(
            progress_at=timezone.now() - timedelta(minutes=30), lease_until=lease
        )

    def test_a_build_nobody_is_working_on_is_picked_up(
        self, funded_user, three, django_capture_on_commit_callbacks
    ):
        export = make_export(funded_user)
        self.old(export)
        with django_capture_on_commit_callbacks(execute=True):
            assert svc.resume_stalled() == 1
        export.refresh_from_db()
        assert export.status == ExportStatus.READY

    def test_a_part_being_built_is_left_alone(self, funded_user, three):
        export = make_export(funded_user)
        self.old(export, lease=timezone.now() + timedelta(minutes=10))
        assert svc.resume_stalled() == 0

    def test_a_recent_build_is_left_alone(self, funded_user, three):
        make_export(funded_user)
        assert svc.resume_stalled() == 0

    def test_a_build_with_every_part_done_but_not_finished_is_finished(self, funded_user, three):
        export = make_export(funded_user)
        W9ExportPart.objects.filter(export=export).update(built_at=timezone.now())
        self.old(export)
        svc.resume_stalled()
        export.refresh_from_db()
        assert export.status == ExportStatus.READY

    def test_the_retry_job_resumes_stalled_exports_and_is_registered(
        self, funded_user, three, django_capture_on_commit_callbacks
    ):
        from apps.core.scheduler.registry import get_jobs

        job = {job.name: job for job in get_jobs()}['w9.retry_exports']
        assert job.interval == timedelta(minutes=5) and job.description
        export = make_export(funded_user)
        self.old(export)
        with django_capture_on_commit_callbacks(execute=True):
            jobs.retry_exports()
        export.refresh_from_db()
        assert export.status == ExportStatus.READY

    def test_without_storage_a_charged_build_is_failed_and_refunded_once(
        self, funded_user, three, request
    ):
        export = make_export(funded_user)
        assert get_balance(funded_user) == 100 - 3 * PRICE
        request.getfixturevalue('unconfigured')  # an operator removed the bucket's settings
        self.old(export)

        assert jobs.retry_exports() is None
        export.refresh_from_db()
        assert export.status == ExportStatus.FAILED
        assert export.refunded_credits == 3 * PRICE and get_balance(funded_user) == 100
        assert Notification.objects.filter(
            user=funded_user, key=svc.notice_key(export.pk), title__icontains='could not'
        ).exists()
        # It no longer blocks the user's next export, and a second run refunds nothing more.
        assert not W9Export.objects.filter(status=ExportStatus.BUILDING).exists()
        jobs.retry_exports()
        assert get_balance(funded_user) == 100
        assert (
            CreditTransaction.objects.filter(
                user=funded_user, type=CreditTransactionType.REFUND
            ).count()
            == 1
        )

    def test_without_storage_a_recent_build_is_failed_too(self, funded_user, three, request):
        # Nothing can build whatever its age: waiting for it to look stalled would only delay it.
        export = make_export(funded_user)
        request.getfixturevalue('unconfigured')
        assert svc.fail_without_storage() == 1
        export.refresh_from_db()
        assert export.status == ExportStatus.FAILED and 'not set up' in export.last_error

    def test_a_storage_error_while_cleaning_up_cannot_stop_the_refund(
        self, funded_user, three, fake_storage
    ):
        export = make_export(funded_user)
        fake_storage.failing_deletes.update(fake_storage.objects)

        def broken():
            raise RuntimeError('w9/users/secret/key is unreachable')

        fake_storage.delete_prefix = lambda prefix: broken()
        assert svc.fail_without_storage() == 1
        export.refresh_from_db()
        assert export.status == ExportStatus.FAILED and get_balance(funded_user) == 100
        # The rows are left for the daily job (nothing loops): it finishes them once storage works.
        assert export.parts.exists()
        del fake_storage.delete_prefix
        assert svc.expire_exports() == 0
        assert not export.parts.exists()

    def test_the_failure_path_survives_a_refund_that_cannot_notify(
        self, funded_user, three, request
    ):
        export = make_export(funded_user)
        request.getfixturevalue('unconfigured')
        User.objects.filter(pk=funded_user.pk).update(is_active=False)
        assert svc.fail_without_storage() == 1
        export.refresh_from_db()
        assert export.status == ExportStatus.FAILED
        assert not Notification.objects.filter(key=svc.notice_key(export.pk)).exists()

    def test_a_failed_part_waits_out_its_backoff_before_it_is_retried(
        self, funded_user, three, fake_storage
    ):
        export = make_export(funded_user)
        fake_storage.failing_reads.add(three[0].file_key)
        svc.build_part.call(str(export.pk), 1)
        W9Export.objects.filter(pk=export.pk).update(
            progress_at=timezone.now() - timedelta(hours=1)
        )
        now = timezone.now()
        assert svc.resume_stalled(now + svc.RETRY_BACKOFF - timedelta(seconds=30)) == 0
        assert svc.resume_stalled(now + svc.RETRY_BACKOFF + timedelta(seconds=30)) == 1


# -- Notifications and email ---------------------------------------------------------------------


class TestReady:
    def test_notifies_with_a_link_to_the_export(self, funded_user, three):
        export = make_export(funded_user)
        build_all(export)
        note = Notification.objects.get(user=funded_user, key=svc.notice_key(export.pk))
        assert svc.notice_key(export.pk) == f'w9_export:{export.pk}'
        assert note.title == 'Your W-9 export is ready'
        assert note.url == f'/w9/exports/{export.pk}/' == svc.export_url_path(export.pk)
        assert '3 W-9s in 1 zip file' in note.body and 'Available until' in note.body
        assert note.source == 'w9'

    def test_one_notice_per_export(self, funded_user, three):
        export = make_export(funded_user)
        build_all(export)
        engine._notify_ready(svc.KIND, export)
        assert (
            Notification.objects.filter(user=funded_user, key=svc.notice_key(export.pk)).count()
            == 1
        )

    def test_the_email_goes_to_a_confirmed_address(self, funded_user, three, sent_emails):
        export = make_export(funded_user)
        build_all(export)

        emails.send_export_ready_email.call(str(export.pk))

        [mail] = sent_emails
        assert mail['to'] == funded_user.email
        assert mail['subject'] == 'Your W-9 export is ready'
        assert f'/w9/exports/{export.pk}/' in mail['text_body']
        assert f'/w9/exports/{export.pk}/' in mail['html_body']
        assert '3 files in 1 zip file' in mail['text_body']
        assert 'fake-s3' not in mail['text_body'] and 'fake-s3' not in mail['html_body']

    def test_no_email_to_an_unconfirmed_address(self, funded_user, three, sent_emails):
        export = make_export(funded_user)
        build_all(export)
        funded_user.email_confirmed = False
        funded_user.save()
        emails.send_export_ready_email.call(str(export.pk))
        assert sent_emails == []

    def test_no_email_or_notice_to_an_inactive_account(self, funded_user, three, sent_emails):
        export = make_export(funded_user)
        build_all(export)
        User.objects.filter(pk=funded_user.pk).update(status=User.STATUS_INACTIVE)
        emails.send_export_ready_email.call(str(export.pk))
        User.objects.filter(pk=funded_user.pk).update(status=User.STATUS_ACTIVE, is_active=False)
        emails.send_export_ready_email.call(str(export.pk))
        assert sent_emails == []

    def test_no_in_app_notice_for_an_inactive_account(self, funded_user, three):
        User.objects.filter(pk=funded_user.pk).update(status=User.STATUS_INACTIVE)
        export = make_export(funded_user)
        build_all(export)
        export.refresh_from_db()
        assert export.status == ExportStatus.READY
        assert not Notification.objects.filter(user=funded_user).exists()

    def test_no_email_for_an_export_that_is_not_ready_or_unknown(
        self, funded_user, three, sent_emails
    ):
        export = make_export(funded_user)
        emails.send_export_ready_email.call(str(export.pk))
        emails.send_export_ready_email.call('00000000-0000-0000-0000-000000000000')
        emails.send_export_ready_email.call('not-a-uuid')
        assert sent_emails == []

    def test_the_email_says_what_was_left_out(self, funded_user, three, fake_storage, sent_emails):
        export = make_export(funded_user)
        del fake_storage.objects[three[0].file_key]
        build_all(export)
        emails.send_export_ready_email.call(str(export.pk))
        text = sent_emails[0]['text_body']
        assert '1 file was no longer there' in text and 'refunded' in text

    def test_the_html_is_autoescaped_and_the_subject_fixed(self, funded_user, three, sent_emails):
        funded_user.name = '<script>alert(1)</script>'
        funded_user.save()
        export = make_export(funded_user)
        build_all(export)
        emails.send_export_ready_email.call(str(export.pk))
        assert '<script>' not in sent_emails[0]['html_body']
        assert '<script>' not in sent_emails[0]['subject']

    def test_the_tasks_are_on_the_default_queue(self):
        assert emails.send_export_ready_email.queue_name == 'default'
        assert svc.build_part.queue_name == 'default'


# -- Downloading --------------------------------------------------------------------------------


class TestDownload:
    @pytest.fixture
    def ready(self, funded_user, three):
        export = make_export(funded_user)
        build_all(export)
        return export

    def test_a_presigned_attachment_url_named_like_the_part(self, ready, fake_storage):
        url = svc.part_download_url(ready, 1)
        day = timezone.localdate(ready.created_at, svc.user_tz(ready.user)).isoformat()
        assert url.startswith('https://fake-s3.test/')
        assert fake_storage.get_urls[-1]['filename'] == f'{DOWNLOAD_PREFIX}-{day}.zip'
        assert fake_storage.get_urls[-1]['disposition'] == 'attachment'

    def test_the_part_is_dated_where_the_user_is(self, ready, funded_user):
        funded_user.timezone = 'Pacific/Auckland'
        funded_user.save()
        W9Export.objects.filter(pk=ready.pk).update(created_at=utc(2026, 11, 16, 22, 0))
        ready.refresh_from_db()
        assert svc.part_name(ready, 1) == 'w9s-2026-11-17.zip'

    def test_a_multi_part_name_says_which(self, ready):
        W9Export.objects.filter(pk=ready.pk).update(part_count=5, created_at=utc(2026, 11, 16, 12))
        ready.refresh_from_db()
        assert svc.part_name(ready, 2) == 'w9s-2026-11-16-part-02-of-05.zip'

    def test_refused_while_storage_is_paused(self, ready, freeze):
        with pytest.raises(AccountFrozenError):
            svc.part_download_url(ready, 1)

    def test_refused_while_still_building(self, funded_user, three):
        export = make_export(funded_user)
        with pytest.raises(ValidationError):
            svc.part_download_url(export, 1)

    @pytest.mark.parametrize('status', ['failed', 'expired', 'deleted'])
    def test_refused_once_ended(self, ready, status):
        W9Export.objects.filter(pk=ready.pk).update(status=status)
        ready.refresh_from_db()
        with pytest.raises(ValidationError):
            svc.part_download_url(ready, 1)

    def test_an_unknown_part_is_a_typed_refusal(self, ready):
        from apps.core.services.export_errors import ExportPartMissingError

        with pytest.raises(ExportPartMissingError):
            svc.part_download_url(ready, 9)

    def test_the_part_comes_with_the_url(self, ready):
        url, part = svc.part_download(ready, 1)
        assert part.number == 1 and url


# -- Ending ----------------------------------------------------------------------------------------


class TestEnding:
    @pytest.fixture
    def ready(self, funded_user, three):
        export = make_export(funded_user)
        build_all(export)
        return export

    def test_deleting_removes_the_files_and_rows_without_a_refund(
        self, ready, funded_user, fake_storage
    ):
        key = ready.parts.get().key
        balance = get_balance(funded_user)
        assert svc.delete_export(ready) is True
        ready.refresh_from_db()
        assert ready.status == ExportStatus.DELETED
        assert key not in fake_storage.objects and not ready.parts.exists()
        assert not ready.items.exists() and get_balance(funded_user) == balance

    def test_deleting_twice_is_fine(self, ready):
        svc.delete_export(ready)
        assert svc.delete_export(ready) is False

    def test_a_building_export_cannot_be_deleted(self, funded_user, three):
        export = make_export(funded_user)
        with pytest.raises(ExportStillBuildingError, match='still being prepared'):
            svc.delete_export(export)

    def test_a_failed_export_can_be_deleted(self, funded_user, three):
        export = make_export(funded_user)
        svc.fail_export(export.pk)
        export.refresh_from_db()
        assert svc.delete_export(export) is True

    def test_expiry_deletes_what_is_past_and_keeps_the_rest(
        self, ready, funded_user, three, fake_storage
    ):
        other = make_export(funded_user)
        build_all(other)
        W9Export.objects.filter(pk=ready.pk).update(expires_at=timezone.now() - timedelta(days=1))
        assert svc.expire_exports() == 1
        ready.refresh_from_db()
        other.refresh_from_db()
        assert ready.status == ExportStatus.EXPIRED and not ready.parts.exists()
        assert other.status == ExportStatus.READY and other.parts.exists()

    def test_the_job_expires_and_is_registered(self, ready):
        from apps.core.scheduler.registry import get_jobs

        job = {job.name: job for job in get_jobs()}['w9.purge_exports']
        assert job.interval == timedelta(hours=24) and job.description
        W9Export.objects.filter(pk=ready.pk).update(expires_at=timezone.now() - timedelta(days=1))
        jobs.purge_exports()
        ready.refresh_from_db()
        assert ready.status == ExportStatus.EXPIRED

    def test_without_storage_the_job_only_marks_what_expired(
        self, ready, funded_user, three, fake_storage, request
    ):
        fresh = make_export(funded_user)
        build_all(fresh)
        key = ready.parts.get().key
        W9Export.objects.filter(pk=ready.pk).update(expires_at=timezone.now() - timedelta(days=1))
        request.getfixturevalue('unconfigured')

        jobs.purge_exports()
        ready.refresh_from_db()
        fresh.refresh_from_db()
        # Expired, so no Download button; the files and rows wait for storage to come back.
        assert ready.status == ExportStatus.EXPIRED and ready.parts.exists()
        assert key in fake_storage.objects
        assert fresh.status == ExportStatus.READY
        jobs.purge_exports()  # idempotent
        ready.refresh_from_db()
        assert ready.status == ExportStatus.EXPIRED

    def test_the_rows_of_an_expired_export_are_deleted_once_storage_is_back(
        self, ready, fake_storage, monkeypatch
    ):
        key = ready.parts.get().key
        W9Export.objects.filter(pk=ready.pk).update(expires_at=timezone.now() - timedelta(days=1))
        with monkeypatch.context() as patched:
            patched.setattr(jobs, 'is_configured', lambda: False)
            jobs.purge_exports()
        assert ready.parts.exists() and key in fake_storage.objects
        jobs.purge_exports()
        assert not ready.parts.exists() and key not in fake_storage.objects

    def test_a_failed_delete_is_finished_by_the_next_run(self, ready, fake_storage):
        key = ready.parts.get().key
        fake_storage.failing_deletes.add(key)
        W9Export.objects.filter(pk=ready.pk).update(expires_at=timezone.now() - timedelta(days=1))

        jobs.purge_exports()  # the objects could not be deleted: the rows stay
        ready.refresh_from_db()
        assert ready.status == ExportStatus.EXPIRED and ready.parts.exists()
        assert key in fake_storage.objects

        fake_storage.failing_deletes.clear()
        jobs.purge_exports()
        assert not ready.parts.exists() and key not in fake_storage.objects

    def test_the_users_whole_prefix_holds_the_exports(self, ready, funded_user):
        key = ready.parts.get().key
        assert key == f'{user_prefix(funded_user.pk)}exports/{ready.pk}/part-01.zip'
        assert key == f'{export_prefix(funded_user.pk, ready.pk)}part-01.zip'
        assert key.startswith('w9/users/')

    def test_deleting_the_account_deletes_the_zip_files(self, ready, funded_user, fake_storage):
        from ..services import lifecycle

        key = ready.parts.get().key
        lifecycle.delete_user_storage.call(str(funded_user.pk))
        assert key not in fake_storage.objects

    def test_the_w9_files_are_untouched_by_ending(self, ready, three, fake_storage):
        svc.delete_export(ready)
        assert all(form.file_key in fake_storage.objects for form in three)
        assert W9Form.objects.filter(pk__in=[f.pk for f in three]).count() == 3
