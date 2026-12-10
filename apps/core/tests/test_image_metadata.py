"""Removing metadata from images without re-encoding them (issue #407)."""

import io
import random
import struct
import time
import zlib

import pytest
from PIL import Image

from apps.core.services import image_metadata
from apps.core.services.image_metadata import UnstrippableImageError, strip_metadata
from apps.core.services.image_size import image_size

from .metadata_images import (
    ICC,
    TEXT,
    XMP,
    exif,
    frames,
    gps_of,
    heic_with_gps,
    jpeg_with_gps,
    leaks,
    picture,
    png_text,
    png_with_gps,
    save,
    webp_with_gps,
)

pytestmark = pytest.mark.unit

JPEG, PNG, WEBP, GIF, HEIC = 'image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/heic'


def _turned(data: bytes) -> Image.Image:
    return picture().rotate(180)


def _with_gps() -> dict[str, tuple[bytes, str]]:
    small = picture()
    return {
        'jpeg': (jpeg_with_gps(), JPEG),
        'jpeg-progressive': (jpeg_with_gps(progressive=True), JPEG),
        'jpeg-cmyk': (save('JPEG', small.convert('CMYK'), exif=exif()), JPEG),
        'jpeg-grey-restarts': (
            save('JPEG', small.convert('L'), exif=exif(), restart_marker_blocks=2),
            JPEG,
        ),
        'png': (png_with_gps(), PNG),
        'png-palette-transparency': (
            save('PNG', small.convert('P'), transparency=0, pnginfo=png_text()),
            PNG,
        ),
        'webp': (webp_with_gps(), WEBP),
        'webp-lossless': (webp_with_gps(lossless=True), WEBP),
        'webp-alpha': (save('WEBP', small.convert('RGBA'), exif=exif()), WEBP),
        'heic': (heic_with_gps(), HEIC),
        'heic-not-turned': (heic_with_gps(None), HEIC),
        'heic-mirrored': (heic_with_gps(2), HEIC),
        'heic-alpha': (save('HEIF', small.convert('RGBA'), exif=exif().tobytes()), HEIC),
        'heic-two-pictures': (
            heic_with_gps(save_all=True, append_images=[small.rotate(180)]),
            HEIC,
        ),
    }


WITH_GPS = _with_gps()


@pytest.mark.parametrize('name', WITH_GPS)
def test_the_metadata_goes_and_the_picture_does_not_change(name):
    data, content_type = WITH_GPS[name]

    clean = strip_metadata(data, content_type)

    assert leaks(data), 'the sample must carry something to remove'
    assert leaks(clean) == []
    assert gps_of(clean) == {}
    assert frames(clean) == frames(data)  # the same pixels, turned the same way
    with Image.open(io.BytesIO(clean)) as image, Image.open(io.BytesIO(data)) as original:
        assert image.info.get('icc_profile') == original.info.get('icc_profile')
    # Cleaning a clean file changes nothing: the very same object comes back.
    assert strip_metadata(clean, content_type) is clean


@pytest.mark.parametrize('content_type, format', [(JPEG, 'JPEG'), (PNG, 'PNG'), (WEBP, 'WEBP')])
@pytest.mark.parametrize('orientation', [2, 3, 4, 5, 6, 7, 8])
def test_the_orientation_is_the_only_exif_left(content_type, format, orientation):
    data = save(format, exif=exif(orientation))

    clean = strip_metadata(data, content_type)

    with Image.open(io.BytesIO(clean)) as image:
        assert dict(image.getexif()) == {0x0112: orientation}


@pytest.mark.parametrize(
    'content_type, format', [(JPEG, 'JPEG'), (PNG, 'PNG'), (WEBP, 'WEBP'), (GIF, 'GIF')]
)
def test_a_file_with_nothing_to_remove_is_left_as_it_is(content_type, format):
    data = save(format)

    assert strip_metadata(data, content_type) is data


def test_the_layout_size_still_follows_the_orientation():
    clean = strip_metadata(jpeg_with_gps(6), JPEG)

    assert image_size(clean) == (64, 96)


class TestAnimation:
    @pytest.mark.parametrize(
        'content_type, format, extra',
        [
            (PNG, 'PNG', {'pnginfo': png_text()}),
            (WEBP, 'WEBP', {'exif': exif(None), 'xmp': XMP}),
            (GIF, 'GIF', {'comment': TEXT.encode()}),
        ],
    )
    def test_every_frame_and_the_loop_count_stay(self, content_type, format, extra):
        first = picture()
        data = save(
            format,
            first,
            save_all=True,
            append_images=[first.rotate(180), first.transpose(Image.Transpose.FLIP_LEFT_RIGHT)],
            loop=3,
            duration=70,
            **extra,
        )

        clean = strip_metadata(data, content_type)

        assert leaks(clean) == []
        assert len(frames(clean)) == 3 and frames(clean) == frames(data)
        with Image.open(io.BytesIO(clean)) as image:
            assert image.info['loop'] == 3
            image.seek(1)
            image.load()
            assert image.info['duration'] == 70


class TestJpeg:
    def test_the_extra_pictures_of_a_multi_picture_file_go(self):
        second = picture().rotate(180)
        data = save('MPO', exif=exif(), save_all=True, append_images=[second])

        clean = strip_metadata(data, JPEG)

        assert len(frames(data)) == 2 and len(frames(clean)) == 1
        assert frames(clean)[0] == frames(data)[0]
        assert b'MPF\x00' not in clean and leaks(clean) == []

    def test_what_follows_the_picture_goes(self):
        data = jpeg_with_gps() + b'\x00\x00\x00\x18ftypmp42 GPSLatitude of a motion photo'

        clean = strip_metadata(data, JPEG)

        assert clean.endswith(b'\xff\xd9') and b'ftypmp42' not in clean

    @pytest.mark.parametrize(
        'marker, payload',
        [
            (0xE1, b'http://ns.adobe.com/xap/1.0/\x00' + TEXT.encode()),
            (0xE1, b'http://ns.adobe.com/xmp/extension/\x00' + TEXT.encode()),
            (0xE2, b'MPF\x00' + TEXT.encode()),
            (0xE4, TEXT.encode()),
            (0xEB, b'JP ' + TEXT.encode()),  # C2PA
            (0xED, b'Photoshop 3.0\x008BIM' + TEXT.encode()),  # IPTC
            (0xEF, TEXT.encode()),
            (0xFE, TEXT.encode()),
            (0xF1, TEXT.encode()),  # a marker nobody knows
        ],
    )
    def test_other_segments_go(self, marker, payload):
        plain = save('JPEG')
        segment = bytes([0xFF, marker]) + struct.pack('>H', len(payload) + 2) + payload

        clean = strip_metadata(plain[:2] + segment + plain[2:], JPEG)

        assert clean == plain

    def test_the_thumbnail_of_the_jfif_header_goes(self):
        plain = save('JPEG')
        thumb = b'JFIF\x00\x01\x02\x00\x00\x01\x00\x01\x02\x01' + b'SecretText'[:6]
        segment = b'\xff\xe0' + struct.pack('>H', len(thumb) + 2) + thumb
        rest = plain[2 + 2 + struct.unpack('>H', plain[4:6])[0] :]  # after Pillow's JFIF

        clean = strip_metadata(b'\xff\xd8' + segment + rest, JPEG)

        assert b'Secret' not in clean and frames(clean) == frames(plain)

    def test_the_adobe_colour_marker_stays(self):
        data = save('JPEG', picture().convert('CMYK'))

        assert b'\xff\xee\x00\x0eAdobe' in strip_metadata(data, JPEG)

    def test_fill_bytes_and_junk_between_segments_are_tolerated(self):
        plain = save('JPEG')
        data = plain[:2] + b'\xff\xff\xff' + plain[2:]
        assert frames(strip_metadata(data, JPEG)) == frames(plain)

    def test_a_picture_without_its_end_marker_is_still_taken(self):
        data = jpeg_with_gps()[:-2]

        assert leaks(strip_metadata(data, JPEG)) == []


class TestPng:
    def test_what_follows_the_picture_goes(self):
        clean = strip_metadata(save('PNG') + b'PK\x03\x04' + TEXT.encode(), PNG)

        assert clean == save('PNG')

    @staticmethod
    def with_chunk(kind: bytes) -> bytes:
        plain = save('PNG')
        body = kind + TEXT.encode()
        chunk = struct.pack('>I', len(body) - 4) + body + struct.pack('>I', zlib.crc32(body))
        return plain[:33] + chunk + plain[33:]  # after the header chunk

    @pytest.mark.parametrize('kind', [b'tEXt', b'zTXt', b'iTXt', b'tIME', b'caBX', b'prVt'])
    def test_ancillary_chunks_that_do_not_change_the_look_go(self, kind):
        assert strip_metadata(self.with_chunk(kind), PNG) == save('PNG')

    def test_an_unknown_chunk_the_picture_needs_is_refused(self):
        with pytest.raises(UnstrippableImageError):
            strip_metadata(self.with_chunk(b'PRVT'), PNG)


class TestGif:
    def test_xmp_and_other_application_blocks_go(self):
        plain = save('GIF')
        # XMP as GIF writes it: raw text, then the "magic trailer" that ends the pieces.
        magic = bytes([1]) + bytes(range(255, -1, -1)) + b'\x00'
        xmp = b'\x21\xff\x0bXMP DataXMP' + XMP + magic
        other = b'\x21\xff\x0bSECRETAPP10' + bytes([len(TEXT)]) + TEXT.encode() + b'\x00'
        at = 13 + 3 * (2 << (plain[10] & 7))
        data = plain[:at] + xmp + other + plain[at:]

        clean = strip_metadata(data, GIF)

        assert leaks(clean) == [] and b'XMP' not in clean and b'SECRETAPP' not in clean
        assert frames(clean) == frames(plain)


class TestHeic:
    def test_a_video_or_vendor_box_after_the_picture_goes(self):
        data = heic_with_gps()
        video = TEXT.encode() * 20
        extra = struct.pack('>I', len(video) + 8) + b'mpvd' + video

        clean = strip_metadata(data + extra, HEIC)

        assert leaks(clean) == [] and len(clean) == len(data)
        assert frames(clean) == frames(data)

    def test_bytes_after_the_last_box_go(self):
        data = heic_with_gps()

        assert len(strip_metadata(data + TEXT.encode(), HEIC)) == len(data)

    def test_bytes_no_picture_uses_are_blanked(self):
        data = bytearray(heic_with_gps())
        at = data.find(b'mdat') - 4
        size = struct.unpack('>I', data[at : at + 4])[0]
        data[at : at + 4] = struct.pack('>I', size + 40)  # an editor's leftovers in the media
        data += TEXT.encode() * 4

        clean = strip_metadata(bytes(data), HEIC)

        assert leaks(clean) == [] and frames(clean) == frames(bytes(data))

    def test_nothing_moves(self):
        data = heic_with_gps()

        assert len(strip_metadata(data, HEIC)) == len(data)

    def test_an_image_sequence_is_refused(self):
        data = heic_with_gps() + struct.pack('>I', 8) + b'moov'

        with pytest.raises(UnstrippableImageError):
            strip_metadata(data, HEIC)


class TestFailsClosed:
    @pytest.mark.parametrize('content_type', [JPEG, PNG, WEBP, GIF, HEIC])
    @pytest.mark.parametrize('data', [b'', b'not an image at all', b'\x00' * 100])
    def test_what_is_not_the_type_it_says_is_refused(self, content_type, data):
        with pytest.raises(UnstrippableImageError):
            strip_metadata(data, content_type)

    def test_a_type_it_does_not_know_is_refused(self):
        with pytest.raises(UnstrippableImageError):
            strip_metadata(b'%PDF-1.7', 'application/pdf')

    @pytest.mark.parametrize(
        'data, content_type',
        [
            (jpeg_with_gps()[:100], JPEG),
            (png_with_gps()[:200], PNG),
            (webp_with_gps()[:100], WEBP),
            (save('GIF')[:100], GIF),
            (heic_with_gps()[:200], HEIC),
        ],
    )
    def test_a_file_cut_off_is_refused(self, data, content_type):
        with pytest.raises(UnstrippableImageError):
            strip_metadata(data, content_type)

    @pytest.mark.parametrize('name', ['jpeg', 'png', 'webp', 'heic'])
    def test_damaged_files_never_raise_anything_else(self, name):
        data, content_type = WITH_GPS[name]
        samples = [data, save('GIF')] if name == 'jpeg' else [data]
        randomly = random.Random(407)
        for sample in samples:
            kind = GIF if sample.startswith(b'GIF') else content_type
            for _ in range(300):
                damaged = bytearray(sample[: randomly.randrange(1, len(sample) + 1)])
                for _ in range(randomly.randrange(1, 6)):
                    # Mostly in the headers, where the lengths and offsets are.
                    reach = min(len(damaged), 700 if randomly.random() < 0.8 else len(damaged))
                    damaged[randomly.randrange(reach)] = randomly.choice([0, 1, 0x7F, 0xFF, 8])
                try:
                    strip_metadata(bytes(damaged), kind)
                except UnstrippableImageError:
                    pass

    @pytest.mark.parametrize(
        'data, content_type',
        [
            (b'\xff\xd8' + b'\xff\xfe\x00\x02' * 2_000_000, JPEG),
            (b'\x89PNG\r\n\x1a\n' + b'\x00\x00\x00\x00IHDR\x00\x00\x00\x00' * 500_000, PNG),
            (
                b'RIFF' + struct.pack('<I', 8_000_004) + b'WEBP' + b'junk\0\0\0\0' * 1_000_000,
                WEBP,
            ),
            (b'GIF89a' + b'\x01\x00\x01\x00\x00\x00\x00' + b'\x21\xfe\x00' * 2_000_000, GIF),
        ],
    )
    def test_a_file_made_to_be_slow_is_refused_quickly(self, data, content_type):
        started = time.monotonic()

        with pytest.raises(UnstrippableImageError):
            strip_metadata(data, content_type)

        assert time.monotonic() - started < 3

    def test_the_cap_on_parts(self, monkeypatch):
        monkeypatch.setattr(image_metadata, 'MAX_PARTS', 3)

        with pytest.raises(UnstrippableImageError, match='too many parts'):
            strip_metadata(jpeg_with_gps(), JPEG)

    def test_icc_is_not_mistaken_for_metadata(self):
        assert ICC[:40] in strip_metadata(jpeg_with_gps(), JPEG)
