"""The size an image is shown at, read from the first bytes of the file by hand.

`image_size(head)` answers `(width, height)` for a PNG, GIF, JPEG or WebP and `None` when it can't
tell (a HEIC, a file cut off before the size, anything damaged). Pure Python on a few header
fields: no image library and no pixel is decoded, so a web request can run it on a file a stranger
sent (Notes stores it for the `width` and `height` of an `<img>`, issue #407). A JPEG whose EXIF
orientation turns it a quarter is answered with its sides swapped, which is how a browser shows
it. The numbers are only a layout hint: a wrong one costs a jump of the page, nothing else.
"""

#: How much of a file is worth keeping for `image_size`: a JPEG's size sits after its EXIF and
#: colour profile blocks.
HEADER_BYTES = 256 * 1024

_PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
#: The JPEG markers that start a frame header, which holds the size (not DHT, JPG or DAC).
_JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def image_size(head: bytes) -> tuple[int, int] | None:
    """`(width, height)` from `head`, the first bytes of an image, or `None`."""
    if head.startswith(_PNG_SIGNATURE):
        size = _png(head)
    elif head.startswith((b'GIF87a', b'GIF89a')):
        size = _gif(head)
    elif head.startswith(b'\xff\xd8'):
        size = _jpeg(head)
    elif head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        size = _webp(head)
    else:
        size = None
    if size is None or size[0] <= 0 or size[1] <= 0:
        return None
    return size


def _number(data: bytes, offset: int, length: int, order: str = 'big') -> int:
    chunk = data[offset : offset + length]
    return int.from_bytes(chunk, 'little' if order == 'little' else 'big')


def _png(head: bytes) -> tuple[int, int] | None:
    if len(head) < 24 or head[12:16] != b'IHDR':
        return None
    return _number(head, 16, 4), _number(head, 20, 4)


def _gif(head: bytes) -> tuple[int, int] | None:
    if len(head) < 10:
        return None
    return _number(head, 6, 2, 'little'), _number(head, 8, 2, 'little')


def _webp(head: bytes) -> tuple[int, int] | None:
    if len(head) < 30:
        return None
    kind = head[12:16]
    if kind == b'VP8X':  # the extended format: the canvas size, minus one, in 24 bits each
        return _number(head, 24, 3, 'little') + 1, _number(head, 27, 3, 'little') + 1
    if kind == b'VP8L':  # lossless: 14 bits each, minus one, after a 0x2f byte
        if head[20] != 0x2F:
            return None
        bits = _number(head, 21, 4, 'little')
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if kind == b'VP8 ':  # lossy: after the frame tag and the start code
        if head[23:26] != b'\x9d\x01\x2a':
            return None
        return _number(head, 26, 2, 'little') & 0x3FFF, _number(head, 28, 2, 'little') & 0x3FFF
    return None


def _jpeg(head: bytes) -> tuple[int, int] | None:
    offset = 2
    turned = False
    while offset + 4 <= len(head):
        if head[offset] != 0xFF:
            return None
        marker = head[offset + 1]
        if marker == 0xFF:  # fill bytes
            offset += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:  # markers with no length
            offset += 2
            continue
        length = _number(head, offset + 2, 2)
        if length < 2:
            return None
        if marker in _JPEG_FRAMES:
            if offset + 9 > len(head):
                return None
            height, width = _number(head, offset + 5, 2), _number(head, offset + 7, 2)
            return (height, width) if turned else (width, height)
        if marker == 0xE1:
            turned = turned or _turned(head[offset + 4 : offset + 2 + length])
        if marker == 0xDA:  # the picture itself starts: no frame header was found
            return None
        offset += 2 + length
    return None


def _turned(segment: bytes) -> bool:
    """Whether an EXIF block says the picture is shown turned a quarter (orientation 5 to 8)."""
    if not segment.startswith(b'Exif\x00\x00'):
        return False
    tiff = segment[6:]
    if tiff[:2] == b'II':
        order = 'little'
    elif tiff[:2] == b'MM':
        order = 'big'
    else:
        return False
    directory = _number(tiff, 4, 4, order)
    if directory < 8 or directory + 2 > len(tiff):
        return False
    for index in range(_number(tiff, directory, 2, order)):
        entry = directory + 2 + index * 12
        if entry + 12 > len(tiff):
            return False
        if _number(tiff, entry, 2, order) == 0x0112:  # Orientation, a SHORT
            return _number(tiff, entry + 8, 2, order) in (5, 6, 7, 8)
    return False
