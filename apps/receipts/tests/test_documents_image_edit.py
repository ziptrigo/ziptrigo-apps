"""Cutting and turning an image before the AI reads it (issue #385): `documents.prepare_input(...,
image_edit=...)`, in-process (the sandbox is off under pytest) and through a real child process.

The pictures are four coloured quadrants, so the direction of a turn and the place of a crop can
be read off the pixels: red top left, green top right, blue bottom left, yellow bottom right."""

import io
import json

import pytest
from PIL import Image, ImageDraw

from ..services import documents

pytestmark = [pytest.mark.unit]

RED, GREEN, BLUE, YELLOW = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)
WHITE = (255, 255, 255)


def quadrants(size=(200, 100), fmt='PNG') -> bytes:
    width, height = size
    image = Image.new('RGB', size, WHITE)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, width // 2 - 1, height // 2 - 1), fill=RED)
    draw.rectangle((width // 2, 0, width - 1, height // 2 - 1), fill=GREEN)
    draw.rectangle((0, height // 2, width // 2 - 1, height - 1), fill=BLUE)
    draw.rectangle((width // 2, height // 2, width - 1, height - 1), fill=YELLOW)
    out = io.BytesIO()
    image.save(out, format=fmt)
    return out.getvalue()


def decode(jpeg: bytes) -> Image.Image:
    return Image.open(io.BytesIO(jpeg)).convert('RGB')


def red(image: Image.Image, xy: tuple[int, int]) -> int:
    """The red channel of the pixel at `xy`."""
    pixel = image.getpixel(xy)
    assert isinstance(pixel, tuple)
    return pixel[0]


def near(pixel, colour, tolerance=60) -> bool:
    return all(abs(a - b) <= tolerance for a, b in zip(pixel, colour))


def corners(image: Image.Image):
    """The colour a little inside each corner: top left, top right, bottom left, bottom right."""
    width, height = image.size
    return [
        image.getpixel((5, 5)),
        image.getpixel((width - 6, 5)),
        image.getpixel((5, height - 6)),
        image.getpixel((width - 6, height - 6)),
    ]


def edit(quarter=0, fine=0, crop=(0, 0, 1, 1)) -> dict:
    return {'quarter': quarter, 'fine': fine, 'crop': list(crop)}


def prepared_image(data, content_type=documents.PNG, **edit_args) -> Image.Image:
    prepared = documents.prepare_input(data, content_type, image_edit=edit(**edit_args))
    assert len(prepared.images) == 1
    return decode(prepared.images[0])


class TestTurning:
    def test_without_an_edit_the_image_is_as_it_was(self):
        image = decode(documents.prepare_input(quadrants(), documents.PNG).images[0])

        assert image.size == (200, 100)
        assert all(near(p, c) for p, c in zip(corners(image), (RED, GREEN, BLUE, YELLOW)))

    def test_an_edit_that_changes_nothing_is_ignored(self):
        image = prepared_image(quadrants())

        assert image.size == (200, 100)
        assert all(near(p, c) for p, c in zip(corners(image), (RED, GREEN, BLUE, YELLOW)))

    def test_a_quarter_turn_goes_clockwise(self):
        image = prepared_image(quadrants(), quarter=1)

        assert image.size == (100, 200)
        # The bottom left comes to the top left, the top left to the top right, and so on.
        assert all(near(p, c) for p, c in zip(corners(image), (BLUE, RED, YELLOW, GREEN)))

    def test_three_quarter_turns_are_one_turn_to_the_left(self):
        image = prepared_image(quadrants(), quarter=3)

        assert image.size == (100, 200)
        assert all(near(p, c) for p, c in zip(corners(image), (GREEN, YELLOW, RED, BLUE)))

    def test_two_quarter_turns_turn_it_upside_down(self):
        image = prepared_image(quadrants(), quarter=2)

        assert image.size == (200, 100)
        assert all(near(p, c) for p, c in zip(corners(image), (YELLOW, BLUE, GREEN, RED)))

    def test_a_little_clockwise_turn_lowers_the_right_end(self):
        # A black bar across a white picture; turned 10 degrees clockwise its right end goes down.
        picture = Image.new('RGB', (200, 200), WHITE)
        ImageDraw.Draw(picture).rectangle((0, 90, 199, 110), fill=(0, 0, 0))
        out = io.BytesIO()
        picture.save(out, format='PNG')

        image = prepared_image(out.getvalue(), fine=10)

        width, height = image.size
        assert width > 200 and height > 200  # the frame grew to hold the tilted picture
        centre = height // 2
        assert red(image, (width - 25, centre + 16)) < 80  # right end, lower: the bar
        assert red(image, (width - 25, centre - 16)) > 200
        assert red(image, (25, centre - 16)) < 80  # left end, higher: the bar
        assert red(image, (25, centre + 16)) > 200

    def test_what_a_tilt_opens_is_white(self):
        solid = Image.new('RGB', (200, 200), (0, 0, 0))
        out = io.BytesIO()
        solid.save(out, format='PNG')

        image = prepared_image(out.getvalue(), fine=45)

        assert near(image.getpixel((3, 3)), WHITE, 10)
        assert near(image.getpixel((image.width // 2, image.height // 2)), (0, 0, 0), 10)

    def test_a_turn_and_a_tilt_add_up(self):
        solid = Image.new('RGB', (300, 100), (0, 0, 0))
        out = io.BytesIO()
        solid.save(out, format='PNG')

        # 90 degrees and 5 more: nearly upright, nearly 100 wide and 300 tall.
        image = prepared_image(out.getvalue(), quarter=1, fine=5)

        assert 100 < image.width < 160 and 290 < image.height < 340


class TestCutting:
    def test_the_crop_keeps_the_area(self):
        image = prepared_image(quadrants(), crop=(0.5, 0, 0.5, 0.5))

        assert image.size == (100, 50)
        assert near(image.getpixel((50, 25)), GREEN)

    def test_the_crop_is_taken_from_the_turned_frame(self):
        # Turned right, the frame is 100 x 200 and its top left quarter is the old bottom left.
        image = prepared_image(quadrants(), quarter=1, crop=(0, 0, 0.5, 0.5))

        assert image.size == (50, 100)
        assert near(image.getpixel((25, 50)), BLUE)

    def test_a_crop_of_a_big_photo_keeps_its_detail(self):
        # A 6000 x 4000 photo, a quarter of it kept: 1500 x 1000, not a quarter of a 2048 shrink.
        big = Image.new('RGB', (6000, 4000), (200, 200, 200))
        out = io.BytesIO()
        big.save(out, format='JPEG')

        image = prepared_image(out.getvalue(), documents.JPEG, crop=(0, 0, 0.25, 0.25))

        assert 1400 <= image.width <= 1600 and 900 <= image.height <= 1100

    def test_the_result_is_still_within_the_size_limit(self):
        big = Image.new('RGB', (6000, 4000), (200, 200, 200))
        out = io.BytesIO()
        big.save(out, format='JPEG')

        image = prepared_image(out.getvalue(), documents.JPEG, quarter=1, fine=3)

        assert max(image.size) <= documents.MAX_IMAGE_SIDE_PX

    def test_a_gif_less_alpha_picture_is_flattened_onto_white_before_the_turn(self):
        translucent = Image.new('RGBA', (100, 100), (0, 0, 0, 0))
        out = io.BytesIO()
        translucent.save(out, format='PNG')

        image = prepared_image(out.getvalue(), fine=20)

        assert near(image.getpixel((50, 50)), WHITE, 10)
        assert near(image.getpixel((2, 2)), WHITE, 10)


def whole_image_reference(image: Image.Image, edit_args) -> Image.Image:
    """What turning the **whole** image and then cutting the crop gives: what `_apply_image_edit`
    must agree with while turning only a piece of it."""
    quarter, fine, (x, y, w, h) = edit_args
    turned = image.rotate(
        -(quarter * 90 + fine),
        resample=Image.Resampling.BICUBIC,
        expand=True,
        fillcolor=WHITE,
    )
    width, height = turned.size
    left, top = round(x * width), round(y * height)
    return turned.crop((left, top, round((x + w) * width), round((y + h) * height)))


def smooth_picture(size=(400, 300)) -> Image.Image:
    """A gradient, so that a one pixel difference in where a resampled piece sits is a small
    difference in colour (a sharp pattern would make any 1 px shift a large one)."""
    width, height = size
    picture = Image.new('RGB', size)
    pixels = picture.load()
    assert pixels is not None
    for y in range(height):
        for x in range(width):
            pixels[x, y] = (x * 255 // width, y * 255 // height, (x + y) * 255 // (width + height))
    return picture


def mean_difference(a: Image.Image, b: Image.Image) -> float:
    from PIL import ImageChops, ImageStat

    assert abs(a.width - b.width) <= 1 and abs(a.height - b.height) <= 1, (a.size, b.size)
    size = (min(a.width, b.width), min(a.height, b.height))
    diff = ImageChops.difference(a.crop((0, 0, *size)), b.crop((0, 0, *size)))
    return sum(ImageStat.Stat(diff).mean) / 3


class TestOnlyAPieceIsTurned:
    """A tilt turns the piece of the image the crop needs, not the whole of it (the memory the
    child may use is what `MAX_IMAGE_SIDE_PX` was sized for), with the same result."""

    @pytest.mark.parametrize(
        'edit_args',
        [
            (0, 12.5, (0.0, 0.0, 1.0, 1.0)),
            (0, -30.0, (0.3, 0.2, 0.4, 0.5)),
            (1, 7.0, (0.1, 0.1, 0.5, 0.6)),
            (3, -44.5, (0.55, 0.0, 0.45, 0.4)),
            (2, 45.0, (0.0, 0.0, 0.3, 0.3)),  # a corner the tilt left white
            (0, 22.0, (0.35, 0.35, 0.3, 0.3)),
            (1, 0.0, (0.2, 0.3, 0.5, 0.4)),  # a quarter turn alone
            (0, 3.0, (0.7, 0.8, 0.3, 0.2)),
        ],
    )
    def test_the_result_is_that_of_turning_the_whole_image(self, edit_args):
        picture = smooth_picture()

        piece_wise = documents._apply_image_edit(picture, edit_args)
        reference = whole_image_reference(picture, edit_args)

        assert mean_difference(piece_wise, reference) < 4

    def test_the_corners_a_tilt_opens_are_white(self):
        black = Image.new('RGB', (300, 300), (0, 0, 0))

        corner = documents._apply_image_edit(black, (0, 45.0, (0.0, 0.0, 0.2, 0.2)))
        middle = documents._apply_image_edit(black, (0, 45.0, (0.4, 0.4, 0.2, 0.2)))

        assert near(corner.getpixel((2, 2)), WHITE, 10)
        assert near(middle.getpixel((middle.width // 2, middle.height // 2)), (0, 0, 0), 10)

    def test_a_small_crop_of_a_big_image_turns_a_small_piece(self, monkeypatch):
        turned = []
        original = Image.Image.rotate

        def recording(self, *args, **kwargs):
            result = original(self, *args, **kwargs)
            turned.append((self.size, result.size))
            return result

        monkeypatch.setattr(Image.Image, 'rotate', recording)
        big = Image.new('RGB', (4096, 3072), (10, 120, 200))

        out = documents._apply_image_edit(big, (0, 45.0, (0.4, 0.4, 0.2, 0.2)))

        [(piece, result)] = turned
        # The crop is 1,000 pixels of the 5,069 pixel frame the whole picture would open at 45
        # degrees: the piece (and its turned frame) is the crop's neighbourhood, not 5,000 pixels.
        assert max(piece) < 1500 and max(result) < 2100, (piece, result)
        assert 1000 <= out.size[0] <= 1030 and near(
            out.getpixel((out.width // 2, out.height // 2)), (10, 120, 200), 10
        )

    def test_whatever_the_crop_the_turned_piece_is_bounded_by_the_output_size(self, monkeypatch):
        """The caller shrinks the image so that the crop comes out at `MAX_IMAGE_SIDE_PX`: the
        piece that is turned, and its turned frame, are then at most a bit more than that."""
        turned = []
        original = Image.Image.rotate

        def recording(self, *args, **kwargs):
            result = original(self, *args, **kwargs)
            turned.append(result.size)
            return result

        monkeypatch.setattr(Image.Image, 'rotate', recording)
        picture = Image.new('RGB', (2048, 1536), (10, 120, 200))

        documents._apply_image_edit(picture, (0, 45.0, (0.0, 0.0, 1.0, 1.0)))
        documents._apply_image_edit(picture, (0, 45.0, (0.2, 0.2, 0.6, 0.6)))

        assert all(max(size) <= documents.MAX_IMAGE_SIDE_PX * 1.5 for size in turned), turned

    def test_the_work_image_of_a_big_photo_is_bounded(self):
        assert documents.EDIT_MAX_WORK_SIDE_PX == 3 * documents.MAX_IMAGE_SIDE_PX
        small_crop = (0, 10.0, (0.1, 0.1, 0.1, 0.1))
        assert documents._work_side(small_crop) == documents.EDIT_MAX_WORK_SIDE_PX
        assert documents._work_side(None) == documents.MAX_IMAGE_SIDE_PX

    def test_a_big_image_tilted_through_prepare_input_comes_out_cut_at_full_detail(self):
        big = Image.new('RGB', (3000, 2000), (0, 0, 0))
        out = io.BytesIO()
        big.save(out, format='PNG')

        prepared = documents.prepare_input(
            out.getvalue(), documents.PNG, image_edit=edit(fine=30, crop=(0.3, 0.3, 0.2, 0.2))
        )

        image = decode(prepared.images[0])
        assert max(image.size) <= documents.MAX_IMAGE_SIDE_PX
        assert near(image.getpixel((image.width // 2, image.height // 2)), (0, 0, 0), 10)


class TestWhatIsAndIsNotEdited:
    def test_a_webp_and_a_jpeg_are_edited_too(self):
        for fmt, content_type in (('WEBP', documents.WEBP), ('JPEG', documents.JPEG)):
            image = prepared_image(quadrants((200, 100), fmt), content_type, quarter=1)

            assert image.size == (100, 200)

    def test_a_heic_is_edited_but_its_stored_preview_is_not(self):
        prepared = documents.prepare_input(
            quadrants((200, 100), 'HEIF'), documents.HEIC, image_edit=edit(quarter=1)
        )

        assert decode(prepared.images[0]).size == (100, 200)
        # The preview is the plain conversion, never the edited image: an edited HEIC (auto-crop
        # crops one before its preview is stored, issue #388) gets it from the same decode.
        assert prepared.preview_jpeg is not None
        preview = decode(prepared.preview_jpeg)
        assert preview.size == (200, 100)
        plain = documents.prepare_input(quadrants((200, 100), 'HEIF'), documents.HEIC)
        assert plain.preview_jpeg is not None
        assert mean_difference(preview, decode(plain.preview_jpeg)) < 3

    def test_a_big_edited_heic_gives_a_preview_of_the_usual_size(self, monkeypatch):
        monkeypatch.setattr(documents, 'MAX_IMAGE_SIDE_PX', 64)
        prepared = documents.prepare_input(
            quadrants((400, 200), 'HEIF'), documents.HEIC, image_edit=edit(crop=[0, 0, 0.5, 0.5])
        )

        assert prepared.preview_jpeg is not None
        assert decode(prepared.preview_jpeg).size == (64, 32)

    def test_a_heic_without_an_edit_gives_the_image_as_its_preview(self):
        prepared = documents.prepare_input(quadrants((200, 100), 'HEIF'), documents.HEIC)

        assert prepared.preview_jpeg == prepared.images[0]

    def test_the_edit_of_a_pdf_is_ignored(self):
        from . import samples

        plain = documents.prepare_input(samples.text_pdf_bytes(), documents.PDF)
        edited = documents.prepare_input(
            samples.text_pdf_bytes(), documents.PDF, image_edit=edit(quarter=1)
        )

        assert edited.text == plain.text

    @pytest.mark.parametrize(
        'broken',
        [
            {'quarter': 'x', 'fine': 0, 'crop': [0, 0, 1, 1]},
            {'quarter': 1, 'fine': 90, 'crop': [0, 0, 1, 1]},
            {'quarter': 1, 'fine': 0, 'crop': [0, 0, 2, 1]},
            {'quarter': 1, 'fine': 0, 'crop': [0, 0, 0, 1]},
            {'quarter': 1, 'fine': float('nan'), 'crop': [0, 0, 1, 1]},
            {'quarter': 1, 'fine': 0},
            {'quarter': 1, 'fine': 0, 'crop': 'all'},
            {'quarter': float('inf'), 'fine': 0, 'crop': [0, 0, 1, 1]},
        ],
    )
    def test_an_edit_the_child_cannot_trust_is_ignored(self, broken):
        prepared = documents.prepare_input(quadrants(), documents.PNG, image_edit=broken)

        assert decode(prepared.images[0]).size == (200, 100)


class TestChildProtocol:
    def request(self, **extra) -> bytes:
        header = {'content_type': documents.PNG, 'max_pdf_pages': 5, 'memory_mb': 1000}
        header |= {'cpu_seconds': 10} | extra
        return json.dumps(header).encode() + b'\n' + quadrants()

    def test_the_request_may_carry_an_edit(self):
        reply = documents._handle_request(self.request(image_edit=edit(quarter=1)))

        import base64

        assert decode(base64.b64decode(reply['ok']['images'][0])).size == (100, 200)

    def test_without_one_it_is_the_plain_image(self):
        reply = documents._handle_request(self.request())

        import base64

        assert decode(base64.b64decode(reply['ok']['images'][0])).size == (200, 100)


class TestRealChild:
    def test_the_edit_reaches_the_sandboxed_child(self, settings):
        settings.RECEIPTS_DOCUMENT_SANDBOX = True

        prepared = documents.prepare_input(
            quadrants(), documents.PNG, image_edit=edit(quarter=1, crop=(0, 0, 1, 0.5))
        )

        image = decode(prepared.images[0])
        assert image.size == (100, 100)
        assert near(image.getpixel((25, 50)), BLUE) and near(image.getpixel((75, 50)), RED)

    def test_no_edit_leaves_the_request_unchanged(self, settings):
        settings.RECEIPTS_DOCUMENT_SANDBOX = True

        prepared = documents.prepare_input(quadrants(), documents.PNG)

        assert decode(prepared.images[0]).size == (200, 100)


class TestTheLocateImage:
    """`prepare_input(..., locate=True)` (auto-crop, issue #388): the picture the AI is shown to
    find the receipt in: oriented, flattened, never edited, at most `LOCATE_MAX_SIDE_PX`."""

    def test_a_big_image_is_shrunk_to_the_locate_size(self):
        prepared = documents.prepare_input(quadrants((3200, 1600)), documents.PNG, locate=True)

        [jpeg] = prepared.images
        assert decode(jpeg).size == (1600, 800)
        assert prepared.preview_jpeg is None and prepared.text == ''

    def test_a_small_image_is_not_enlarged(self):
        prepared = documents.prepare_input(quadrants(), documents.PNG, locate=True)

        assert decode(prepared.images[0]).size == (200, 100)

    def test_an_edit_is_never_applied_to_it(self):
        prepared = documents.prepare_input(
            quadrants(),
            documents.PNG,
            image_edit=edit(quarter=1, crop=(0, 0, 0.5, 0.5)),
            locate=True,
        )

        image = decode(prepared.images[0])
        assert image.size == (200, 100)
        assert all(near(p, c) for p, c in zip(corners(image), (RED, GREEN, BLUE, YELLOW)))

    def test_the_exif_orientation_is_applied(self):
        image = Image.new('RGB', (200, 100), WHITE)
        exif = Image.Exif()
        exif[0x0112] = 6  # turn 90 degrees clockwise to view
        out = io.BytesIO()
        image.save(out, format='JPEG', exif=exif)

        prepared = documents.prepare_input(out.getvalue(), documents.JPEG, locate=True)

        assert decode(prepared.images[0]).size == (100, 200)

    def test_a_transparent_image_is_flattened_onto_white(self):
        out = io.BytesIO()
        Image.new('RGBA', (60, 40), (0, 0, 0, 0)).save(out, format='PNG')

        prepared = documents.prepare_input(out.getvalue(), documents.PNG, locate=True)

        assert near(decode(prepared.images[0]).getpixel((5, 5)), WHITE)

    def test_a_heic_gives_no_preview_here(self):
        from . import samples

        prepared = documents.prepare_input(samples.heic_bytes(), documents.HEIC, locate=True)

        assert prepared.preview_jpeg is None and len(prepared.images) == 1

    def test_the_request_may_ask_for_it(self):
        import base64

        header = {'content_type': documents.PNG, 'max_pdf_pages': 5, 'memory_mb': 1000}
        header |= {'cpu_seconds': 10, 'locate': True}
        payload = json.dumps(header).encode() + b'\n' + quadrants((3200, 1600))

        reply = documents._handle_request(payload)

        assert decode(base64.b64decode(reply['ok']['images'][0])).size == (1600, 800)

    def test_the_sandboxed_child_does_it_too(self, settings):
        settings.RECEIPTS_DOCUMENT_SANDBOX = True

        prepared = documents.prepare_input(quadrants((3200, 1600)), documents.PNG, locate=True)

        assert decode(prepared.images[0]).size == (1600, 800)

    def test_a_pdf_is_unaffected_by_the_flag(self):
        from . import samples

        prepared = documents.prepare_input(samples.text_pdf_bytes(), documents.PDF, locate=True)

        assert prepared.text
