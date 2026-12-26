"""The send page's photo album (issue #491): the sender's choices, saved on the draft as each is
made, and the photos' thumbnails. JSON like the uploads (`views.uploads`), for the draft's owner
only (another draft is a 404). A refusal is a 422 `{"error"}`, checked before the rate limit where
no lock is needed; every change answers the album as it now is (`state_json`), which is what the
page draws.
"""

import json
from collections.abc import Callable
from uuid import UUID

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core import ratelimit

from .. import services
from ..models import (
    AlbumQuality,
    AlbumSort,
    FileTransferSettings,
    Transfer,
    TransferKind,
    TransferStatus,
)
from ..services import album, album_choices

#: The most ids an order may name: well over what a transfer holds.
_MAX_ORDER_IDS = 10_000
#: How long a browser may keep the redirect to a thumbnail; the address it leads to lasts longer.
_THUMBNAIL_CACHE_SECONDS = 600


def state_json(draft: Transfer) -> dict:
    """A draft's album for the page: the choices and the photos in order."""
    state = album_choices.draft_album(draft)
    return {
        'album': state.album,
        'quality': state.quality,
        'sort': state.sort,
        'cover': str(state.cover) if state.cover else None,
        'photos': [
            {
                'id': str(tile.file_id),
                'name': tile.name,
                'state': tile.state,
            }
            for tile in state.photos
        ],
        'location_count': state.location_count,
    }


def _body(request: HttpRequest) -> dict:
    try:
        body = json.loads(request.body or b'{}')
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _refused(message: str) -> JsonResponse:
    return JsonResponse({'error': message}, status=422)


def _owned_draft(
    request: AuthenticatedHttpRequest, draft_id: str, rule: str
) -> Transfer | HttpResponse:
    """The caller's draft, once albums are on and `rule` allows the call; else the response."""
    draft = get_object_or_404(
        Transfer,
        id=draft_id,
        owner=request.user,
        status=TransferStatus.DRAFT,
        kind=TransferKind.SEND,
    )
    if not FileTransferSettings.load().albums_enabled:
        return _refused(album.NOT_AVAILABLE_MESSAGE)
    limited = ratelimit.hit_user(request.user, rule)
    if not limited.allowed:
        return ratelimit.json_response(limited)
    return draft


def _change(
    request: AuthenticatedHttpRequest,
    draft_id: str,
    apply: Callable[[Transfer], None],
    rule: str = 'FT_ALBUM_EDIT_USER',
) -> HttpResponse:
    draft = _owned_draft(request, draft_id, rule)
    if isinstance(draft, HttpResponse):
        return draft
    try:
        apply(draft)
    except ValidationError as exc:
        return _refused(exc.messages[0])
    draft.refresh_from_db()
    return JsonResponse(state_json(draft))


@login_required
@require_GET
def album_state(request: AuthenticatedHttpRequest, draft_id: str) -> HttpResponse:
    """The album as it is now; the page polls this while photos are being prepared."""
    draft = _owned_draft(request, draft_id, 'FT_ALBUM_STATE_USER')
    if isinstance(draft, HttpResponse):
        return draft
    return JsonResponse(state_json(draft))


@login_required
@require_POST
def album_toggle(request: AuthenticatedHttpRequest, draft_id: str) -> HttpResponse:
    """Tick or untick Photo album: `{"on": true|false}`."""
    on = _body(request).get('on')
    if not isinstance(on, bool):
        return _refused('on must be true or false.')
    return _change(
        request, draft_id, lambda draft: services.set_album(draft, on), 'FT_ALBUM_TOGGLE_USER'
    )


@login_required
@require_POST
def album_sort(request: AuthenticatedHttpRequest, draft_id: str) -> HttpResponse:
    sort = _body(request).get('sort')
    if sort not in AlbumSort.values:
        return _refused('Choose an order.')
    return _change(request, draft_id, lambda draft: album_choices.set_sort(draft, str(sort)))


@login_required
@require_POST
def album_order(request: AuthenticatedHttpRequest, draft_id: str) -> HttpResponse:
    """`{"file_ids": [...]}`, the photos in their new order."""
    raw = _body(request).get('file_ids')
    if not isinstance(raw, list) or len(raw) > _MAX_ORDER_IDS:
        return _refused('file_ids must be a list of file ids.')
    ids = [file_id for file_id in map(_uuid, raw) if file_id]
    return _change(request, draft_id, lambda draft: album_choices.set_order(draft, ids))


@login_required
@require_POST
def album_cover(request: AuthenticatedHttpRequest, draft_id: str) -> HttpResponse:
    """`{"file_id": id}`, or null for the first photo."""
    body = _body(request)
    file_id = _uuid(body.get('file_id'))
    if 'file_id' not in body or (file_id is None and body['file_id'] is not None):
        return _refused(album_choices.NOT_A_PHOTO_MESSAGE)
    return _change(request, draft_id, lambda draft: album_choices.set_cover(draft, file_id))


@login_required
@require_POST
def album_quality(request: AuthenticatedHttpRequest, draft_id: str) -> HttpResponse:
    quality = _body(request).get('quality')
    if quality not in AlbumQuality.values:
        return _refused('Choose what recipients can download.')
    return _change(request, draft_id, lambda draft: album_choices.set_quality(draft, str(quality)))


@login_required
@require_GET
def album_thumbnail(request: AuthenticatedHttpRequest, draft_id: str, file_id: str) -> HttpResponse:
    """A redirect to a photo's thumbnail; a 404 while it has none."""
    draft = _owned_draft(request, draft_id, 'FT_ALBUM_THUMB_USER')
    if isinstance(draft, HttpResponse):
        return draft
    url = album_choices.copy_url(draft, file_id, 'thumb')
    if url is None:
        raise Http404
    response = HttpResponseRedirect(url)
    response['Cache-Control'] = f'private, max-age={_THUMBNAIL_CACHE_SECONDS}'
    return response
