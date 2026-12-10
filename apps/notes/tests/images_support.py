"""Helpers of the image tests: put an image on a note the way the editor does."""

import io

from PIL import Image

from apps.todo.tests.shrink_images import big_png, small_png

from ..models import Note, NoteImage, NotesAccount
from ..services import get_account, images, storage
from .fakes import b64_sha256

__all__ = [
    'account_of',
    'add_image',
    'b64_sha256',
    'big_png',
    'heic_bytes',
    'reference',
    'small_png',
    'start',
    'stored_bytes',
]


def start(note: Note, data: bytes, *, filename: str = 'photo.png', shrink: bool | None = None):
    """Start an upload and PUT `data` where the ticket says."""
    ticket = images.start_upload(
        note, filename=filename, size=len(data), checksum_sha256=b64_sha256(data), shrink=shrink
    )
    key = storage.image_key(note.user_id, ticket.image.pk)
    storage.get_storage().seed(key, data)  # ty: ignore[missing-attribute] -- the fake bucket
    return ticket


def add_image(
    note: Note, data: bytes | None = None, *, filename: str = 'photo.png', shrink: bool = False
) -> NoteImage:
    """An uploaded image on `note` (a small PNG by default)."""
    ticket = start(note, data or small_png(), filename=filename, shrink=shrink)
    images.complete_upload(ticket.image)
    return NoteImage.objects.get(pk=ticket.image.pk)


def reference(image: NoteImage) -> str:
    return f'![{image.filename}](image:{image.pk})'


def account_of(user) -> NotesAccount:
    get_account(user)
    return NotesAccount.objects.get(user=user)


def stored_bytes(user) -> int:
    return account_of(user).stored_bytes


def heic_bytes(width: int = 64, height: int = 48) -> bytes:
    import pillow_heif

    pillow_heif.register_heif_opener()
    out = io.BytesIO()
    Image.new('RGB', (width, height), (200, 40, 40)).save(out, 'HEIF')
    return out.getvalue()
