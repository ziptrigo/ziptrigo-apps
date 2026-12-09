"""Real images for the shrink tests (issue #403), made with Pillow. No Django: the browser tests
import it too."""

import io

from PIL import Image


def noise_image(width: int, height: int) -> Image.Image:
    grey = Image.effect_noise((width, height), 90)
    return Image.merge('RGB', (grey, grey.transpose(Image.Transpose.ROTATE_180), grey))


def png_of(width: int, height: int) -> bytes:
    out = io.BytesIO()
    noise_image(width, height).save(out, 'PNG')
    return out.getvalue()


#: A wide strip of noise: over 2000 px on its long side, so it is shrunk, and still cheap to make.
_BIG = png_of(2300, 160)
#: A small image: left as it is.
_SMALL = png_of(60, 40)


def big_png() -> bytes:
    return _BIG


def small_png() -> bytes:
    return _SMALL
