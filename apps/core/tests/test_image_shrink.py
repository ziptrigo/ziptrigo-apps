"""The image engine (issue #403): `apps.core.services.image_shrink`, pure Pillow, with the images
made here (no fixture files): a big JPEG, an RGBA PNG, an EXIF-rotated photo, a HEIC, a header of
60 megapixels, animated files and damaged ones."""

import ast
import io
import pathlib

import pytest
from PIL import Image, ImageCms

from apps.core.services import image_shrink
from apps.core.services.image_shrink import KEPT, REFUSED, SHRUNK, shrink_image
from apps.core.services.sniff import sniff_image_type

pytestmark = pytest.mark.unit


def noise(width: int, height: int, *, mode: str = 'RGB') -> Image.Image:
    """An image that compresses badly, so a big one is a big file."""
    grey = Image.effect_noise((width, height), 90)
    return Image.merge('RGB', (grey, grey.transpose(Image.Transpose.ROTATE_180), grey)).convert(
        mode
    )


def encode(image: Image.Image, fmt: str, **options) -> bytes:
    out = io.BytesIO()
    image.save(out, fmt, **options)
    return out.getvalue()


@pytest.fixture(scope='module')
def big_jpeg() -> bytes:
    return encode(noise(3000, 2000), 'JPEG', quality=95)


def result_image(outcome) -> Image.Image:
    assert outcome.state == SHRUNK
    image = Image.open(io.BytesIO(outcome.data))
    image.load()
    return image


class TestSniffing:
    def test_the_type_comes_from_the_bytes(self, big_jpeg):
        assert sniff_image_type(big_jpeg[:64]) == 'image/jpeg'
        assert sniff_image_type(encode(noise(8, 8), 'PNG')[:64]) == 'image/png'
        assert sniff_image_type(encode(noise(8, 8), 'WEBP')[:64]) == 'image/webp'
        assert sniff_image_type(encode(noise(8, 8), 'GIF')[:64]) == 'image/gif'
        assert sniff_image_type(b'%PDF-1.7 ...') is None
        assert sniff_image_type(b'<svg xmlns="http://www.w3.org/2000/svg"/>') is None
        assert sniff_image_type(b'') is None

    def test_a_heic_by_its_brands_and_an_avif_is_not_one(self):
        heic = b'\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic' + b'\x00' * 40
        avif = b'\x00\x00\x00\x18ftypavif\x00\x00\x00\x00mif1avif' + b'\x00' * 40
        assert sniff_image_type(heic) == 'image/heic'
        assert sniff_image_type(avif) is None


class TestShrinking:
    def test_a_big_photo_becomes_a_smaller_webp_of_at_most_2000_px(self, big_jpeg):
        outcome = shrink_image(big_jpeg)

        assert outcome.state == SHRUNK
        assert outcome.content_type == 'image/webp'
        assert sniff_image_type(outcome.data[:64]) == 'image/webp'
        assert (outcome.width, outcome.height) == (2000, 1333)
        assert outcome.from_bytes == len(big_jpeg)
        assert outcome.to_bytes == len(outcome.data) <= len(big_jpeg) * 0.9
        assert result_image(outcome).size == (2000, 1333)

    def test_the_orientation_is_applied(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # rotate 90 degrees clockwise to display
        photo = encode(noise(3000, 1500), 'JPEG', quality=95, exif=exif)

        outcome = shrink_image(photo)

        assert (outcome.width, outcome.height) == (1000, 2000)

    def test_camera_and_location_data_are_not_copied(self, big_jpeg):
        exif = Image.Exif()
        exif[0x010F] = 'Acme Camera Co'
        exif.get_ifd(0x8825)[2] = (40.0, 0.0, 0.0)  # GPS latitude
        photo = encode(noise(3000, 2000), 'JPEG', quality=95, exif=exif)
        assert b'Acme Camera Co' in photo

        outcome = shrink_image(photo)

        assert b'Acme Camera Co' not in outcome.data
        assert not result_image(outcome).getexif()

    def test_an_rgb_colour_profile_is_kept(self):
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()
        photo = encode(noise(2600, 1800), 'JPEG', quality=95, icc_profile=profile)

        outcome = shrink_image(photo)

        assert result_image(outcome).info.get('icc_profile')

    def test_a_png_with_transparency_keeps_it(self):
        image = noise(2400, 1800, mode='RGBA')
        image.putalpha(Image.linear_gradient('L').resize((2400, 1800)))
        outcome = shrink_image(encode(image, 'PNG'))

        shrunk = result_image(outcome)
        assert shrunk.mode == 'RGBA'
        assert shrunk.getchannel('A').getextrema()[0] < 20  # ty: ignore[unsupported-operator]

    def test_a_palette_png_with_a_transparent_colour_keeps_it(self):
        image = noise(2400, 1800).quantize(64)
        outcome = shrink_image(encode(image, 'PNG', transparency=0))

        assert result_image(outcome).mode == 'RGBA'

    def test_a_cmyk_jpeg_is_left_alone_rather_than_given_shifted_colours(self):
        photo = encode(noise(2400, 1800).convert('CMYK'), 'JPEG', quality=95)

        outcome = shrink_image(photo)

        assert outcome.state == REFUSED
        assert outcome.reason == image_shrink.UNSUPPORTED_MODE

    @pytest.mark.parametrize('mode', ['L', 'LA'])
    def test_grey_images_become_colour_webps(self, mode):
        image = noise(2400, 1800).convert(mode)
        outcome = shrink_image(encode(image, 'PNG'))

        assert result_image(outcome).mode in ('RGB', 'RGBA')

    def test_a_bilevel_image_is_resized_smoothly_not_by_nearest_neighbour(self):
        image = noise(3000, 2400).convert('1')  # dithered, 1 bit
        outcome = shrink_image(encode(image, 'PNG'))

        # A 1-bit image can't be resized by a smooth filter: it is expanded first, so the
        # result is a grey-scale-looking RGB image, not a 2-colour one.
        if outcome.state == SHRUNK:
            assert len(set(result_image(outcome).convert('L').getdata())) > 2  # ty: ignore[invalid-argument-type]
        else:
            assert outcome.state == KEPT

    def test_a_big_oriented_png_is_turned_without_another_copy(self, monkeypatch):
        """The turn is done in place (a copy of a 40 MP image is 160 MB)."""
        exif = Image.Exif()
        exif[0x0112] = 6
        seen = {}
        real = image_shrink.ImageOps.exif_transpose

        def spy(image, *, in_place=False):
            seen['in_place'] = in_place
            return real(image, in_place=in_place)

        monkeypatch.setattr(image_shrink.ImageOps, 'exif_transpose', spy)

        outcome = shrink_image(encode(noise(2600, 1500), 'PNG', exif=exif))

        assert seen == {'in_place': True}
        assert (outcome.width, outcome.height) == (1154, 2000)

    def test_an_image_over_one_mib_but_within_2000_px_is_re_encoded_at_its_size(self):
        png = encode(noise(1800, 1800), 'PNG')
        assert len(png) > image_shrink.MIN_BYTES_TO_TRY

        outcome = shrink_image(png)

        assert outcome.state == SHRUNK
        assert (outcome.width, outcome.height) == (1800, 1800)

    def test_an_image_is_never_enlarged(self):
        outcome = shrink_image(encode(noise(1500, 900), 'PNG'))

        assert outcome.state == SHRUNK
        assert (outcome.width, outcome.height) == (1500, 900)

    def test_a_webp_source_is_shrunk_too(self):
        outcome = shrink_image(encode(noise(3000, 2000), 'WEBP', quality=100, lossless=True))

        assert outcome.state == SHRUNK
        assert max(outcome.width, outcome.height) == 2000

    def test_a_heic_becomes_a_webp(self):
        import pillow_heif

        pillow_heif.register_heif_opener()
        try:
            heic = encode(noise(2600, 1700), 'HEIF', quality=95)
        except Exception as exc:  # no HEIF encoder in this build
            pytest.skip(f'pillow-heif cannot encode here: {exc}')
        assert sniff_image_type(heic[:64]) == 'image/heic'

        outcome = shrink_image(heic)

        assert outcome.state == SHRUNK
        assert outcome.content_type == 'image/webp'
        assert max(outcome.width, outcome.height) == 2000


class TestLeavingItAlone:
    def test_a_small_image_is_kept_without_decoding_it(self, monkeypatch):
        small = encode(noise(500, 400), 'JPEG', quality=90)
        assert len(small) < image_shrink.MIN_BYTES_TO_TRY

        def boom(*args, **kwargs):
            raise AssertionError('the image was decoded')

        monkeypatch.setattr(image_shrink.ImageOps, 'exif_transpose', boom)
        monkeypatch.setattr(Image.Image, 'load', boom)

        outcome = shrink_image(small)

        assert outcome.state == KEPT
        assert outcome.to_bytes == outcome.from_bytes == len(small)

    def test_a_result_that_is_not_enough_smaller_is_not_used(self, big_jpeg, monkeypatch):
        monkeypatch.setattr(image_shrink, 'MIN_GAIN', 0.999)

        outcome = shrink_image(big_jpeg)

        assert outcome.state == KEPT
        assert outcome.data == b''
        assert outcome.to_bytes == len(big_jpeg)

    def test_worth_it_is_a_tenth_smaller(self):
        assert image_shrink.worth_it(1000, 900)
        assert not image_shrink.worth_it(1000, 901)
        assert not image_shrink.worth_it(0, 0)


class TestRefusing:
    def test_something_that_is_not_an_image(self):
        outcome = shrink_image(b'%PDF-1.7 not an image')

        assert outcome.state == REFUSED
        assert outcome.reason == image_shrink.UNSUPPORTED

    def test_the_claimed_type_is_not_a_thing_the_engine_can_be_told(self):
        """There is no type argument: a PNG renamed `.jpg` is read as the PNG it is."""
        assert shrink_image(encode(noise(2400, 1800), 'PNG')).state == SHRUNK

    def test_over_50_megapixels_is_refused_from_the_header(self, monkeypatch):
        flat = encode(Image.new('1', (8000, 7500)), 'PNG')  # 60 MP, a few KB
        assert 8000 * 7500 > image_shrink.MAX_PIXELS

        def boom(*args, **kwargs):
            raise AssertionError('the image was decoded')

        monkeypatch.setattr(Image.Image, 'load', boom)
        monkeypatch.setattr(image_shrink.ImageOps, 'exif_transpose', boom)

        outcome = shrink_image(flat)

        assert outcome.state == REFUSED
        assert outcome.reason == image_shrink.TOO_MANY_PIXELS

    def test_pillows_global_pixel_limit_is_left_alone(self, big_jpeg):
        before = Image.MAX_IMAGE_PIXELS

        shrink_image(big_jpeg)
        shrink_image(encode(Image.new('1', (8000, 7500)), 'PNG'))

        assert Image.MAX_IMAGE_PIXELS == before

    def test_an_animated_gif(self):
        frames = [noise(300, 200), noise(300, 200)]
        gif = encode(frames[0], 'GIF', save_all=True, append_images=frames[1:], duration=100)

        outcome = shrink_image(gif)

        assert outcome.state == REFUSED
        assert outcome.reason == image_shrink.ANIMATED

    def test_a_still_gif_is_not_one_the_engine_takes(self):
        outcome = shrink_image(encode(noise(300, 200), 'GIF'))

        assert outcome.state == REFUSED
        assert outcome.reason == image_shrink.UNSUPPORTED

    def test_an_animated_webp(self):
        frames = [noise(2200, 300), noise(2200, 300)]
        webp = encode(frames[0], 'WEBP', save_all=True, append_images=frames[1:], duration=100)

        assert shrink_image(webp).reason == image_shrink.ANIMATED

    def test_an_animated_png(self):
        frames = [noise(300, 200), noise(300, 200)]
        apng = encode(frames[0], 'PNG', save_all=True, append_images=frames[1:], duration=100)

        outcome = shrink_image(apng)

        assert outcome.state == REFUSED
        assert outcome.reason == image_shrink.ANIMATED

    def test_a_truncated_photo_is_unreadable_not_an_error(self, big_jpeg):
        outcome = shrink_image(big_jpeg[:4000])

        assert outcome.state == REFUSED
        assert outcome.reason == image_shrink.UNREADABLE

    def test_a_16_bit_image_is_left_alone_with_a_reason_that_says_so(self):
        outcome = shrink_image(encode(Image.new('I;16', (2500, 100)), 'PNG'))

        assert outcome.state == REFUSED
        assert outcome.reason == image_shrink.UNSUPPORTED_MODE

    def test_a_png_or_webp_has_a_lower_pixel_limit_than_a_jpeg(self, monkeypatch):
        assert image_shrink.MAX_PIXELS_FULL_DECODE < image_shrink.MAX_PIXELS
        flat = encode(Image.new('1', (7000, 6500)), 'PNG')  # 45.5 MP: over the PNG limit only
        assert 7000 * 6500 > image_shrink.MAX_PIXELS_FULL_DECODE

        def boom(*args, **kwargs):
            raise AssertionError('the image was decoded')

        monkeypatch.setattr(Image.Image, 'load', boom)

        outcome = shrink_image(flat)

        assert outcome.reason == image_shrink.TOO_MANY_PIXELS


class TestTheModule:
    def test_it_imports_no_django_and_no_app(self):
        tree = ast.parse(pathlib.Path(image_shrink.__file__).read_text())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add(('.' * node.level) + (node.module or ''))
        assert 'django' not in imported
        assert not {name for name in imported if name.startswith('apps')}
