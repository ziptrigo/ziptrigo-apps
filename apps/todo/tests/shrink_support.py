"""Helpers for the image shrink tests (issue #403): real images (`shrink_images`) and rows."""

from ..models import Attachment, Task
from .factories import make_attachment
from .shrink_images import big_png, noise_image, png_of, small_png

__all__ = ['big_attachment', 'big_png', 'noise_image', 'png_of', 'small_png']


def big_attachment(task: Task, storage, **fields) -> Attachment:
    """An uploaded image attachment that the engine shrinks."""
    return make_attachment(task, storage, data=big_png(), **fields)
