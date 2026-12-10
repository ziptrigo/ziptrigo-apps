"""The files behind a note's images when the note itself is deleted or copied (issue #407): what
`services.notes` needs, apart from `services.images` (which imports it) so neither imports the
other.

**Deleting** (`delete_for_notes`, for "Delete forever" and the Trash purge): the objects first
(the file and any kept original), then the rows and their bytes, like
`apps.todo.services.attachments.delete_for_tasks`. A storage error raises before any row goes, so
the note stays and the next try (or purge run) finishes the job.

**Copying** (duplicating a note, or a visitor's copy of a shared one): only the images the text
references are copied (the copy has no history that could need another). The objects are copied
first, outside any transaction, under new ids; then the note is created and charged with the rows
in one transaction, and the references in its text point at the new ids. If anything fails the
copied objects are deleted again. Refused while the copier's image storage is paused. A visitor's
copy of a note whose owner's storage is paused has no images (they aren't being served), and so
has a copy made while images aren't set up on the site: those references show their alt text.
"""

import logging
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from botocore.exceptions import ClientError
from django.db import transaction

from apps.core.markdown import extract_image_ids

from ..models import HEIC_TYPE, Note, NoteImage
from . import shrinking
from .accounts import add_stored_bytes, is_frozen
from .errors import ImageStorageError, StorageFrozenError, StorageNotConfiguredError
from .storage import STORAGE_ERRORS, delete_quietly, get_storage, image_key, is_configured

logger = logging.getLogger(__name__)

DELETE_FAILED_MESSAGE = 'The images could not be deleted right now. Try again later.'
COPY_FAILED_MESSAGE = 'The images could not be copied right now. Try again later.'

_REFERENCE = re.compile(r'(image:)([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})', re.IGNORECASE)


def referenced_ids(content: str) -> list[uuid.UUID]:
    """The ids of the images `content` shows (`![alt](image:<id>)`), in order of appearance.
    Anything that isn't a UUID is left out."""
    try:
        found = extract_image_ids(content, profile='extended')
    except ValueError:  # over the Markdown size guard (the services cap at it)
        return []
    ids: list[uuid.UUID] = []
    for item in found:
        try:
            ids.append(uuid.UUID(item))
        except ValueError:
            continue
    return ids


# -- Deleting -------------------------------------------------------------------------------------


def delete_for_notes(note_ids: Iterable[uuid.UUID]) -> int:
    """Delete every image of the given notes: their objects first (one `delete_objects`; a
    per-key S3 error raises after deleting the rest, leaving the rows and the bytes for the next
    try), then the rows, subtracting the uploaded ones' bytes from each account.

    Called inside the transaction that deletes the notes, which holds their owner's account lock.
    Returns how many images were deleted.

    Raises:
        ImageStorageError: the bucket failed (or images aren't set up any more).
    """
    ids = list(note_ids)
    rows = list(
        NoteImage.objects.filter(note_id__in=ids).only('id', 'user_id', 'file_key', 'kept_file_key')
    )
    if not rows:
        return 0
    first_keys = {key for row in rows for key in row.object_keys}
    try:
        get_storage().delete_objects(sorted(first_keys))
    except (StorageNotConfiguredError, *STORAGE_ERRORS) as exc:
        logger.exception('Could not delete the images of %d note(s)', len(ids))
        raise ImageStorageError(DELETE_FAILED_MESSAGE) from exc
    with transaction.atomic():
        # Re-read under a lock for what to subtract.
        locked = list(NoteImage.objects.select_for_update().filter(note_id__in=ids))
        freed: dict[uuid.UUID, int] = {}
        for row in locked:
            if row.uploaded:
                freed[row.user_id] = freed.get(row.user_id, 0) + row.stored_size
        NoteImage.objects.filter(pk__in=[row.pk for row in locked]).delete()
        for user_id, size in freed.items():
            add_stored_bytes(user_id, -size)
    # A pending upload's browser PUT may have landed between the delete above and the row going,
    # and a shrink may have written a new object: delete those keys now that the rows are gone
    # (best effort: the rows are already deleted).
    pending_keys = [row.object_key for row in locked if not row.uploaded]
    late_keys = {key for row in locked for key in row.object_keys} - first_keys
    again = sorted({*pending_keys, *late_keys})
    if again:
        try:
            get_storage().delete_objects(again)
        except STORAGE_ERRORS:
            logger.exception('Could not re-delete the objects of %d late images', len(again))
    return len(locked)


# -- Copying --------------------------------------------------------------------------------------


@dataclass(slots=True)
class ImageCopy:
    """One image copied (the object is in the bucket) and not yet attached to a note."""

    source: NoteImage
    image_id: uuid.UUID
    key: str


def images_to_copy(note: Note, content: str, copier_id: object) -> list[NoteImage]:
    """The images a copy of `note` (whose text is `content`) would take: the uploaded ones the
    text references. None when images aren't set up, or for someone else's copy while the note
    owner's storage is paused."""
    if not is_configured():
        return []
    ids = referenced_ids(content)
    if not ids:
        return []
    if note.user_id != copier_id and is_frozen(note.user_id):
        return []
    return list(NoteImage.objects.filter(note_id=note.pk, uploaded=True, pk__in=ids))


def copy_counts(notes: list[Note], copier_id: object) -> dict[uuid.UUID, int]:
    """How many images a copy of each of the copier's own `notes` would take, for a list's
    "Duplicate" dialogs: one query for the page, and each id looked for in its note's text (a
    cheaper test than parsing 50 documents, and only a number in a sentence depends on it)."""
    if not notes or not is_configured():
        return {}
    texts = {note.pk: note.content.lower() for note in notes}
    counts: dict[uuid.UUID, int] = {}
    rows = NoteImage.objects.filter(
        note_id__in=list(texts), user_id=copier_id, uploaded=True
    ).values_list('note_id', 'pk')
    for note_id, image_id in rows:
        if f'image:{image_id}' in texts[note_id]:
            counts[note_id] = counts.get(note_id, 0) + 1
    return counts


def check_can_copy(images: list[NoteImage], copier_id: object) -> None:
    """Refuse a copy with images while the copier's image storage is paused (nothing is created or
    charged).

    Raises:
        StorageFrozenError
    """
    if images and is_frozen(copier_id):
        raise StorageFrozenError()


def copy_files(images: list[NoteImage], copier_id: object) -> list[ImageCopy]:
    """Copy each image's file to a new key of the copier's, outside any transaction. An image
    deleted meanwhile is left out; any other failure deletes what was copied and raises.

    Raises:
        ImageStorageError
    """
    if not images:
        return []
    storage = get_storage()
    copies: list[ImageCopy] = []
    try:
        for image in images:
            new_id = uuid.uuid4()
            key = image_key(copier_id, new_id)
            try:
                storage.copy_object(image.object_key, key)
            except ClientError as exc:
                if exc.response.get('Error', {}).get('Code') in ('NoSuchKey', '404'):
                    continue
                raise
            copies.append(ImageCopy(image, new_id, key))
    except STORAGE_ERRORS as exc:
        logger.exception('Could not copy the images of note %s', images[0].note_id)
        discard_copies(copies)
        raise ImageStorageError(COPY_FAILED_MESSAGE) from exc
    return copies


def rewrite_references(content: str, copies: list[ImageCopy]) -> str:
    """`content` with every reference to a copied image pointing at its copy."""
    new_ids = {str(copy.source.pk): str(copy.image_id) for copy in copies}

    def replace(match: re.Match[str]) -> str:
        new_id = new_ids.get(match.group(2).lower())
        return match.group(0) if new_id is None else f'{match.group(1)}{new_id}'

    return _REFERENCE.sub(replace, content)


def attach_copies(note: Note, copies: list[ImageCopy]) -> None:
    """Make the copied files the images of `note`, counting their bytes. Call inside the
    transaction that creates the note, which holds its owner's account lock.

    Raises:
        StorageFrozenError: the owner's storage was paused meanwhile.
    """
    if not copies:
        return
    if is_frozen(note.user_id):
        raise StorageFrozenError()
    total = 0
    for copy in copies:
        source = copy.source
        row = NoteImage(
            id=copy.image_id,
            note=note,
            user_id=note.user_id,
            filename=source.filename,
            size_bytes=source.size_bytes,
            content_type=source.content_type,
            sha256=source.sha256,
            width=source.width,
            height=source.height,
            uploaded=True,
        )
        state = shrinking.state_of(source)
        # A shrink still waiting (or a HEIC that has to become a WebP) is done for the copy too. A
        # copy of a shrunk file has no original to go back to, and shrinking it again would gain
        # nothing.
        pending = state == shrinking.PENDING or source.content_type == HEIC_TYPE
        if pending:
            for column, value in shrinking.pending_fields().items():
                setattr(row, column, value)
        elif state == shrinking.SHRUNK:
            row.shrink = {'state': shrinking.KEPT}
        elif state:
            row.shrink = {'state': state, **_reason_of(source)}
        row.save(force_insert=True)
        if pending:
            shrinking.queue_pending(row.pk, copy.key)
        total += row.size_bytes
    add_stored_bytes(note.user_id, total)


def _reason_of(image: NoteImage) -> dict:
    reason = (image.shrink or {}).get('reason')
    return {'reason': reason} if reason else {}


def discard_copies(copies: list[ImageCopy]) -> None:
    """Delete the objects of copies that never became images."""
    delete_quietly(*(copy.key for copy in copies))
