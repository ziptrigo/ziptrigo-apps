"""The CSVs of a W-9 export (issue #360, phase 5c): `w9s.csv` (one line per W-9) and
`1099_decisions.csv` (the user's 1099 decisions for the vendors in the export) in part 1 of the
zips, and the free "Export CSV" (`w9s.csv` for a range, without the two columns that say where a
file is in the zips).

**Never more than the last four digits of a taxpayer ID.** `W9Form.tin_last4` is validated on every
write, but this file leaves the site, so it is cut here again whatever the column holds
(`last4_of`: the last four ASCII digits), and every free-text cell goes through
`tin.redact_full_tin`, which masks anything shaped like a whole SSN or EIN. Every text cell is also
guarded against being read as a spreadsheet formula (`export_names.cell_text`, an apostrophe).
Lines end in `\\r\\n`, as the other CSVs of the site do.

**Two cells are not text cells.** The `file` column is the path in the zips exactly as the planner
made it (`export_plan`: already masked and with no leading formula character, so the cell is the
very name of the zip entry, with nothing added). And the last 4 digits are written as `="0012"`
(`tin_cell`) so that Excel keeps the leading zeros: the one deliberate exception to the formula
guard, safe because the branch is reached only for a value that is exactly four ASCII digits
(`last4_of` cuts everything else off), which the code checks again; any other value is written as
the digits it has, never as a formula.
"""

import csv
import re
from collections.abc import Iterable, Iterator
from datetime import date, datetime, tzinfo
from typing import IO

from apps.core.services.export_names import cell_text

from ..models import (
    Decision,
    FormSource,
    TaxClassification,
    TinType,
    W9Decision,
    W9Form,
    W9Status,
)
from ..models.form import LlcTaxClass
from .tin import redact_full_tin

#: In `w9s.csv`, after the columns about the W-9 itself: where its file is in the zips.
FILE_COLUMNS = ['file', 'part']

W9_COLUMNS = [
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

DECISION_COLUMNS = ['vendor', 'tax year', 'decision', 'note', 'decided at']

_ASCII_DIGITS = re.compile(r'[0-9]')


def last4_of(value: str) -> str:
    """The last four digits of `value` and nothing more: ASCII digits only, whatever it holds."""
    return ''.join(_ASCII_DIGITS.findall(value or ''))[-4:]


def _label(choices: type, value: str) -> str:
    try:
        return str(choices(value).label) if value else ''
    except ValueError:
        return str(value)


def tin_cell(last4: str) -> str:
    """The last four digits as a cell that keeps leading zeros in a spreadsheet: `="0012"`. Only
    for a value of exactly four ASCII digits (the formula is then a constant string); anything
    else (fewer digits, nothing) is written plainly, as the digits it holds."""
    digits = last4_of(last4)
    if len(digits) == 4 and digits.isascii() and digits.isdigit():
        return f'="{digits}"'
    return digits


def cell(value: object) -> str:
    """One text cell: no whole taxpayer ID, nothing a spreadsheet would run."""
    text = '' if value is None else str(value)
    return cell_text(redact_full_tin(text))


def _day(value: date | None) -> str:
    return value.isoformat() if value else ''


def _moment(value: datetime | None, zone: tzinfo) -> str:
    return value.astimezone(zone).isoformat(timespec='minutes') if value else ''


def w9_row(form: W9Form, zone: tzinfo, *, file: tuple[str, int] | None = None) -> list[str]:
    """One W-9's line. `file` is `(path in the zips, part number)` for an export's CSV; `None` is
    the free CSV, which has no file columns."""
    vendor = form.vendor.name if form.vendor_id is not None and form.vendor is not None else ''
    row = [
        cell(vendor),
        cell(form.legal_name),
        cell(form.business_name),
        cell(_label(TaxClassification, form.tax_classification)),
        cell(_label(LlcTaxClass, form.llc_tax_class)),
        cell(form.other_classification),
        cell(form.exempt_payee_code),
        cell(form.fatca_code),
        cell(form.address),
        cell(_label(TinType, form.tin_type)),
        tin_cell(form.tin_last4),
        _day(form.signed_on),
        cell(form.form_revision),
        cell(_label(W9Status, form.status)),
        cell(_label(FormSource, form.source)),
        _moment(form.sent_at, zone),
        cell(form.sent_note),
        _moment(form.created_at, zone),
    ]
    if file is not None:
        row += [file[0], str(file[1])]
    return row


class _Echo:
    """A file-like object whose `write` hands the text back, so `csv.writer.writerow` returns the
    line (what a streamed response is made of)."""

    def write(self, value: str) -> str:
        return value


def _w9_rows(
    forms: Iterable[W9Form],
    zone: tzinfo,
    files: dict[object, tuple[str, int]] | None,
) -> Iterator[list[str]]:
    """The header and a row per W-9 (with `files`, only the W-9s that have an entry)."""
    yield W9_COLUMNS + (FILE_COLUMNS if files is not None else [])
    for form in forms:
        entry = None
        if files is not None:
            entry = files.get(form.pk)
            if entry is None:
                continue
        yield w9_row(form, zone, file=entry)


def write_w9s(
    target: IO[str],
    forms: Iterable[W9Form],
    zone: tzinfo,
    *,
    files: dict[object, tuple[str, int]] | None = None,
) -> int:
    """`w9s.csv` into `target` (a text file): the header and a line per W-9. With `files` (form id
    -> path and part) the file columns are written, and a W-9 with no entry there is left out (it
    is not in the zips). Returns the number of lines written."""
    writer = csv.writer(target)
    count = -1  # the header is not a W-9
    for row in _w9_rows(forms, zone, files):
        writer.writerow(row)
        count += 1
    return count


def stream_w9s(forms: Iterable[W9Form], zone: tzinfo) -> Iterator[bytes]:
    """The free `w9s.csv` (no file columns) a line at a time, as UTF-8: constant memory however
    many W-9s there are."""
    writer = csv.writer(_Echo())
    for row in _w9_rows(forms, zone, None):
        yield writer.writerow(row).encode('utf-8')


def write_missing_w9s(target: IO[str], files: Iterable[tuple[str, int]]) -> None:
    """Lines for files whose W-9 row no longer exists (deleted for good while the export was
    being made, with the file still in a zip): only where the file is, so nothing in the zips is
    unlisted."""
    writer = csv.writer(target)
    blank = [''] * len(W9_COLUMNS)
    for path, part in files:
        writer.writerow([*blank, path, str(part)])


def write_decisions(target: IO[str], decisions: Iterable[W9Decision], zone: tzinfo) -> int:
    """`1099_decisions.csv`: the header and a line per decision. Returns how many."""
    writer = csv.writer(target)
    writer.writerow(DECISION_COLUMNS)
    count = 0
    for decision in decisions:
        writer.writerow(
            [
                cell(decision.vendor.name),
                str(decision.tax_year),
                cell(_label(Decision, decision.decision)),
                cell(decision.note),
                _moment(decision.decided_at, zone),
            ]
        )
        count += 1
    return count


def encoded(text: str) -> Iterator[bytes]:
    """`text` as the UTF-8 chunks a zip entry is written from."""
    yield text.encode('utf-8')
