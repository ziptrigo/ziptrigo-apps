"""What a recipient of a photo album (issue #491) sees: `/t/<slug>/` shows the photos instead of the
list of files.

Only the photos: a file that isn't one is never listed or shown here. Names, facts and images are
for a visitor who passed the download page's checks (`views.album_page`); while a password is asked
for, the page says no more than the album's title. Nothing about a place or a serial number is
stored, so none can be shown, and looking at photos counts as nothing.
"""

from datetime import datetime

from django.template.defaultfilters import filesizeformat

from apps.core.datetime_format import PUBLIC, format_datetime

from ..models import AlbumPhoto, AlbumSort, Transfer
from . import album_choices

#: What an album without a title is called. `Transfer.display_name` would be a file's name, which
#: a visitor may not see before the password.
UNTITLED = 'Photo album'


#: The orders a visitor may choose, for their own view only.
SORT_OPTIONS = [
    {'value': 'sender', 'label': "Sender's order"},
    {'value': AlbumSort.TAKEN.value, 'label': 'Date taken'},
    {'value': AlbumSort.NAME.value, 'label': 'File name'},
]


def title(transfer: Transfer) -> str:
    return transfer.title or UNTITLED


def _taken(photo: AlbumPhoto) -> str:
    """By the camera's own clock, in the public wording: never converted between time zones."""
    if not photo.taken_at:
        return ''
    return format_datetime(datetime.fromisoformat(photo.taken_at), formats=PUBLIC)


def _exposure(info: dict) -> str:
    parts = []
    if time := info.get('exposure_time'):
        parts.append(f'{time} s')
    if number := info.get('f_number'):
        parts.append(f'f/{number:g}')
    if iso := info.get('iso'):
        parts.append(f'ISO {iso}')
    if length := info.get('focal_length'):
        parts.append(f'{length:g} mm')
    return ', '.join(parts)


def _photo_json(photo: AlbumPhoto) -> dict:
    return {
        'id': str(photo.file_id),
        'name': str(photo.file.name),
        'state': album_choices.tile_state(photo),
        'width': photo.width,
        'height': photo.height,
        'size': filesizeformat(photo.file.size),  # ty: ignore[missing-attribute]
        'taken': _taken(photo),
        'camera': photo.info.get('camera', ''),
        'lens': photo.info.get('lens', ''),
        'exposure': _exposure(photo.info),
    }


def state(transfer: Transfer) -> dict:
    """The album for its page: the photos in the sender's order, the other orders a visitor may
    choose (as file ids) and the cover."""
    photos = album_choices.ordered_photos(transfer)
    cover = album_choices.cover_photo(transfer, photos)
    if cover and album_choices.tile_state(cover) == 'none':
        # The sender's choice can't be shown: the first photo that can stands in for it.
        cover = next((p for p in photos if album_choices.tile_state(p) != 'none'), None)
    return {
        'photos': [_photo_json(photo) for photo in photos],
        'orders': {
            sort.value: [
                str(photo.file_id) for photo in album_choices.sorted_photos(photos, sort.value)
            ]
            for sort in (AlbumSort.TAKEN, AlbumSort.NAME)
        },
        'cover': str(cover.file_id) if cover else None,
    }
