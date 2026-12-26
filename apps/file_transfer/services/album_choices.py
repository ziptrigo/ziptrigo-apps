"""What the sender of a photo album (issue #491) chooses on the send page, and what the pages say
about an album.

The order, the cover and what recipients can download are saved on the draft as each is chosen, so
a reload keeps them. Every write is made under the transfer's row lock (`album`'s lock order), on a
ticked draft only, while albums are switched on. The photos, their order and the cover are fixed
once it is sent.

`ordered_photos` is the one place an album's order is decided. Choosing Manual writes the order
shown at that moment into `AlbumPhoto.position`, which a later upload joins at the end.
"""

import re
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..models import (
    AlbumPhoto,
    AlbumPhotoStatus,
    AlbumQuality,
    AlbumSort,
    FileTransferSettings,
    Transfer,
    TransferFile,
    TransferStatus,
)
from . import album
from .storage import S3Storage, get_storage

NOT_TICKED_MESSAGE = 'Tick Photo album first.'
NOT_A_PHOTO_MESSAGE = 'Choose a photo of this album.'
OFF_SEND_MESSAGE = 'Photo albums are not available. Reload the page to send without one.'
CHANGED_MESSAGE = 'The photo album choices changed in another tab. Reload the page and try again.'
NO_PHOTOS_MESSAGE = (
    'There are no photos in this album. Add some, or untick Photo album to send these files.'
)
NOTHING_TO_LIMIT_MESSAGE = (
    'This album is low res only. Nothing in it counts as a download, so there is nothing to limit.'
)


@dataclass(frozen=True, slots=True)
class Tile:
    """A photo as the send page shows it. `state` is `ready` (there is a thumbnail), `preparing`
    or `none` (no preview: the file can't be processed, or no build is left to try)."""

    file_id: UUID
    name: str
    state: str


@dataclass(frozen=True, slots=True)
class DraftAlbum:
    """A draft's album: the choices made, and its photos in order."""

    album: bool
    quality: str
    sort: str
    cover: UUID | None
    photos: list[Tile]
    location_count: int


@dataclass(frozen=True, slots=True)
class AlbumSummary:
    """What the dashboard and the sent page say about a sent album. Both sizes are billed."""

    photos: int
    others: int
    low_only: bool
    files_bytes: int
    copies_bytes: int


# -- Order and cover -----------------------------------------------------------------------------


def natural_key(name: str) -> list[str | int]:
    """Sorts names ignoring case, with their numbers as numbers: `IMG_9` before `IMG_10`."""
    parts = re.split(r'(\d+)', name.casefold())
    # The split alternates text and digits, so the same positions always hold the same type.
    return [int(part) if index % 2 else part for index, part in enumerate(parts)]


def _name_key(photo: AlbumPhoto) -> tuple:
    name = str(photo.file.name)
    return (natural_key(name), name, str(photo.file_id))


def _sort_key(sort: str):
    if sort == AlbumSort.MANUAL:
        return lambda photo: (photo.position, photo.pk)
    if sort == AlbumSort.NAME:
        return _name_key
    # Date taken: the undated photos last.
    return lambda photo: (not photo.taken_at, photo.taken_at, _name_key(photo))


def ordered_photos(transfer: Transfer, sort: str | None = None) -> list[AlbumPhoto]:
    """The album's photos (with their files), in `sort` or the order the sender chose."""
    photos = AlbumPhoto.objects.filter(file__transfer=transfer).select_related('file')
    return sorted_photos(photos, sort or transfer.album_sort)


def sorted_photos(photos: Iterable[AlbumPhoto], sort: str) -> list[AlbumPhoto]:
    """`photos`, loaded with their files, in `sort`."""
    return sorted(photos, key=_sort_key(sort))


def cover_photo(transfer: Transfer, photos: list[AlbumPhoto]) -> AlbumPhoto | None:
    """The photo chosen as the cover while it is still in the album, else the first in order that
    can be shown (or simply the first, when none can)."""
    chosen = next((photo for photo in photos if photo.file_id == transfer.cover_file_id), None)
    shown = next((photo for photo in photos if tile_state(photo) != 'none'), None)
    return chosen or shown or (photos[0] if photos else None)


def allows_originals(transfer: Transfer) -> bool:
    """Whether recipients may have the original files: not from a low-res-only album."""
    return not (transfer.is_album and transfer.album_quality == AlbumQuality.LOW)


# -- Choosing ------------------------------------------------------------------------------------


@contextmanager
def _ticked_draft(transfer: Transfer) -> Generator[Transfer]:
    """The locked row of a ticked draft, for one change to its album; records the activity that
    keeps the draft from being cleaned up.

    Raises:
        ValidationError: albums are switched off, the transfer was sent, or the box is not ticked.
    """
    if not FileTransferSettings.load().albums_enabled:
        raise ValidationError(album.NOT_AVAILABLE_MESSAGE)
    with transaction.atomic():
        locked = album.lock_transfer(transfer.pk)
        if locked is None or locked.status != TransferStatus.DRAFT:
            raise ValidationError(album.ALREADY_SENT_MESSAGE)
        if not locked.is_album:
            raise ValidationError(NOT_TICKED_MESSAGE)
        yield locked
        Transfer.objects.filter(pk=locked.pk).update(last_activity_at=timezone.now())


def _place(photos: Iterable[AlbumPhoto]) -> None:
    """Number `photos` in the order given, so no two are tied."""
    photos = list(photos)
    for position, photo in enumerate(photos):
        photo.position = position
    AlbumPhoto.objects.bulk_update(photos, ['position'])


def set_sort(transfer: Transfer, sort: str) -> None:
    """Choose the order. Manual keeps the order shown at this moment."""
    if sort not in AlbumSort.values:
        raise ValidationError('Choose an order.')
    with _ticked_draft(transfer) as locked:
        if sort == AlbumSort.MANUAL and locked.album_sort != AlbumSort.MANUAL:
            _place(ordered_photos(locked))
        Transfer.objects.filter(pk=locked.pk).update(album_sort=sort)


def set_order(transfer: Transfer, file_ids: list[UUID]) -> None:
    """Put the photos in the order of `file_ids` and make the order Manual. An id that is no photo
    of the album is ignored; photos left out keep their order, after the listed ones."""
    with _ticked_draft(transfer) as locked:
        photos = ordered_photos(locked)
        by_file = {photo.file_id: photo for photo in photos}
        listed = [by_file.pop(file_id) for file_id in file_ids if file_id in by_file]
        _place(listed + [photo for photo in photos if photo.file_id in by_file])
        Transfer.objects.filter(pk=locked.pk).update(album_sort=AlbumSort.MANUAL)


def set_cover(transfer: Transfer, file_id: UUID | None) -> None:
    """Choose the cover: a photo of this album, or `None` for the first one."""
    with _ticked_draft(transfer) as locked:
        photos = AlbumPhoto.objects.filter(file__transfer=locked)
        if file_id is not None and not photos.filter(file_id=file_id).exists():
            raise ValidationError(NOT_A_PHOTO_MESSAGE)
        Transfer.objects.filter(pk=locked.pk).update(cover_file_id=file_id)


def set_quality(transfer: Transfer, quality: str) -> None:
    """Choose what recipients can download."""
    if quality not in AlbumQuality.values:
        raise ValidationError('Choose what recipients can download.')
    with _ticked_draft(transfer) as locked:
        Transfer.objects.filter(pk=locked.pk).update(album_quality=quality)


# -- Reading -------------------------------------------------------------------------------------


def tile_state(photo: AlbumPhoto) -> str:
    """How the pages show a photo: see `Tile`."""
    if photo.status == AlbumPhotoStatus.READY:
        return 'ready'
    if photo.status in (AlbumPhotoStatus.PENDING, AlbumPhotoStatus.BUILDING):
        return 'preparing'
    if photo.status == AlbumPhotoStatus.FAILED and photo.attempts < album.MAX_ATTEMPTS:
        # Tried again by itself later.
        return 'preparing'
    return 'none'


def draft_album(transfer: Transfer) -> DraftAlbum:
    """A draft as the send page shows it. A photo with no row yet (the box is not ticked, or its
    upload has just completed) is listed last, as preparing."""
    files = list(transfer.files.filter(uploaded=True).order_by('created_at', 'id'))
    photos = ordered_photos(transfer)
    tiles = [Tile(photo.file_id, str(photo.file.name), tile_state(photo)) for photo in photos]
    listed = {tile.file_id for tile in tiles}
    tiles += [
        Tile(file.pk, file.name, 'preparing')
        for file in files
        if album.is_photo(file) and file.pk not in listed
    ]
    cover = cover_photo(transfer, photos)
    return DraftAlbum(
        album=transfer.is_album,
        quality=transfer.album_quality,
        sort=transfer.album_sort,
        cover=cover.file_id if cover else (tiles[0].file_id if tiles else None),
        photos=tiles,
        location_count=sum(
            photo.status == AlbumPhotoStatus.READY and photo.has_location for photo in photos
        ),
    )


def copy_url(
    transfer: Transfer, file_id: object, size: str, *, storage: S3Storage | None = None
) -> str | None:
    """A short-lived address of a photo's copy, `size` being `thumb` or `low`; `None` while there is
    none."""
    key = {'thumb': album.thumb_key, 'low': album.low_key}[size]
    ready = AlbumPhoto.objects.filter(
        file__transfer=transfer, file_id=file_id, status=AlbumPhotoStatus.READY
    )
    if not ready.exists():
        return None
    return (storage or get_storage()).presigned_get_url(
        key(transfer.pk, file_id),
        'photo.webp',
        disposition='inline',
        content_type=album.CONTENT_TYPE,
    )


def summary(transfer: Transfer) -> AlbumSummary | None:
    """What a sent album holds, or `None` for a transfer that isn't one. Counted from
    `transfer.files.all()`, so a list that prefetched them adds no query."""
    if not transfer.is_album:
        return None
    files = [file for file in transfer.files.all() if file.uploaded]
    photos = sum(album.is_photo(file) for file in files)
    return AlbumSummary(
        photos=photos,
        others=len(files) - photos,
        low_only=not allows_originals(transfer),
        files_bytes=transfer.size_bytes,
        copies_bytes=transfer.derived_bytes,
    )


# -- Sending -------------------------------------------------------------------------------------


def check_sending(
    locked: Transfer,
    files: list[TransferFile],
    *,
    expected: bool | None,
    expected_quality: str | None,
    enabled: bool,
) -> None:
    """Refuse to send an album that can't be one, or one the page that sends it doesn't show.
    `expected` is whether that page shows an album and `expected_quality` what it shows recipients
    may download; `None` (the JWT API) checks neither.

    Raises:
        ValidationError: albums were switched off, another tab changed the box or what can be
            downloaded, or the album has no photos.
    """
    if locked.is_album and not enabled:
        raise ValidationError(OFF_SEND_MESSAGE)
    if expected is not None and expected != locked.is_album:
        raise ValidationError(CHANGED_MESSAGE)
    if not locked.is_album:
        return
    if expected_quality is not None and expected_quality != locked.album_quality:
        raise ValidationError(CHANGED_MESSAGE)
    if not any(album.is_photo(file) for file in files):
        raise ValidationError(NO_PHOTOS_MESSAGE)
