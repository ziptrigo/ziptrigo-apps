"""The automatic edit (issue #388): `image_edit.edit_from_outline` turns the four corners the AI
found into `{quarter, fine, crop, auto}`, the flag is kept only while the values are the automatic
ones, and an automatic edit is not "the person looked at it" (`is_user_edit`).

The pictures are a coloured receipt drawn at a known place and angle on a different background, so
what the edit keeps is read off the pixels after `documents` applies it, the code the pipeline
runs: the receipt must come out upright, whole, and with little background around it."""

import io
import math
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from PIL import Image, ImageDraw

from ..services import documents, image_edit

pytestmark = [pytest.mark.unit]

BACKGROUND = (200, 30, 30)
PAPER = (30, 30, 200)
HEADER = (30, 200, 30)  # the top tenth of the receipt: tells upright from upside down
SIZE = (800, 600)


def outline_of(corners, orientation=0):
    return SimpleNamespace(
        corners=[SimpleNamespace(x=x, y=y) for x, y in corners], orientation=orientation
    )


def photographed(
    *, width=300, height=400, degrees=0.0, centre=(400, 300), size=SIZE, header=True
) -> tuple[bytes, list[tuple[float, float]], int]:
    """A receipt of `width` x `height` pixels (a green header band over blue paper) turned
    `degrees` clockwise about `centre` on a red background. Returns the PNG, the receipt's corners
    as fractions of the image in reading order (its top-left, top-right, bottom-right,
    bottom-left) and the number of paper pixels drawn."""
    radians = math.radians(degrees)
    cos, sin = math.cos(radians), math.sin(radians)

    def place(dx: float, dy: float) -> tuple[float, float]:
        return centre[0] + dx * cos - dy * sin, centre[1] + dx * sin + dy * cos

    half_w, half_h = width / 2, height / 2
    corners = [
        place(-half_w, -half_h),
        place(half_w, -half_h),
        place(half_w, half_h),
        place(-half_w, half_h),
    ]
    image = Image.new('RGB', size, BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.polygon(corners, fill=PAPER)
    if header:
        band = height / 10
        draw.polygon(
            [
                place(-half_w, -half_h),
                place(half_w, -half_h),
                place(half_w, -half_h + band),
                place(-half_w, -half_h + band),
            ],
            fill=HEADER,
        )
    out = io.BytesIO()
    image.save(out, format='PNG')
    paper_pixels = sum(1 for p in image.getdata() if p in (PAPER, HEADER))
    fractions = [(x / size[0], y / size[1]) for x, y in corners]
    return out.getvalue(), fractions, paper_pixels


def apply(data: bytes, edit: dict) -> Image.Image:
    jpeg = documents.prepare_input(data, documents.PNG, image_edit=edit).images[0]
    return Image.open(io.BytesIO(jpeg)).convert('RGB')


def is_(pixel, colour, tolerance=70) -> bool:
    return all(abs(a - b) <= tolerance for a, b in zip(pixel, colour))


def counts(image: Image.Image) -> tuple[int, int]:
    """How many pixels are paper (blue or green) and how many background (red)."""
    paper = background = 0
    for pixel in image.getdata():
        if is_(pixel, BACKGROUND):
            background += 1
        elif is_(pixel, PAPER) or is_(pixel, HEADER):
            paper += 1
    return paper, background


def crop_for(degrees, *, width=300, height=400, centre=(400, 300), size=SIZE, orientation=None):
    """The automatic edit for a receipt turned `degrees` clockwise, with its photo and paper size."""
    data, corners, paper = photographed(
        width=width, height=height, degrees=degrees, centre=centre, size=size
    )
    if orientation is None:
        orientation = (round(degrees / 90) * 90) % 360
    edit = image_edit.edit_from_outline(*size, outline_of(corners, orientation))
    return data, edit, paper


def assert_whole_and_tight(data, edit, paper, *, lost=0.015, extra=0.12):
    """The cut image holds at least `1 - lost` of the paper and at most `extra` of it again as
    background, and its top is the header (the receipt is upright)."""
    image = apply(data, edit)
    kept, background = counts(image)
    assert kept >= paper * (1 - lost), (kept, paper)
    assert background <= paper * extra, (background, paper)
    # Upright: the green header band is along the top edge, the paper below it.
    middle = image.width // 2
    top = next(y for y in range(image.height) if not is_(image.getpixel((middle, y)), BACKGROUND))
    assert is_(image.getpixel((middle, top + 3)), HEADER)
    assert is_(image.getpixel((middle, image.height - 1 - max(8, image.height // 20))), PAPER)


class TestAnOutlineBecomesAnEdit:
    def test_an_upright_receipt_is_only_cropped(self):
        data, edit, paper = crop_for(0)

        assert edit is not None
        assert (edit['quarter'], edit['fine'], edit['auto']) == (0, 0, True)
        x, y, w, h = edit['crop']
        # 300 x 400 in 800 x 600, plus 1% of the photo's longer side (8 px) on each side.
        assert x == pytest.approx(242 / 800, abs=2e-3) and w == pytest.approx(316 / 800, abs=3e-3)
        assert y == pytest.approx(92 / 600, abs=2e-3) and h == pytest.approx(416 / 600, abs=3e-3)
        assert_whole_and_tight(data, edit, paper, extra=0.1)

    @pytest.mark.parametrize('degrees', [5, -5, 30, -30, 12.5, -44])
    def test_a_tilted_receipt_is_straightened_and_cropped(self, degrees):
        data, edit, paper = crop_for(degrees)

        assert edit is not None
        assert edit['quarter'] == 0 and edit['fine'] == -degrees
        assert_whole_and_tight(data, edit, paper)

    @pytest.mark.parametrize('degrees', [180, 175, 185, 150])
    def test_an_upside_down_receipt_is_turned_over(self, degrees):
        data, edit, paper = crop_for(degrees)

        assert edit is not None
        assert edit['quarter'] == 2 and edit['fine'] == pytest.approx(180 - degrees)
        assert_whole_and_tight(data, edit, paper)

    @pytest.mark.parametrize(('degrees', 'quarter'), [(90, 3), (270, 1), (80, 3), (100, 3)])
    def test_a_sideways_receipt_is_turned_upright(self, degrees, quarter):
        data, edit, paper = crop_for(degrees)

        assert edit is not None and edit['quarter'] == quarter
        assert_whole_and_tight(data, edit, paper)

    def test_the_turn_is_split_into_whole_quarters_and_the_rest(self):
        # A receipt turned 50 degrees clockwise needs 50 degrees back: `fine` can't hold that, so
        # it is a quarter turn to the left (3) and 40 degrees the other way.
        _, edit, _ = crop_for(50)

        assert edit is not None and (edit['quarter'], edit['fine']) == (3, 40)

    def test_the_straightening_is_in_steps_of_half_a_degree(self):
        _, edit, _ = crop_for(3.3)

        assert edit is not None and edit['fine'] == -3.5

    def test_a_receipt_that_runs_past_the_photos_edge_is_cut_there(self):
        # The receipt's left third is off the photo: its corners sit on the edge (x = 0).
        corners = [(0.0, 0.1), (0.5, 0.1), (0.5, 0.9), (0.0, 0.9)]

        edit = image_edit.edit_from_outline(*SIZE, outline_of(corners))

        assert edit is not None
        x, _, w, _ = edit['crop']
        assert x == 0.0 and w == pytest.approx(0.51, abs=0.01)  # the margin, on its free side

    def test_a_long_narrow_receipt_is_kept_whole(self):
        data, edit, paper = crop_for(0, width=60, height=480, size=(300, 600), centre=(150, 300))

        assert edit is not None
        # 1% of a 60 px width is less than a pixel: a column at the edge may come out half cut.
        assert_whole_and_tight(data, edit, paper, lost=0.03, extra=0.2)

    def test_a_long_narrow_tilted_receipt_is_kept_whole(self):
        data, edit, paper = crop_for(8, width=60, height=480, size=(500, 700), centre=(250, 350))

        assert edit is not None
        # The margin is 1% of a 60 px width: a sliver. Nothing but a sliver may be lost.
        assert_whole_and_tight(data, edit, paper, lost=0.03, extra=0.35)

    def test_a_receipt_filling_the_photo_needs_nothing(self):
        corners = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]

        assert image_edit.edit_from_outline(*SIZE, outline_of(corners)) == {}


class TestTheCropErrsOutwards:
    @pytest.mark.parametrize('degrees', [0, 7, -22.5, 90, 180, 33.3])
    def test_the_crop_holds_every_corner_and_at_most_the_margin_more(self, degrees):
        _, corners, _ = photographed(degrees=degrees)
        edit = image_edit.edit_from_outline(
            *SIZE, outline_of(corners, (round(degrees / 90) * 90) % 360)
        )
        assert edit is not None
        total = edit['quarter'] * 90 + edit['fine']
        frame_w, frame_h = documents.frame_size(*SIZE, total)
        framed = [documents.to_frame(x * SIZE[0], y * SIZE[1], *SIZE, total) for x, y in corners]
        x, y, w, h = edit['crop']
        margin = (
            0.01 * max(SIZE) + 1.5
        )  # the margin's floor (1% of the longer side), and the rounding
        slack = 1e-3
        for u, v in framed:
            assert x * frame_w - slack <= u <= (x + w) * frame_w + slack
            assert y * frame_h - slack <= v <= (y + h) * frame_h + slack
        assert x * frame_w >= min(u for u, _ in framed) - margin - 1
        assert (x + w) * frame_w <= max(u for u, _ in framed) + margin + 1
        assert y * frame_h >= min(v for _, v in framed) - margin - 1
        assert (y + h) * frame_h <= max(v for _, v in framed) + margin + 1

    def test_the_margin_is_a_fraction_of_the_receipts_width(self):
        _, corners, _ = photographed()
        narrow = image_edit.edit_from_outline(*SIZE, outline_of(corners), margin=0, floor=0)
        wide = image_edit.edit_from_outline(*SIZE, outline_of(corners), margin=0.1, floor=0)

        assert narrow is not None and wide is not None
        assert wide['crop'][2] * SIZE[0] - narrow['crop'][2] * SIZE[0] == pytest.approx(60, abs=2)

    def test_a_narrow_receipt_gets_a_margin_of_a_hundredth_of_the_photos_longer_side(self):
        # 60 px wide in an 800 x 600 photo: 1% of its width is under a pixel.
        corners = [(0.4, 0.2), (0.475, 0.2), (0.475, 0.8), (0.4, 0.8)]
        plain = image_edit.edit_from_outline(*SIZE, outline_of(corners), floor=0)
        padded = image_edit.edit_from_outline(*SIZE, outline_of(corners))

        assert plain is not None and padded is not None
        gain = padded['crop'][2] * SIZE[0] - plain['crop'][2] * SIZE[0]
        assert gain == pytest.approx(2 * (0.01 * 800 - 0.6), abs=2)  # 8 px on each side

    def test_the_crop_is_kept_inside_the_image(self):
        corners = [(0.0, 0.0), (0.4, 0.0), (0.4, 0.5), (0.0, 0.5)]
        edit = image_edit.edit_from_outline(*SIZE, outline_of(corners), margin=0.5)

        assert edit is not None
        x, y, w, h = edit['crop']
        assert x == 0 and y == 0 and x + w <= 1 + 1e-9 and y + h <= 1 + 1e-9

    def test_the_crop_is_never_below_the_minimum(self):
        corners = [(0.5, 0.5), (0.505, 0.5), (0.505, 0.9), (0.5, 0.9)]
        edit = image_edit.edit_from_outline(*SIZE, outline_of(corners), margin=0, floor=0)

        assert edit is not None
        x, _, w, _ = edit['crop']
        assert w == pytest.approx(image_edit.MIN_CROP, abs=1e-3)
        assert x <= 0.5 and x + w >= 0.505  # still over the paper

    def test_the_result_is_a_valid_edit_marked_automatic(self):
        _, corners, _ = photographed(degrees=12)
        edit = image_edit.edit_from_outline(*SIZE, outline_of(corners))

        assert edit is not None
        assert image_edit.clean_edit(edit) == edit
        assert edit['auto'] is True


class TestAnUnusableOutline:
    def test_a_top_edge_with_no_length_is_nothing(self):
        corners = [(0.5, 0.1), (0.5, 0.1), (0.8, 0.9), (0.2, 0.9)]

        assert image_edit.edit_from_outline(*SIZE, outline_of(corners)) is None

    def test_an_orientation_that_disagrees_with_the_top_edge_is_discarded(self):
        _, corners, _ = photographed(degrees=0)

        assert image_edit.edit_from_outline(*SIZE, outline_of(corners, 90)) is None
        assert image_edit.edit_from_outline(*SIZE, outline_of(corners, 180)) is None
        assert image_edit.edit_from_outline(*SIZE, outline_of(corners, 0)) is not None

    def test_an_orientation_within_45_degrees_of_the_edge_is_believed(self):
        _, corners, _ = photographed(degrees=40)  # 40 clockwise: nearer 0 than 90

        assert image_edit.edit_from_outline(*SIZE, outline_of(corners, 0)) is not None

    def test_a_sideways_orientation_and_an_upright_outline_disagree(self):
        _, corners, _ = photographed(degrees=270)

        assert image_edit.edit_from_outline(*SIZE, outline_of(corners, 270)) is not None
        assert image_edit.edit_from_outline(*SIZE, outline_of(corners, 0)) is None


class TestTheFrameHelpersMatchWhatIsApplied:
    """`edit_from_outline` and `documents._apply_image_edit` share `frame_size` and `to_frame`,
    and both agree with Pillow's own idea of turning an image."""

    @pytest.mark.parametrize('degrees', [0, 3, -17.5, 45, -45, 90, 135, 180, 270, 300])
    def test_the_frame_is_what_pillow_grows_the_canvas_to(self, degrees):
        image = Image.new('RGB', (300, 120), (255, 255, 255))

        turned = image.rotate(-degrees, expand=True, resample=Image.Resampling.BICUBIC)
        frame = documents.frame_size(300, 120, degrees)

        assert abs(turned.width - frame[0]) <= 2 and abs(turned.height - frame[1]) <= 2

    @pytest.mark.parametrize('degrees', [0, 12.5, -30, 90, 180, 200, -45])
    def test_a_point_lands_where_the_turned_image_has_it(self, degrees):
        size = (300, 120)
        point = (250, 30)
        image = Image.new('RGB', size, (255, 255, 255))
        ImageDraw.Draw(image).ellipse(
            (point[0] - 4, point[1] - 4, point[0] + 4, point[1] + 4), fill=(0, 0, 0)
        )

        turned = image.rotate(
            -degrees, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255)
        )
        dark = [
            (x, y)
            for y in range(turned.height)
            for x in range(turned.width)
            if is_(turned.getpixel((x, y)), (0, 0, 0), tolerance=100)
        ]
        centre = (sum(x for x, _ in dark) / len(dark), sum(y for _, y in dark) / len(dark))
        expected = documents.to_frame(*point, *size, degrees)

        assert centre[0] == pytest.approx(expected[0], abs=2) and centre[1] == pytest.approx(
            expected[1], abs=2
        )

    def test_the_crop_of_a_straight_receipt_is_where_the_paper_is(self):
        # The mapping and the applying agree: cutting what `edit_from_outline` says gives an
        # image whose edges are the paper's, whatever the turn.
        data, edit, paper = crop_for(20, width=200, height=300)

        assert edit is not None
        image = apply(data, edit)
        kept, background = counts(image)
        assert kept >= paper * 0.985 and background <= paper * 0.16


class TestTheAutoFlag:
    EDIT = {'quarter': 0, 'fine': 2.5, 'crop': [0.1, 0.1, 0.5, 0.5]}

    def test_it_is_kept_only_as_a_boolean_true(self):
        assert image_edit.clean_edit({**self.EDIT, 'auto': True})['auto'] is True
        for value in (False, None, 1, 'true', 'yes', 0):
            assert 'auto' not in image_edit.clean_edit({**self.EDIT, 'auto': value})

    def test_an_edit_that_changes_nothing_is_no_edit_whatever_its_flag(self):
        assert image_edit.clean_edit({'auto': True}) == {}

    def test_who_made_the_edit(self):
        auto = {**self.EDIT, 'auto': True}

        assert image_edit.is_auto(auto) and not image_edit.is_user_edit(auto)
        assert image_edit.is_user_edit(self.EDIT) and not image_edit.is_auto(self.EDIT)
        assert not image_edit.is_user_edit({}) and not image_edit.is_auto({})
        assert not image_edit.is_user_edit('nonsense')

    def test_the_flag_follows_stored_reads(self):
        assert image_edit.stored({**self.EDIT, 'auto': True})['auto'] is True
        assert 'auto' not in image_edit.stored(self.EDIT)

    def test_an_automatic_edit_counts_as_an_edit_for_the_note_and_the_page(self):
        assert image_edit.is_edited({**self.EDIT, 'auto': True})


class TestSavingKeepsTheFlagOnlyWhenAsked:
    EDIT = {'quarter': 0, 'fine': 2.5, 'crop': [0.1, 0.1, 0.5, 0.5]}

    def test_a_save_of_the_suggestion_as_it_was_stays_automatic(self, make_receipt):
        receipt = make_receipt()

        stored = image_edit.save_edit(receipt, 1, self.EDIT, auto=True)

        receipt.refresh_from_db()
        assert stored['auto'] is True and receipt.image_edit['auto'] is True

    def test_a_save_that_does_not_say_so_is_the_persons_own(self, make_receipt):
        receipt = make_receipt(image_edit={**self.EDIT, 'auto': True})

        stored = image_edit.save_edit(receipt, 1, {**self.EDIT, 'fine': 3})

        receipt.refresh_from_db()
        assert 'auto' not in stored and 'auto' not in receipt.image_edit

    def test_saving_the_same_values_without_the_flag_makes_them_the_persons(self, make_receipt):
        receipt = make_receipt(image_edit={**self.EDIT, 'auto': True})

        image_edit.save_edit(receipt, 1, self.EDIT)

        receipt.refresh_from_db()
        assert receipt.image_edit == self.EDIT

    def test_nothing_to_save_with_the_flag_is_still_no_edit(self, make_receipt):
        receipt = make_receipt(image_edit={**self.EDIT, 'auto': True})

        assert image_edit.save_edit(receipt, 1, {}, auto=True) == {}

    def test_a_bad_value_is_refused_as_ever(self, make_receipt):
        with pytest.raises(ValidationError):
            image_edit.save_edit(make_receipt(), 1, {'fine': 99}, auto=True)
