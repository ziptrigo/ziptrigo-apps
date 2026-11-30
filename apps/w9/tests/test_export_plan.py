"""Planning an export (`services/export_plan.py`, issue #360 phase 5c): paths, names, collisions
and packing. Pure functions: no database."""

import uuid
from datetime import UTC, date, datetime

import pytest

from ..services.export_plan import (
    DOWNLOAD_PREFIX,
    NAME_MAX,
    ExportRow,
    extension_of,
    file_name_of,
    plan_export,
)

pytestmark = pytest.mark.unit

MB = 1024**2


def row(
    legal_name='Northwind Studio LLC',
    *,
    vendor='Northwind',
    business_name='',
    signed_on=date(2026, 3, 4),
    created=(2026, 4, 1),
    content_type='application/pdf',
    original_filename='scan.pdf',
    size=100,
) -> ExportRow:
    return ExportRow(
        form_id=uuid.uuid4(),
        vendor=vendor,
        legal_name=legal_name,
        business_name=business_name,
        signed_on=signed_on,
        created_at=datetime(*created, tzinfo=UTC),
        content_type=content_type,
        original_filename=original_filename,
        file_key=f'w9/users/u/files/{uuid.uuid4()}',
        size_bytes=size,
    )


def paths(rows, part_bytes=100 * MB) -> list[str]:
    return [item.path for item in plan_export(rows, part_bytes).items]


class TestNames:
    def test_the_vendor_folder_the_name_and_the_signing_date(self):
        assert paths([row()]) == ['Northwind/Northwind Studio LLC - 2026-03-04.pdf']

    def test_a_w9_with_no_vendor_goes_in_no_vendor(self):
        assert paths([row(vendor='')]) == ['No vendor/Northwind Studio LLC - 2026-03-04.pdf']

    def test_no_signing_date_is_undated(self):
        assert paths([row(signed_on=None)]) == ['Northwind/Northwind Studio LLC - undated.pdf']

    def test_the_business_name_when_there_is_no_legal_name(self):
        assert paths([row('', business_name='Northwind Studio')]) == [
            'Northwind/Northwind Studio - 2026-03-04.pdf'
        ]

    def test_a_w9_with_no_name_at_all_is_called_w9(self):
        assert paths([row('', business_name='  ')]) == ['Northwind/W-9 - 2026-03-04.pdf']

    def test_the_extension_is_what_the_file_is_not_what_it_was_called(self):
        scan = row(content_type='image/jpeg', original_filename='scan.pdf')
        assert extension_of(scan) == '.jpg'
        for content_type, ext in [
            ('application/pdf', '.pdf'),
            ('image/png', '.png'),
            ('image/webp', '.webp'),
            ('image/heic', '.heic'),
        ]:
            assert extension_of(row(content_type=content_type)) == ext

    def test_an_unknown_type_falls_back_to_the_uploaded_extension_or_none(self):
        assert extension_of(row(content_type='', original_filename='W9.PDF')) == '.pdf'
        assert extension_of(row(content_type='', original_filename='noextension')) == ''
        assert file_name_of(row(content_type='', original_filename='x')).endswith('2026-03-04')

    def test_characters_a_platform_refuses_are_cleaned(self):
        [path] = paths([row('Acme: Sales/East <LLC>?', vendor='A/B\\C*')])
        assert path == 'A_B_C_/Acme_ Sales_East _LLC__ - 2026-03-04.pdf'

    def test_a_reserved_name_is_avoided(self):
        assert paths([row('x', vendor='CON')])[0].startswith('_CON/')

    def test_a_long_name_never_takes_the_date_or_the_extension_with_it(self):
        [path] = paths([row('N' * 300)])
        name = path.split('/')[1]
        assert name == 'N' * NAME_MAX + ' - 2026-03-04.pdf'

    def test_zero_width_and_bidi_characters_are_dropped(self):
        [path] = paths([row('Acme​ ‮Inc')])
        assert path == 'Northwind/Acme Inc - 2026-03-04.pdf'

    def test_the_download_prefix(self):
        assert DOWNLOAD_PREFIX == 'w9s'


class TestCollisions:
    def test_the_same_name_the_same_day_is_numbered(self):
        rows = [row(created=(2026, 4, 1)), row(created=(2026, 4, 2)), row(created=(2026, 4, 3))]
        assert paths(rows) == [
            'Northwind/Northwind Studio LLC - 2026-03-04 (1).pdf',
            'Northwind/Northwind Studio LLC - 2026-03-04 (2).pdf',
            'Northwind/Northwind Studio LLC - 2026-03-04.pdf',
        ]

    def test_the_earlier_one_keeps_the_plain_name(self):
        older, newer = row(created=(2026, 1, 1)), row(created=(2026, 6, 1))
        plan = plan_export([newer, older], MB)
        by_id = {item.row.form_id: item.path for item in plan.items}
        assert by_id[older.form_id].endswith('2026-03-04.pdf')
        assert by_id[newer.form_id].endswith('2026-03-04 (1).pdf')

    def test_names_are_compared_ignoring_case(self):
        rows = [row('ACME', signed_on=None, created=(2026, 1, 1)), row('acme', signed_on=None)]
        assert sorted(paths(rows)) == [
            'Northwind/ACME - undated.pdf',
            'Northwind/acme - undated (1).pdf',
        ]

    def test_two_vendors_differing_only_by_case_share_a_folder_named_by_the_first(self):
        first = row('A', vendor='Acme', signed_on=None)
        second = row('B', vendor='ACME', signed_on=None, created=(2026, 5, 1))
        assert {p.split('/')[0] for p in paths([second, first])} == {'Acme'}

    def test_a_different_extension_is_a_different_file(self):
        rows = [row(), row(content_type='image/png')]
        assert sorted(paths(rows)) == [
            'Northwind/Northwind Studio LLC - 2026-03-04.pdf',
            'Northwind/Northwind Studio LLC - 2026-03-04.png',
        ]

    def test_the_order_does_not_depend_on_the_order_given(self):
        rows = [row(created=(2026, 4, n)) for n in range(1, 6)]
        assert paths(rows) == paths(list(reversed(rows)))


class TestParts:
    def test_one_part_when_it_fits(self):
        plan = plan_export([row(size=10), row('B', size=10)], 100)
        assert plan.part_count == 1 and {i.part_number for i in plan.items} == {1}
        assert plan.total_bytes == 20

    def test_a_part_is_closed_when_the_next_file_would_take_it_over(self):
        plan = plan_export([row(n, size=60) for n in 'ABC'], 100)
        assert plan.part_count == 3
        assert [i.part_number for i in plan.items] == [1, 2, 3]

    def test_a_file_bigger_than_a_part_goes_alone(self):
        plan = plan_export([row('A', size=10), row('B', size=500), row('C', size=10)], 100)
        sizes = {i.row.legal_name: i.part_number for i in plan.items}
        assert sizes == {'A': 1, 'B': 2, 'C': 3}

    def test_files_are_packed_in_path_order_and_a_vendor_may_span_parts(self):
        rows = [row(n, size=60, vendor='V') for n in 'ABCD']
        plan = plan_export(rows, 100)
        assert [i.path for i in plan.items] == sorted(i.path for i in plan.items)
        assert plan.part_count == 4

    def test_nothing_is_no_parts(self):
        plan = plan_export([], 100)
        assert plan.items == [] and plan.part_count == 0 and plan.total_bytes == 0
