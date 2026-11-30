"""The CSVs of an export (`services/export_csv.py`, issue #360 phase 5c): the columns, the labels,
dates in the user's zone, the formula guard, and -- above all -- never more than the last four
digits of a taxpayer ID, whatever a column holds."""

import csv
import io
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from apps.receipts.tests.factories import create_vendor

from ..models import W9Decision, W9Form
from ..services import export_csv

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

UTC_ZONE = ZoneInfo('UTC')


def parse(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text, newline='')))


def written(forms, zone=UTC_ZONE, files=None) -> str:
    out = io.StringIO(newline='')
    export_csv.write_w9s(out, forms, zone, files=files)
    return out.getvalue()


@pytest.fixture
def form(make_ready):
    return make_ready(
        address='12 Oak Street\nAustin, TX 78701-1234',
        form_revision='March 2024',
        exempt_payee_code='5',
        fatca_code='A',
    )


class TestColumns:
    def test_the_header_and_a_line(self, form):
        [header, line] = parse(written([form]))
        assert header == export_csv.W9_COLUMNS
        by = dict(zip(header, line, strict=True))
        assert by['vendor'] == 'Northwind Studio'
        assert by['legal name'] == 'Northwind Studio LLC'
        assert by['tax classification'] == 'Limited liability company'
        assert by['LLC tax class'] == 'S corporation'
        assert by['address'] == '12 Oak Street\nAustin, TX 78701-1234'
        assert by['taxpayer ID type'] == 'EIN' and by['taxpayer ID last 4'] == '="4417"'
        assert by['signed on'] == '2026-03-04' and by['form revision'] == 'March 2024'
        assert by['exempt payee code'] == '5' and by['FATCA code'] == 'A'
        assert by['status'] == 'Ready' and by['source'] == 'Uploaded'
        assert by['sent at'] == '' and by['sent note'] == ''

    def test_every_column_is_in_the_issues_list(self):
        assert export_csv.W9_COLUMNS == [
            'vendor',
            'legal name',
            'business name',
            'tax classification',
            'LLC tax class',
            'other classification',
            'exempt payee code',
            'FATCA code',
            'address',
            'taxpayer ID type',
            'taxpayer ID last 4',
            'signed on',
            'form revision',
            'status',
            'source',
            'sent at',
            'sent note',
            'added on',
        ]
        assert export_csv.FILE_COLUMNS == ['file', 'part']

    def test_the_free_csv_has_no_file_columns_and_an_export_does(self, form):
        assert len(parse(written([form]))[0]) == 18
        header, line = parse(written([form], files={form.pk: ('V/x.pdf', 2)}))
        assert header[-2:] == ['file', 'part'] and line[-2:] == ['V/x.pdf', '2']

    def test_with_files_a_w9_that_is_not_in_the_zips_is_left_out(self, form, make_ready):
        other = make_ready('Other LLC')
        rows = parse(written([form, other], files={form.pk: ('V/x.pdf', 1)}))
        assert len(rows) == 2

    def test_no_vendor_is_an_empty_cell(self, make_w9):
        w9 = make_w9(legal_name='Loose LLC')
        assert parse(written([w9]))[1][0] == ''

    def test_dates_are_written_in_the_users_zone(self, form):
        W9Form.objects.filter(pk=form.pk).update(
            sent_at=datetime(2026, 11, 1, 3, 30, tzinfo=UTC),
            created_at=datetime(2026, 11, 1, 3, 30, tzinfo=UTC),
        )
        form.refresh_from_db()
        by = dict(zip(*parse(written([form], ZoneInfo('America/Chicago'))), strict=True))
        assert by['sent at'] == '2026-10-31T22:30-05:00'
        assert by['added on'] == '2026-10-31T22:30-05:00'

    def test_lines_end_in_crlf(self, form):
        assert written([form]).count('\r\n') == 2

    def test_a_dangling_choice_is_written_as_it_is(self, form):
        W9Form.objects.filter(pk=form.pk).update(tax_classification='future')
        form.refresh_from_db()
        assert dict(zip(*parse(written([form])), strict=True))['tax classification'] == 'future'


class TestTaxpayerId:
    def test_only_four_digits_are_ever_written(self, form):
        W9Form.objects.filter(pk=form.pk).update(tin_last4='123456789')
        form.refresh_from_db()
        text = written([form])
        assert dict(zip(*parse(text), strict=True))['taxpayer ID last 4'] == '="6789"'
        assert '123456789' not in text

    @pytest.mark.parametrize(
        ('stored', 'written_as'),
        [
            ('4417', '4417'),
            ('44', '44'),
            ('', ''),
            ('xx4417', '4417'),
            ('12-3456789', '6789'),
            ('٤٤١٧', ''),  # Arabic-Indic digits are not ASCII digits
            ('4 4 1 7 9', '4179'),
        ],
    )
    def test_last4_of(self, stored, written_as):
        assert export_csv.last4_of(stored) == written_as

    @pytest.mark.parametrize(
        ('stored', 'cell_is'),
        [
            ('0012', '="0012"'),  # Excel keeps the zeros
            ('4417', '="4417"'),
            ('12-3456789', '="6789"'),
            ('12', '12'),  # not four digits: plain, never a formula
            ('', ''),
            ('٤٤١٧', ''),
            ('=cmd', ''),
            ('=1+1', '11'),
            ('@SUM(1,2,3,4)', '="1234"'),
        ],
    )
    def test_the_last_four_digits_keep_their_leading_zeros(self, stored, cell_is):
        assert export_csv.tin_cell(stored) == cell_is

    def test_nothing_but_four_ascii_digits_reaches_the_formula_branch(self):
        # Every string whatever its content: the cell is a plain digit string or `="dddd"`.
        import itertools
        import re

        alphabet = ['0', '9', '=', '"', '+', '@', '-', ' ', 'a', '٤', '\n', ',', ')']
        shape = re.compile(r'[0-9]{0,3}|="[0-9]{4}"')
        for length in range(0, 5):
            for chars in itertools.product(alphabet, repeat=length):
                assert shape.fullmatch(export_csv.tin_cell(''.join(chars)))
        assert shape.fullmatch(export_csv.tin_cell('=HYPERLINK("x")' * 20))

    def test_the_zero_is_kept_in_both_csvs(self, form):
        W9Form.objects.filter(pk=form.pk).update(tin_last4='0012')
        form.refresh_from_db()
        assert dict(zip(*parse(written([form])), strict=True))['taxpayer ID last 4'] == '="0012"'
        streamed = b''.join(export_csv.stream_w9s([form], UTC_ZONE)).decode()
        assert dict(zip(*parse(streamed), strict=True))['taxpayer ID last 4'] == '="0012"'

    def test_the_stream_is_the_same_csv_a_line_at_a_time(self, form, make_ready):
        other = make_ready('Other LLC')
        chunks = list(export_csv.stream_w9s([form, other], UTC_ZONE))
        assert len(chunks) == 3 and all(chunk.endswith(b'\r\n') for chunk in chunks)
        assert b''.join(chunks).decode() == written([form, other])

    def test_a_whole_number_in_free_text_is_masked(self, form):
        W9Form.objects.filter(pk=form.pk).update(
            legal_name='Jo Doe 123-45-6789',
            business_name='EIN 12-3456789',
            address='Box 9\n987654321',
            sent_note='sent, ssn 111 22 3333',
        )
        form.refresh_from_db()
        text = written([form])
        for whole in ('123-45-6789', '12-3456789', '987654321', '111 22 3333', '123456789'):
            assert whole not in text
        assert '••6789' in text and '••3333' in text

    def test_ordinary_numbers_are_left_alone(self, form):
        W9Form.objects.filter(pk=form.pk).update(address='1 Main St\nAustin, TX 78701-1234')
        form.refresh_from_db()
        assert '78701-1234' in written([form])


class TestFormulaGuard:
    def test_a_text_that_looks_like_a_formula_is_prefixed(self, form):
        W9Form.objects.filter(pk=form.pk).update(
            legal_name='=HYPERLINK("http://evil","x")', business_name='+1+1', sent_note='@cmd'
        )
        form.refresh_from_db()
        by = dict(zip(*parse(written([form])), strict=True))
        assert by['legal name'] == '\'=HYPERLINK("http://evil","x")'
        assert by['business name'] == "'+1+1" and by['sent note'] == "'@cmd"

    def test_the_vendors_name_is_guarded_too(self, make_w9, funded_user):
        vendor = create_vendor(funded_user, '=SUM(A1)', vetted=True)
        w9 = make_w9(vendor=vendor)
        assert parse(written([w9]))[1][0] == "'=SUM(A1)"

    def test_the_file_path_is_written_as_the_planner_made_it(self, form):
        # The path is the zip entry's name; the planner already made it safe (see test_export_plan),
        # so the cell adds nothing -- not an apostrophe, not a mask: the two must be the same string.
        for path in ('Northwind/Acme - 2026-03-04.pdf', '=evil/x.pdf', 'V •/a 123-45-6789.pdf'):
            rows = parse(written([form], files={form.pk: (path, 1)}))
            assert rows[1][-2] == path
        out = io.StringIO(newline='')
        export_csv.write_missing_w9s(out, [('=x/y.pdf', 2)])
        assert parse(out.getvalue())[0][-2] == '=x/y.pdf'


class TestMissingAndDecisions:
    def test_a_file_whose_w9_is_gone_is_listed_by_its_path(self):
        out = io.StringIO(newline='')
        export_csv.write_missing_w9s(out, [('V/a.pdf', 1), ('V/b.pdf', 3)])
        rows = parse(out.getvalue())
        assert [r[-2:] for r in rows] == [['V/a.pdf', '1'], ['V/b.pdf', '3']]
        assert all(set(r[:-2]) == {''} for r in rows)

    def test_decisions(self, funded_user):
        vendor = create_vendor(funded_user, 'Northwind', vetted=True)
        decision = W9Decision.objects.create(
            user=funded_user,
            vendor=vendor,
            tax_year=2025,
            decision='needed',
            note='=cmd',
            decided_at=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
        )
        out = io.StringIO(newline='')
        assert export_csv.write_decisions(out, [decision], UTC_ZONE) == 1
        header, line = parse(out.getvalue())
        assert header == export_csv.DECISION_COLUMNS
        assert line == ['Northwind', '2025', '1099 needed', "'=cmd", '2026-01-02T12:00+00:00']

    def test_no_decisions_is_a_header_alone(self):
        out = io.StringIO(newline='')
        assert export_csv.write_decisions(out, [], UTC_ZONE) == 0
        assert parse(out.getvalue()) == [export_csv.DECISION_COLUMNS]


def test_signed_on_none_is_empty(make_w9):
    assert dict(zip(*parse(written([make_w9(signed_on=None)])), strict=True))['signed on'] == ''
    assert date(2026, 1, 1).isoformat() == '2026-01-01'
