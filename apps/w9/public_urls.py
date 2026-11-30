"""The shared W-9 pages, mounted at the site root rather than under the app's `w9/` prefix.

`/w9s/<code>` is the address of a share (`services.shares.link_url`): it is emailed to other people,
so it must stay short and never move. The paths are spelled without a trailing slash everywhere
(one is accepted). The code is `secrets.token_urlsafe(16)`: letters, digits, `-` and `_`,
case-sensitive. The prefix is in `settings.TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` (`/w9s/`), so the pages
render in UTC and the public wording and are never terms-gated. (`/w9/` is the owner's app; the
different prefix keeps the two apart for nginx and the middleware.)
"""

from django.urls import re_path

from .views.public import (
    share_code,
    share_file,
    share_leave,
    share_page,
    share_verify,
    zip_download,
    zip_start,
    zip_status,
)

app_name = 'w9s'

_CODE = r'(?P<code>[A-Za-z0-9_-]+)'

urlpatterns = [
    re_path(rf'^w9s/{_CODE}/?$', share_page, name='page'),
    re_path(rf'^w9s/{_CODE}/code/?$', share_code, name='code'),
    re_path(rf'^w9s/{_CODE}/verify/?$', share_verify, name='verify'),
    re_path(rf'^w9s/{_CODE}/done/?$', share_leave, name='leave'),
    re_path(rf'^w9s/{_CODE}/files/(?P<form_id>[0-9a-fA-F-]+)/?$', share_file, name='file'),
    re_path(rf'^w9s/{_CODE}/zip/?$', zip_start, name='zip'),
    re_path(rf'^w9s/{_CODE}/zip/status/?$', zip_status, name='zip-status'),
    re_path(rf'^w9s/{_CODE}/zip/download/?$', zip_download, name='zip-download'),
]
