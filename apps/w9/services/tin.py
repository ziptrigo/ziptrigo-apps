"""Recognising a whole taxpayer ID (an SSN or EIN) in free text -- the one definition.

**The full taxpayer ID is never stored.** Two places must agree on what "a taxpayer ID written in
text" looks like, or a number slips through the one that is stricter than the other:

- what a person **types** (`services.actions.clean_fields` refuses it in every free-text field);
- what the AI **reads** (`services.ai` masks it, and `read_values` then runs the very same
  `clean_fields` as a second guard).

Both use the separator class below: whitespace of every kind (non-breaking and the other Unicode
spaces included), every hyphen and dash (`-`, U+2010 to U+2015, the minus sign and its look-alikes),
and `.`, `/`, `_`, `,` and the middle dots. An SSN written `123-45-6789` with en dashes, middle
dots or underscores is therefore the same number as with hyphens.

Two shapes:

- `FULL_TIN` -- text that is *shaped* like a taxpayer ID: nine digits in a row, the SSN (3-2-4) and
  EIN (2-7) groupings with separators between the groups (never across a line). At least one
  separator is required in the grouped shapes (without one, `12345-6789`, a ZIP+4, would read as
  3-2-4), and a digit may not touch the match (a ten digit phone number is not nine). Used where
  ordinary digits belong (an address, notes, a form revision), so a ZIP code, a ZIP+4 and a phone
  number are left alone.
- `DIGIT_RUN` -- *any* run of 5 or more digits joined by separators, which the AI path masks in
  fields that hold no numbers at all (names, codes, "other").
"""

import re

from apps.core.services.filenames import split_extension

#: Hyphens and dashes, and the other punctuation people put between the groups of a number.
_DASHES = '\\-\u2010-\u2015\u2212\ufe58\ufe63\uff0d'
_PUNCTUATION = '._,/\u00b7\u2219\u22c5\u30fb'
_SEPARATOR_CHARS = _DASHES + _PUNCTUATION

#: Between the groups of a number on one line: whitespace (not a line break) or punctuation.
SEPARATOR = rf'(?:[^\S\r\n]|[{_SEPARATOR_CHARS}])+'

#: A run of 5 or more digits joined by separators (line breaks included) in any amount.
DIGIT_RUN = re.compile(rf'\d(?:[\s{_SEPARATOR_CHARS}]*\d){{4,}}')

#: Text shaped like a whole taxpayer ID (see the module docstring).
FULL_TIN = re.compile(
    rf'(?<![0-9])(?:[0-9]{{9}}|[0-9]{{3}}{SEPARATOR}[0-9]{{2}}{SEPARATOR}[0-9]{{4}}'
    rf'|[0-9]{{2}}{SEPARATOR}[0-9]{{7}})(?![0-9])'
)


def masked(text: str) -> str:
    """`••` and the last four digits of `text` (ASCII, whatever script the digits came in)."""
    digits = ''.join(str(int(ch)) for ch in re.findall(r'\d', text))
    return f'••{digits[-4:]}'


def contains_full_tin(text: str) -> bool:
    """Whether free text holds what looks like a whole taxpayer ID (`123456789`, `123-45-6789`,
    `12-3456789`, also with spaces, dots, en dashes ...). ZIP+4 codes and ordinary phone numbers
    are not."""
    return FULL_TIN.search(text) is not None


def redact_full_tin(value: str) -> str:
    """Mask text shaped like a whole taxpayer ID to `••` and its last 4 digits, leaving every other
    number (a ZIP code, a ZIP+4, a phone number, a revision date) alone."""
    return FULL_TIN.sub(lambda match: masked(match.group()), value)


def mask_digit_runs(value: str) -> str:
    """Keep only the last 4 digits of any run of 5 or more digits (joined by separators):
    `Jo Doe 123-45-6789` becomes `Jo Doe ••6789`. Text with no such run is returned as it is."""
    return DIGIT_RUN.sub(lambda match: masked(match.group()), value)


def redact_filename(name: str) -> str:
    """`name` with anything shaped like a whole taxpayer ID masked in its stem, its extension kept:
    `w9_EIN_12-3456789.pdf` is `w9_EIN_••6789.pdf`. What a page or the API says about a file's
    name, since the person who named it (or the vendor or email that sent it) may have put the
    number there; the stored name and the file itself are untouched."""
    stem, extension = split_extension(name)
    return redact_full_tin(stem) + extension
