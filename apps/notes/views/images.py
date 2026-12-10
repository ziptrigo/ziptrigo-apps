"""The images of a note on the owner's pages (issue #407).

The editor's upload script coordinates with Django over JSON while the browser sends each file
straight to S3 with a presigned PUT, like To-do's attachments:

1. `POST /notes/<note>/images/start/` with the file's name, size and base64 SHA-256 -> a presigned
   URL and the headers its signature binds.
2. The browser PUTs the file there.
3. `POST /notes/<note>/images/<image>/complete/` -> verified and counted; the answer carries the
   Markdown `reference` the script inserts into the text.

A cancelled upload is `.../cancel/`. Statuses of those: 422 for a refusal (a frozen account with
`frozen` and a `top_up_url`, a locked note with a `top_up_url`), 503 while images aren't set up,
404 for another user's note or image, 429 over the limit. `NOTES_UPLOAD_USER` is spent only after
every refusal that needs no write; `NOTES_UPLOAD_COMPLETE_USER` first, since each call is an S3
request even for an object that never arrived.

`GET /notes/<note>/images/<image>/` is the `src` of the `<img>`: a redirect to a fresh presigned
inline URL, answered as an image would be (a plain 404 for anything that can't be shown, a JSON 429
over `NOTES_IMAGE_USER`), never with a message on a page. The note page's Images section downloads,
deletes, shrinks and undoes.
"""

import json
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core import ratelimit
from apps.core.htmx import hx_redirect, is_htmx
from apps.core.json_numbers import whole_number

from ..models import Note, NoteImage, NotesSettings
from ..services import (
    ImageStorageError,
    StorageFrozenError,
    StorageNotConfiguredError,
    get_account,
    images,
    shrinking,
    storage,
)
from ..services.errors import NoteLockedError
from .common import credits_url, limited, owned_note, refuse, validation_lines

#: Where a refused action's message goes on the note page.
MSG_SLOT = '#image-msg'

#: How long a browser may reuse the redirect of an image: two thirds of the presigned URL's
#: lifetime, so a cached redirect never outlives its URL.
IMAGE_CACHE_SECONDS = storage.GET_URL_EXPIRES_SECONDS * 2 // 3


# -- Context ----------------------------------------------------------------------------------------


def _section_context(note: Note) -> dict:
    """What every row of the Images section needs, whichever image it shows."""
    return {
        'note': note,
        'images_frozen': get_account(note.user).is_frozen,
        'images_available': storage.is_configured(),
    }


def _row(image: NoteImage, section: dict, used: set[UUID], *, polls: int) -> dict:
    frozen = section['images_frozen']
    return {
        'image': image,
        'used': image.pk in used,
        'reference': images.reference_for(image),
        'shrink': shrinking.describe(image, section['note'], frozen=frozen, polls=polls),
        'thumbnail': images.owner_url(image)
        if section['images_available'] and not frozen and image.is_displayable
        else '',
    }


def image_rows(note: Note) -> dict:
    """What the Images section needs."""
    section = _section_context(note)
    used = images.used_ids(note)
    rows = [_row(image, section, used, polls=0) for image in images.list_images(note)]
    return section | {'image_rows': rows}


def upload_context(note: Note | None) -> dict:
    """What the editor's image controls need: `state` is `new` (save the note first),
    `unavailable` (images aren't set up on this site), `frozen`, or `ready` with the upload's
    addresses and limits."""
    if not storage.is_configured():
        return {'state': 'unavailable'}
    if note is None:
        return {'state': 'new'}
    account = get_account(note.user)
    if account.is_frozen:
        return {'state': 'frozen'}
    config = NotesSettings.load()
    placeholder = '00000000-0000-0000-0000-000000000000'
    return {
        'state': 'ready',
        'start_url': reverse('notes:image-start', args=[note.pk]),
        'complete_url': reverse('notes:image-complete', args=[note.pk, placeholder]),
        'cancel_url': reverse('notes:image-cancel', args=[note.pk, placeholder]),
        'placeholder': placeholder,
        'max_bytes': config.max_image_bytes,
        'shrink': account.shrink_new_images,
    }


# -- Showing and downloading ------------------------------------------------------------------------


def _owned_image(
    request: AuthenticatedHttpRequest, note_id: UUID, image_id: UUID, *, uploaded: bool = True
) -> tuple[Note, NoteImage]:
    """The requester's image of their note, or a 404. By default only an uploaded one."""
    note = owned_note(request, note_id)
    queryset = NoteImage.objects.filter(note=note, user=request.user)
    if uploaded:
        queryset = queryset.filter(uploaded=True)
    image = get_object_or_404(queryset, pk=image_id)
    image.note = note
    return note, image


@login_required
@require_GET
def note_image(request: AuthenticatedHttpRequest, note_id: UUID, image_id: UUID) -> HttpResponse:
    """A redirect to a fresh presigned inline URL: the `src` of the image."""
    _, image = _owned_image(request, note_id, image_id)
    try:
        url = images.display_url(image)
    except ValidationError as exc:  # not displayable, or images paused: nothing was signed
        raise Http404(exc.messages[0]) from exc
    result = ratelimit.hit_user(request.user, 'NOTES_IMAGE_USER')
    if not result.allowed:
        return ratelimit.json_response(result)
    response = redirect(url)
    response['Cache-Control'] = f'private, max-age={IMAGE_CACHE_SECONDS}'
    return response


@login_required
@require_GET
def note_image_download(
    request: AuthenticatedHttpRequest, note_id: UUID, image_id: UUID
) -> HttpResponse:
    """Redirect to a fresh presigned download URL (`?original=1`: the kept original of a shrunk
    image). While storage is paused, or when no original is kept any more: back to the note, with a
    message."""
    note, image = _owned_image(request, note_id, image_id)
    try:
        url = images.download_url(image, original=request.GET.get('original') == '1')
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect(reverse('notes:note', args=[note.pk]))
    if (response := limited(request, 'NOTES_IMAGE_USER')) is not None:
        return response
    response = redirect(url)
    response['Cache-Control'] = 'no-store, private'
    return response


# -- Uploading --------------------------------------------------------------------------------------


def _json_body(request: HttpRequest) -> dict:
    try:
        body = json.loads(request.body or b'{}')
    except json.JSONDecodeError, UnicodeDecodeError:
        return {}
    return body if isinstance(body, dict) else {}


def _refusal(exc: ValidationError) -> JsonResponse:
    """A refused upload as the script reads it."""
    data: dict = {'error': exc.messages[0]}
    if isinstance(exc, StorageNotConfiguredError):
        return JsonResponse({**data, 'unavailable': True}, status=503)
    if isinstance(exc, StorageFrozenError):
        data.update(frozen=True, top_up_url=credits_url())
    elif isinstance(exc, NoteLockedError):
        data['top_up_url'] = credits_url()
    return JsonResponse(data, status=422)


@login_required
@require_POST
def note_image_start(request: AuthenticatedHttpRequest, note_id: UUID) -> HttpResponse:
    note = owned_note(request, note_id)
    body = _json_body(request)
    size = whole_number(body.get('size', 0))
    if size is None or size < 0:
        return JsonResponse({'error': 'The file size must be a whole number of bytes.'}, status=422)
    checksum = str(body.get('checksum_sha256', ''))
    try:
        images.check_upload(note, size=size, checksum_sha256=checksum)
    except ValidationError as exc:
        return _refusal(exc)
    limit = ratelimit.hit_user(request.user, 'NOTES_UPLOAD_USER')
    if not limit.allowed:
        return ratelimit.json_response(limit)
    try:
        ticket = images.start_upload(
            note,
            filename=str(body.get('name', '')),
            size=size,
            checksum_sha256=checksum,
            # The "Shrink images" box; anything but true/false follows the account.
            shrink=body['shrink'] if isinstance(body.get('shrink'), bool) else None,
        )
    except ValidationError as exc:
        return _refusal(exc)
    return JsonResponse(
        {
            'image_id': str(ticket.image.pk),
            'url': ticket.url,
            'headers': ticket.headers,
            'expires_in': ticket.expires_in,
        },
        status=201,
    )


@login_required
@require_POST
def note_image_complete(
    request: AuthenticatedHttpRequest, note_id: UUID, image_id: UUID
) -> HttpResponse:
    limit = ratelimit.hit_user(request.user, 'NOTES_UPLOAD_COMPLETE_USER')
    if not limit.allowed:
        return ratelimit.json_response(limit)
    try:
        _, image = _owned_image(request, note_id, image_id, uploaded=False)
        image = images.complete_upload(image)
    except Http404, NoteImage.DoesNotExist:
        # The row (or its note) is gone: a PUT that landed afterwards must not stay behind.
        images.discard_orphan_object(request.user.pk, image_id)
        return JsonResponse({'error': 'This upload no longer exists.'}, status=404)
    except ValidationError as exc:
        return _refusal(exc)
    return JsonResponse(
        {
            'ok': True,
            'image_id': str(image.pk),
            'filename': image.filename,
            'size_bytes': image.size_bytes,
            'reference': images.reference_for(image),
        }
    )


@login_required
@require_POST
def note_image_cancel(
    request: AuthenticatedHttpRequest, note_id: UUID, image_id: UUID
) -> HttpResponse:
    """Drop a pending upload (the script's Cancel button). `ok` for one that is already gone; a
    finished image is a 422 (delete it from the note page instead)."""
    note = owned_note(request, note_id)
    image = NoteImage.objects.filter(pk=image_id, note=note, user=request.user).first()
    if image is not None and image.uploaded:
        return JsonResponse({'error': images.ALREADY_ATTACHED_MESSAGE}, status=422)
    limit = ratelimit.hit_user(request.user, 'NOTES_EDIT_USER')
    if not limit.allowed:
        return ratelimit.json_response(limit)
    if image is None:
        images.discard_orphan_object(request.user.pk, image_id)
        return JsonResponse({'ok': True})
    try:
        images.cancel_upload(image)
    except ValidationError as exc:
        return JsonResponse({'error': exc.messages[0]}, status=422)
    return JsonResponse({'ok': True})


# -- The Images section -----------------------------------------------------------------------------


def _section_url(note: Note) -> str:
    return reverse('notes:note', args=[note.pk]) + '#note-images'


@login_required
@require_POST
def note_image_delete(
    request: AuthenticatedHttpRequest, note_id: UUID, image_id: UUID
) -> HttpResponse:
    """Delete an image (from the confirmation modal): the objects and the row, and its bytes stop
    being billed. The text is left as it is. A site without image storage refuses it before
    `NOTES_EDIT_USER` is spent."""
    note, image = _owned_image(request, note_id, image_id)
    if not storage.is_configured():
        messages.error(request, StorageNotConfiguredError().messages[0])
        return hx_redirect(request, _section_url(note))
    if (response := limited(request, 'NOTES_EDIT_USER')) is not None:
        return response
    try:
        images.delete_image(image)
    except ImageStorageError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, f'Removed {image.filename}.')
    return hx_redirect(request, _section_url(note))


def _after_action(request: AuthenticatedHttpRequest, note: Note, message: str) -> HttpResponse:
    """The re-rendered section for htmx, else a flash message and back to it."""
    if is_htmx(request):
        return render(
            request, 'notes/partials/images.html', image_rows(note) | {'clear_image_msg': True}
        )
    messages.success(request, message)
    return redirect(_section_url(note))


@login_required
@require_POST
def note_image_shrink(
    request: AuthenticatedHttpRequest, note_id: UUID, image_id: UUID
) -> HttpResponse:
    """The **Shrink** button: every refusal that needs no write first, then `NOTES_SHRINK_USER`."""
    note, image = _owned_image(request, note_id, image_id)
    back = _section_url(note)
    try:
        if not storage.is_configured():
            raise StorageNotConfiguredError()
        shrinking.check_shrink(image, note)
    except ValidationError as exc:
        return refuse(request, validation_lines(exc), retarget=MSG_SLOT, fallback=back)
    if (response := limited(request, 'NOTES_SHRINK_USER', retarget=MSG_SLOT)) is not None:
        return response
    try:
        shrinking.request_shrink(image)
    except ValidationError as exc:
        return refuse(request, validation_lines(exc), retarget=MSG_SLOT, fallback=back)
    return _after_action(request, note, 'Shrinking the image. This takes a moment.')


@login_required
@require_POST
def note_image_shrink_undo(
    request: AuthenticatedHttpRequest, note_id: UUID, image_id: UUID
) -> HttpResponse:
    """Put the kept original back. No rate limit: one owner-only write of one row. Allowed while
    storage is paused (it only lowers what is stored)."""
    note, image = _owned_image(request, note_id, image_id)
    back = _section_url(note)
    try:
        if not storage.is_configured():
            raise StorageNotConfiguredError()
        shrinking.undo(image)
    except ValidationError as exc:
        return refuse(request, validation_lines(exc), retarget=MSG_SLOT, fallback=back)
    return _after_action(request, note, 'The original image is back.')


@login_required
@require_GET
def note_image_row(
    request: AuthenticatedHttpRequest, note_id: UUID, image_id: UUID
) -> HttpResponse:
    """One image's row, fetched by a row whose shrink is pending until it is done (`polls`, capped).
    Opened directly it goes to the note page."""
    note, image = _owned_image(request, note_id, image_id)
    if not is_htmx(request):
        return redirect(_section_url(note))
    try:
        polls = max(int(request.GET.get('polls', '0')), 0)
    except ValueError:
        polls = 0
    # This image only: a note can have 50, and every pending one asks every 3 seconds.
    section = _section_context(note)
    row = _row(image, section, images.used_ids(note), polls=polls)
    return render(request, 'notes/partials/image_row.html', section | {'row': row})
