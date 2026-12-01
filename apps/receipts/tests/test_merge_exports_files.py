"""A merged receipt in the exports, the CSV and the other places that list files (issue #383):
every page is a file."""

import csv
import io
from datetime import date
from decimal import Decimal

import pytest

from apps.billing.services import get_balance

from ..services import exports as svc
from ..services.export_plan import ExportRow, plan_export
from ..services.filters import export_csv
from ..services.merging import merge_receipts
from .merge_support import distinct_jpeg, settled
from .test_exports import build_all, zip_of  # noqa: F401 -- helpers

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture(autouse=True)
def price(receipts_settings):
    receipts_settings.export_price_per_file = 3
    receipts_settings.save()


@pytest.fixture
def merged(funded_user, make_receipt):
    top = settled(
        make_receipt,
        vendor="Trader Joe's",
        receipt_date=date(2026, 11, 28),
        minutes_ago=5,
        data=b'top-page-bytes',
        original_filename='top.jpg',
    )
    bottom = settled(
        make_receipt,
        amount='84.17',
        minutes_ago=1,
        data=b'bottom-page-bytes',
        original_filename='bottom.jpg',
    )
    return merge_receipts(funded_user, [top.pk, bottom.pk])


class TestZipExport:
    def test_every_page_is_a_file_and_costs_a_file(self, funded_user, merged, make_receipt):
        settled(make_receipt, vendor='Shell', data=distinct_jpeg(5), original_filename='shell.jpg')

        quote = svc.quote_export(funded_user)

        assert quote.file_count == 3 and quote.cost == 9

    def test_the_zip_holds_all_pages_in_order_and_the_csv_lists_each(
        self, funded_user, fake_storage, merged
    ):
        export = svc.create_export(funded_user, None, 'year_vendor', expected_cost=6)

        build_all(export)

        export.refresh_from_db()
        assert export.status == 'ready' and export.file_count == 2 and export.charged_credits == 6
        archive = zip_of(fake_storage, export, 1)
        names = sorted(n for n in archive.namelist() if n != 'receipts.csv')
        assert names == [
            "2026/Trader Joe's/Page 1 - top.jpg",
            "2026/Trader Joe's/Page 2 - bottom.jpg",
        ]
        assert archive.read("2026/Trader Joe's/Page 1 - top.jpg") == b'top-page-bytes'
        assert archive.read("2026/Trader Joe's/Page 2 - bottom.jpg") == b'bottom-page-bytes'
        rows = list(csv.DictReader(io.StringIO(archive.read('receipts.csv').decode())))
        assert [(r['vendor'], r['amount'], r['file']) for r in rows] == [
            ("Trader Joe's", '84.17', "2026/Trader Joe's/Page 1 - top.jpg"),
            ("Trader Joe's", '84.17', "2026/Trader Joe's/Page 2 - bottom.jpg"),
        ]

    def test_a_reordered_receipt_exports_its_pages_in_the_new_order(
        self, funded_user, fake_storage, merged
    ):
        from ..services.page_order import reorder_pages

        reorder_pages(merged, [2, 1])
        export = svc.create_export(funded_user, None, 'year_vendor', expected_cost=6)

        build_all(export)

        archive = zip_of(fake_storage, export, 1)
        assert archive.read("2026/Trader Joe's/Page 1 - bottom.jpg") == b'bottom-page-bytes'
        assert archive.read("2026/Trader Joe's/Page 2 - top.jpg") == b'top-page-bytes'

    def test_the_page_count_is_checked_again_when_the_export_is_created(self, funded_user, merged):
        prepared = svc.prepare_export(funded_user)
        assert prepared.quote.file_count == 2

        # Split while the dialog was open: the plan is made again, the cost judged on the new one.
        from ..services.merging import split_receipt

        split_receipt(merged, [2])

        export = svc.create_export(funded_user, None, 'year_vendor', prepared=prepared)

        assert export.file_count == 2  # still two files: the receipt and the split-off one
        assert get_balance(funded_user) == 100 - 6

    def test_a_missing_page_object_is_skipped_and_refunded_like_any_file(
        self, funded_user, fake_storage, merged
    ):
        page = merged.pages.get()
        del fake_storage.objects[page.file_key]
        export = svc.create_export(funded_user, None, 'year_vendor')

        build_all(export)

        export.refresh_from_db()
        assert export.skipped_count == 1 and export.refunded_credits == 3

    def test_a_receipt_of_one_page_keeps_its_plain_name(self, funded_user, make_receipt):
        settled(make_receipt, vendor='Shell', data=distinct_jpeg(5), original_filename='shell.jpg')

        plan = svc.prepare_export(funded_user).plan

        assert [item.path for item in plan.items] == ['No date/Shell/shell.jpg']


class TestPlanner:
    def row(self, number, total, name='x.jpg'):
        from datetime import datetime
        from uuid import UUID

        return ExportRow(
            receipt_id=UUID(int=1),
            file_key=f'k{number}',
            size_bytes=1,
            file_name=name,
            receipt_date=date(2026, 1, 1),
            vendor='V',
            document_type='',
            amount=Decimal('1.00'),
            currency='USD',
            created_at=datetime(2026, 1, 1),
            page_number=number,
            page_total=total,
        )

    def test_pages_are_named_by_number(self):
        plan = plan_export([self.row(2, 2), self.row(1, 2)], 'year_vendor', 10**9)

        assert [item.path for item in plan.items] == [
            '2026/V/Page 1 - x.jpg',
            '2026/V/Page 2 - x.jpg',
        ]


class TestCsv:
    def test_the_dashboard_csv_has_a_page_count(self, funded_user, merged):
        rows = list(csv.DictReader(io.StringIO(export_csv(funded_user))))

        assert len(rows) == 1 and rows[0]['pages'] == '2' and rows[0]['amount'] == '84.17'


def test_a_merged_receipt_still_shows_as_one_in_the_list(funded_user, merged):
    from ..services.filters import filter_receipts

    assert filter_receipts(funded_user).count() == 1
