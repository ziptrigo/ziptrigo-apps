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

**Automatic edits** (issue #388). The AI finds where the receipt is in a photo and the server turns
its four corners into an edit (`edit_from_outline`); such an edit also carries `"auto": true`
(kept only as a boolean `true`). It is the same edit in every other way (Show original, Reset,
downloads and exports behave as for a manual one), but the page says "Cropped automatically" and
the automatic merge ignores it (`is_user_edit`: only a crop the person made counts as them having
looked at the receipt). The flag stays only while the values are the automatic ones: the dialog
posts `auto` only when nothing was changed from the suggestion (`save_edit(..., auto=True)`).
"""

import hmac
import logging
import math
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.utils import timezone
from django.utils.crypto import salted_hmac

from apps.billing.services import InsufficientCreditsError, spend_credits

from ..models import Receipt, ReceiptPage, ReceiptsSettings
from .accounts import get_account
from .documents import HEIC, JPEG, PNG, WEBP, frame_size, to_frame
from .errors import AccountFrozenError
from .pages import PageFile, own_file, row_file

logger = logging.getLogger(__name__)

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

#: Auto-crop leaves this much background around the receipt, as a fraction of the receipt's width
#: (issue #388: some background is acceptable, a clipped receipt is not). One of the two numbers
#: to tune after trying `receipts_autocrop_try` on real photos; the other is `ai.MIN_CONFIDENCE`.
CROP_MARGIN = 0.01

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


def _canonical(quarter: int, fine: float, crop: list[float], auto: bool = False) -> dict:
    """The stored form of an edit, `{}` when it changes nothing."""
    quarter %= 4
    if quarter == 0 and fine == 0 and crop == [0.0, 0.0, 1.0, 1.0]:
        return {}
    edit: dict = {'quarter': quarter, 'fine': fine, 'crop': crop}
    if auto:
        edit['auto'] = True
    return edit


def clean_edit(data: Any) -> dict:
    """The canonical edit for `data` (a mapping with `quarter`, `fine` and `crop`; any of them may
    be left out, meaning no turn, no straightening and the whole image), or `{}` when it changes
    nothing. Numbers may be strings (a form). `auto` is kept only as the boolean `true`. Each
    refusal is a `ValidationError` keyed by the field.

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
    return _canonical(int(quarter_value), fine, [x, y, w, h], data.get('auto') is True)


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


def is_auto(value: Any) -> bool:
    """Whether the edit is an automatic crop (`"auto": true`), not changed by the person."""
    return bool(stored(value).get('auto'))


def is_user_edit(value: Any) -> bool:
    """Whether the person cropped or rotated the page: an edit that is not an automatic one. This
    is what "they have looked at it" means to the automatic merge."""
    edit = stored(value)
    return bool(edit) and not edit.get('auto')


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
    are cropped or rotated, by the person or automatically: they are read as edited. Empty when
    none is."""
    if not numbers:
        return ''
    if page_total == 1:
        return 'The image is read cropped and rotated.'
    if len(numbers) == 1:
        return f'Page {numbers[0]} is read cropped and rotated.'
    listed = ', '.join(str(n) for n in numbers[:-1]) + f' and {numbers[-1]}'
    return f'Pages {listed} are read cropped and rotated.'


def is_editable(page: PageFile) -> bool:
    """Whether `page` can be cropped and rotated: an image the page can show (a HEIC original is
    shown through its stored JPEG, so it needs one)."""
    if not page.file_key or page.content_type not in EDITABLE_TYPES:
        return False
    return page.content_type != HEIC or bool(page.preview_key)


def _token_for(key: str) -> str:
    return salted_hmac('receipts.image_edit.page', key, algorithm='sha256').hexdigest()[:32]


def page_token(page: PageFile) -> str:
    """Which file a page is, as an opaque value for the dialog to post back (`save_edit`): a keyed
    hash of the stored object's key, which is what stays with a file when a merge or a split moves
    it to another page number or receipt (the key itself is never shown). A shrunk page whose
    original is kept (issue #391) is edited on that original, so its token is the original's."""
    return _token_for(page.kept_file_key or page.file_key)


def editing_edit(page: PageFile) -> dict:
    """The edit the dialog starts from: the original's while a shrunk page keeps it (the crop is
    baked into the shrunk file; a new one is made on the original), else the page's own."""
    return stored(page.kept_image_edit if page.kept_file_key else page.image_edit)


def _find_page(receipt: Receipt, number: int) -> tuple[Receipt | ReceiptPage, PageFile]:
    """The row holding page `number` of `receipt` (the receipt itself for page 1) and its file.

    Raises:
        ValidationError: the receipt has no such page.
    """
    if number == 1:
        return receipt, own_file(receipt)
    found = ReceiptPage.objects.filter(receipt=receipt, number=number).first()
    if found is None:
        raise ValidationError(NO_PAGE_MESSAGE)
    return found, row_file(found)


def _checked_page(
    receipt: Receipt, number: int, token: str | None
) -> tuple[Receipt | ReceiptPage, PageFile]:
    if receipt.deleted_at is not None:
        raise ValidationError(TRASHED_MESSAGE)
    row, page_file = _find_page(receipt, number)
    if token is not None and not any(
        hmac.compare_digest(token.encode(), _token_for(key).encode())
        for key in (page_file.file_key, page_file.kept_file_key)
        if key
    ):
        raise ValidationError(CHANGED_MESSAGE)
    if not is_editable(page_file):
        raise ValidationError(NOT_AN_IMAGE_MESSAGE)
    return row, page_file


def check_page(receipt: Receipt, number: int, token: str | None) -> PageFile:
    """The refusals every change of a page's edit shares, for the receipt as it is now: the
    receipt is not in the Trash, the page exists, is still the file `token` names (`None` skips
    that) and is an image that can be edited. Returns the page's file.

    Raises:
        ValidationError: any of those.
    """
    return _checked_page(receipt, number, token)[1]


def _lock_receipt(receipt: Receipt) -> Receipt:
    locked = (
        Receipt.objects.select_for_update(of=('self',))
        .filter(pk=receipt.pk, user_id=receipt.user_id, uploaded=True)
        .first()
    )
    if locked is None:
        raise Http404('This receipt no longer exists.')
    return locked


def _save_row(locked: Receipt, row: Receipt | ReceiptPage, *fields: str) -> None:
    if isinstance(row, Receipt):
        row.save(update_fields=[*fields, 'updated_at'])
    else:
        row.save(update_fields=list(fields))
        Receipt.objects.filter(pk=locked.pk).update(updated_at=timezone.now())


def save_edit(
    receipt: Receipt, number: int, data: Any, token: str | None = None, *, auto: bool = False
) -> dict:
    """Store the edit `data` for page `number` of `receipt` (replacing the earlier one; `{}`, or
    an edit that changes nothing, removes it) and return what was stored.

    The receipt's row is locked first, which is what the merge and the split lock before they
    move pages, so an edit can never be written to a page that was moving: the page is read again
    under the lock. `token` (`page_token` of the page the person was looking at; `None` skips the
    check) says which file that was: if a merge or a split in another tab put another file at
    `number` since, nothing is stored. Only the edit changes, never a file or a field of the
    receipt. `auto` keeps the edit marked as automatic (issue #388): the dialog says so only when
    the person saved the suggestion as it was.

    Raises:
        ValidationError: the receipt is in the Trash, the page is not an image (or a HEIC with no
            JPEG to show), the page is no longer the file `token` names, or `data` is not an
            acceptable edit.
        Http404: the receipt or the page no longer exists.
    """
    edit = clean_edit({**data, 'auto': True} if auto and isinstance(data, dict) else data)
    with transaction.atomic():
        locked = _lock_receipt(receipt)
        row, _ = _checked_page(locked, number, token)
        if row.kept_file_key:
            # A shrunk page whose original is kept (issue #391): the new crop is made on the
            # original, which is put back with it and shrunk again (the crop baked in). The page
            # is `pending` meanwhile, so a receipt being read now is shrunk once that settles.
            if stored(row.kept_image_edit) != edit:
                from . import shrinking  # it imports this module

                original = shrinking.restore_locked(locked, row, edit=edit)
                shrinking.queue_page(locked, original)
        elif row.image_edit != edit:
            row.image_edit = edit
            _save_row(locked, row, 'image_edit')
    return edit


def edit_from_outline(
    width: int, height: int, outline: Any, margin: float = CROP_MARGIN, floor: float = CROP_MARGIN
) -> dict | None:
    """The automatic edit (issue #388) for a receipt whose four corners the AI found in an image
    of `width` x `height` pixels (oriented, the frame the browser and `documents` work in).

    `outline.corners` are four `(x, y)` points (objects with `.x` and `.y`, fractions of the image,
    origin top-left, y down) in the receipt's own reading order: its top-left, top-right,
    bottom-right and bottom-left as it reads upright. `outline.orientation` (0, 90, 180 or 270: how
    far the receipt is turned clockwise) is a cross-check.

    - The clockwise turn that makes the top edge (TL to TR) horizontal and left to right is the
      *total* rotation: `quarter` takes its whole quarter turns and `fine` the rest, in steps of
      `FINE_STEP` and within `MAX_FINE` degrees.
    - The four corners are turned into the rotated frame (the very `documents.frame_size` and
      `to_frame` the server's and the browser's `image_edit` use); their bounding box, widened by
      `margin` of the receipt's width on every side (and at least `floor` of the photo's longer
      side, so a narrow receipt still gets a usable margin) and kept inside the frame (and at
      least `MIN_CROP`), is the crop. Perspective is not corrected: a trapezoid is covered by its
      bounding box (some background is acceptable, a clipped receipt is not).

    Returns the edit (marked `"auto": true`), `{}` when the receipt fills the image and nothing
    needs turning, or `None` when the outline is unusable (a top edge with no length, or one that
    disagrees with `orientation` by more than 45 degrees)."""
    points = [(corner.x * width, corner.y * height) for corner in outline.corners]
    if len(points) != 4 or width < 1 or height < 1:
        return None
    (left_x, left_y), (right_x, right_y) = points[0], points[1]
    edge = math.hypot(right_x - left_x, right_y - left_y)
    if edge < 1e-6:
        return None
    # The top edge points `angle` degrees clockwise from "to the right" (y grows downwards);
    # turning the image clockwise by `-angle` makes it level.
    total = -math.degrees(math.atan2(right_y - left_y, right_x - left_x))
    total = (total + 180) % 360 - 180
    expected = -(getattr(outline, 'orientation', 0) or 0)
    if abs((total - expected + 180) % 360 - 180) > 45:
        return None
    turns = round(total / 90)
    fine = round((total - 90 * turns) / FINE_STEP) * FINE_STEP
    fine = max(-MAX_FINE, min(MAX_FINE, fine))
    degrees = turns * 90 + fine

    frame_w, frame_h = frame_size(width, height, degrees)
    framed = [to_frame(x, y, width, height, degrees) for x, y in points]
    pad = max(margin * edge, floor * max(width, height))
    left = max(min(u for u, _ in framed) - pad, 0.0)
    top = max(min(v for _, v in framed) - pad, 0.0)
    right = min(max(u for u, _ in framed) + pad, frame_w)
    bottom = min(max(v for _, v in framed) + pad, frame_h)

    def fractions(low: float, high: float, size: float) -> tuple[float, float]:
        # Four places, rounded outwards: the crop never ends up smaller than the paper.
        first = math.floor(max(low / size, 0.0) * 10000) / 10000
        last = math.ceil(min(high / size, 1.0) * 10000) / 10000
        if last - first < MIN_CROP:
            middle = (first + last) / 2
            first = max(0.0, min(1.0 - MIN_CROP, middle - MIN_CROP / 2))
            last = first + MIN_CROP
        return first, last

    x0, x1 = fractions(left, right, frame_w)
    y0, y1 = fractions(top, bottom, frame_h)
    try:
        return clean_edit(
            {'quarter': turns, 'fine': fine, 'crop': [x0, y0, x1 - x0, y1 - y0], 'auto': True}
        )
    except ValidationError:
        return None


def save_auto_edit(receipt: Receipt, number: int, edit: dict, file_key: str) -> dict:
    """Mark page `number` of `receipt` as "auto-crop tried" and, when `edit` (an automatic edit,
    `{}` for none found) is something, store it **and charge for it**, in one transaction
    (issue #388; the intake's own call, see `services.autocrop`). Returns what was stored (`{}`
    when nothing was).

    The receipt's row is locked first, like `save_edit`, and the write is conditional on the page
    still holding the file `file_key` was read from, **without an edit** and **not yet tried**:
    a person who cropped by hand in the meantime always wins (nothing is stored or charged), and
    a page is never tried twice. The charge is `ReceiptsSettings.auto_crop_price` (nothing at 0)
    and only for a stored crop: an account that is paused or can't pay keeps the page as it is
    (still marked as tried: the reading goes on without a crop), and a failed attempt (`edit` is
    `{}`) costs nothing, so there is never a refund to make. **The crop credit is kept when the
    reading that follows fails** (`unreadable`, `too_large`): only the reading's own charge is
    refunded, since the crop was made and stored (the Costs page says so)."""
    with transaction.atomic():
        try:
            locked = _lock_receipt(receipt)
            row, page_file = _find_page(locked, number)
        except Http404, ValidationError:
            return {}
        if page_file.file_key != file_key or row.auto_crop_checked:
            return {}
        row.auto_crop_checked = True
        fields = ['auto_crop_checked']
        stored_edit: dict = {}
        if (
            edit
            and not stored(row.image_edit)
            and locked.deleted_at is None
            and is_editable(page_file)
            and not get_account(locked.user).is_frozen
        ):
            price = ReceiptsSettings.load().auto_crop_price
            try:
                if price > 0:
                    spend_credits(
                        locked.user,
                        price,
                        description=description(locked, page_file),
                        source='receipts',
                    )
            except InsufficientCreditsError:
                logger.info(
                    'Receipt %s: no credits for the auto-crop of page %s', locked.pk, number
                )
            else:
                row.image_edit = edit
                fields.append('image_edit')
                stored_edit = edit
        _save_row(locked, row, *fields)
    return stored_edit


def description(receipt: Receipt, page_file: PageFile) -> str:
    """The ledger line of an auto-crop: `Receipts: auto-crop: <file name cut to 60>`."""
    name = (page_file.original_filename or receipt.original_filename or 'receipt')[:60]
    return f'Receipts: auto-crop: {name}'


def charge_suggestion(receipt: Receipt, number: int, token: str | None) -> int:
    """Charge `ReceiptsSettings.auto_crop_price` for an auto-crop suggestion the Crop & rotate
    dialog is about to be given (issue #388), and return it. In one transaction with the receipt's
    row locked and every refusal of `save_edit` decided again under that lock (a page that moved,
    a receipt trashed or a balance that ran out since the check): nothing is stored, the person
    reviews the suggestion and saves it themselves.

    Raises:
        AccountFrozenError: the account's storage is unpaid.
        InsufficientCreditsError: the balance no longer covers the price.
        ValidationError: any refusal of `check_page`.
        Http404: the receipt no longer exists.
    """
    with transaction.atomic():
        locked = _lock_receipt(receipt)
        page_file = check_page(locked, number, token)
        if get_account(locked.user).is_frozen:
            raise AccountFrozenError()
        price = ReceiptsSettings.load().auto_crop_price
        if price > 0:
            spend_credits(
                locked.user, price, description=description(locked, page_file), source='receipts'
            )
    return price
