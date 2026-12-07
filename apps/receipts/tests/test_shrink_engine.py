"""The image and PDF work of shrinking a stored receipt file (issue #391): `shrink_engine` and the
`shrink` request of the document child. No database."""

import io

import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter

from ..services import documents, shrink_engine
from . import shrink_samples
from .shrink_samples import LOGO, receipt_image


def _outcome(data: bytes, content_type: str, **kwargs) -> documents.PreparedInput:
    return documents.prepare_input(data, content_type, shrink=True, **kwargs)


def meta(prepared: documents.PreparedInput) -> dict:
    """What the shrink said it did."""
    assert prepared.shrunk is not None
    return prepared.shrunk


def _image(prepared: documents.PreparedInput) -> Image.Image:
    return Image.open(io.BytesIO(prepared.images[0]))


class TestImages:
    def test_a_clean_photo_becomes_a_one_bit_png_far_smaller(self):
        data = shrink_samples.clean_photo()
        prepared = _outcome(data, 'image/jpeg')
        assert meta(prepared)['kind'] == shrink_engine.BW
        assert meta(prepared)['content_type'] == 'image/png'
        image = _image(prepared)
        assert image.format == 'PNG'
        assert image.mode == '1'
        # Roughly 95% smaller than the colour JPEG, as the issue expects on clean receipts.
        assert len(prepared.images[0]) < 0.08 * len(data)
        assert meta(prepared)['to_bytes'] == len(prepared.images[0])
        assert meta(prepared)['from_bytes'] == len(data)

    def test_a_noisy_gray_scan_becomes_black_and_white(self):
        data = shrink_samples.noisy_gray_png()
        prepared = _outcome(data, 'image/png')
        assert meta(prepared)['kind'] == shrink_engine.BW
        assert len(prepared.images[0]) < 0.1 * len(data)

    def test_a_faint_noisy_print_falls_back_to_a_grayscale_jpeg(self):
        data = shrink_samples.faint_photo()
        prepared = _outcome(data, 'image/jpeg')
        assert meta(prepared)['kind'] == shrink_engine.GRAY
        image = _image(prepared)
        assert image.format == 'JPEG'
        assert image.mode == 'L'
        assert image.info.get('progressive')
        assert len(prepared.images[0]) < len(data)

    def test_a_faint_print_with_colour_stays_in_colour(self):
        image = receipt_image(paper=(226, 226, 226), ink=(215, 170, 170), noise=30, logo=False)
        data = shrink_samples.encode(image, 'JPEG', quality=92)
        prepared = _outcome(data, 'image/jpeg')
        assert meta(prepared)['kind'] == shrink_engine.COLOUR
        assert _image(prepared).mode == 'RGB'

    def test_an_image_already_in_black_and_white_is_kept(self):
        prepared = _outcome(shrink_samples.bilevel_png(), 'image/png')
        assert meta(prepared)['kind'] == shrink_engine.KEPT
        assert prepared.images == []

    def test_every_output_says_its_resolution(self):
        for data, content_type in (
            (shrink_samples.clean_photo(), 'image/jpeg'),
            (shrink_samples.faint_photo(), 'image/jpeg'),
        ):
            image = _image(_outcome(data, content_type))
            assert round(image.info['dpi'][0]) == shrink_engine.ASSUMED_DPI

    def test_a_resolution_the_file_gives_is_scaled_with_the_image(self):
        image = receipt_image((2000, 4000))
        data = shrink_samples.encode(image, 'PNG', dpi=(400, 400))
        shrunk = _image(_outcome(data, 'image/png'))
        assert max(shrunk.size) == shrink_engine.MAX_LONG_EDGE_PX
        assert round(shrunk.info['dpi'][0]) == 200

    def test_the_long_edge_is_capped_and_never_grown(self):
        big = _image(_outcome(shrink_samples.clean_photo(), 'image/jpeg'))
        assert max(big.size) == shrink_engine.MAX_LONG_EDGE_PX
        small = receipt_image((600, 1400))
        data = shrink_samples.encode(small, 'JPEG', quality=95)
        assert _image(_outcome(data, 'image/jpeg')).size == (600, 1400)

    def test_text_and_paper_land_on_the_right_side(self):
        prepared = _outcome(shrink_samples.clean_photo(), 'image/jpeg')
        image = _image(prepared).convert('L')
        width, height = image.size
        left, top, right, bottom = LOGO
        # The solid logo stays solid (not hollowed out by the local threshold) ...
        assert (
            image.getpixel((int(width * (left + right) / 2), int(height * (top + bottom) / 2))) == 0
        )
        # ... and the paper beside it is white.
        assert image.getpixel((int(width * 0.8), int(height * 0.9))) == 255

    def test_isolated_specks_are_removed(self):
        image = Image.new('L', (800, 800), 240)
        for x in range(50, 750, 60):
            for y in range(50, 750, 60):
                image.putpixel((x, y), 0)
        ink = shrink_engine.binarize(image, 300)
        assert ink.histogram()[255] == 0

    def test_a_long_narrow_receipt_keeps_a_readable_width(self):
        """A strip scan cut to 2000 px on its long edge would be about 200 px wide: it keeps
        `MIN_SHORT_EDGE_PX` instead."""
        image = receipt_image((945, 9000), shade=False)
        data = shrink_samples.encode(image, 'PNG')
        shrunk = _image(_outcome(data, 'image/png'))
        assert min(shrunk.size) >= shrink_engine.MIN_SHORT_EDGE_PX
        assert shrunk.size[0] < 945

    @pytest.mark.parametrize(
        ('size', 'expected'),
        [
            ((3000, 4000), (1500, 2000)),
            ((945, 9000), (800, 7619)),
            ((600, 6000), (600, 6000)),
            ((1500, 1800), (1500, 1800)),
        ],
    )
    def test_the_target_size(self, size, expected):
        assert shrink_engine.target_size(*size) == expected

    def test_the_crop_and_rotation_are_baked_in(self):
        image = receipt_image((1000, 2000), shade=False)
        data = shrink_samples.encode(image, 'PNG')
        edit = {'quarter': 1, 'fine': 0, 'crop': [0.0, 0.0, 1.0, 0.5]}
        shrunk = _image(_outcome(data, 'image/png', image_edit=edit))
        # Turned a quarter (2000 x 1000), then the top half kept (2000 x 500).
        assert shrunk.size == (2000, 500)

    def test_a_heic_photo_is_shrunk_too(self):
        image = receipt_image((900, 1800), shade=False)
        data = shrink_samples.encode(image, 'HEIF')
        prepared = _outcome(data, 'image/heic')
        assert meta(prepared)['kind'] in (shrink_engine.BW, shrink_engine.KEPT)

    def test_the_thresholds_are_constants_a_test_can_change(self, monkeypatch):
        monkeypatch.setattr(shrink_engine, 'MIN_PAPER_INK_GAP', 0)
        prepared = _outcome(shrink_samples.faint_photo(), 'image/jpeg')
        assert meta(prepared)['kind'] == shrink_engine.BW

    def test_the_metrics_of_the_decision_are_reported(self):
        metrics = meta(_outcome(shrink_samples.faint_photo(), 'image/jpeg'))['metrics']
        assert set(metrics) == {'ink_cover', 'gap'}
        assert metrics['gap'] <= shrink_engine.MIN_PAPER_INK_GAP


class TestRules:
    @pytest.mark.parametrize(
        ('to_bytes', 'expected'), [(90, True), (91, False), (100, False), (10, True)]
    )
    def test_only_a_gain_of_ten_percent_replaces_a_file(self, to_bytes, expected):
        assert shrink_engine.worth_it(100, to_bytes) is expected

    @pytest.mark.parametrize(
        ('metrics', 'expected'),
        [
            ({'ink_cover': 0.1, 'gap': 120}, True),
            ({'ink_cover': 0.001, 'gap': 120}, False),
            ({'ink_cover': 0.5, 'gap': 120}, False),
            ({'ink_cover': 0.1, 'gap': 40}, False),
            ({'ink_cover': 0.1, 'gap': None}, False),
        ],
    )
    def test_legibility(self, metrics, expected):
        assert shrink_engine.legible(metrics) is expected

    @pytest.mark.parametrize(
        ('dpi', 'expected'), [(None, 200), (72, 200), (300, 300), (1200, 1200), (60000, 200)]
    )
    def test_an_untrusted_resolution_is_assumed(self, dpi, expected):
        assert shrink_engine.effective_dpi(dpi) == expected


def _filters(data: bytes) -> list[list[str]]:
    filters = []
    for page in PdfReader(io.BytesIO(data)).pages:
        xobjects = page['/Resources']['/XObject']  # ty: ignore[not-subscriptable]
        found = []
        for ref in xobjects.values():
            value = ref.get_object().get('/Filter')
            found.extend([str(v) for v in value] if isinstance(value, list) else [str(value)])
        filters.append(found)
    return filters


class TestPdfs:
    def test_a_scanned_pdf_is_rebuilt_in_group_4_at_its_page_size(self):
        data = shrink_samples.colour_scan_pdf()
        prepared = _outcome(data, 'application/pdf')
        assert meta(prepared)['kind'] == shrink_engine.PDF_REENCODED
        out = prepared.images[0]
        assert len(out) < 0.1 * len(data)
        assert _filters(out) == [['/CCITTFaxDecode']]
        page = PdfReader(io.BytesIO(out)).pages[0]
        assert (round(float(page.mediabox.width)), round(float(page.mediabox.height))) == (612, 792)

    def test_it_opens_and_renders_black_text_on_white(self):
        out = _outcome(shrink_samples.colour_scan_pdf(), 'application/pdf').images[0]
        rendered = pdfium.PdfDocument(out)[0].render(scale=300 / 72).to_pil().convert('L')
        histogram = rendered.histogram()
        assert histogram[0] > 0 and histogram[255] > histogram[0]

    def test_several_pages_keep_their_order_and_sizes_and_a_faint_one_becomes_a_jpeg(self):
        clean = receipt_image((1275, 1650))
        faint = receipt_image((1650, 1275), paper=(226, 226, 226), ink=(192, 192, 192), noise=30)
        data = shrink_samples.scan_pdf(clean, faint, dpi=150)
        prepared = _outcome(data, 'application/pdf')
        assert meta(prepared)['kind'] == shrink_engine.PDF_REENCODED
        out = prepared.images[0]
        pages = PdfReader(io.BytesIO(out)).pages
        sizes = [(round(float(p.mediabox.width)), round(float(p.mediabox.height))) for p in pages]
        assert sizes == [(612, 792), (792, 612)]
        assert _filters(out) == [['/CCITTFaxDecode'], ['/DCTDecode']]

    def test_a_page_rotation_is_kept(self):
        reader = PdfReader(io.BytesIO(shrink_samples.colour_scan_pdf()))
        writer = PdfWriter(clone_from=reader)
        writer.pages[0].rotate(90)
        out = io.BytesIO()
        writer.write(out)
        prepared = _outcome(out.getvalue(), 'application/pdf')
        assert PdfReader(io.BytesIO(prepared.images[0])).pages[0].rotation == 90

    def test_a_pdf_with_text_is_never_re_encoded(self):
        prepared = _outcome(shrink_samples.text_pdf(), 'application/pdf')
        assert meta(prepared)['kind'] in (shrink_engine.KEPT, shrink_engine.PDF_LOSSLESS)
        if prepared.images:
            assert len(PdfReader(io.BytesIO(prepared.images[0])).pages) == 1

    def test_a_mixed_pdf_is_only_rewritten_losslessly(self):
        writer = PdfWriter()
        for source in (shrink_samples.text_pdf(), shrink_samples.colour_scan_pdf()):
            writer.append(PdfReader(io.BytesIO(source)))
        out = io.BytesIO()
        writer.write(out)
        prepared = _outcome(out.getvalue(), 'application/pdf')
        assert meta(prepared)['kind'] in (shrink_engine.KEPT, shrink_engine.PDF_LOSSLESS)
        if prepared.images:
            result = prepared.images[0]
            assert len(PdfReader(io.BytesIO(result)).pages) == 2
            assert ['/CCITTFaxDecode'] not in _filters(result)

    def test_an_encrypted_pdf_is_kept(self):
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(shrink_samples.colour_scan_pdf())))
        writer.encrypt('secret')
        out = io.BytesIO()
        writer.write(out)
        assert meta(_outcome(out.getvalue(), 'application/pdf'))['kind'] == shrink_engine.KEPT

    def test_a_signed_pdf_is_kept_as_it_is(self):
        from pypdf.generic import DictionaryObject, NameObject, NumberObject

        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(shrink_samples.colour_scan_pdf())))
        writer._root_object[NameObject('/AcroForm')] = DictionaryObject(
            {NameObject('/SigFlags'): NumberObject(3)}
        )
        out = io.BytesIO()
        writer.write(out)
        prepared = _outcome(out.getvalue(), 'application/pdf')
        assert meta(prepared)['kind'] == shrink_engine.KEPT
        assert meta(prepared)['metrics'] == {'reason': 'signed'}

    def test_a_broken_pdf_is_unreadable(self):
        with pytest.raises(documents.UnreadableDocumentError):
            _outcome(b'%PDF-1.7\nnot really a pdf', 'application/pdf')

    def test_an_email_body_cannot_be_shrunk(self):
        with pytest.raises(documents.UnsupportedDocumentError):
            _outcome(b'<html><body>Hi</body></html>', 'text/html')


class TestChildProtocol:
    def test_a_reply_with_what_was_shrunk_is_accepted(self):
        reply = documents._parse_reply(
            b'{"ok": {"text": "", "images": [], "preview_jpeg": null, "shrunk": {"kind": "kept"}}}'
        )
        assert reply is not None

    def test_a_reply_whose_shrunk_part_is_not_an_object_is_refused(self):
        assert (
            documents._parse_reply(
                b'{"ok": {"text": "", "images": [], "preview_jpeg": null, "shrunk": 3}}'
            )
            is None
        )

    def test_the_real_child_shrinks_a_photo(self):
        prepared = documents._prepare_in_child(
            shrink_samples.clean_photo(),
            'image/jpeg',
            max_pdf_pages=1,
            memory_mb=1024,
            cpu_seconds=25,
            timeout=60,
            shrink=True,
        )
        assert meta(prepared)['kind'] == shrink_engine.BW
        assert documents.sniff_content_type(prepared.images[0]) == 'image/png'
