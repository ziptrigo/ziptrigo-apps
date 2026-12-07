"""Auto-crop: find the receipt in a photo and crop to it (issue #388).

The AI is asked for the receipt's four corners (`ai.AIClient.locate`), never for an image, and
`image_edit.edit_from_outline` turns them into an **automatic edit** (`{"quarter", "fine", "crop",
"auto": true}`), the very value #385's Crop & rotate stores. The stored file never changes; the
edit only changes how the page is shown and what the AI reads. Two places use it:

- **At intake** (`crop_page`, called by `processing._prepare_page` before an image page is
  prepared for the reading): when the receipt was added with auto-crop on
  (`Receipt.auto_crop_requested`), the page has no edit and was never tried
  (`auto_crop_checked`), the page is located, the edit is stored and **charged** in one
  transaction (`image_edit.save_auto_edit`) and the reading sees the cropped image. A HEIC with
  no stored preview yet is located in the HEIC itself (`locate_edit`), read with the crop (the
  child also hands back its plain preview) and the crop stored once that preview is
  (`store_located`): two child runs, like any photo.
- **From the button** in the Crop & rotate dialog (`suggest`, with `check_autocrop` before it
  and `image_edit.charge_suggestion` after it): the suggestion is charged once it is found, and
  nothing is saved: the person reviews it and saves it themselves.

**Never fail, delay or retry a receipt over auto-crop.** Every failure here (no AI, a timeout, an
invalid or doubtful reply, "no receipt found", a lost race) is a photo that stays as it is, logged
with the receipt id only, and only a crop that is stored (or suggested) is ever charged, so there
is never a refund to make. A page that is a PDF or an email body is never cropped.
"""

import logging
import threading
from collections.abc import Generator
from contextlib import contextmanager

from django.conf import settings
from django.core.exceptions import ValidationError

from apps.billing.services import InsufficientCreditsError, get_balance

from ..models import Receipt, ReceiptsSettings
from . import ai, documents, image_edit
from .accounts import get_account
from .errors import AccountFrozenError, AutoCropCostChangedError
from .pages import PageFile
from .storage import get_storage

logger = logging.getLogger(__name__)

UNAVAILABLE_MESSAGE = "Auto-crop isn't available right now."
NOT_FOUND_MESSAGE = "Couldn't find the edges of the receipt. Adjust the crop by hand."
ALREADY_CROPPED_MESSAGE = 'The photo is already cropped to the receipt.'
BUSY_MESSAGE = 'Auto-crop is busy. Try again in a moment.'

#: One web Auto-crop at a time per process (To-do's `parsing._slot`): the button holds a sync
#: gunicorn worker for the S3 read, the child and the AI call, so a handful of clicks at the same
#: moment must not take every worker. Taken without waiting.
_slot = threading.BoundedSemaphore(1)


class AutoCropBusyError(ValidationError):
    """Another Auto-crop is running in this process: nothing was charged, try again."""


@contextmanager
def web_slot() -> Generator[None]:
    """Hold this process's one Auto-crop slot, **taken without waiting** (`AutoCropBusyError` when
    it is taken). The button takes it before it spends the rate limit or any credit, so a busy
    answer costs nothing."""
    if not _slot.acquire(blocking=False):
        raise AutoCropBusyError(BUSY_MESSAGE)
    try:
        yield
    finally:
        _slot.release()


def available() -> bool:
    """Whether auto-crop can run at all: the AI is configured. There is no site-wide switch."""
    return ai.autocrop_available()


def price() -> int:
    """What a crop costs (`ReceiptsSettings.auto_crop_price`, 0 = free)."""
    return ReceiptsSettings.load().auto_crop_price


def locate_edit(data: bytes, content_type: str, *, web: bool = False) -> dict | None:
    """The automatic edit for the receipt in the image `data` (of `content_type`, an original or a
    HEIC's stored JPEG): the sandboxed child prepares the picture the AI is shown (oriented,
    flattened, never edited, at most `documents.LOCATE_MAX_SIDE_PX`), the AI says where the
    receipt is and `image_edit.edit_from_outline` turns that into an edit. `{}` when the receipt
    fills the photo already, `None` when nothing usable was found or anything failed: this never
    raises. `web` (the dialog's button, inside a request) gives the child and the AI the tighter
    `RECEIPTS_CROP_WEB_*` budgets; intake keeps the normal ones."""
    try:
        prepared = documents.prepare_input(
            data,
            content_type,
            locate=True,
            timeout=settings.RECEIPTS_CROP_WEB_CHILD_TIMEOUT_SECONDS if web else None,
        )
        jpeg = prepared.images[0]
        size = documents.image_dimensions(jpeg)
        if size is None:
            return None
        width, height = size
        outline = ai.get_client().locate(
            ai.LocateRequest(
                ai.ImagePart('image/jpeg', jpeg),
                width,
                height,
                timeout=settings.RECEIPTS_CROP_WEB_AI_TIMEOUT_SECONDS if web else None,
            )
        )
        if outline is None:
            return None
        return image_edit.edit_from_outline(width, height, outline)
    except Exception as exc:  # the photo just stays as it is
        logger.warning('Locating the receipt failed (%s)', type(exc).__name__)
        return None


def _source(page: PageFile) -> tuple[str, str]:
    """The stored object to locate in and its type: a HEIC original is located from its stored
    JPEG, which is the same oriented image (`image_edit.is_editable` needs it). A shrunk page is
    located in its kept original (issue #391), which is what a crop is made on."""
    page = page.for_reading()
    if page.content_type == documents.HEIC:
        return page.preview_key, documents.JPEG
    return page.file_key, page.content_type


#: A HEIC's stored preview is a JPEG of at most `MAX_IMAGE_SIDE_PX` a side: far under this.
_MAX_PREVIEW_BYTES = 30 * 1024 * 1024


def _read_preview(page: PageFile) -> bytes:
    return get_storage().get_object_bytes(page.preview_key, max_bytes=_MAX_PREVIEW_BYTES)


def crop_page(receipt: Receipt, page: PageFile, data: bytes, content_type: str) -> dict:
    """Auto-crop one stored image of `receipt` at intake (see the module docstring): locate the
    receipt in it (a HEIC from its stored JPEG preview, the same oriented picture), store the edit
    and charge for it in one transaction, and mark the page as tried whatever came of it. Returns
    the edit that was stored, `{}` when none was. The caller has checked the receipt asked for it,
    the AI is available, the page is an editable image with no edit and was never tried (a HEIC
    with no stored preview yet goes through `locate_edit` and `store_located` instead, see
    `processing._prepare_page`). Never raises."""
    try:
        source = (
            (_read_preview(page), documents.JPEG)
            if content_type == documents.HEIC
            else (data, content_type)
        )
        edit = locate_edit(*source) or {}
    except Exception as exc:
        logger.warning('Receipt %s: auto-crop failed (%s)', receipt.pk, type(exc).__name__)
        edit = {}
    return store_located(receipt, page, edit)


def store_located(receipt: Receipt, page: PageFile, edit: dict) -> dict:
    """Store `edit` (an automatic edit `locate_edit` found, `{}` for none) for `page` and charge
    for it, and mark the page as tried: `image_edit.save_auto_edit`, which decides under the
    receipt's lock (a hand-made crop wins, an account that can't pay gets none, a HEIC needs its
    stored preview by then). Returns what was stored, `{}` when nothing was. Never raises."""
    try:
        return image_edit.save_auto_edit(receipt, page.number, edit, page.file_key)
    except Exception as exc:
        logger.warning('Receipt %s: auto-crop failed (%s)', receipt.pk, type(exc).__name__)
        if edit:
            try:
                image_edit.save_auto_edit(receipt, page.number, {}, page.file_key)
            except Exception:
                logger.warning('Receipt %s: could not mark auto-crop as tried', receipt.pk)
        return {}


# -- From the Crop & rotate dialog -----------------------------------------------------------------


def check_autocrop(
    receipt: Receipt, number: int, token: str | None, confirm_cost: int | None
) -> int:
    """Every refusal of the dialog's Auto-crop button that needs no write, **before the AI is
    called and before any budget is charged**; returns the price.

    Raises:
        ValidationError: auto-crop is not available, the receipt is in the Trash, the page is
            gone, is not the file `token` names or is not an editable image
            (`image_edit.check_page`), or the price is not the `confirm_cost` the button showed
            (`AutoCropCostChangedError`, with the real `.price`).
        AccountFrozenError: the account's storage is unpaid.
        InsufficientCreditsError: the balance is under the price.
    """
    if not available():
        raise ValidationError(UNAVAILABLE_MESSAGE)
    image_edit.check_page(receipt, number, token)
    if get_account(receipt.user).is_frozen:
        raise AccountFrozenError()
    current = price()
    if current > 0 and get_balance(receipt.user) < current:
        raise InsufficientCreditsError('Insufficient credits')
    if confirm_cost != current:
        raise AutoCropCostChangedError(current)
    return current


def suggest(receipt: Receipt, number: int) -> dict | None:
    """The automatic edit for page `number` of `receipt` for the dialog's button: `None` when no
    receipt was found, `{}` when the photo is already cropped to it (nothing to suggest). Reads
    the stored file, calls the AI (the caller holds no transaction) and charges nothing:
    `image_edit.charge_suggestion` does, once there is something to hand back. Runs inside a web
    request, so under the tighter `RECEIPTS_CROP_WEB_*` budgets; the caller holds `web_slot()`.
    Never raises."""
    try:
        page = image_edit.check_page(receipt, number, None)
        key, content_type = _source(page)
        config = ReceiptsSettings.load()
        data = get_storage().get_object_bytes(
            key, max_bytes=max(config.max_file_bytes, page.size_bytes)
        )
    except Exception as exc:
        logger.warning(
            'Receipt %s: auto-crop could not read the file (%s)', receipt.pk, type(exc).__name__
        )
        return None
    return locate_edit(data, content_type, web=True)
