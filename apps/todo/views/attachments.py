"""Attachments on the task page (issue #184).

The browser sends each file straight to S3 with a presigned PUT and only coordinates with Django
over JSON (so, like Receipts' upload views, `start` and `complete` answer JSON rather than HTMX
partials):

1. `POST /todo/<n>/attachments/start/` with the file's name, size, type and base64 SHA-256 -> a
   presigned URL plus the headers the signature binds (`services.attachments.start_upload`).
2. The browser PUTs the file to that URL.
3. `POST /todo/<n>/attachments/<id>/complete/` -> the object is verified and counted
   (`services.attachments.complete_upload`).

A pending upload the user cancels is removed by `POST /todo/<n>/attachments/<id>/cancel/`
(`cancel_upload`, `TODO_EDIT_USER`), so it stops counting toward the task's cap; it is idempotent
(an upload that is already gone is `ok`) and refuses a file that is already attached.

Statuses of the JSON endpoints: 422 for a refused file (size, the cap, the task's state, the
checksum, a task in the trash) *and* for a frozen account (with `frozen` and a `top_up_url`, which the script shows as a
"Top up" link: htmx is not involved, so there is no 402 to avoid), 429 from `TODO_UPLOAD_USER`
(start) or `TODO_UPLOAD_COMPLETE_USER` (complete), 404 for another user's task or attachment, and
for an upload whose row is gone (the task was deleted, or the upload cancelled or abandoned,
meanwhile): `complete` then also deletes any object the browser's PUT left behind.

Renaming (`POST /todo/attachments/<id>/rename/`, the row's Rename) edits the name without its
extension, which stays (`services.attachments.rename_attachment`); it answers the re-rendered
list, a refusal a 422 into `#attachment-msg`. A comment's files are renamed from the comment's
edit form instead.

Downloading redirects to a short-lived presigned URL (`?inline=1` for "Open", honoured only for a
sniffed image or PDF; `?original=1` for the kept original of a shrunk image); removing is a plain
POST from the shared confirmation modal, redirecting back with a flash message.

Shrinking (issue #403): `start` takes an optional `shrink` (the upload's "Shrink images" box; left
out it follows the account's setting). `POST /todo/attachments/<id>/shrink/` (the row's Shrink,
`TODO_SHRINK_USER`, charged after every refusal that needs no write) and `.../shrink/undo/` answer
the re-rendered list for htmx (`ctx=list`), else a flash and a redirect back; a pending file's row
asks `GET /todo/attachments/<id>/row/` every 3 seconds until it is done.
"""

import json
import logging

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

from ..models import Attachment, Task, TodoSettings
from ..services import attachments, get_account, shrinking
from ..services.errors import AccountFrozenError
from ..services.storage import GET_URL_EXPIRES_SECONDS
from .common import (
    announces_change,
    credits_url,
    limited,
    owned_task,
    refuse,
    validation_lines,
)

logger = logging.getLogger(__name__)

#: Where a refused rename's message goes on the task page.
MSG_SLOT = '#attachment-msg'


def attachments_context(request: AuthenticatedHttpRequest, task: Task) -> dict:
    """What `todo/partials/attachments.html` needs: the task's uploaded attachments, and whether
    this task takes new ones."""
    return {
        'attachments': list(
            Attachment.objects.filter(task=task, uploaded=True, for_comment=False).order_by(
                'created_at', 'id'
            )
        ),
        **_flags(request, task),
    }


def _flags(request: AuthenticatedHttpRequest, task: Task) -> dict:
    """What the attachment partials need besides the files themselves."""
    config = TodoSettings.load()
    account = get_account(request.user)
    return {
        'task': task,
        'attachments_can_upload': not task.is_trashed and not task.is_completed,
        'attachments_can_rename': not task.is_trashed,
        'attachments_frozen': account.is_frozen,
        'attachments_max_bytes': config.max_attachment_bytes,
        'attachments_max_files': config.max_attachments_per_task,
        'attachments_shrink_default': account.shrink_new_images,
        'comment_files_frozen': account.is_frozen,
    }


def _json_body(request: HttpRequest) -> dict:
    try:
        body = json.loads(request.body or b'{}')
    except json.JSONDecodeError, UnicodeDecodeError:
        return {}
    return body if isinstance(body, dict) else {}


def _owned_attachment(request: AuthenticatedHttpRequest, attachment_id: object) -> Attachment:
    return get_object_or_404(
        Attachment.objects.select_related('task', 'user'),
        pk=attachment_id,
        user=request.user,
        uploaded=True,
    )


def _frozen_response(exc: AccountFrozenError) -> JsonResponse:
    return JsonResponse(
        {'error': exc.messages[0], 'frozen': True, 'top_up_url': credits_url()}, status=422
    )


@login_required
@require_POST
def attachment_start(request: AuthenticatedHttpRequest, number: int) -> HttpResponse:
    limit = ratelimit.hit_user(request.user, 'TODO_UPLOAD_USER')
    if not limit.allowed:
        return ratelimit.json_response(limit)

    task = owned_task(request, number)
    body = _json_body(request)
    name = str(body.get('name', ''))
    size = whole_number(body.get('size', 0))
    if size is None or size < 0:
        return JsonResponse({'error': 'The file size must be a whole number of bytes.'}, status=422)

    try:
        ticket = attachments.start_upload(
            task,
            filename=name,
            size=size,
            declared_type=str(body.get('content_type', '')),
            checksum_sha256=str(body.get('checksum_sha256', '')),
            for_comment=body.get('for_comment') is True,
            # The upload's "Shrink images" box; anything but true/false follows the account.
            shrink=body['shrink'] if isinstance(body.get('shrink'), bool) else None,
        )
    except AccountFrozenError as exc:
        return _frozen_response(exc)
    except ValidationError as exc:
        return JsonResponse({'error': exc.messages[0]}, status=422)

    return JsonResponse(
        {
            'attachment_id': str(ticket.attachment.pk),
            'url': ticket.url,
            'headers': ticket.headers,
            'expires_in': ticket.expires_in,
        },
        status=201,
    )


@login_required
@require_POST
def attachment_complete(
    request: AuthenticatedHttpRequest, number: int, attachment_id: str
) -> HttpResponse:
    # Each call is an S3 HEAD, and an attachment whose object never arrived stays `uploaded=False`,
    # so `complete` is not bounded by `start`: it has its own (looser) per-user rule, charged first.
    limit = ratelimit.hit_user(request.user, 'TODO_UPLOAD_COMPLETE_USER')
    if not limit.allowed:
        return ratelimit.json_response(limit)

    try:
        task = owned_task(request, number, trashed=None)
        attachment = get_object_or_404(Attachment, pk=attachment_id, task=task, user=request.user)
        attachment = attachments.complete_upload(attachment)
    except Http404, Attachment.DoesNotExist:
        # The row (or its task) is gone: a PUT that landed afterwards must not stay behind.
        attachments.discard_orphan_object(request.user.pk, attachment_id)
        return JsonResponse({'error': 'This upload no longer exists.'}, status=404)
    except ValidationError as exc:
        return JsonResponse({'error': exc.messages[0]}, status=422)
    return JsonResponse(
        {
            'ok': True,
            'attachment_id': str(attachment.pk),
            'filename': attachment.filename,
            'size_bytes': attachment.size_bytes,
        }
    )


@login_required
@require_POST
def attachment_cancel(
    request: AuthenticatedHttpRequest, number: int, attachment_id: str
) -> HttpResponse:
    """Drop a pending upload (the upload script's Cancel button): its row and its object, if the
    PUT landed. Answers `ok` for one that is already gone; a completed file is a 422 (remove it
    instead)."""
    limit = ratelimit.hit_user(request.user, 'TODO_EDIT_USER')
    if not limit.allowed:
        return ratelimit.json_response(limit)
    task = owned_task(request, number, trashed=None)
    attachment = Attachment.objects.filter(pk=attachment_id, task=task, user=request.user).first()
    if attachment is None:
        attachments.discard_orphan_object(request.user.pk, attachment_id)
        return JsonResponse({'ok': True})
    try:
        attachments.cancel_upload(attachment)
    except ValidationError as exc:
        return JsonResponse({'error': exc.messages[0]}, status=422)
    return JsonResponse({'ok': True})


@login_required
@require_POST
def attachment_discard(
    request: AuthenticatedHttpRequest, number: int, attachment_id: str
) -> HttpResponse:
    """Delete a comment file that was uploaded but not saved with a comment yet (the user removed
    it from the comment form). Idempotent like `cancel`; a file that is attached is a 422."""
    limit = ratelimit.hit_user(request.user, 'TODO_EDIT_USER')
    if not limit.allowed:
        return ratelimit.json_response(limit)
    task = owned_task(request, number, trashed=None)
    attachment = Attachment.objects.filter(pk=attachment_id, task=task, user=request.user).first()
    if attachment is None:
        return JsonResponse({'ok': True})
    try:
        attachments.discard_draft(attachment)
    except ValidationError as exc:
        return JsonResponse({'error': exc.messages[0]}, status=422)
    except attachments.STORAGE_ERRORS:
        logger.exception('Could not delete the unused comment file %s', attachment.pk)
        return JsonResponse({'error': 'The file could not be removed right now.'}, status=503)
    return JsonResponse({'ok': True})


@login_required
@require_GET
@announces_change
def attachment_list(request: AuthenticatedHttpRequest, number: int) -> HttpResponse:
    """The task's attachment list (what the upload script refreshes after a file lands). Opened
    directly rather than by htmx it goes to the task page."""
    task = owned_task(request, number, trashed=None)
    if not is_htmx(request):
        return redirect(reverse('todo:task', args=[task.number]))
    return render(request, 'todo/partials/attachment_list.html', attachments_context(request, task))


@login_required
@require_GET
def attachment_download(request: AuthenticatedHttpRequest, attachment_id: str) -> HttpResponse:
    """Redirect to a fresh presigned URL (`?inline=1` to show it in the browser, `?original=1` for
    the kept original of a shrunk image). While storage is frozen, or when no original is kept
    any more: back to the task, with a message."""
    if (response := limited(request, 'TODO_DOWNLOAD_USER')) is not None:
        return response
    attachment = _owned_attachment(request, attachment_id)
    task_url = reverse('todo:task', args=[attachment.task.number])
    original = request.GET.get('original') == '1'
    try:
        url = attachments.download_url(
            attachment, inline=request.GET.get('inline') == '1', original=original
        )
    except AccountFrozenError as exc:
        messages.error(request, exc.messages[0])
        return redirect(task_url)
    except ValidationError as exc:
        if original:
            messages.error(request, exc.messages[0])
            return redirect(task_url)
        raise Http404(exc.messages[0]) from exc
    response = redirect(url)
    response['Cache-Control'] = 'no-store, private'
    return response


#: How long a browser may reuse the thumbnail's redirect: two thirds of the presigned URL's
#: lifetime (`GET_URL_EXPIRES_SECONDS`, 15 minutes), so a cached redirect never outlives its URL.
THUMBNAIL_CACHE_SECONDS = GET_URL_EXPIRES_SECONDS * 2 // 3


@login_required
@require_GET
def attachment_thumbnail(request: AuthenticatedHttpRequest, attachment_id: str) -> HttpResponse:
    """The `src` of an image attachment's thumbnail (issue #344): a redirect to a fresh presigned
    inline URL. It is only ever fetched by an `<img>`, so it answers nothing a page could show: no
    flash message (nothing is added to the session) and nothing a person would see in the `<img>`
    slot matters: a plain 404 for another user's file, a file with no thumbnail (not an image, or
    over the size cap) and frozen storage, and a JSON 429 with `Retry-After` over
    `TODO_THUMBNAIL_USER`."""
    result = ratelimit.hit_user(request.user, 'TODO_THUMBNAIL_USER')
    if not result.allowed:
        return ratelimit.json_response(result)
    attachment = _owned_attachment(request, attachment_id)
    try:
        url = attachments.thumbnail_url(attachment)
    except ValidationError as exc:
        # Includes frozen storage (`AccountFrozenError` is a `ValidationError`): the page doesn't
        # render thumbnails then, so this is a stale page, and it needs no message.
        raise Http404(exc.messages[0]) from exc
    response = redirect(url)
    response['Cache-Control'] = f'private, max-age={THUMBNAIL_CACHE_SECONDS}'
    return response


@login_required
@require_POST
def attachment_delete(request: AuthenticatedHttpRequest, attachment_id: str) -> HttpResponse:
    """Remove a file from its task: the object and the row, and its bytes stop being billed."""
    if (response := limited(request, 'TODO_EDIT_USER')) is not None:
        return response
    attachment = _owned_attachment(request, attachment_id)
    task_url = reverse('todo:task', args=[attachment.task.number])
    try:
        attachments.delete_attachment(attachment)
    except attachments.STORAGE_ERRORS:
        logger.exception('Could not delete attachment %s', attachment.pk)
        messages.error(request, 'The file could not be removed right now. Try again later.')
    else:
        messages.success(request, f'Removed {attachment.filename}.')
    return hx_redirect(request, task_url)


@login_required
@require_POST
@announces_change
def attachment_rename(request: AuthenticatedHttpRequest, attachment_id: str) -> HttpResponse:
    """Rename one of the task's files (`filename` is the new name without the extension). The name
    is checked before `TODO_EDIT_USER` is spent, so a refused one costs nothing."""
    attachment = get_object_or_404(
        Attachment.objects.select_related('task'),
        pk=attachment_id,
        user=request.user,
        uploaded=True,
        for_comment=False,
    )
    task = attachment.task
    task_url = reverse('todo:task', args=[task.number])
    name = request.POST.get('filename', '')
    try:
        attachments.check_rename(attachment, name)
    except ValidationError as exc:
        return refuse(request, validation_lines(exc), retarget=MSG_SLOT, fallback=task_url)
    if (response := limited(request, 'TODO_EDIT_USER', retarget=MSG_SLOT)) is not None:
        return response
    try:
        attachment = attachments.rename_attachment(attachment, name)
    except ValidationError as exc:
        return refuse(request, validation_lines(exc), retarget=MSG_SLOT, fallback=task_url)
    if not is_htmx(request):
        messages.success(request, f'Renamed to {attachment.filename}.')
        return redirect(task_url)
    context = attachments_context(request, task) | {'attachments_clear_msg': True}
    return render(request, 'todo/partials/attachment_list.html', context)


# -- Shrinking (issue #403) -------------------------------------------------------------------


def _back(attachment: Attachment) -> str:
    """Where a plain (non-htmx) action on a file goes back to: the task page, at the comment the
    file belongs to."""
    url = reverse('todo:task', args=[attachment.task.number])
    return f'{url}#comment-{attachment.comment_id}' if attachment.comment_id else url


def _after_shrink_action(
    request: AuthenticatedHttpRequest, attachment: Attachment, message: str
) -> HttpResponse:
    """The answer of a successful shrink or undo: the re-rendered list of the task's files for
    htmx from that list (`ctx=list`), else a flash message and a redirect back."""
    if is_htmx(request) and request.POST.get('ctx') == 'list':
        context = attachments_context(request, attachment.task) | {'attachments_clear_msg': True}
        return render(request, 'todo/partials/attachment_list.html', context)
    messages.success(request, message)
    return hx_redirect(request, _back(attachment))


@login_required
@require_POST
def attachment_shrink(request: AuthenticatedHttpRequest, attachment_id: str) -> HttpResponse:
    """The row's **Shrink** button: queue the shrink of one image (`services.shrinking`). Every
    refusal that needs no write comes first, then `TODO_SHRINK_USER` (120 an hour) is charged, so
    a refused request spends none of it; a 422 into `#attachment-msg`."""
    attachment = _owned_attachment(request, attachment_id)
    back = _back(attachment)
    try:
        shrinking.check_shrink(attachment, attachment.task)
    except ValidationError as exc:
        return refuse(request, validation_lines(exc), retarget=MSG_SLOT, fallback=back)
    if (response := limited(request, 'TODO_SHRINK_USER', retarget=MSG_SLOT)) is not None:
        return response
    try:
        shrinking.request_shrink(attachment)
    except ValidationError as exc:
        return refuse(request, validation_lines(exc), retarget=MSG_SLOT, fallback=back)
    attachment.refresh_from_db()
    return _after_shrink_action(request, attachment, 'Shrinking the file. This takes a moment.')


@login_required
@require_POST
def attachment_shrink_undo(request: AuthenticatedHttpRequest, attachment_id: str) -> HttpResponse:
    """Put the kept original of a shrunk image back. No rate limit: one owner-only write of one
    row. Allowed while storage is frozen (it only lowers what is stored)."""
    attachment = _owned_attachment(request, attachment_id)
    back = _back(attachment)
    try:
        shrinking.undo(attachment)
    except ValidationError as exc:
        return refuse(request, validation_lines(exc), retarget=MSG_SLOT, fallback=back)
    attachment.refresh_from_db()
    return _after_shrink_action(request, attachment, 'The original file is back.')


@login_required
@require_GET
def attachment_row(request: AuthenticatedHttpRequest, attachment_id: str) -> HttpResponse:
    """One file's row, fetched by a row whose shrink is pending until it is done (`polls` counts
    the asks, capped). Opened directly it goes to the task page. Nothing is written, so no rate
    limit and no `taskChanged`."""
    attachment = _owned_attachment(request, attachment_id)
    task = attachment.task
    if not is_htmx(request):
        return redirect(_back(attachment))
    try:
        polls = max(int(request.GET.get('polls', '0')), 0)
    except ValueError:
        polls = 0
    context = _flags(request, task) | {'polls': polls}
    if attachment.for_comment:
        return render(
            request, 'todo/partials/comment_file_row.html', context | {'file': attachment}
        )
    return render(
        request, 'todo/partials/attachment_row.html', context | {'attachment': attachment}
    )
