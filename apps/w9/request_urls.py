"""The page a vendor opens to send a W-9, mounted at the site root rather than under the app's
`w9/` prefix.

`/w9r/<code>` is the address of a request (`services.vendor_requests.link_url`): it is emailed to
a vendor (or copied by the owner), so it must stay short and never move. The paths are spelled
without a trailing slash everywhere (one is accepted). The code is `secrets.token_urlsafe(16)`:
letters, digits, `-` and `_`, case-sensitive. The prefix is in
`settings.TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` (`/w9r/`), so the pages render in UTC and the public
wording and are never terms-gated. (`/w9/` is the owner's app and `/w9s/` the shares sent to
accounting; the different prefixes keep the three apart for nginx and the middleware.)
"""

from django.urls import re_path

from .views.request_public import report_request, request_page, upload_complete, upload_start

app_name = 'w9r'

_CODE = r'(?P<code>[A-Za-z0-9_-]+)'

urlpatterns = [
    re_path(rf'^w9r/{_CODE}/?$', request_page, name='page'),
    re_path(rf'^w9r/{_CODE}/upload/start/?$', upload_start, name='upload-start'),
    re_path(rf'^w9r/{_CODE}/upload/complete/?$', upload_complete, name='upload-complete'),
    re_path(rf'^w9r/{_CODE}/report/?$', report_request, name='report'),
]
