"""The images of a note (issue #407): uploaded straight to S3, shown where the note's Markdown
puts them (`![alt](image:<id>)`) and billed by storage. Only the note's owner adds them.

The upload is To-do's attachment upload (`apps.todo.services.attachments`):

1. `start_upload` validates the request and creates a `NoteImage(uploaded=False)`, returning a
   presigned PUT URL whose signature binds the exact `Content-Length` and the client-computed
   `x-amz-checksum-sha256`.
2. The client PUTs the file to the URL.
3. `complete_upload` checks the size, reads the object back and compares its SHA-256 (always),
   **sniffs the bytes** (only JPEG, PNG, WebP, GIF and HEIC are images here; anything else is
   deleted and refused), **removes its location, camera and other metadata** (below), marks it
   uploaded, counts its bytes and queues the shrink (or, for a HEIC, the conversion)
   (`services.shrinking`).

**No stored image says where it was taken**, shrunk or not, so a shared note never does either.
`apps.core.services.image_metadata.strip_metadata` takes the metadata out without touching a pixel
(the orientation and colour profile stay). When there was any, the clean file is written under a
new key and the upload deleted, and the row describes the clean file: its key, size and SHA-256.
A file that can't be cleaned for sure is refused and deleted (`UNCLEANABLE_MESSAGE`). Everything
later (the kept original, Undo, Download, the shared pages, a Duplicate) only ever has the clean
file.

An upload the user cancels is removed at once; one never completed is removed after 24 hours
(`abandon_uploads`, the `notes.cleanup_uploads` job).

**Refused** on a note in the Trash, a locked one (unpaid renewal) and a taken-down one, while the
owner's image storage is paused (`StorageFrozenError`), and while images aren't set up on the site
(`StorageNotConfiguredError`). The start and the completion both decide under the account lock, so
an upload that was in flight when the note or the storage changed is discarded. Deleting an image
is allowed in every one of those states but the last: it only removes. Editing the text never
deletes an image.

**Showing.** `owner_resolver`, `shared_resolver` and `presigned_resolver` are what
`apps.core.markdown.render` asks for the images of a note: the owner's pages and the shared pages
get a path on this site (which redirects to a fresh presigned URL, `display_url`), the API a
presigned URL. None of them resolves anything while the owner's storage is paused: the note shows
each image's alt text. A reference to another note's image, a deleted one or a made-up id resolves
to nothing.

Lock order, as everywhere in Notes: the user's `NotesAccount` row, then the note, then the image.
"""

import base64
import binascii
import hashlib
import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, OuterRef, QuerySet, Subquery
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone

from apps.core.markdown import ImageInfo
from apps.core.services import image_metadata
from apps.core.services.filenames import split_extension
from apps.core.services.image_size import HEADER_BYTES, image_size
from apps.core.services.sniff import IMAGE_SNIFF_BYTES, sniff_image_type

from ..limits import IMAGE_FILENAME_MAX
from ..models import DISPLAYABLE_TYPES, Note, NoteImage, NotesSettings, ShareLink
from . import image_files, shrinking
from .accounts import add_stored_bytes, get_account, is_frozen, lock_account, shrinks_new_images
from .errors import ImageStorageError, StorageFrozenError, StorageNotConfiguredError
from .guards import require_writable
from .storage import (
    GET_URL_EXPIRES_SECONDS,
    PUT_URL_EXPIRES_SECONDS,
    STORAGE_ERRORS,
    clean_key,
    delete_quietly,
    get_storage,
    image_key,
    is_configured,
)

logger = logging.getLogger(__name__)

#: How long an upload may stay un-completed before `abandon_uploads` removes it.
ABANDONED_AFTER = timedelta(hours=24)

#: How long the presigned URL of a shared note's image lasts: short, so revoking a link, trashing,
#: locking or taking down the note stops its images at once rather than 15 minutes later. The
#: browser follows the redirect immediately.
SHARED_URL_EXPIRES_SECONDS = 120

#: What reading an object back can raise: a failing S3 call, or the connection dropping mid-body.
READ_ERRORS = (ClientError, BotoCoreError, OSError)
READ_CHUNK_BYTES = 1024 * 1024

INCOMPLETE_MESSAGE = 'The upload did not complete correctly.'
NOT_UPLOADED_MESSAGE = 'The image has not been uploaded.'
ALREADY_ATTACHED_MESSAGE = 'This image is already uploaded.'
DELETE_FAILED_MESSAGE = 'The image could not be removed right now. Try again later.'
NOT_AVAILABLE_MESSAGE = 'There is no image to show.'
UNCLEANABLE_MESSAGE = (
    "This image couldn't be read well enough to remove its location and camera data, so it wasn't "
    'added. Save it again (as a JPEG or PNG, say) and try once more.'
)
NOT_SAVED_MESSAGE = 'The image could not be saved; try again.'

_MIB = 1024 * 1024
#: Characters that would break the Markdown of a reference if they were part of its alt text.
_ALT_BREAKERS = re.compile(r'[\[\]\\`<>]')


def not_an_image_message(config: NotesSettings) -> str:
    return f'Only {config.image_types_text()} images can be added.'


def too_many_message(limit: int) -> str:
    return f'A note can have up to {limit} images.'


def format_megabytes(size: int) -> str:
    """`20` for 20 MiB, `0.5` for half of one: the "N MB" of a limit message."""
    value = size / _MIB
    return f'{value:.0f}' if value >= 10 or value == int(value) else f'{value:.1f}'


def clean_filename(name: str) -> str:
    """A display-safe name: control characters stripped, `/` and `\\` replaced by `_` (a name is
    never a path), at most 255 characters, `image` when nothing is left."""
    stripped = ''.join(ch for ch in name if unicodedata.category(ch) != 'Cc')
    cleaned = stripped.replace('/', '_').replace('\\', '_').strip()
    return cleaned[:IMAGE_FILENAME_MAX].strip() or 'image'


def reference_for(image: NoteImage) -> str:
    """The Markdown that shows `image`, with its name (without the extension) as the alt text."""
    stem, _ = split_extension(image.filename)
    alt = ' '.join(_ALT_BREAKERS.sub(' ', stem).split())
    return f'![{alt or "image"}](image:{image.pk})'


# -- Uploading ------------------------------------------------------------------------------------


@dataclass(slots=True)
class UploadTicket:
    """What a client needs to upload one image: PUT the bytes to `url` with these `headers`."""

    image: NoteImage
    url: str
    headers: dict[str, str]
    expires_in: int


def _validate_checksum(checksum_sha256: str) -> str:
    """The base64 SHA-256 S3 expects in `x-amz-checksum-sha256` (44 characters)."""
    try:
        if len(base64.b64decode(checksum_sha256, validate=True)) == 32:
            return checksum_sha256
    except binascii.Error, ValueError:
        pass
    raise ValidationError('The file checksum must be a base64-encoded SHA-256.')


def check_can_add(note: Note) -> None:
    """Whether images can be added to `note` at all now.

    Raises:
        StorageNotConfiguredError, ValidationError (the note is in the Trash), NoteLockedError,
        NoteTakenDownError, StorageFrozenError
    """
    if not is_configured():
        raise StorageNotConfiguredError()
    require_writable(note)
    if is_frozen(note.user_id):
        raise StorageFrozenError()


def check_upload(note: Note, *, size: int, checksum_sha256: str) -> None:
    """Every refusal of `start_upload`, with no write or lock: the views and the API check before
    they spend a rate-limit hit. (`start_upload` decides again under the locks.)

    Raises:
        Whatever `check_can_add` raises, and ValidationError for an empty or too large file, a
        malformed checksum, or a note that already has its most images.
    """
    check_can_add(note)
    config = NotesSettings.load()
    if size < 1:
        raise ValidationError('The image is empty.')
    if size > config.max_image_bytes:
        raise ValidationError(
            f'The image is too large (max {format_megabytes(config.max_image_bytes)} MB).'
        )
    _validate_checksum(checksum_sha256)
    if NoteImage.objects.filter(note_id=note.pk).count() >= config.max_images_per_note:
        raise ValidationError(too_many_message(config.max_images_per_note))


def start_upload(
    note: Note,
    *,
    filename: str,
    size: int,
    checksum_sha256: str,
    shrink: bool | None = None,
) -> UploadTicket:
    """Register a new image on `note` and presign its PUT. The caller must have checked that
    `note` belongs to the requesting user. `shrink` is the upload's "Shrink images" box; `None`
    follows the account's setting.

    Raises:
        Whatever `check_upload` raises.
    """
    check_upload(note, size=size, checksum_sha256=checksum_sha256)
    get_account(note.user)
    config = NotesSettings.load()
    image = NoteImage(
        note=note,
        user_id=note.user_id,
        filename=clean_filename(filename),
        size_bytes=size,
        sha256=checksum_sha256,
        uploaded=False,
        shrink_requested=shrinks_new_images(note.user_id) if shrink is None else bool(shrink),
    )
    with transaction.atomic():
        # The account lock is what the cap is counted under, so two starts can't both take the
        # last place; the note's state is read again under it.
        lock_account(note.user_id)
        locked = Note.objects.select_for_update().get(pk=note.pk)
        require_writable(locked)
        if is_frozen(locked.user_id):
            raise StorageFrozenError()
        if NoteImage.objects.filter(note=locked).count() >= config.max_images_per_note:
            raise ValidationError(too_many_message(config.max_images_per_note))
        image.note = locked
        image.save(force_insert=True)
    url = get_storage().presigned_put_url(
        image_key(note.user_id, image.pk),
        content_length=size,
        checksum_sha256=checksum_sha256,
    )
    return UploadTicket(
        image=image,
        url=url,
        headers={'x-amz-checksum-sha256': checksum_sha256},
        expires_in=PUT_URL_EXPIRES_SECONDS,
    )


def _discard(image: NoteImage) -> None:
    """Remove an upload that cannot be completed: the row first (a conditional delete on
    `uploaded=False`, the claim), then its object. If the row is still there and uploaded, another
    call completed it and its object is not ours to delete. Nothing was ever counted."""
    NoteImage.objects.filter(pk=image.pk, uploaded=False).delete()
    if not NoteImage.objects.filter(pk=image.pk).exists():
        delete_quietly(image_key(image.user_id, image.pk))


def discard_orphan_object(user_id: object, image_id: object) -> None:
    """Delete the object of an upload whose row no longer exists (the note was deleted, or the
    upload cancelled or abandoned, while the browser's PUT was in flight). The caller passes the
    requesting user's id, so this can only touch that user's own prefix; it does nothing while any
    row has that id."""
    if is_configured() and not NoteImage.objects.filter(pk=image_id).exists():
        delete_quietly(image_key(user_id, image_id))


def _read_back(storage, key: str, expected: int) -> bytes:
    """The object's bytes. Reading stops once there is more than `expected` (the caller refuses
    it), so memory stays bounded by the size the upload was allowed."""
    chunks: list[bytes] = []
    total = 0
    stream = storage.get_object_stream(key)
    try:
        while total <= expected and (chunk := stream.read(READ_CHUNK_BYTES)):
            chunks.append(chunk)
            total += len(chunk)
    finally:
        stream.close()
    return b''.join(chunks)


def _sha256(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode()


def _unreadable(image: NoteImage, exc: Exception, message: str) -> NoteImage:
    """The upload's object couldn't be read. A concurrent `complete_upload` that finished removes
    it (once the clean file is stored), so look at the row before calling it a failure."""
    current = NoteImage.objects.filter(pk=image.pk).first()
    if current is None:
        raise NoteImage.DoesNotExist('This upload no longer exists.') from exc
    if current.uploaded:
        return current
    raise ValidationError(message) from exc


def complete_upload(image: NoteImage) -> NoteImage:
    """Finish an upload after the client's PUT. Idempotent: completing a completed image returns
    it unchanged. The caller must have checked that `image` belongs to the requesting user.

    The stored file may be smaller than the upload: its metadata is removed (see the module
    docstring).

    Raises:
        ValidationError: the object isn't there (yet), can't be read back or the clean file can't
            be written (the row is kept, try again); it is not the size or SHA-256 declared, not
            an image, or one whose metadata can't be removed for sure (the object and the row are
            deleted); or, since the upload started, the note became read-only
            (`NoteLockedError`, `NoteTakenDownError` for those two) or the owner's image storage
            was paused (`StorageFrozenError`): the object and the row are deleted.
        StorageNotConfiguredError
        NoteImage.DoesNotExist: the row is gone (the note was deleted, or the upload cancelled or
            abandoned, meanwhile); any object found is deleted.
    """
    if image.uploaded:
        return image
    storage = get_storage()
    key = image.object_key

    try:
        info = storage.head_object(key)
    except (ClientError, BotoCoreError) as exc:
        return _unreadable(image, exc, NOT_UPLOADED_MESSAGE)
    if info.size != image.size_bytes:
        _discard(image)
        raise ValidationError(INCOMPLETE_MESSAGE)

    # The comparison never depends on S3 echoing a checksum: the bytes are hashed here.
    try:
        data = _read_back(storage, key, image.size_bytes)
    except READ_ERRORS as exc:
        return _unreadable(image, exc, 'The image could not be read back; try again.')
    if len(data) != image.size_bytes or _sha256(data) != image.sha256:
        _discard(image)
        raise ValidationError(INCOMPLETE_MESSAGE)

    config = NotesSettings.load()
    content_type = sniff_image_type(data[:IMAGE_SNIFF_BYTES])
    if content_type is None or content_type not in config.image_types():
        _discard(image)
        raise ValidationError(not_an_image_message(config))
    try:
        clean = image_metadata.strip_metadata(data, content_type)
    except image_metadata.UnstrippableImageError as exc:
        logger.warning('Note image %s: refused, could not remove its metadata: %s', image.pk, exc)
        _discard(image)
        raise ValidationError(UNCLEANABLE_MESSAGE) from exc
    dimensions = image_size(clean[:HEADER_BYTES])
    width, height = dimensions if dimensions is not None else (None, None)
    queue_shrink = shrinking.wanted(image.shrink_requested, content_type)
    fields: dict = {
        'uploaded': True,
        'content_type': content_type,
        'width': width,
        'height': height,
    }
    if queue_shrink:
        fields.update(shrinking.pending_fields())

    # The clean file goes in before the row says the upload is done, so the row never points at a
    # file that still has its metadata. Each call writes its own key: one that loses the race (or
    # is refused) deletes only what it wrote.
    stored_key = key
    if clean is not data:
        stored_key = clean_key(image.user_id, image.pk)
        try:
            storage.put_object(stored_key, clean, content_type=content_type)
        except (ClientError, BotoCoreError) as exc:
            delete_quietly(stored_key)
            raise ValidationError(NOT_SAVED_MESSAGE) from exc
        fields.update(file_key=stored_key, size_bytes=len(clean), sha256=_sha256(clean))

    refusal: ValidationError | None = None
    won = 0
    committed = False
    try:
        with transaction.atomic():
            lock_account(image.user_id)
            note = Note.objects.select_for_update().filter(pk=image.note_id).first()
            if note is not None:
                try:
                    require_writable(note)
                    # Storage may have been paused since the upload started (metering freezes
                    # under this same lock), and a paused account takes no new bytes.
                    if is_frozen(image.user_id):
                        raise StorageFrozenError()
                except ValidationError as exc:
                    refusal = exc
                else:
                    won = NoteImage.objects.filter(pk=image.pk, uploaded=False).update(**fields)
                    if won:
                        add_stored_bytes(image.user_id, len(clean))
                        if queue_shrink:
                            shrinking.queue_pending(image.pk, stored_key)
                        if stored_key != key:  # the upload, with its metadata, goes
                            transaction.on_commit(lambda: delete_quietly(key))
        committed = bool(won)
    finally:
        if not committed and stored_key != key:
            delete_quietly(stored_key)
    if committed:
        for column, value in fields.items():
            setattr(image, column, value)
        return image
    if refusal is not None:
        _discard(image)
        raise refusal
    current = NoteImage.objects.filter(pk=image.pk).first()
    if current is None:  # deleted meanwhile: don't leave its object behind
        delete_quietly(image_key(image.user_id, image.pk))
        raise NoteImage.DoesNotExist('This upload no longer exists.')
    return current  # completed by a concurrent call


def cancel_upload(image: NoteImage) -> None:
    """Remove a pending upload the user gave up on: its row (so it stops counting toward the
    note's cap) and then its object, if the PUT landed.

    Raises:
        ValidationError: the image is already uploaded (delete it instead).
    """
    if image.uploaded:
        raise ValidationError(ALREADY_ATTACHED_MESSAGE)
    claimed = NoteImage.objects.filter(pk=image.pk, uploaded=False).delete()[0]
    if claimed:
        delete_quietly(image_key(image.user_id, image.pk))
    elif NoteImage.objects.filter(pk=image.pk).exists():
        raise ValidationError(ALREADY_ATTACHED_MESSAGE)


def abandon_uploads(*, older_than: timedelta = ABANDONED_AFTER) -> int:
    """Remove uploads started but never completed within `older_than`: their rows (claimed first,
    so a `complete` arriving late finds none), then their objects. One bad row is logged and
    skipped. Returns how many were removed. Does nothing while images aren't set up."""
    if not is_configured():
        return 0
    cutoff = timezone.now() - older_than
    removed = 0
    for image in NoteImage.objects.filter(uploaded=False, created_at__lte=cutoff):
        try:
            claimed = NoteImage.objects.filter(pk=image.pk, uploaded=False).delete()[0]
            if claimed:
                removed += claimed
                get_storage().delete_object(image_key(image.user_id, image.pk))
        except Exception:
            logger.exception('Failed to clean up abandoned note image upload %s', image.pk)
    return removed


# -- Deleting -------------------------------------------------------------------------------------


def delete_image(image: NoteImage) -> None:
    """Delete one image: its objects (the file and, while it is kept, the original), then its row,
    subtracting its bytes from the account's storage. Deleting one that is already gone is a
    no-op. The note's text is left as it is: the reference shows its alt text.

    Raises:
        ImageStorageError: the bucket failed; nothing was changed.
        StorageNotConfiguredError
    """
    fresh = NoteImage.objects.filter(pk=image.pk).first()
    if fresh is None:
        return
    storage = get_storage()
    # The upload's own key too: normally gone once the clean file was stored, but its PUT URL
    # outlives the completion.
    deleted = list(dict.fromkeys([*fresh.object_keys, image_key(fresh.user_id, fresh.pk)]))
    try:
        for key in deleted:
            storage.delete_object(key)
    except STORAGE_ERRORS as exc:
        logger.exception('Could not delete note image %s', fresh.pk)
        raise ImageStorageError(DELETE_FAILED_MESSAGE) from exc
    with transaction.atomic():
        lock_account(fresh.user_id)  # first, as every write that moves `stored_bytes` does
        current = NoteImage.objects.select_for_update().filter(pk=image.pk).first()
        if current is None:
            return
        current.delete()
        if current.uploaded:
            add_stored_bytes(current.user_id, -current.stored_size)
        # A shrink that landed between the read above and the lock moved the file to a new key.
        late = [key for key in current.object_keys if key not in deleted]
        if late:
            transaction.on_commit(lambda: delete_quietly(*late))


# -- Reading --------------------------------------------------------------------------------------


def list_images(note: Note) -> list[NoteImage]:
    """The note's uploaded images, oldest first."""
    return list(NoteImage.objects.filter(note_id=note.pk, uploaded=True))


def used_ids(note: Note) -> set[UUID]:
    """The ids of the images the note's text shows."""
    return set(image_files.referenced_ids(note.content))


def with_image_count(queryset: QuerySet) -> QuerySet:
    """Annotate `image_count` (uploaded images) on a queryset of notes: one subquery column."""
    counts = (
        NoteImage.objects.filter(note=OuterRef('pk'), uploaded=True)
        .order_by()
        .values('note')
        .annotate(total=Count('pk'))
        .values('total')
    )
    return queryset.annotate(image_count=Coalesce(Subquery(counts), 0))


def download_url(image: NoteImage, *, original: bool = False) -> str:
    """A short-lived URL that downloads the image (`original=True`: the kept original of a shrunk
    one, under the name it would be restored to).

    Raises:
        StorageNotConfiguredError, StorageFrozenError, ValidationError (the upload never
        completed, or no original is kept).
    """
    if not is_configured():
        raise StorageNotConfiguredError()
    if is_frozen(image.user_id):
        raise StorageFrozenError()
    if not image.uploaded:
        raise ValidationError(NOT_UPLOADED_MESSAGE)
    if original:
        if not image.kept_file_key:
            raise ValidationError(shrinking.NO_ORIGINAL_MESSAGE)
        return get_storage().presigned_get_url(
            image.kept_file_key,
            shrinking.original_name(image),
            GET_URL_EXPIRES_SECONDS,
            disposition='attachment',
            content_type=image.kept_content_type or None,
        )
    return get_storage().presigned_get_url(
        image.object_key,
        image.filename or 'image',
        GET_URL_EXPIRES_SECONDS,
        disposition='attachment',
        content_type=image.content_type or None,
    )


def _inline_url(image: NoteImage, *, shared: bool = False) -> str:
    """A presigned URL that shows a displayable image (its sniffed type, never anything else)."""
    expires = SHARED_URL_EXPIRES_SECONDS if shared else GET_URL_EXPIRES_SECONDS
    return get_storage().presigned_get_url(
        image.object_key,
        image.filename or 'image',
        expires,
        disposition='inline',
        content_type=image.content_type,
        cache_control='no-store, private' if shared else f'private, max-age={expires}',
    )


def display_url(image: NoteImage, *, shared: bool = False) -> str:
    """The URL the image endpoints redirect to. `shared` is for a shared note: it lasts only
    `SHARED_URL_EXPIRES_SECONDS` and is never cached.

    Raises:
        ValidationError: there is nothing to show (not uploaded, a HEIC still to be converted,
            images not set up or the owner's storage paused). Nothing is signed then.
    """
    if not is_configured() or not image.is_displayable or is_frozen(image.user_id):
        raise ValidationError(NOT_AVAILABLE_MESSAGE)
    return _inline_url(image, shared=shared)


# -- Showing them in the note -----------------------------------------------------------------


class NoteImageResolver:
    """The `image_resolver` of `apps.core.markdown.render` for one note: of the ids a text
    mentions, the note's own uploaded images a browser can draw, as `url_for` addresses them.
    Nothing while images aren't set up or the owner's storage is paused."""

    #: A Django template passes it on to the `render_note` tag instead of calling it.
    do_not_call_in_templates = True

    def __init__(
        self, note: Note, url_for: Callable[[NoteImage], str], *, presigned: bool = False
    ) -> None:
        self.note = note
        self.url_for = url_for
        self.presigned = presigned

    def __call__(self, ids: list[str]) -> dict[str, ImageInfo]:
        wanted: list[UUID] = []
        for item in ids:
            try:
                wanted.append(UUID(item))
            except ValueError:
                continue
        if not wanted or not is_configured() or is_frozen(self.note.user_id):
            return {}
        rows = NoteImage.objects.filter(
            note_id=self.note.pk,
            uploaded=True,
            content_type__in=DISPLAYABLE_TYPES,
            pk__in=wanted,
        )
        return {
            str(row.pk): ImageInfo(
                self.url_for(row), width=row.width, height=row.height, presigned=self.presigned
            )
            for row in rows
        }


def owner_url(image: NoteImage) -> str:
    """The owner's address of an image: a path that redirects to a fresh presigned URL."""
    path = reverse('notes:image', args=[image.note_id, image.pk])
    return f'{path}?v={image.cache_version}'


def owner_resolver(note: Note) -> NoteImageResolver:
    return NoteImageResolver(note, owner_url)


def shared_resolver(link: ShareLink) -> NoteImageResolver:
    """For the shared pages of `link`: paths under `/n/<code>/`, which work only while the link
    does."""

    def url_for(image: NoteImage) -> str:
        path = reverse('n:image', args=[link.code, str(image.pk)])
        return f'{path}?v={image.cache_version}'

    return NoteImageResolver(link.note, url_for)


def presigned_resolver(note: Note) -> NoteImageResolver:
    """For the API's `content_html`: a client with no session can't follow a site path."""
    return NoteImageResolver(note, _inline_url, presigned=True)
