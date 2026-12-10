"""Reading an image's size from its first bytes (issue #407)."""

import io

import pytest
from PIL import Image

from apps.core.services.image_size import image_size

pytestmark = pytest.mark.unit


def encoded(fmt, size=(123, 45), mode='RGB', **options):
    out = io.BytesIO()
    Image.new(mode, size, (10, 20, 30, 40)[: len(mode)]).save(out, fmt, **options)
    return out.getvalue()


@pytest.mark.parametrize(
    'data',
    [
        encoded('PNG'),
        encoded('GIF'),
        encoded('JPEG'),
        encoded('JPEG', progressive=True),
        encoded('WEBP'),
        encoded('WEBP', lossless=True),
        encoded('WEBP', mode='RGBA'),
    ],
    ids=['png', 'gif', 'jpeg', 'progressive', 'webp', 'lossless', 'alpha'],
)
def test_the_size_is_read(data):
    assert image_size(data) == (123, 45)


@pytest.mark.parametrize('orientation, expected', [(1, (123, 45)), (3, (123, 45)), (6, (45, 123))])
def test_a_jpeg_turned_by_its_exif(orientation, expected):
    exif = Image.Exif()
    exif[0x0112] = orientation

    assert image_size(encoded('JPEG', exif=exif.tobytes())) == expected


@pytest.mark.parametrize(
    'data',
    [
        b'',
        b'not an image',
        b'\x89PNG\r\n\x1a\n',
        b'GIF89a',
        b'\xff\xd8\xff',
        b'\xff\xd8\xff\xda\x00\x02',
        b'RIFF\x00\x00\x00\x00WEBP',
        encoded('PNG')[:20],
        encoded('JPEG')[:30],
    ],
)
def test_what_cannot_be_read_is_none(data):
    assert image_size(data) is None


def test_random_damage_never_raises():
    original = encoded('JPEG')
    for index in range(2, min(len(original), 200)):
        for value in (0, 255):
            image_size(original[:index] + bytes([value]) + original[index + 1 :])
