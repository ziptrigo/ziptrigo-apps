"""Shrinking a stored receipt file to save storage (issue #391): the image and PDF work itself.

**Pure functions over Pillow and pypdf, with no Django and no import from this app**, because it
runs inside the sandboxed document child (`documents.prepare_input(..., shrink=True)`), which is a
script run with `python -I` and loads this file by its path. Decoding the stored file, turning
EXIF orientation, flattening and applying the page's crop and rotation are `documents`' (the very
functions the AI path uses, so the shrunk file looks exactly like the preview did); this module
gets the resulting RGB image, or a PDF's bytes.

**Images.** Shrunk to at most `MAX_LONG_EDGE_PX` on the long edge (area averaging, never made
larger), but never narrower than `MIN_SHORT_EDGE_PX` (`target_size`: a long strip receipt keeps a
readable width), then turned black and white:

- an adaptive threshold: a pixel is ink when it is darker than the Gaussian-weighted mean around
  it by at least `ADAPTIVE_OFFSET` (which copes with shadows and uneven light), with a window of
  `ADAPTIVE_BLOCK_AT_300` pixels at 300 dpi, scaled with the image's resolution;
- every pixel darker than `DARK_INK_FRACTION` of the Otsu threshold is ink too, so a solid logo is
  not hollowed out by the local mean;
- specks: an ink pixel with at most `SPECK_PX_AT_300` (scaled with the resolution's square) ink
  pixels in its 5 x 5 neighbourhood, itself included, is dropped. This is an approximation of
  "connected components smaller than 4 px", which would need a labelling library; it removes the
  isolated dots a phone photo of paper has.

The result is kept only when it is legible (`legible`, no OCR: the ink covers between
`INK_COVER_MIN` and `INK_COVER_MAX` of the image and the paper is at least `MIN_PAPER_INK_GAP`
grey levels lighter than the ink, both measured on the grey image). A legible image is saved as a
1-bit PNG (maximum compression); an illegible one as a JPEG (`JPEG_QUALITY`, optimized,
progressive), 8-bit grey when the image has no real colour (`has_colour`), else colour with 4:2:0
chroma subsampling. Black and white is never saved as a lossy JPEG or WebP: they bloat sharp
edges. Every output carries its resolution (dpi).

**PDFs** stay PDFs. When every page is a pure scan (`scanned_page`: one image filling the page and
nothing else), each page's image goes through the steps above and the page is rebuilt at its
original size (black and white as CCITT Group 4, the rest as JPEG, both by Pillow's PDF writer),
then the pages are put together in their order. Any other PDF gets a lossless rewrite only
(content streams compressed, duplicate and orphan objects dropped). pypdf cannot write object
streams, so that is all a lossless rewrite does (accepted when the issue was planned). JBIG2 is
never written. An encrypted or **digitally signed** PDF is kept as it is (`is_signed`: a rewrite
would break its signature). Scanned pages are checked first and decoded one at a time while they
are re-encoded, so a long scan never holds every page's bitmap at once.

**Never bigger.** `MIN_GAIN`: a result is used only when it is at least that much smaller than the
stored file; otherwise the outcome is `KEPT` and the caller keeps the file as it is.

The thresholds are module constants on purpose: `./manage.py receipts_shrink_try` runs this on
local files to tune them on real scans.
"""

import io
import math
from dataclasses import dataclass, field

from PIL import Image, ImageChops, ImageFilter

#: The long edge of a shrunk image (and of a re-encoded PDF page's image), in pixels ...
MAX_LONG_EDGE_PX = 2000
#: ... unless that would make its short edge narrower than this: a long strip receipt (a 945 x
#: 9000 scan) cut to 2000 on its long edge would be 210 px wide and unreadable, so it keeps this
#: width instead (an 80 mm till roll at about 250 dpi).
MIN_SHORT_EDGE_PX = 800
#: How many pixels `documents` keeps when it decodes an image for shrinking, before the crop: room
#: for a small crop of a big photo to keep its detail, and far inside the child's memory budget.
MAX_WORK_PIXELS = 24_000_000
#: The resolution written into an image whose own is unknown (a phone photo says 72 or nothing):
#: a receipt cropped to the paper and shrunk to `MAX_LONG_EDGE_PX` is about this.
ASSUMED_DPI = 200
#: A resolution outside these in a file's metadata is not trusted (cameras write 72; a huge value
#: would blow up the threshold's window and overflow PNG's resolution field).
MIN_TRUSTED_DPI = 100
MAX_TRUSTED_DPI = 1200
#: JPEG settings of the fallback (an image that is not legible in black and white).
JPEG_QUALITY = 75
#: A result must be at least this much smaller than the stored file to replace it.
MIN_GAIN = 0.10

#: The adaptive threshold's window, in pixels at 300 dpi (scaled with the resolution, kept odd and
#: at least `ADAPTIVE_BLOCK_MIN`), and how much darker than the local mean a pixel must be.
ADAPTIVE_BLOCK_AT_300 = 51
ADAPTIVE_BLOCK_MIN = 15
ADAPTIVE_OFFSET = 12
#: Pixels darker than this fraction of the Otsu threshold are ink whatever the local mean says.
DARK_INK_FRACTION = 0.60
#: An ink pixel with at most this many ink pixels in its 5 x 5 neighbourhood at 300 dpi (itself
#: included; scaled with the square of the resolution) is a speck.
SPECK_PX_AT_300 = 4

#: The legibility check: the share of the image that is ink, and how much lighter the paper must
#: be than the ink (medians of the grey image, 0-255).
INK_COVER_MIN = 0.003
INK_COVER_MAX = 0.35
MIN_PAPER_INK_GAP = 50

#: An image "has colour" when more than `COLOUR_PIXEL_SHARE` of its pixels have channels further
#: apart than `COLOUR_PIXEL_SPREAD` (0-255).
COLOUR_PIXEL_SPREAD = 24
COLOUR_PIXEL_SHARE = 0.005

#: A PDF with more pages than this is only rewritten losslessly.
MAX_REENCODED_PAGES = 50
#: A PDF page image with more pixels than this is not decoded (the page is not re-encoded).
MAX_PAGE_IMAGE_PIXELS = 50_000_000
#: How far a scanned page's image may be from filling the page, in points.
PAGE_FIT_TOLERANCE_PT = 1.5
#: pypdf's limit on what one stream may decompress to while shrinking (a scanned page's image is
#: tens of megabytes); the child's memory budget bounds the whole.
PDF_STREAM_LIMITS = {
    'zlib_maximum_output_length': 160_000_000,
    'lzw_maximum_output_length': 160_000_000,
    'run_length_maximum_output_length': 160_000_000,
    'brotli_maximum_output_length': 160_000_000,
    'array_based_stream_maximum_output_length': 160_000_000,
}

PNG = 'image/png'
JPEG = 'image/jpeg'
PDF = 'application/pdf'

# What was done to a file.
BW = 'bw'
GRAY = 'gray'
COLOUR = 'color'
PDF_REENCODED = 'pdf_reencoded'
PDF_LOSSLESS = 'pdf_lossless'
KEPT = 'kept'
KINDS = (BW, GRAY, COLOUR, PDF_REENCODED, PDF_LOSSLESS, KEPT)


@dataclass(slots=True)
class Encoded:
    """One image encoded the way `encode_image` chose."""

    data: bytes
    content_type: str
    kind: str
    dpi: int
    image: Image.Image
    """What was encoded: mode `1` for black and white, `L` or `RGB` for a JPEG."""
    metrics: dict = field(default_factory=dict)


@dataclass(slots=True)
class Outcome:
    """What shrinking a file came to. `data` is `None` when the file is kept as it is (`kind` is
    `KEPT`: no gain of `MIN_GAIN`)."""

    data: bytes | None
    content_type: str
    kind: str
    dpi: int
    from_bytes: int
    to_bytes: int
    metrics: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            'content_type': self.content_type,
            'kind': self.kind,
            'dpi': self.dpi,
            'from_bytes': self.from_bytes,
            'to_bytes': self.to_bytes,
            'metrics': self.metrics,
        }


def worth_it(from_bytes: int, to_bytes: int) -> bool:
    """Whether a result of `to_bytes` replaces a file of `from_bytes`: at least `MIN_GAIN`
    smaller."""
    return to_bytes <= from_bytes * (1 - MIN_GAIN)


def _decide(encoded_data: bytes, content_type: str, kind: str, dpi: int, from_bytes: int, metrics):
    if worth_it(from_bytes, len(encoded_data)):
        return Outcome(
            encoded_data, content_type, kind, dpi, from_bytes, len(encoded_data), metrics
        )
    return Outcome(None, '', KEPT, dpi, from_bytes, from_bytes, metrics)


# -- Images -------------------------------------------------------------------------------------


def effective_dpi(dpi: float | None) -> float:
    """The resolution to work with: `dpi` when it can be trusted, else `ASSUMED_DPI`."""
    if dpi is None or not math.isfinite(dpi) or not MIN_TRUSTED_DPI <= dpi <= MAX_TRUSTED_DPI:
        return float(ASSUMED_DPI)
    return float(dpi)


def target_size(width: int, height: int) -> tuple[int, int]:
    """The size a `width` x `height` image is shrunk to: long edge at most `MAX_LONG_EDGE_PX`,
    but the short edge never below `MIN_SHORT_EDGE_PX` (nor above what it is: never enlarged)."""
    long_edge, short_edge = max(width, height), min(width, height)
    if long_edge <= MAX_LONG_EDGE_PX:
        return width, height
    scale = max(MAX_LONG_EDGE_PX / long_edge, min(1.0, MIN_SHORT_EDGE_PX / short_edge))
    if scale >= 1:
        return width, height
    return max(1, round(width * scale)), max(1, round(height * scale))


def downscale(image: Image.Image, dpi: float | None) -> tuple[Image.Image, float | None]:
    """`image` shrunk with area averaging to `target_size` (never made larger), and `dpi` scaled
    with it (`None` stays `None`)."""
    size = target_size(*image.size)
    if size == image.size:
        return image, dpi
    scale = size[0] / image.width
    factor = int(1 / scale)
    if factor >= 2:
        # `reduce` averages whole blocks at once (cheap); the resize finishes the job.
        image = image.reduce(factor)
    shrunk = image.resize(size, Image.Resampling.BOX)
    return shrunk, (dpi * scale if dpi is not None else None)


def _odd(value: float, minimum: int) -> int:
    number = max(minimum, round(value))
    return number if number % 2 else number + 1


def otsu_threshold(gray: Image.Image) -> int:
    """Otsu's threshold of a grey image, from its histogram."""
    histogram = gray.histogram()[:256]
    total = sum(histogram)
    if not total:
        return 128
    sum_all = sum(level * count for level, count in enumerate(histogram))
    sum_back = 0.0
    weight_back = 0
    best, best_level = -1.0, 128
    for level, count in enumerate(histogram):
        weight_back += count
        if weight_back == 0:
            continue
        weight_fore = total - weight_back
        if weight_fore == 0:
            break
        sum_back += level * count
        mean_back = sum_back / weight_back
        mean_fore = (sum_all - sum_back) / weight_fore
        between = weight_back * weight_fore * (mean_back - mean_fore) ** 2
        if between > best:
            best, best_level = between, level
    return best_level


def _median(histogram: list[int]) -> float | None:
    total = sum(histogram)
    if not total:
        return None
    half = total / 2
    running = 0
    for level, count in enumerate(histogram):
        running += count
        if running >= half:
            return float(level)
    return 255.0


def binarize(gray: Image.Image, dpi: float) -> Image.Image:
    """The ink of `gray` (mode `L`) as a mask (mode `L`, 255 = ink): see the module docstring."""
    block = _odd(ADAPTIVE_BLOCK_AT_300 * dpi / 300, ADAPTIVE_BLOCK_MIN)
    # OpenCV's sigma for a Gaussian window of this size; Pillow's radius is the standard deviation.
    sigma = 0.3 * ((block - 1) * 0.5 - 1) + 0.8
    local = gray.filter(ImageFilter.GaussianBlur(sigma))
    darker = ImageChops.subtract(local, gray)  # how much darker than around it (0 when lighter)
    offset = ADAPTIVE_OFFSET
    ink = darker.point(lambda value: 255 if value >= offset else 0)
    dark_limit = DARK_INK_FRACTION * otsu_threshold(gray)
    dark = gray.point(lambda value: 255 if value < dark_limit else 0)
    ink = ImageChops.lighter(ink, dark)
    # Specks: count the ink in each 5 x 5 neighbourhood (the kernel's average of 0/255 values).
    speck = max(1, round(SPECK_PX_AT_300 * (dpi / 300) ** 2))
    counted = ink.filter(ImageFilter.Kernel((5, 5), [1] * 25, scale=25))
    limit = (speck + 0.5) * 255 / 25
    keep = counted.point(lambda value: 255 if value > limit else 0)
    return ImageChops.multiply(ink, keep)


def legibility(gray: Image.Image, ink: Image.Image) -> dict:
    """The numbers the legibility check reads: `ink_cover` (share of ink pixels) and `gap` (the
    paper's median grey minus the ink's, `None` when either is empty)."""
    ink_histogram = ink.histogram()
    total = sum(ink_histogram)
    ink_pixels = ink_histogram[255]
    paper_mask = ImageChops.invert(ink)
    ink_median = _median(gray.histogram(mask=ink.point(lambda v: 255 if v else 0)))
    paper_median = _median(gray.histogram(mask=paper_mask.point(lambda v: 255 if v else 0)))
    gap = None if ink_median is None or paper_median is None else paper_median - ink_median
    return {'ink_cover': ink_pixels / total if total else 0.0, 'gap': gap}


def legible(metrics: dict) -> bool:
    """Whether the black-and-white version would be legible (see `legibility`)."""
    gap = metrics.get('gap')
    return (
        INK_COVER_MIN <= metrics.get('ink_cover', 0) <= INK_COVER_MAX
        and gap is not None
        and gap > MIN_PAPER_INK_GAP
    )


def has_colour(image: Image.Image) -> bool:
    """Whether an RGB image has real colour (not a grey scan with a tint of noise)."""
    if image.mode != 'RGB':
        return False
    red, green, blue = image.split()
    spread = ImageChops.lighter(
        ImageChops.lighter(ImageChops.difference(red, green), ImageChops.difference(green, blue)),
        ImageChops.difference(red, blue),
    )
    histogram = spread.histogram()
    coloured = sum(histogram[COLOUR_PIXEL_SPREAD + 1 :])
    return coloured > COLOUR_PIXEL_SHARE * sum(histogram)


def to_black_and_white(ink: Image.Image) -> Image.Image:
    """The ink mask as a 1-bit image: ink black, paper white."""
    return ImageChops.invert(ink).convert('1', dither=Image.Dither.NONE)


def encode_image(image: Image.Image, dpi: float | None) -> Encoded:
    """Shrink and encode one image (any mode; already oriented, flattened and edited) the way the
    module docstring says, without judging the gain."""
    if image.mode not in ('RGB', 'L'):
        image = image.convert('RGB')
    image, dpi = downscale(image, dpi)
    resolution = effective_dpi(dpi)
    written = round(resolution)
    gray = image.convert('L') if image.mode != 'L' else image
    ink = binarize(gray, resolution)
    metrics = legibility(gray, ink)
    out = io.BytesIO()
    if legible(metrics):
        bw = to_black_and_white(ink)
        bw.save(out, format='PNG', optimize=True, compress_level=9, dpi=(written, written))
        return Encoded(out.getvalue(), PNG, BW, written, bw, metrics)
    if has_colour(image):
        picture, kind = image, COLOUR
        options = {'subsampling': '4:2:0'}
    else:
        picture, kind = gray, GRAY
        options = {}
    picture.save(
        out,
        format='JPEG',
        quality=JPEG_QUALITY,
        optimize=True,
        progressive=True,
        dpi=(written, written),
        **options,
    )
    return Encoded(out.getvalue(), JPEG, kind, written, picture, metrics)


def shrink_image(image: Image.Image, *, dpi: float | None, from_bytes: int) -> Outcome:
    """`encode_image`, judged against the stored file's `from_bytes` (`MIN_GAIN`)."""
    encoded = encode_image(image, dpi)
    return _decide(
        encoded.data, encoded.content_type, encoded.kind, encoded.dpi, from_bytes, encoded.metrics
    )


# -- PDFs ---------------------------------------------------------------------------------------


@dataclass(slots=True)
class ScannedPage:
    """A page that is a pure scan; its image is decoded only when it is re-encoded (`image`), one
    page at a time, so a long scanned PDF never holds every page's bitmap at once."""

    page: object
    width_pt: float
    height_pt: float
    rotate: int

    def image(self) -> Image.Image:
        images = self.page.images  # ty: ignore[missing-attribute]
        if len(images) != 1:
            raise ValueError('The page no longer has one image.')
        image = images[0].image
        image.load()
        return image


#: The operators a scanned page's content stream may use: save, place, draw the image, restore.
_SCAN_OPERATORS = frozenset({b'q', b'Q', b'cm', b'Do'})


def _number(value) -> float:
    return float(value)


def scanned_page(page, reader) -> ScannedPage | None:
    """The image of `page` when the page is a pure scan, else `None`: no fonts, no annotations,
    one image XObject (no mask, no soft mask), a content stream of only `q`, `cm`, `Do` and `Q`
    drawing it once, and the image filling the page (its placement within
    `PAGE_FIT_TOLERANCE_PT` of the media box). Never raises: anything unexpected is "not a
    scan"."""
    from pypdf.generic import ContentStream

    try:
        resources = page.get('/Resources')
        resources = resources.get_object() if resources is not None else {}
        if resources.get('/Font') or page.get('/Annots'):
            return None
        xobjects = resources.get('/XObject')
        xobjects = xobjects.get_object() if xobjects is not None else {}
        if len(xobjects) != 1:
            return None
        name, ref = next(iter(xobjects.items()))
        xobject = ref.get_object()
        if xobject.get('/Subtype') != '/Image':
            return None
        if xobject.get('/SMask') is not None or xobject.get('/Mask') is not None:
            return None
        if xobject.get('/ImageMask'):
            return None
        width_px, height_px = int(xobject['/Width']), int(xobject['/Height'])
        if width_px < 1 or height_px < 1 or width_px * height_px > MAX_PAGE_IMAGE_PIXELS:
            return None
        contents = page.get_contents()
        if contents is None:
            return None
        operations = ContentStream(contents, reader).operations
        matrix = None
        draws = 0
        for operands, operator in operations:
            if operator not in _SCAN_OPERATORS:
                return None
            if operator == b'cm':
                if matrix is not None:
                    return None
                matrix = [_number(value) for value in operands]
            elif operator == b'Do':
                draws += 1
                if draws > 1 or operands[0] != name:
                    return None
        if draws != 1 or matrix is None or len(matrix) != 6:
            return None
        a, b, c, d, e, f = matrix
        box = page.mediabox
        left, bottom = float(box.left), float(box.bottom)
        width_pt, height_pt = float(box.width), float(box.height)
        if b or c or a <= 0 or d <= 0:
            return None
        tolerance = PAGE_FIT_TOLERANCE_PT
        if (
            abs(e - left) > tolerance
            or abs(f - bottom) > tolerance
            or abs(a - width_pt) > tolerance
            or abs(d - height_pt) > tolerance
        ):
            return None
        rotate = int(page.get('/Rotate', 0) or 0) % 360
        return ScannedPage(page, width_pt, height_pt, rotate)
    except Exception:
        return None


def _single_page_pdf(picture: Image.Image, width_pt: float, height_pt: float) -> bytes:
    """`picture` as a one-page PDF of exactly `width_pt` x `height_pt` (the resolution is chosen
    so the page comes out at that size): Group 4 for a 1-bit image, JPEG otherwise."""
    out = io.BytesIO()
    options: dict = {
        'dpi': (picture.width * 72 / width_pt, picture.height * 72 / height_pt),
        'title': None,
    }
    if picture.mode != '1':
        options.update(quality=JPEG_QUALITY, optimize=True, progressive=True)
        if picture.mode == 'RGB':
            options['subsampling'] = '4:2:0'
    picture.save(out, format='PDF', **options)
    return out.getvalue()


def _write(writer) -> bytes:
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def reencode_pdf(pages: list[ScannedPage]) -> tuple[bytes, int]:
    """The scanned `pages` re-encoded and put back together in their order and at their sizes;
    returns the PDF and the average resolution written."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject, NumberObject

    writer = PdfWriter()
    resolutions = []
    for scanned in pages:
        image = scanned.image()
        dpi = image.width * 72 / scanned.width_pt if scanned.width_pt else None
        encoded = encode_image(image, dpi)
        del image
        resolutions.append(encoded.dpi)
        single = _single_page_pdf(encoded.image, scanned.width_pt, scanned.height_pt)
        writer.add_page(PdfReader(io.BytesIO(single)).pages[0])
        added = writer.pages[-1]
        if scanned.rotate:
            added[NameObject('/Rotate')] = NumberObject(scanned.rotate)
        added.compress_content_streams()
    writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
    average = round(sum(resolutions) / len(resolutions)) if resolutions else 0
    return _write(writer), average


def lossless_pdf(reader) -> bytes:
    """`reader`'s PDF rewritten without changing any content: content streams compressed,
    duplicate and orphan objects dropped."""
    from pypdf import PdfWriter

    writer = PdfWriter(clone_from=reader)
    for page in writer.pages:
        page.compress_content_streams()
    writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
    return _write(writer)


def _same_pages(data: bytes, sizes: list[tuple[float, float]]) -> bool:
    """Whether the PDF `data` has exactly the pages `sizes` (in order, within half a point)."""
    from pypdf import PdfReader

    pages = PdfReader(io.BytesIO(data), strict=False).pages
    if len(pages) != len(sizes):
        return False
    for page, (width, height) in zip(pages, sizes, strict=True):
        box = page.mediabox
        if abs(float(box.width) - width) > 0.5 or abs(float(box.height) - height) > 0.5:
            return False
    return True


def is_signed(reader) -> bool:
    """Whether the PDF has a digital signature (signature flags on its form, or a signature
    field): rewriting it at all would break the signed byte ranges, so it is kept as it is."""
    try:
        form = reader.trailer['/Root'].get('/AcroForm')
        if form is None:
            return False
        form = form.get_object()
        if int(form.get('/SigFlags', 0) or 0):
            return True
        for field_ref in form.get('/Fields', []) or []:
            if field_ref.get_object().get('/FT') == '/Sig':
                return True
    except Exception:
        return True  # can't tell: leave it alone
    return False


def shrink_pdf(data: bytes) -> Outcome:
    """Shrink a PDF (see the module docstring). Raises whatever pypdf or Pillow raise on a file
    they can't read (the caller keeps the file); an encrypted PDF is kept as it is."""
    from pypdf import PdfReader, apply_configuration

    with apply_configuration(None, **PDF_STREAM_LIMITS):
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            return Outcome(None, '', KEPT, 0, len(data), len(data), {'reason': 'encrypted'})
        if is_signed(reader):
            return Outcome(None, '', KEPT, 0, len(data), len(data), {'reason': 'signed'})
        pages = list(reader.pages)
        if not pages:
            return Outcome(None, '', KEPT, 0, len(data), len(data), {'reason': 'no pages'})
        sizes = [(float(page.mediabox.width), float(page.mediabox.height)) for page in pages]
        scans: list[ScannedPage] = []
        if len(pages) <= MAX_REENCODED_PAGES:
            for page in pages:
                scanned = scanned_page(page, reader)
                if scanned is None:
                    scans = []
                    break
                scans.append(scanned)
        if scans:
            rebuilt, dpi = reencode_pdf(scans)
            if _same_pages(rebuilt, sizes):
                return _decide(rebuilt, PDF, PDF_REENCODED, dpi, len(data), {'pages': len(scans)})
        rewritten = lossless_pdf(reader)
    if not _same_pages(rewritten, sizes):
        return Outcome(None, '', KEPT, 0, len(data), len(data), {'reason': 'pages changed'})
    return _decide(rewritten, PDF, PDF_LOSSLESS, 0, len(data), {'pages': len(pages)})
