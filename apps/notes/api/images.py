"""The image endpoints (`/api/notes/notes/{id}/images`, issue #407): the API/CLI twin of the
editor's upload script and the note page's Images section, sharing their rules and rate limits.

1. `POST /notes/{id}/images` registers the file and returns a presigned `PUT` URL.
2. The client `PUT`s the bytes to it with the returned headers.
3. `POST /notes/{id}/images/{image_id}/complete` verifies the object (size, SHA-256 and that it is
   an image), removes its location, camera and other metadata, and counts it: only then is it the
   note's, and billed as storage.
4. The client puts the image's `reference` in the note's content (`PATCH /notes/{id}`).

A client that gives up between 1 and 3 deletes the image (`DELETE`): a pending upload counts
toward the note's cap until then, or until it is abandoned after 24 hours.
"""

from uuid import UUID

from django.http import Http404
from django.shortcuts import get_object_or_404
from ninja.errors import HttpError

from ..models import Note, NoteImage
from ..schemas import (
    NoteImageListSchema,
    NoteImageSchema,
    NoteImageUploadStartSchema,
    NoteImageUploadTicketSchema,
    NoteImageUrlSchema,
)
from ..services import StorageNotConfiguredError, images, shrinking, storage
from .common import charge, image_data, mapped_errors, owned_note
from .router import router


def _owned_image(note: Note, image_id: UUID, *, uploaded: bool | None = True) -> NoteImage:
    """The image of the caller's note, or a 404. By default only an uploaded one; `None` takes
    one still uploading too."""
    queryset = NoteImage.objects.filter(note=note, user=note.user_id)
    if uploaded is not None:
        queryset = queryset.filter(uploaded=uploaded)
    image = get_object_or_404(queryset, pk=image_id)
    image.note = note
    return image


def _answer(note: Note, image: NoteImage) -> dict:
    return image_data(image, used=image.pk in images.used_ids(note))


@router.get('/notes/{note_id}/images', response=NoteImageListSchema)
def list_images(request, note_id: UUID):
    """The note's images, oldest first, used in the text or not."""
    note = owned_note(request, note_id)
    rows = images.list_images(note)
    used = images.used_ids(note)
    return {'count': len(rows), 'results': [image_data(row, used=row.pk in used) for row in rows]}


@router.post('/notes/{note_id}/images', response={201: NoteImageUploadTicketSchema})
def start_image_upload(request, note_id: UUID, payload: NoteImageUploadStartSchema):
    """Start adding an image to one of your notes. 400 for an empty or too large file
    (`max_image_bytes`), a note that already has `max_images_per_note`, a malformed checksum or a
    note in the Trash; 402 while the note is locked or your image storage is paused; 409 for a note
    taken down; 503 when images aren't set up on the site. A refused request spends none of the
    budget (`NOTES_UPLOAD_USER`)."""
    note = owned_note(request, note_id)
    with mapped_errors():
        images.check_upload(note, size=payload.size, checksum_sha256=payload.checksum_sha256)
        charge(request, 'NOTES_UPLOAD_USER')
        ticket = images.start_upload(
            note,
            filename=payload.filename,
            size=payload.size,
            checksum_sha256=payload.checksum_sha256,
            shrink=payload.shrink,
        )
    return 201, {
        'image_id': ticket.image.pk,
        'url': ticket.url,
        'headers': ticket.headers,
        'expires_in': ticket.expires_in,
    }


@router.post('/notes/{note_id}/images/{image_id}/complete', response=NoteImageSchema)
def complete_image_upload(request, note_id: UUID, image_id: UUID):
    """Finish an upload after the `PUT`. Idempotent.

    **The location, camera and other metadata stored in the file are removed**, without
    re-compressing the picture (its orientation and colour profile stay), so `size_bytes` can be
    smaller than what you uploaded.

    400 if the object isn't there yet or can't be read back or saved (try again), or if it was
    rejected (wrong size or checksum, not a JPEG, PNG, WebP, GIF or HEIC image, or one whose
    metadata can't be removed for sure, such as a damaged file: the upload is discarded); 404 if
    the upload no longer exists. The upload is also discarded when, since it started, the note was moved to the Trash (400) or
    locked (402), taken down (409), or your image storage was paused (402). The note's text is not
    changed: add `reference` to it."""
    charge(request, 'NOTES_UPLOAD_COMPLETE_USER')
    try:
        note = owned_note(request, note_id)
        image = _owned_image(note, image_id, uploaded=None)
        with mapped_errors():
            image = images.complete_upload(image)
    except Http404, NoteImage.DoesNotExist:
        # The row (or its note) is gone: a PUT that landed afterwards must not stay behind.
        images.discard_orphan_object(request.auth.pk, image_id)
        raise HttpError(404, 'This upload no longer exists.') from None
    return _answer(note, image)


@router.get('/notes/{note_id}/images/{image_id}/url', response=NoteImageUrlSchema)
def image_url(request, note_id: UUID, image_id: UUID, original: bool = False):
    """A short-lived URL that downloads the image; `original=true` the **original of an image that
    was shrunk**, while it is still kept (400 once it is gone). 402 while your image storage is
    paused, 503 when images aren't set up. Never cache the URL; ask again."""
    note = owned_note(request, note_id)
    image = _owned_image(note, image_id)
    with mapped_errors():
        url = images.download_url(image, original=original)
    charge(request, 'NOTES_IMAGE_USER')
    return {
        'url': url,
        'filename': shrinking.original_name(image) if original else image.filename,
        'expires_in': storage.GET_URL_EXPIRES_SECONDS,
    }


@router.delete('/notes/{note_id}/images/{image_id}', response={204: None})
def delete_image(request, note_id: UUID, image_id: UUID):
    """Delete an image: its file (and kept original), and its bytes stop being billed. The note's
    text is left as it is, so a reference to it shows its description instead. Allowed whatever
    the note's state and while storage is paused. On an upload that was not completed it cancels
    it. 503 when images aren't set up on the site (nothing of the rate limit is spent) or the file
    could not be removed (try again)."""
    note = owned_note(request, note_id)
    image = _owned_image(note, image_id, uploaded=None)
    with mapped_errors():
        if image.uploaded:
            _require_storage()
    charge(request, 'NOTES_EDIT_USER')
    with mapped_errors():
        if image.uploaded:
            images.delete_image(image)
        else:
            images.cancel_upload(image)
    return 204, None


@router.post('/notes/{note_id}/images/{image_id}/shrink', response=NoteImageSchema)
def shrink_image(request, note_id: UUID, image_id: UUID):
    """Shrink an image that was uploaded without it (or whose shrink failed or was undone): it is
    queued and the answer is the image with `shrink.state` `pending`. 400 when it can't be shrunk
    (the message says why) or the note is in the Trash, 402 while it is locked, 409 when taken
    down. Spends `NOTES_SHRINK_USER`, after those."""
    note = owned_note(request, note_id)
    image = _owned_image(note, image_id)
    with mapped_errors():
        _require_storage()
        shrinking.check_shrink(image, note)
        charge(request, 'NOTES_SHRINK_USER')
        shrinking.request_shrink(image)
    return _answer(note, _owned_image(note, image_id))


@router.post('/notes/{note_id}/images/{image_id}/shrink/undo', response=NoteImageSchema)
def undo_image_shrink(request, note_id: UUID, image_id: UUID):
    """Put the original of a shrunk image back while it is kept. 400 when no original is kept,
    when the original is a HEIC (a browser can't show it: download it instead) or the note is in
    the Trash; 402 while it is locked, 409 when taken down. Not rate limited, and allowed while
    storage is paused."""
    note = owned_note(request, note_id)
    image = _owned_image(note, image_id)
    with mapped_errors():
        _require_storage()
        shrinking.undo(image)
    return _answer(note, _owned_image(note, image_id))


def _require_storage() -> None:
    if not storage.is_configured():
        raise StorageNotConfiguredError()
