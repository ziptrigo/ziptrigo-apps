"""Small files for the upload tests."""

import io

from apps.receipts.tests import samples as receipt_samples


def pdf_bytes(extra: bytes = b'') -> bytes:
    """Something that starts like a PDF (the sniffer reads the magic bytes only)."""
    return b'%PDF-1.4\n% a W-9\n' + extra + b'\n%%EOF'


def jpeg_bytes() -> bytes:
    return receipt_samples.jpeg_bytes()


def png_bytes() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new('RGB', (4, 4), 'white').save(buffer, 'PNG')
    return buffer.getvalue()


def heic_bytes() -> bytes:
    return receipt_samples.heic_bytes()
