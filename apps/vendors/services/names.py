"""What a vendor is called, and the key it is matched under."""

import re
import unicodedata

from django.core.exceptions import ValidationError

from ..models import MAX_VENDOR_NAME_LENGTH

#: Trailing words that say what kind of company it is, not which one. Dropped (repeatedly, but
#: never down to nothing) when a name becomes a key, so `ACME Industries, LLC` and `ACME
#: Industries` are the same vendor. Dots are removed before this (`L.L.C.` is `llc`).
LEGAL_FORMS = frozenset(
    {
        'ab',
        'ag',
        'aps',
        'as',
        'bv',
        'co',
        'company',
        'corp',
        'corporation',
        'eurl',
        'gmbh',
        'inc',
        'incorporated',
        'kg',
        'kk',
        'limited',
        'llc',
        'llp',
        'lda',
        'lp',
        'ltd',
        'ltda',
        'nv',
        'oy',
        'plc',
        'pllc',
        'pte',
        'pty',
        'sa',
        'sarl',
        'sas',
        'sl',
        'spa',
        'srl',
        'ug',
    }
)


def clean_name(name: str | None) -> str:
    """`name` with control characters removed and whitespace collapsed (what a vendor is called)."""
    text = ''.join(ch for ch in name or '' if unicodedata.category(ch) != 'Cc' or ch.isspace())
    return ' '.join(text.split())


def normalize_key(name: str) -> str:
    """The key `name` is matched under: NFKC, casefolded, Latin accents stripped, `&` read as
    "and", dots and apostrophes removed (`L.L.C.` is `llc`, `McDonald's` is `mcdonalds`), any other
    punctuation a word break, a leading "the" and the trailing legal forms (`LEGAL_FORMS`) dropped.
    Neither is ever dropped down to nothing: the key of `The Co` is `co`. A name with no letters or
    digits at all keys as its own casefolded text."""
    text = unicodedata.normalize('NFKC', name).casefold()
    # Only accents on an ASCII letter: stripping the marks of other scripts (a kana's dakuten) would
    # turn one name into another.
    kept: list[str] = []
    for char in unicodedata.normalize('NFKD', text):
        if unicodedata.combining(char) and kept and kept[-1].isascii():
            continue
        kept.append(char)
    text = ''.join(kept).replace('&', ' and ')
    text = re.sub(r"[.'’`´]", '', text)
    tokens = re.sub(r'[\W_]+', ' ', text).split()
    if len(tokens) > 1 and tokens[0] == 'the':
        tokens = tokens[1:]
    while len(tokens) > 1 and tokens[-1] in LEGAL_FORMS:
        tokens.pop()
    key = ' '.join(tokens) or ' '.join(unicodedata.normalize('NFKC', name).casefold().split())
    return key[:MAX_VENDOR_NAME_LENGTH]


def check_name(name: str, label: str = 'The vendor name') -> str:
    """A name typed by the user, cleaned and checked."""
    cleaned = clean_name(name)
    if not cleaned:
        raise ValidationError('Enter a vendor name.')
    if len(cleaned) > MAX_VENDOR_NAME_LENGTH:
        raise ValidationError(f'{label} can be at most {MAX_VENDOR_NAME_LENGTH} characters.')
    return cleaned
