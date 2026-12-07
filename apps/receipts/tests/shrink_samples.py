"""Synthetic receipts for the shrink tests (issue #391): a clean colour photo, a grey one with
noise, one already in black and white, a faint and noisy thermal print (which must fall back to a
JPEG), and PDFs built from them. All drawn with Pillow, deterministic."""

import io
import random
from functools import cache

from PIL import Image, ImageDraw, ImageFont

#: Where `receipt_image` draws its solid black logo, as fractions of the image: (left, top,
#: right, bottom).
LOGO = (0.08, 0.86, 0.45, 0.95)


def receipt_image(
    size: tuple[int, int] = (1200, 3000),
    *,
    paper=(236, 229, 214),
    ink=(25, 25, 25),
    noise: int = 0,
    shade: bool = True,
    logo: bool = True,
    seed: int = 1,
) -> Image.Image:
    """A long receipt: lines of text, a solid logo near the bottom, uneven light (`shade`) and
    `noise` (the spread of random grey added to a twentieth of the pixels)."""
    width, height = size
    image = Image.new('RGB', size, paper)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=max(12, width // 30))
    step = max(16, width // 22)
    for line in range(int(height * 0.8 // step)):
        draw.text(
            (width * 0.06, height * 0.03 + line * step),
            f'ITEM {line:02d}  COFFEE BEANS   ${line * 1.37:6.2f}',
            fill=ink,
            font=font,
        )
    if logo:
        left, top, right, bottom = LOGO
        draw.rectangle(
            (width * left, height * top, width * right, height * bottom), fill=(10, 10, 10)
        )
    if noise:
        pixels = image.load()
        assert pixels is not None
        rng = random.Random(seed)
        for _ in range(width * height // 20):
            x, y = rng.randrange(width), rng.randrange(height)
            change = rng.randint(-noise, noise)
            pixel = pixels[x, y]
            assert isinstance(pixel, tuple)
            pixels[x, y] = tuple(max(0, min(255, value + change)) for value in pixel)
    if shade:
        gradient = Image.linear_gradient('L').resize(size).point(lambda value: value // 10)
        image = Image.composite(Image.new('RGB', size, (0, 0, 0)), image, gradient)
    return image


def encode(image: Image.Image, fmt: str, **options) -> bytes:
    out = io.BytesIO()
    image.save(out, format=fmt, **options)
    return out.getvalue()


@cache
def clean_photo() -> bytes:
    """A clean colour photo of a receipt (a JPEG, as phones write)."""
    return encode(receipt_image(), 'JPEG', quality=92)


@cache
def noisy_gray_png() -> bytes:
    """A grey scan with noise, as a PNG."""
    return encode(receipt_image(paper=(205, 205, 205), noise=40).convert('L'), 'PNG')


@cache
def faint_photo() -> bytes:
    """A faint, noisy thermal print: too little contrast for black and white."""
    image = receipt_image(paper=(226, 226, 226), ink=(192, 192, 192), noise=30, logo=False)
    return encode(image, 'JPEG', quality=92)


@cache
def bilevel_png() -> bytes:
    """A receipt already in black and white (1-bit, optimized)."""
    image = (
        receipt_image((800, 1600), shade=False).convert('L').point(lambda v: 255 if v > 128 else 0)
    )
    return encode(image.convert('1'), 'PNG', optimize=True)


def scan_pdf(*images: Image.Image, dpi: int = 300) -> bytes:
    """A PDF whose pages are each one scanned image filling the page."""
    first, *rest = images
    return encode(first, 'PDF', resolution=dpi, save_all=True, append_images=list(rest), quality=92)


@cache
def colour_scan_pdf() -> bytes:
    """A one-page PDF made from a colour scan of a Letter page at 300 dpi."""
    return scan_pdf(receipt_image((2550, 3300)))


def text_pdf() -> bytes:
    """A PDF with real text (a font, no image): only a lossless rewrite applies."""
    from reportlab.pdfgen import canvas

    out = io.BytesIO()
    pdf = canvas.Canvas(out)
    for line in range(40):
        pdf.drawString(72, 760 - line * 16, f'Line {line}: coffee beans 12.50 USD')
    pdf.save()
    return out.getvalue()
