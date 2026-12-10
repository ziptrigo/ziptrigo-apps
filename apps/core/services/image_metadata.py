"""Removing location, camera and other metadata from an image file without re-encoding it
(issue #407: Notes does it to every upload, so a shared note never says where a photo was taken).

`strip_metadata(data, content_type)` answers the file without it: the very same object when there
was nothing to remove. **No pixel is decoded or encoded**: the compressed picture is copied byte for
byte and everything around it is rebuilt from an allow-list, so what isn't known to change how the
picture looks is left out.

- **JPEG.** Kept: what decodes the picture, the JFIF header (without its thumbnail), the ICC
  profile, Adobe's colour-transform marker and, from EXIF, **only the orientation**. Everything else
  goes: the rest of EXIF (GPS, camera, times, the thumbnail), XMP, IPTC, comments, every other
  application segment, and **whatever follows the end of the picture** (the extra images of a
  multi-picture file such as a depth or HDR gain map, a motion photo's video).
- **PNG.** Kept: the critical chunks, the ones that change the look (colour, gamma, transparency,
  pixel size, HDR) and the animation's; from `eXIf` only the orientation. Text chunks (where XMP
  lives), times, unknown ancillary chunks and anything after `IEND` go.
- **WebP.** Kept: the picture, alpha, ICC profile and animation chunks; from `EXIF` only the
  orientation. `XMP ` and unknown chunks go, inside animation frames too.
- **GIF.** Kept: the pictures, their timing, the loop count and an ICC profile. Comments, XMP,
  other application blocks and anything after the trailer go.
- **HEIC.** Rewritten **in place**, so no offset moves: the data of every item that isn't a picture
  (EXIF, XMP, ...) is blanked (EXIF keeps its orientation), as is every byte of the media data
  that no picture uses, user descriptions and boxes that aren't needed to show the picture
  (a motion photo's video, vendor boxes). Image sequences (`moov`) are refused.

**It fails closed**: a file that can't be followed well enough to be sure raises
`UnstrippableImageError`, and the caller must not keep it. The input is hostile and read inside a
web request: pure Python on the bytes (no image library), linear in the size of the file, with the
number of parts a file may have capped (`MAX_PARTS`).

Not removed, because they are part of the picture: what the ICC profile says about itself, and
anything inside the compressed picture data (a HEVC stream may carry messages of its own).
"""

import re
import struct
import zlib
from bisect import bisect_right
from collections.abc import Iterator

#: The most segments, chunks, blocks, boxes or items of one file. A real photo has a few dozen
#: (a long animation, or a PNG written in small pieces, a few thousand); this bounds the time a
#: file built to be slow can take.
MAX_PARTS = 100_000
#: A GIF's data comes in pieces of at most 255 bytes, so it has far more of those.
MAX_GIF_PIECES = 1_000_000
#: The most `mdat` boxes of a HEIC (a camera writes one).
MAX_HEIF_DATA_BOXES = 64
#: How many EXIF items of a HEIC get their orientation back (a camera writes one per picture), and
#: how much of each is read for it. Items may all point at the same bytes, so neither is unbounded.
MAX_HEIF_EXIF = 16
MAX_HEIF_EXIF_BYTES = 64 * 1024

_ORIENTATION = 0x0112


class UnstrippableImageError(ValueError):
    """The file can't be read well enough to be sure its metadata is gone."""


def strip_metadata(data: bytes, content_type: str) -> bytes:
    """`data`, an image of the (sniffed) `content_type`, without its metadata; `data` itself when
    there was none. See the module docstring for what is kept.

    Raises:
        UnstrippableImageError: the type isn't one of JPEG, PNG, WebP, GIF and HEIC, or the file
            is cut off, damaged or has too many parts.
    """
    stripper = _STRIPPERS.get(content_type)
    if stripper is None:
        raise UnstrippableImageError(f'Not an image type that can be cleaned: {content_type}')
    try:
        result = stripper(data)
    except UnstrippableImageError:
        raise
    except (IndexError, KeyError, ValueError, OverflowError, struct.error) as exc:
        raise UnstrippableImageError('The file is damaged.') from exc
    return data if result == data else result


class _Parts:
    """Counts the parts of a file, refusing one with too many."""

    def __init__(self, limit: int | None = None) -> None:
        self.left = MAX_PARTS if limit is None else limit

    def take(self, count: int = 1) -> None:
        self.left -= count
        if self.left < 0:
            raise UnstrippableImageError('The file has too many parts.')


# -- EXIF orientation -----------------------------------------------------------------------------


def _orientation(tiff: bytes) -> int | None:
    """The orientation an EXIF block (its TIFF part) asks for, when it turns or mirrors the
    picture (2 to 8); `None` for the normal one, none at all, or a block too damaged to say."""
    if tiff[:4] == b'II*\x00':
        order = '<'
    elif tiff[:4] == b'MM\x00*':
        order = '>'
    else:
        return None
    if len(tiff) < 8:
        return None
    (directory,) = struct.unpack_from(f'{order}I', tiff, 4)
    if directory < 8 or directory + 2 > len(tiff):
        return None
    (count,) = struct.unpack_from(f'{order}H', tiff, directory)
    for index in range(count):
        entry = directory + 2 + index * 12
        if entry + 12 > len(tiff):
            return None
        tag, kind = struct.unpack_from(f'{order}HH', tiff, entry)
        if tag != _ORIENTATION:
            continue
        if kind not in (3, 4):  # SHORT, or the LONG a few writers use
            return None
        (value,) = struct.unpack_from(f'{order}{"H" if kind == 3 else "I"}', tiff, entry + 8)
        return value if 2 <= value <= 8 else None
    return None


def _orientation_tiff(orientation: int) -> bytes:
    """An EXIF block that says the orientation and nothing else."""
    return b'MM\x00*' + struct.pack('>IHHHIHHI', 8, 1, _ORIENTATION, 3, 1, orientation, 0, 0)


# -- JPEG -----------------------------------------------------------------------------------------

#: Markers that decode the picture: the frame headers, the tables, the scan header.
_JPEG_PICTURE = frozenset(range(0xC0, 0xD0)) - {0xC8} | {0xDA, 0xDB, 0xDC, 0xDD, 0xDE, 0xDF}
_NOT_FF = re.compile(rb'[^\xff]')
#: Where the compressed data of a scan ends: a marker that is neither a stuffed byte nor a restart.
_SCAN_END = re.compile(rb'\xff[^\x00\xd0-\xd7\xff]')


def _jpeg(data: bytes) -> bytes:
    if data[:2] != b'\xff\xd8':
        raise UnstrippableImageError('Not a JPEG.')
    view = memoryview(data)
    out: list[bytes | memoryview] = [b'\xff\xd8']
    parts = _Parts()
    position = 2
    scanned = exif_seen = False
    while True:
        parts.take()
        start = data.find(b'\xff', position)  # bytes between segments are dropped
        found = _NOT_FF.search(data, start) if start >= 0 else None
        if found is None:
            break
        marker = data[found.start()]
        position = found.end()
        if marker == 0xD9:  # the end: whatever follows is not part of this picture
            out.append(b'\xff\xd9')
            break
        if marker <= 0x01 or 0xD0 <= marker <= 0xD8:  # markers with nothing after them
            continue
        if position + 2 > len(data):
            raise UnstrippableImageError('The file is cut off.')
        length = int.from_bytes(data[position : position + 2], 'big')
        end = position + length
        if length < 2 or end > len(data):
            raise UnstrippableImageError('The file is cut off.')
        segment = view[found.start() - 1 : end]
        payload = view[position + 2 : end]
        position = end
        if marker in _JPEG_PICTURE:
            out.append(segment)
        elif marker == 0xE0 and payload[:5] == b'JFIF\x00' and len(payload) >= 14:
            # Without the thumbnail it may carry.
            out.append(b'\xff\xe0\x00\x10' + bytes(payload[:12]) + b'\x00\x00')
        elif marker == 0xE1 and payload[:5] == b'Exif\x00' and not exif_seen:
            exif_seen = True
            orientation = _orientation(bytes(payload[6:]))
            if orientation is not None:
                block = b'Exif\x00\x00' + _orientation_tiff(orientation)
                out.append(b'\xff\xe1' + (len(block) + 2).to_bytes(2, 'big') + block)
        elif marker == 0xE2 and payload[:12] == b'ICC_PROFILE\x00':
            out.append(segment)
        elif marker == 0xEE and payload[:5] == b'Adobe' and len(payload) >= 12:
            out.append(b'\xff\xee\x00\x0e' + bytes(payload[:12]))
        # Anything else (other application segments, comments, unknown markers) is left out.
        if marker == 0xDA:
            scanned = True
            ahead = _SCAN_END.search(data, position)
            end = ahead.start() if ahead else len(data)
            out.append(view[position:end])
            position = end
    if not scanned:
        raise UnstrippableImageError('There is no picture in the file.')
    return b''.join(out)


# -- PNG ------------------------------------------------------------------------------------------

_PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
_PNG_END = b'\x00\x00\x00\x00IEND\xaeB`\x82'
_PNG_KEPT = frozenset(
    {
        b'IHDR',
        b'PLTE',
        b'IDAT',
        # How it looks.
        b'tRNS',
        b'cHRM',
        b'gAMA',
        b'iCCP',
        b'sBIT',
        b'sRGB',
        b'cICP',
        b'mDCv',
        b'mDCV',
        b'cLLi',
        b'cLLI',
        b'bKGD',
        b'pHYs',
        # Animation (APNG).
        b'acTL',
        b'fcTL',
        b'fdAT',
    }
)


def _png(data: bytes) -> bytes:
    if data[:8] != _PNG_SIGNATURE:
        raise UnstrippableImageError('Not a PNG.')
    view = memoryview(data)
    out: list[bytes | memoryview] = [_PNG_SIGNATURE]
    parts = _Parts()
    position = 8
    header = pictured = False
    while position < len(data):
        parts.take()
        if position + 8 > len(data):
            raise UnstrippableImageError('The file is cut off.')
        length = int.from_bytes(data[position : position + 4], 'big')
        kind = data[position + 4 : position + 8]
        if not header and kind != b'IHDR':
            raise UnstrippableImageError('The file has no header.')
        header = True
        if kind == b'IEND':  # whatever follows is not part of the picture
            out.append(_PNG_END)
            break
        end = position + 12 + length
        if end > len(data):
            raise UnstrippableImageError('The file is cut off.')
        if kind in _PNG_KEPT:
            out.append(view[position:end])
            pictured = pictured or kind == b'IDAT'
        elif kind == b'eXIf':
            orientation = _orientation(data[position + 8 : end - 4])
            if orientation is not None:
                chunk = b'eXIf' + _orientation_tiff(orientation)
                out.append(
                    (len(chunk) - 4).to_bytes(4, 'big')
                    + chunk
                    + zlib.crc32(chunk).to_bytes(4, 'big')
                )
        elif not kind[0] & 0x20:  # an unknown chunk the picture can't be shown without
            raise UnstrippableImageError('The file has a part that is not understood.')
        position = end
    if not pictured:
        raise UnstrippableImageError('There is no picture in the file.')
    return b''.join(out)


# -- WebP -----------------------------------------------------------------------------------------

_WEBP_KEPT = frozenset({b'VP8X', b'VP8 ', b'VP8L', b'ALPH', b'ICCP', b'ANIM'})
_WEBP_FRAME = frozenset({b'VP8 ', b'VP8L', b'ALPH'})
_WEBP_HAS_EXIF = 0x08
_WEBP_HAS_XMP = 0x04


def _riff_chunks(
    data: memoryview, start: int, end: int, parts: _Parts
) -> Iterator[tuple[bytes, memoryview]]:
    position = start
    while position + 8 <= end:
        parts.take()
        kind = bytes(data[position : position + 4])
        size = int.from_bytes(data[position + 4 : position + 8], 'little')
        if position + 8 + size > end:
            raise UnstrippableImageError('The file is cut off.')
        yield kind, data[position + 8 : position + 8 + size]
        position += 8 + size + (size & 1)


def _riff_chunk(kind: bytes, body: bytes | memoryview) -> bytes:
    return b''.join((kind, len(body).to_bytes(4, 'little'), body, b'\x00' * (len(body) & 1)))


def _webp(data: bytes) -> bytes:
    if data[:4] != b'RIFF' or data[8:12] != b'WEBP':
        raise UnstrippableImageError('Not a WebP.')
    view = memoryview(data)
    end = min(len(data), 8 + int.from_bytes(data[4:8], 'little'))
    parts = _Parts()
    chunks: list[tuple[bytes, bytes | memoryview]] = []
    orientation: int | None = None
    pictured = False
    for kind, body in _riff_chunks(view, 12, end, parts):
        if kind in _WEBP_KEPT:
            chunks.append((kind, body))
            pictured = pictured or kind in (b'VP8 ', b'VP8L')
        elif kind == b'ANMF':
            if len(body) < 16:
                raise UnstrippableImageError('The file is cut off.')
            inside = b''.join(
                _riff_chunk(name, piece)
                for name, piece in _riff_chunks(body, 16, len(body), parts)
                if name in _WEBP_FRAME
            )
            chunks.append((kind, bytes(body[:16]) + inside))
            pictured = True
        elif kind == b'EXIF' and orientation is None:
            block = bytes(body)
            orientation = _orientation(block.removeprefix(b'Exif\x00\x00'))
    if not pictured:
        raise UnstrippableImageError('There is no picture in the file.')
    # Only the extended format (VP8X) says it has EXIF or XMP, and only it may.
    if chunks[0][0] == b'VP8X':
        header = bytearray(chunks[0][1])
        header[0] &= ~(_WEBP_HAS_EXIF | _WEBP_HAS_XMP) & 0xFF
        if orientation is not None:
            header[0] |= _WEBP_HAS_EXIF
            chunks.append((b'EXIF', _orientation_tiff(orientation)))
        chunks[0] = (b'VP8X', bytes(header))
    body = b''.join(_riff_chunk(kind, piece) for kind, piece in chunks)
    return b''.join((b'RIFF', (len(body) + 4).to_bytes(4, 'little'), b'WEBP', body))


# -- GIF ------------------------------------------------------------------------------------------

#: Application blocks that change how the animation plays or the colours look.
_GIF_APPLICATIONS = frozenset({b'NETSCAPE2.0', b'ANIMEXTS1.0', b'ICCRGBG1012'})


def _gif_pieces_end(data: bytes, position: int, pieces: _Parts) -> int:
    """Where the chain of length-prefixed pieces starting at `position` ends."""
    while True:
        if position >= len(data):
            raise UnstrippableImageError('The file is cut off.')
        size = data[position]
        position += 1
        if not size:
            return position
        pieces.take()
        position += size


def _gif(data: bytes) -> bytes:
    if data[:6] not in (b'GIF87a', b'GIF89a') or len(data) < 13:
        raise UnstrippableImageError('Not a GIF.')
    position = 13
    if data[10] & 0x80:  # the global colour table
        position += 3 << ((data[10] & 7) + 1)
    if position > len(data):
        raise UnstrippableImageError('The file is cut off.')
    view = memoryview(data)
    out: list[bytes | memoryview] = [view[:position]]
    parts, pieces = _Parts(), _Parts(MAX_GIF_PIECES)
    pictures = 0
    control: int | None = None  # where in `out` the timing of the next picture is
    while position < len(data):
        parts.take()
        introducer = data[position]
        if introducer == 0x3B:  # the trailer: whatever follows is not part of the file
            break
        if introducer == 0x00:  # padding some tools write between blocks
            position += 1
            continue
        if introducer == 0x2C:  # a picture
            if position + 10 > len(data):
                raise UnstrippableImageError('The file is cut off.')
            flags = data[position + 9]
            end = position + 10
            if flags & 0x80:
                end += 3 << ((flags & 7) + 1)
            end = _gif_pieces_end(data, end + 1, pieces)  # after the code size
            out.append(view[position:end])
            pictures += 1
            control = None
        elif introducer == 0x21:  # an extension
            label = data[position + 1]
            end = _gif_pieces_end(data, position + 2, pieces)
            if label == 0xF9:
                control = len(out)
                out.append(view[position:end])
            elif label == 0xFF and data[position + 2] == 11:
                if data[position + 3 : position + 14] in _GIF_APPLICATIONS:
                    out.append(view[position:end])
            elif label == 0x01 and control is not None:
                # Text drawn as a picture (no browser does): its timing goes with it.
                del out[control]
                control = None
        elif pictures:
            break  # junk after the last picture, where a browser stops too
        else:
            raise UnstrippableImageError('The file is damaged.')
        position = end
    if not pictures:
        raise UnstrippableImageError('There is no picture in the file.')
    out.append(b';')
    return b''.join(out)


# -- HEIC -----------------------------------------------------------------------------------------

#: Item types that are pictures, or build one. The data of every other item is blanked.
_HEIF_PICTURES = frozenset(
    {
        b'hvc1',
        b'hev1',
        b'hvt1',
        b'lhv1',
        b'av01',
        b'avc1',
        b'jpeg',
        b'j2k1',
        b'unci',
        b'grid',
        b'iden',
        b'iovl',
        b'tmap',
    }
)
#: The boxes of `meta` that describe the pictures. Others are blanked.
_HEIF_META = frozenset(
    {
        b'hdlr',
        b'pitm',
        b'iinf',
        b'iloc',
        b'iref',
        b'iprp',
        b'idat',
        b'dinf',
        b'grpl',
        b'ipro',
    }
)

Span = tuple[int, int]


def _box(data: bytes, position: int, end: int) -> tuple[bytes, int, int] | None:
    """`(type, where its content starts, where it ends)` of the box at `position`, or `None` when
    there is no whole box there."""
    if position + 8 > end:
        return None
    size = int.from_bytes(data[position : position + 4], 'big')
    kind = data[position + 4 : position + 8]
    header = 8
    if size == 1:
        if position + 16 > end:
            return None
        size = int.from_bytes(data[position + 8 : position + 16], 'big')
        header = 16
    elif size == 0:  # to the end
        size = end - position
    if size < header or position + size > end:
        return None
    return kind, position + header, position + size


def _boxes(
    data: bytes, start: int, end: int, parts: _Parts
) -> Iterator[tuple[bytes, int, int, int]]:
    """Each box between `start` and `end`: `(type, start, content start, end)`."""
    position = start
    while position < end:
        parts.take()
        box = _box(data, position, end)
        if box is None:
            raise UnstrippableImageError('The file is damaged.')
        kind, content, box_end = box
        yield kind, position, content, box_end
        position = box_end


def _blank_box(out: bytearray, start: int, content: int, end: int) -> None:
    """Turn a box into an empty `free` one of the same size, so nothing after it moves."""
    out[start + 4 : start + 8] = b'free'
    out[content:end] = bytes(end - content)


def _heif_items(data: bytes, start: int, end: int, parts: _Parts) -> dict[int, bytes]:
    """`{item id: type}` from the `iinf` box."""
    first = start + 4 + (2 if data[start] == 0 else 4)  # after the version and the count
    items: dict[int, bytes] = {}
    for kind, _, content, box_end in _boxes(data, first, end, parts):
        if kind != b'infe':
            continue
        version = data[content]
        if version not in (2, 3):
            raise UnstrippableImageError('The file lists its items in an unknown way.')
        width = 2 if version == 2 else 4
        item = int.from_bytes(data[content + 4 : content + 4 + width], 'big')
        at = content + 4 + width + 2  # after the protection index
        if at + 4 > box_end or item in items:
            raise UnstrippableImageError('The file is damaged.')
        items[item] = data[at : at + 4]
    return items


def _heif_locations(
    data: bytes, start: int, end: int, parts: _Parts
) -> list[tuple[int, int, int, list[tuple[int, int]]]]:
    """Where each item's data is, from the `iloc` box: `(item id, construction method, data
    reference, [(offset, length)])`."""
    position = start

    def read(width: int) -> int:
        nonlocal position
        if position + width > end:
            raise UnstrippableImageError('The file is damaged.')
        value = int.from_bytes(data[position : position + width], 'big')
        position += width
        return value

    version = read(1)
    read(3)
    if version > 2:
        raise UnstrippableImageError('The file locates its items in an unknown way.')
    first, second = read(1), read(1)
    offset_width, length_width, base_width = first >> 4, first & 15, second >> 4
    index_width = second & 15 if version else 0
    if any(width not in (0, 4, 8) for width in (offset_width, length_width, base_width)):
        raise UnstrippableImageError('The file is damaged.')
    count = read(2 if version < 2 else 4)
    parts.take(count)
    locations = []
    for _ in range(count):
        item = read(2 if version < 2 else 4)
        method = read(2) & 15 if version else 0
        reference = read(2)
        base = read(base_width)
        extent_count = read(2)
        parts.take(extent_count)
        extents = []
        for _ in range(extent_count):
            read(index_width)
            offset = read(offset_width)
            extents.append((base + offset, read(length_width)))
        locations.append((item, method, reference, extents))
    return locations


def _merged(spans: list[Span]) -> list[Span]:
    merged: list[Span] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _overlaps(merged: list[Span], start: int, end: int) -> bool:
    index = bisect_right(merged, (start, end))
    return any(a < end and start < b for a, b in merged[max(index - 1, 0) : index + 1])


def _zero_all_but(out: bytearray, region: Span, kept: list[Span]) -> None:
    """Blank every byte of `region` that no kept span covers."""
    cursor, end = region
    for start, stop in kept[max(bisect_right(kept, (cursor, cursor)) - 1, 0) :]:
        if start >= end:
            break
        if stop <= cursor:
            continue
        if start > cursor:
            out[cursor:start] = bytes(start - cursor)
        cursor = stop
    if cursor < end:
        out[cursor:end] = bytes(end - cursor)


def _heic(data: bytes) -> bytes:
    if data[4:8] != b'ftyp':
        raise UnstrippableImageError('Not a HEIC.')
    out = bytearray(data)
    parts = _Parts()
    meta: list[Span] = []
    media: list[Span] = []
    keep_to = position = 0
    while position < len(data):
        parts.take()
        box = _box(data, position, len(data))
        if box is None:
            if meta and media:
                break  # bytes after the last box: cut off below
            raise UnstrippableImageError('The file is cut off.')
        kind, content, end = box
        if kind == b'moov':
            raise UnstrippableImageError('Image sequences are not understood.')
        if kind == b'meta':
            meta.append((content, end))
            keep_to = end
        elif kind == b'mdat':
            media.append((content, end))
            keep_to = end
        elif kind == b'ftyp':
            keep_to = end
        else:
            _blank_box(out, position, content, end)
        position = end
    if len(meta) != 1 or len(media) > MAX_HEIF_DATA_BOXES:
        raise UnstrippableImageError('The file is damaged.')

    children: dict[bytes, Span] = {}
    content, end = meta[0]
    for kind, start, inner, box_end in _boxes(data, content + 4, end, parts):
        if kind not in _HEIF_META:
            _blank_box(out, start, inner, box_end)
        elif kind in children:
            raise UnstrippableImageError('The file is damaged.')
        else:
            children[kind] = (inner, box_end)
    if b'iinf' not in children or b'iloc' not in children:
        raise UnstrippableImageError('The file does not say what is in it.')
    items = _heif_items(data, *children[b'iinf'], parts)
    if b'iprp' in children:
        _blank_descriptions(data, out, children[b'iprp'], parts)

    inline = children.get(b'idat')
    kept: list[Span] = []
    dropped: list[Span] = []
    exif: list[list[Span]] = []
    for item, method, reference, extents in _heif_locations(data, *children[b'iloc'], parts):
        if reference:
            raise UnstrippableImageError('Part of the picture is in another file.')
        if method == 0:  # offsets in the file
            origin, regions = 0, media
        elif method == 1 and inline is not None:  # offsets in `idat`
            origin, regions = inline[0], [inline]
        else:
            raise UnstrippableImageError('The file locates its items in an unknown way.')
        spans = []
        for offset, length in extents:
            start, stop = origin + offset, origin + offset + length
            if not length or not any(a <= start and stop <= b for a, b in regions):
                raise UnstrippableImageError('The file is damaged.')
            spans.append((start, stop))
        kind = items.get(item)
        if kind in _HEIF_PICTURES:
            kept += spans
        else:
            dropped += spans
            if kind == b'Exif':
                exif.append(spans)

    kept = _merged(kept)
    if any(_overlaps(kept, start, stop) for start, stop in dropped):
        raise UnstrippableImageError('The picture and its metadata share bytes.')
    for region in [*media, *([inline] if inline is not None else [])]:
        _zero_all_but(out, region, kept)
    for spans in exif[:MAX_HEIF_EXIF]:
        _keep_orientation(data, out, spans)
    return bytes(out[:keep_to])


def _keep_orientation(data: bytes, out: bytearray, spans: list[Span]) -> None:
    """Write an EXIF block holding only the orientation where the item's (now blank) EXIF was."""
    if len(spans) != 1:
        return
    start, stop = spans[0]
    original = data[start : min(stop, start + MAX_HEIF_EXIF_BYTES)]
    tiff = original[4 + int.from_bytes(original[:4], 'big') :]
    block = (6).to_bytes(4, 'big') + b'Exif\x00\x00' + _orientation_tiff(_orientation(tiff) or 1)
    if len(block) <= stop - start:
        out[start : start + len(block)] = block


def _blank_descriptions(data: bytes, out: bytearray, properties: Span, parts: _Parts) -> None:
    """Blank the user descriptions (`udes`: a name, a text, tags) among the item properties."""
    for kind, _, content, end in _boxes(data, *properties, parts):
        if kind != b'ipco':
            continue
        for name, start, inner, box_end in _boxes(data, content, end, parts):
            if name == b'udes':
                _blank_box(out, start, inner, box_end)


_STRIPPERS = {
    'image/jpeg': _jpeg,
    'image/png': _png,
    'image/gif': _gif,
    'image/webp': _webp,
    'image/heic': _heic,
}
