"""Recognising what a W-9 file really is, from its first bytes (never its name or the type the
client claimed): PDF, JPEG, PNG, WebP or HEIC. A copy of Receipts' sniffer without the email-body
types (products may not import each other)."""

PDF = 'application/pdf'
JPEG = 'image/jpeg'
PNG = 'image/png'
WEBP = 'image/webp'
HEIC = 'image/heic'

#: Brands of the ISO base media `ftyp` box that mean HEIC/HEIF (and the ones that are AVIF).
_HEVC_BRANDS = frozenset({b'heic', b'heix', b'hevc', b'hevx', b'heim', b'heis', b'hevm', b'hevs'})
_GENERIC_HEIF_BRANDS = frozenset({b'mif1', b'msf1'})
_AVIF_BRANDS = frozenset({b'avif', b'avis'})


def sniff_content_type(data: bytes) -> str | None:
    """The content type `data` really is, or `None` when it is none of the five."""
    head = data[:1024]
    if head.lstrip(b'\x00\t\r\n \xef\xbb\xbf').startswith(b'%PDF-'):
        return PDF
    if data.startswith(b'\xff\xd8\xff'):
        return JPEG
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return PNG
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return WEBP
    if data[4:8] == b'ftyp':
        brands = {data[8:12]}
        # The compatible-brands list: 4 bytes each after the 4-byte minor version.
        box_size = int.from_bytes(data[:4], 'big')
        for offset in range(16, min(box_size, len(data), 64) - 3, 4):
            brands.add(data[offset : offset + 4])
        if brands & _HEVC_BRANDS:
            return HEIC
        if brands & _GENERIC_HEIF_BRANDS and not brands & _AVIF_BRANDS:
            return HEIC
    return None
