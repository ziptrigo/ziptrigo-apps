"""Planning an export (issue #360, phase 5c): which folder and file name each W-9 gets inside the
zips and which zip it goes into. Pure functions: no database, no storage. The naming rules and the
packing are shared with Receipts and To-do (`apps.core.services.export_names`).

The layout is `<Vendor>/<name> - <signed date>.<ext>`: the vendor's folder (`No vendor` for a W-9
filed under none), the name on the form (the legal name, else the business name, else `W-9`), the
date it was signed (`undated` when nobody wrote one) and the extension of what the file really is
(from its contents, not from what it was called). Folders and files are unique ignoring case
across every zip (`name (1).pdf`; the first spelling of a folder wins), so extracting all the zips
into one folder merges cleanly; the order of rows is deterministic (vendor, signing date, when it
was added, id), so the earlier W-9 keeps the plain name. Items are then sorted by path and packed
in order: a zip is closed when the next file would take it over the part size (a file is never cut
in two; a file bigger than the part size goes alone).

**The path is final and safe as it is.** It is both the zip entry's name and the `file` column of
`w9s.csv`, which must be the same string, so the planner does what the CSV's cell guard would
otherwise do to it: anything shaped like a whole taxpayer ID in the vendor's name or the name on the
form is masked to `••` and its last four digits (`tin.redact_full_tin`; vendor names come from
emails and the AI, so "Store 123-45-6789" is possible), and a component never starts with `=`, `+`,
`-` or `@` (a spreadsheet would run it), the leading characters being dropped. A component with
nothing left takes its default name.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from uuid import UUID

from apps.core.services.export_names import (
    Folders,
    clean_file_name,
    clean_folder_name,
    pack_parts,
    split_extension,
    unique_path,
)

from .tin import mask_digit_runs, redact_full_tin

NO_VENDOR = 'No vendor'
UNNAMED = 'W-9'
UNDATED = 'undated'
#: Longest name on the form that goes into a file name (the date and extension follow it).
NAME_MAX = 80

#: What the sniffed content type of a stored W-9 is called on disk.
EXTENSIONS = {
    'application/pdf': '.pdf',
    'image/jpeg': '.jpg',
    'image/png': '.png',
    'image/webp': '.webp',
    'image/heic': '.heic',
}


@dataclass(frozen=True, slots=True)
class ExportRow:
    """One W-9 file as the planner sees it (what it needs is copied into the export)."""

    form_id: UUID
    vendor: str
    legal_name: str
    business_name: str
    signed_on: date | None
    created_at: datetime
    content_type: str
    original_filename: str
    file_key: str
    size_bytes: int


@dataclass(slots=True)
class PlannedItem:
    row: ExportRow
    path: str
    part_number: int = 0


@dataclass(slots=True)
class Plan:
    items: list[PlannedItem] = field(default_factory=list)
    part_count: int = 0

    @property
    def total_bytes(self) -> int:
        return sum(item.row.size_bytes for item in self.items)


def _row_order(row: ExportRow) -> tuple:
    return (
        row.vendor.casefold(),
        row.signed_on is None,
        row.signed_on or date.min,
        row.created_at,
        str(row.form_id),
    )


def extension_of(row: ExportRow) -> str:
    """`.pdf` for a PDF: from what the file is, else from the extension it was uploaded with."""
    known = EXTENSIONS.get(row.content_type)
    if known:
        return known
    return split_extension(row.original_filename)[1].lower()


#: What a spreadsheet would run (see `export_names.looks_like_formula`), whitespace and dots (which
#: the name cleaning removes from the start anyway) in front of it.
_LEADING = re.compile(r'^[\s.=+\-@]+')


def safe_text(text: str) -> str:
    """`text` ready to become a path component: format characters dropped (they would vanish in the
    cleaning and could uncover a formula character), a whole taxpayer ID masked, and nothing a
    spreadsheet would run (nor a space or dot) at the start. May be empty."""
    text = unicodedata.normalize('NFC', text)
    text = ''.join(char for char in text if unicodedata.category(char) not in ('Cf', 'Cs', 'Co'))
    return _LEADING.sub('', redact_full_tin(text))


def display_name_of(row: ExportRow) -> str:
    """The name on the form that goes into the file name: safe and cut (see `safe_text`)."""
    name = safe_text(row.legal_name) or safe_text(row.business_name) or UNNAMED
    # The name is cut first, so a long one never takes the date (or the extension) with it.
    return _LEADING.sub('', name[:NAME_MAX]) or UNNAMED


def file_name_of(row: ExportRow, name: str | None = None) -> str:
    """`Northwind Studio LLC - 2026-03-04.pdf` (`name`: the name part, when it was changed)."""
    signed = row.signed_on.isoformat() if row.signed_on else UNDATED
    return clean_file_name(
        f'{display_name_of(row) if name is None else name} - {signed}{extension_of(row)}',
        fallback=UNNAMED,
    )


_DIGITS = re.compile(r'[0-9]')


def _shaped_like_a_tin(vendor: str, name: str) -> bool:
    path = f'{vendor}/{name}'
    return redact_full_tin(path) != path


def _taxpayer_safe(row: ExportRow, vendor: str) -> tuple[str, str]:
    """`(folder, file name)` such that the whole path holds nothing shaped like a taxpayer ID. Each
    part is safe alone (`safe_text`), but digits at the end of the folder and the start of the
    name (or the name and the date) can join across the `/` and the ` - ` into one. Any such match
    has a run of 5 or more digits on one side, which are masked first (the date is not touched);
    if three short pieces still join, every digit of the folder and the name goes (`#`)."""
    name = display_name_of(row)
    file = file_name_of(row, name)
    if not _shaped_like_a_tin(vendor, file):
        return vendor, file
    vendor, name = mask_digit_runs(vendor), mask_digit_runs(name)
    file = file_name_of(row, name)
    if _shaped_like_a_tin(vendor, file):
        vendor, name = _DIGITS.sub('#', vendor), _DIGITS.sub('#', name)
        file = file_name_of(row, name)
    return vendor, file


def plan_export(rows: list[ExportRow], part_bytes: int) -> Plan:
    """Give every row its path and its part."""
    folders = Folders()
    used: set[str] = set()
    items: list[PlannedItem] = []
    for row in sorted(rows, key=_row_order):
        vendor = folders.resolve('', clean_folder_name(safe_text(row.vendor), NO_VENDOR))
        vendor, name = _taxpayer_safe(row, vendor)
        path = unique_path(vendor, name, used)
        items.append(PlannedItem(row=row, path=path))

    items.sort(key=lambda item: (item.path.casefold(), item.path))
    numbers = pack_parts((item.row.size_bytes for item in items), part_bytes)
    for item, number in zip(items, numbers, strict=True):
        item.part_number = number
    return Plan(items=items, part_count=numbers[-1] if numbers else 0)


#: What a zip is downloaded as (`w9s-2026-11-16-part-01-of-05.zip`): the one place the name is
#: written, read by `KIND` (`exports.py`), which the engine names the parts from.
DOWNLOAD_PREFIX = 'w9s'
