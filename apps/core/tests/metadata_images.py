"""Real images carrying GPS, camera and text metadata, made with Pillow and pillow-heif, for the
tests of `apps.core.services.image_metadata`. No Django: any app's tests can import it."""

import io

import pillow_heif
from PIL import Image, ImageCms, ImageOps, ImageSequence
from PIL.PngImagePlugin import PngInfo

pillow_heif.register_heif_opener()

CAMERA = 'SecretCamera'
TEXT = 'SecretText'
XMP = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF><rdf:Description GPSLatitude="38,43N"/>'
    b'</rdf:RDF></x:xmpmeta>'
)
#: What must not be found anywhere in a cleaned file.
SECRETS = (CAMERA.encode(), TEXT.encode(), b'GPSLatitude')
ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()

GPS_IFD = 0x8825
ORIENTATION = 0x0112
MAKE = 0x010F


def exif(orientation: int | None = 6) -> Image.Exif:
    """EXIF with a camera name and a GPS position, and an orientation unless `None`."""
    data = Image.Exif()
    data[MAKE] = CAMERA
    if orientation is not None:
        data[ORIENTATION] = orientation
    gps = data.get_ifd(GPS_IFD)
    gps[1], gps[2] = 'N', (38.0, 43.0, 12.0)
    gps[3], gps[4] = 'W', (9.0, 8.0, 21.0)
    return data


def picture(width: int = 96, height: int = 64) -> Image.Image:
    """A picture with no symmetry, so a lost rotation shows."""
    image = Image.effect_mandelbrot((width, height), (-2, -1, 1, 1), 40).convert('RGB')
    image.paste((200, 20, 20), (0, 0, width // 4, height // 6))
    return image


def save(format: str, image: Image.Image | None = None, **options) -> bytes:
    out = io.BytesIO()
    (image if image is not None else picture()).save(out, format, **options)
    return out.getvalue()


def jpeg_with_gps(orientation: int | None = 6, **options) -> bytes:
    return save(
        'JPEG', exif=exif(orientation), xmp=XMP, comment=TEXT.encode(), icc_profile=ICC, **options
    )


def png_text() -> PngInfo:
    info = PngInfo()
    info.add_text('Comment', TEXT)
    info.add_itxt('XML:com.adobe.xmp', XMP.decode())
    return info


def png_with_gps(orientation: int | None = 6, **options) -> bytes:
    return save('PNG', exif=exif(orientation), pnginfo=png_text(), icc_profile=ICC, **options)


def webp_with_gps(orientation: int | None = 6, **options) -> bytes:
    return save('WEBP', exif=exif(orientation), xmp=XMP, icc_profile=ICC, **options)


def heic_with_gps(orientation: int | None = 6, **options) -> bytes:
    return save('HEIF', exif=exif(orientation).tobytes(), xmp=XMP, **options)


def frames(data: bytes) -> list[tuple[tuple[int, int], bytes]]:
    """Every frame as it is shown (turned as its orientation says): size and RGBA pixels."""
    with Image.open(io.BytesIO(data)) as image:
        shown = []
        for frame in ImageSequence.Iterator(image):
            turned = ImageOps.exif_transpose(frame.copy())
            shown.append((turned.size, turned.convert('RGBA').tobytes()))
        return shown


def gps_of(data: bytes) -> dict:
    with Image.open(io.BytesIO(data)) as image:
        return dict(image.getexif().get_ifd(GPS_IFD))


def leaks(data: bytes) -> list[bytes]:
    return [secret for secret in SECRETS if secret in data]
