"""Cutting and turning the image of a receipt page (issue #385).

The user can crop an image page and turn it (by quarter turns and by a little, "straighten"). **The
stored file never changes**: the edit is a small JSON value kept on the page's row (`Receipt.
image_edit` for page 1, `ReceiptPage.image_edit` for the others) and applied

- by the browser, to the big preview and the page strip's small pictures (`static/receipts/js/
  image_edit.js`), and
- by the server, to the image the AI is sent (`services.documents`, in the sandboxed child, on the
  full-size decoded image, before it is downscaled).

It is not applied to the download of a page, "Open full size", the zip export, the CSV or the
duplicate check: those are about the file.

**The value** is `{"quarter": 0-3, "fine": -45..45, "crop": [x, y, w, h]}`, or `{}` for no edit:

- `quarter`: whole turns to the right (clockwise), modulo 4;
- `fine`: the straightening, in degrees clockwise, in steps of 0.5;
- `crop`: the area kept, as fractions (0 to 1) of the **rotated frame** -- the smallest rectangle
  holding the picture once it has been turned by `quarter * 90 + fine` degrees (what is outside
  the picture, the corners a tilt opens, is white). `w` and `h` are at least `MIN_CROP`.

An edit that changes nothing is stored as `{}`, so "edited" is `bool(edit)`. A damaged stored value
reads as no edit (`stored`), never as an error: it is only ever written by `save_edit`.
"""

import hmac
import math
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.utils import timezone
from django.utils.crypto import salted_hmac

from ..models import Receipt, ReceiptPage
from .documents import HEIC, JPEG, PNG, WEBP
from .pages import PageFile, own_file, row_file

#: The straightening goes this far either way, in steps of `FINE_STEP` degrees.
MAX_FINE = 45
FINE_STEP = 0.5
#: The smallest side of the crop, as a fraction of the rotated frame.
MIN_CROP = 0.02

#: What can be edited: the images a browser shows inline (a HEIC through its stored JPEG).
EDITABLE_TYPES = frozenset({JPEG, PNG, WEBP, HEIC})

NOT_AN_IMAGE_MESSAGE = 'Only an image can be cropped and rotated.'
TRASHED_MESSAGE = 'Restore the receipt before changing it.'
NO_PAGE_MESSAGE = 'This page no longer exists. Reload the page and try again.'
CHANGED_MESSAGE = 'This page changed since you opened it. Reload the page and try again.'

_EPSILON = 1e-6


def _number(value: Any, field: str, message: str) -> float:
    if isinstance(value, bool):
        raise ValidationError({field: message})
    try:
        number = float(value)
    except TypeError, ValueError:
        raise ValidationError({field: message}) from None
    if not math.isfinite(number):
        raise ValidationError({field: message})
    return number


def _canonical(quarter: int, fine: float, crop: list[float]) -> dict:
    """The stored form of an edit, `{}` when it changes nothing."""
    quarter %= 4
    if quarter == 0 and fine == 0 and crop == [0.0, 0.0, 1.0, 1.0]:
        return {}
    return {'quarter': quarter, 'fine': fine, 'crop': crop}


def clean_edit(data: Any) -> dict:
    """The canonical edit for `data` (a mapping with `quarter`, `fine` and `crop`; any of them may
    be left out, meaning no turn, no straightening and the whole image), or `{}` when it changes
    nothing. Numbers may be strings (a form). Each refusal is a `ValidationError` keyed by the
    field.

    Raises:
        ValidationError: a value that is not a number, a straightening outside -45 to 45 or not a
            multiple of 0.5, a crop that is smaller than `MIN_CROP` or reaches outside the image.
    """
    if not isinstance(data, dict):
        raise ValidationError('Send the crop and rotation as an object.')
    quarter_value = _number(
        data.get('quarter', 0), 'quarter', 'The number of turns must be a whole number.'
    )
    if quarter_value != int(quarter_value) or abs(quarter_value) > 1000:
        raise ValidationError({'quarter': 'The number of turns must be a whole number.'})
    fine = _number(
        data.get('fine', 0),
        'fine',
        f'Straighten must be between -{MAX_FINE} and {MAX_FINE} degrees, in steps of {FINE_STEP}.',
    )
    steps = fine / FINE_STEP
    if abs(fine) > MAX_FINE or abs(steps - round(steps)) > _EPSILON:
        raise ValidationError(
            {
                'fine': f'Straighten must be between -{MAX_FINE} and {MAX_FINE} degrees, '
                f'in steps of {FINE_STEP}.'
            }
        )
    fine = round(steps) * FINE_STEP
    raw_crop = data.get('crop', [0, 0, 1, 1])
    crop_message = 'The crop area must lie inside the image.'
    if not isinstance(raw_crop, list | tuple) or len(raw_crop) != 4:
        raise ValidationError({'crop': crop_message})
    x, y, w, h = (_number(value, 'crop', crop_message) for value in raw_crop)
    if (
        x < -_EPSILON
        or y < -_EPSILON
        or w < MIN_CROP - _EPSILON
        or h < MIN_CROP - _EPSILON
        or x + w > 1 + _EPSILON
        or y + h > 1 + _EPSILON
    ):
        raise ValidationError({'crop': crop_message})
    # Rounded to four places, and kept inside the frame whatever the rounding did.
    x, y = max(round(x, 4), 0.0), max(round(y, 4), 0.0)
    w, h = min(max(round(w, 4), MIN_CROP), 1 - x), min(max(round(h, 4), MIN_CROP), 1 - y)
    return _canonical(int(quarter_value), fine, [x, y, w, h])


def stored(value: Any) -> dict:
    """The edit held by a row's `image_edit`, as `clean_edit` would give it, or `{}` when there is
    none or the value is damaged (it is only ever written through `save_edit`, so that is a
    manual change; reading never raises)."""
    if not value:
        return {}
    try:
        return clean_edit(value)
    except ValidationError:
        return {}


def is_edited(value: Any) -> bool:
    return bool(stored(value))


def describe(value: Any) -> str:
    """What an edit does, in words: `turned 90° right, straightened 3°, cropped to 28% x 96%`
    (empty for no edit)."""
    edit = stored(value)
    if not edit:
        return ''
    bits = []
    quarter = edit['quarter']
    if quarter:
        bits.append({1: 'turned 90° right', 2: 'turned 180°', 3: 'turned 90° left'}[quarter])
    fine = edit['fine']
    if fine:
        bits.append(f'straightened {fine:g}°')
    x, y, w, h = edit['crop']
    if (x, y, w, h) != (0, 0, 1, 1):
        bits.append(f'cropped to {round(w * 100)}% × {round(h * 100)}%')
    return ', '.join(bits)


def edited_note(numbers: list[int], page_total: int) -> str:
    """The sentence the "Re-run extraction" question adds when pages `numbers` (of `page_total`)
    are cropped or rotated: they are read as edited. Empty when none is."""
    if not numbers:
        return ''
    if page_total == 1:
        return 'The image is read as you cropped and rotated it.'
    if len(numbers) == 1:
        return f'Page {numbers[0]} is read as you cropped and rotated it.'
    listed = ', '.join(str(n) for n in numbers[:-1]) + f' and {numbers[-1]}'
    return f'Pages {listed} are read as you cropped and rotated them.'


def is_editable(page: PageFile) -> bool:
    """Whether `page` can be cropped and rotated: an image the page can show (a HEIC original is
    shown through its stored JPEG, so it needs one)."""
    if not page.file_key or page.content_type not in EDITABLE_TYPES:
        return False
    return page.content_type != HEIC or bool(page.preview_key)


def page_token(page: PageFile) -> str:
    """Which file a page is, as an opaque value for the dialog to post back (`save_edit`): a keyed
    hash of the stored object's key, which is what stays with a file when a merge or a split moves
    it to another page number or receipt (the key itself is never shown)."""
    return salted_hmac('receipts.image_edit.page', page.file_key, algorithm='sha256').hexdigest()[
        :32
    ]


def save_edit(receipt: Receipt, number: int, data: Any, token: str | None = None) -> dict:
    """Store the edit `data` for page `number` of `receipt` (replacing the earlier one; `{}`, or
    an edit that changes nothing, removes it) and return what was stored.

    The receipt's row is locked first, which is what the merge and the split lock before they
    move pages, so an edit can never be written to a page that was moving: the page is read again
    under the lock. `token` (`page_token` of the page the person was looking at; `None` skips the
    check) says which file that was: if a merge or a split in another tab put another file at
    `number` since, nothing is stored. Only the edit changes, never a file or a field of the
    receipt.

    Raises:
        ValidationError: the receipt is in the Trash, the page is not an image (or a HEIC with no
            JPEG to show), the page is no longer the file `token` names, or `data` is not an
            acceptable edit.
        Http404: the receipt or the page no longer exists.
    """
    edit = clean_edit(data)
    with transaction.atomic():
        locked = (
            Receipt.objects.select_for_update(of=('self',))
            .filter(pk=receipt.pk, user_id=receipt.user_id, uploaded=True)
            .first()
        )
        if locked is None:
            raise Http404('This receipt no longer exists.')
        if locked.deleted_at is not None:
            raise ValidationError(TRASHED_MESSAGE)
        if number == 1:
            row: Receipt | ReceiptPage = locked
            page_file = own_file(locked)
        else:
            found = ReceiptPage.objects.filter(receipt=locked, number=number).first()
            if found is None:
                raise ValidationError(NO_PAGE_MESSAGE)
            row = found
            page_file = row_file(found)
        if token is not None and not hmac.compare_digest(
            token.encode(), page_token(page_file).encode()
        ):
            raise ValidationError(CHANGED_MESSAGE)
        if not is_editable(page_file):
            raise ValidationError(NOT_AN_IMAGE_MESSAGE)
        if row.image_edit != edit:
            row.image_edit = edit
            if isinstance(row, Receipt):
                row.save(update_fields=['image_edit', 'updated_at'])
            else:
                row.save(update_fields=['image_edit'])
                Receipt.objects.filter(pk=locked.pk).update(updated_at=timezone.now())
    return edit
