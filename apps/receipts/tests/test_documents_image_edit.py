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
        assert prepared.preview_jpeg is not None
        assert decode(prepared.preview_jpeg).size == (200, 100)  # the plain conversion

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
