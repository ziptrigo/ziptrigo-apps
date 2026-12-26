"""The public album page's calls (issue #491), under `/t/<slug>/album/`: the album as JSON, which
the page asks for again while photos are being prepared, and the two copies of a photo.

They have **exactly the gates of the download page** (`download._password_gated_transfer`: the
transfer is available, the password was entered) and count as nothing. A refused password is a plain
403 rather than a redirect to the page, since an `<img>` or `fetch()` reads the answer; anything
else that isn't there, a transfer that is no album included, is a 404. Neither ever answers an
original or a file that is no photo of the album.
"""

from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.views.decorators.http import require_GET

from apps.core import ratelimit

from ..models import Transfer
from ..services import album_choices, album_page
from .download import _password_gated_transfer, _preview_headers
from .types import PublicHttpRequest

#: How long a browser may keep the redirect to a photo; the address it leads to lasts longer.
_IMAGE_CACHE_SECONDS = 600


def _album(request: PublicHttpRequest, slug: str) -> Transfer | HttpResponse:
    """The album, for a visitor who may see it; else the response."""
    limited = ratelimit.hit_ip(request, 'FT_ALBUM_VIEW_IP')
    if not limited.allowed:
        return ratelimit.json_response(limited)
    transfer = _password_gated_transfer(request, slug)
    if isinstance(transfer, HttpResponseRedirect):
        return _preview_headers(HttpResponse(status=403))
    if isinstance(transfer, HttpResponse):
        return _preview_headers(HttpResponse(status=404))
    if not transfer.is_album:
        return _preview_headers(HttpResponse(status=404))
    return transfer


@require_GET
def album_state(request: PublicHttpRequest, slug: str) -> HttpResponse:
    transfer = _album(request, slug)
    if isinstance(transfer, HttpResponse):
        return transfer
    return _preview_headers(JsonResponse(album_page.state(transfer)))


@require_GET
def album_image(request: PublicHttpRequest, slug: str, file_id: str, size: str) -> HttpResponse:
    """A redirect to a photo's thumbnail or low-res copy; a 404 while it has none."""
    transfer = _album(request, slug)
    if isinstance(transfer, HttpResponse):
        return transfer
    url = album_choices.copy_url(transfer, file_id, size)
    if url is None:
        return _preview_headers(HttpResponse(status=404))
    response = HttpResponseRedirect(url)
    response['Cache-Control'] = f'private, max-age={_IMAGE_CACHE_SECONDS}'
    return response
