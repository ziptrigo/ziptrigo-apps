"""Making a stored image smaller (issue #403): resize it and save it as a WebP, in colour.

Pure Pillow and `pillow-heif`: no Django and no import of an app, so any product that stores
images can run it (To-do's attachments do, `apps.todo.services.shrinking`). Receipts has its own,
different engine (`apps.receipts.services.shrink_engine`): that one turns paper receipts black
and white, which would ruin a photo or a screenshot.

`shrink_image(data)` reads the file's type from its **bytes** (`sniff_image_type`; what a client
claimed is never used) and answers an `Outcome`:

- `SHRUNK`: a WebP (`data`, quality `WEBP_QUALITY`, alpha and a colour profile kept, **no EXIF or
  XMP**, so the camera's location and device data are not copied), at most `MAX_LONG_EDGE_PX` on
  the long side and never enlarged, with the camera's orientation applied.
- `KEPT`: leave the file as it is: it is small already (at or under `MAX_LONG_EDGE_PX` on its long
  side *and* under `MIN_BYTES_TO_TRY`, which is decided without decoding it), or the WebP is not
  at least `MIN_GAIN` smaller.
- `REFUSED`, with a `reason`: not an image the engine takes (`UNSUPPORTED`: a type other than
  JPEG, PNG, WebP or HEIC), `ANIMATED` (a GIF, an animated WebP or PNG: a single frame would lose
  the animation), `TOO_MANY_PIXELS` (over `MAX_PIXELS`, read from the header **before** the image
  is decoded) or `UNREADABLE` (corrupt, truncated, or a mode this does not convert).

Pillow's process-wide `MAX_IMAGE_PIXELS` is left alone: the engine checks the size of the header
itself. A JPEG is decoded at a reduced size (`Image.draft`), so a big photo costs little memory.
The work runs in the caller's process: the limit above and the size caps of the callers are what
bound it.
"""

import io
import logging
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps

from .sniff import IMAGE_SNIFF_BYTES, sniff_image_type

logger = logging.getLogger(__name__)

SHRUNK = 'shrunk'
KEPT = 'kept'
REFUSED = 'refused'

UNSUPPORTED = 'unsupported'
ANIMATED = 'animated'
TOO_MANY_PIXELS = 'too_many_pixels'
UNREADABLE = 'unreadable'

JPEG = 'image/jpeg'
PNG = 'image/png'
WEBP = 'image/webp'
HEIC = 'image/heic'
GIF = 'image/gif'

#: The types the engine decodes. (A GIF is sniffed so it can be refused as animated, but it is not
#: one a caller queues.)
SUPPORTED_TYPES = frozenset({JPEG, PNG, WEBP, HEIC})

#: The longest side of the result, in pixels. A longer image is scaled down to it.
MAX_LONG_EDGE_PX = 2000

#: An image at or under `MAX_LONG_EDGE_PX` is only re-encoded when its file is bigger than this.
MIN_BYTES_TO_TRY = 1024 * 1024

#: A result is kept only when it is at least this fraction smaller than the file it replaces.
MIN_GAIN = 0.10

WEBP_QUALITY = 80
#: libwebp's effort, 0 (fast) to 6 (small): 4 is its default.
WEBP_METHOD = 4

#: An image of more pixels than this is not decoded (read from the header). 50 megapixels is
#: 200 MB as RGBA.
MAX_PIXELS = 50_000_000

#: The mode an image is converted to before it is saved: RGBA only when it has transparency.
_OPAQUE = 'RGB'
_TRANSPARENT = 'RGBA'


@dataclass(frozen=True, slots=True)
class Outcome:
    """What `shrink_image` decided. `data`, `content_type`, `width` and `height` describe the new
    file of a `SHRUNK` outcome; `from_bytes` is always the size of the file looked at, and
    `to_bytes` the size of the result (the original's when it is `KEPT`)."""

    state: str
    from_bytes: int
    data: bytes = b''
    content_type: str = ''
    width: int = 0
    height: int = 0
    reason: str = ''

    @property
    def to_bytes(self) -> int:
        return len(self.data) if self.state == SHRUNK else self.from_bytes


def worth_it(from_bytes: int, to_bytes: int) -> bool:
    """Whether a file of `to_bytes` replacing one of `from_bytes` saves at least `MIN_GAIN`."""
    return from_bytes > 0 and to_bytes <= from_bytes * (1 - MIN_GAIN)


def is_supported(content_type: str | None) -> bool:
    """Whether the engine decodes images of this (sniffed) type."""
    return content_type in SUPPORTED_TYPES


def _register_heif() -> None:
    import pillow_heif

    pillow_heif.register_heif_opener()


def _refused(from_bytes: int, reason: str) -> Outcome:
    return Outcome(REFUSED, from_bytes, reason=reason)


def _target_size(width: int, height: int) -> tuple[int, int]:
    """`(width, height)` scaled so the long side is at most `MAX_LONG_EDGE_PX`, never enlarged."""
    long_edge = max(width, height)
    if long_edge <= MAX_LONG_EDGE_PX:
        return width, height
    scale = MAX_LONG_EDGE_PX / long_edge
    return max(1, round(width * scale)), max(1, round(height * scale))


def _has_alpha(image: Image.Image) -> bool:
    return image.mode in ('RGBA', 'LA', 'PA') or 'transparency' in image.info


def _icc_profile(image: Image.Image) -> bytes | None:
    """The image's colour profile when it is an RGB one (a gray or CMYK profile on an RGB WebP
    would be wrong), else `None`."""
    profile = image.info.get('icc_profile')
    if isinstance(profile, bytes) and len(profile) > 20 and profile[16:20] == b'RGB ':
        return profile
    return None


def shrink_image(data: bytes) -> Outcome:
    """Decide what to do with the image `data` (see the module docstring). Never raises for a file
    that can't be shrunk: that is a `REFUSED` outcome."""
    size = len(data)
    content_type = sniff_image_type(data[:IMAGE_SNIFF_BYTES])
    if content_type is None:
        return _refused(size, UNSUPPORTED)
    try:
        return _shrink(data, size, content_type)
    except MemoryError, Image.DecompressionBombError:
        return _refused(size, TOO_MANY_PIXELS)
    except Exception:
        # Pillow raises many kinds of error for a damaged file (`OSError`, `SyntaxError`,
        # `ValueError`, `Image.DecompressionBombError`, ...); a file is never lost over one.
        logger.warning('An image could not be shrunk (%s)', content_type, exc_info=True)
        return _refused(size, UNREADABLE)


def _shrink(data: bytes, size: int, content_type: str) -> Outcome:
    if content_type == HEIC:
        _register_heif()
    # Pillow reads only the header here. Its own bomb check warns (and, far above, raises) for a
    # huge image: the engine applies its own, lower limit below, before anything is decoded.
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', Image.DecompressionBombWarning)
        image = Image.open(io.BytesIO(data))
    with image:
        width, height = image.size
        if width * height > MAX_PIXELS:
            return _refused(size, TOO_MANY_PIXELS)
        if getattr(image, 'is_animated', False) or getattr(image, 'n_frames', 1) > 1:
            return _refused(size, ANIMATED)
        if content_type not in SUPPORTED_TYPES:
            return _refused(size, UNSUPPORTED)
        if max(width, height) <= MAX_LONG_EDGE_PX and size <= MIN_BYTES_TO_TRY:
            return Outcome(KEPT, size)
        return _encode(image, size, width, height, content_type)


def _encode(image: Image.Image, size: int, width: int, height: int, content_type: str) -> Outcome:
    target = _target_size(width, height)
    if content_type == JPEG and target != (width, height):
        # Decode a big photo at a reduced size (1/2, 1/4 or 1/8, never below the target).
        image.draft(image.mode, (MAX_LONG_EDGE_PX, MAX_LONG_EDGE_PX))
    if image.mode.startswith(('I', 'F')):
        return _refused(size, UNREADABLE)  # 16-bit and float images: not worth guessing a scale
    oriented = ImageOps.exif_transpose(image)
    icc = _icc_profile(oriented)
    mode = _TRANSPARENT if _has_alpha(oriented) else _OPAQUE
    if oriented.mode != mode:
        oriented = oriented.convert(mode)
    if max(oriented.size) > MAX_LONG_EDGE_PX:
        oriented.thumbnail((MAX_LONG_EDGE_PX, MAX_LONG_EDGE_PX), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    options: dict = {'quality': WEBP_QUALITY, 'method': WEBP_METHOD}
    if icc is not None:
        options['icc_profile'] = icc
    oriented.save(out, 'WEBP', **options)
    result = out.getvalue()
    if not worth_it(size, len(result)):
        return Outcome(KEPT, size)
    return Outcome(
        SHRUNK,
        size,
        data=result,
        content_type=WEBP,
        width=oriented.width,
        height=oriented.height,
    )
