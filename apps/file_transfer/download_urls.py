"""The public download page's URLs, mounted at the site root rather than under the app's
`transfer/` prefix (spec section 4): `/t/<slug>/`. Short and memorable, like `/go/<code>` for QR
codes (`apps/qr_code/redirect_urls.py`) -- this is the link that goes out in emails. The anonymous
manage link (spec section 6) lives here too, for the same reason.

Every answer under `/t/` (these routes' and the ones no view returns: a raised 404, a CSRF refusal, the
slash redirect, a 500) gets `X-Robots-Tag: noindex, nofollow` from `apps.core.middleware.
NoindexPathsMiddleware` (issue #430), so a new route here needs nothing; plain `django.urls.path` is used.
"""

from django.urls import path

from .views import album_page as album_views
from .views import (
    download_file,
    download_page,
    download_zip,
    preview_file,
    preview_full,
    preview_page,
    preview_status,
    report_transfer,
    request_public,
    request_upload,
    unlock,
    zip_status,
)
from .views import manage as manage_views

app_name = 't'


urlpatterns = [
    path('t/<str:slug>/', download_page, name='download'),
    path('t/<str:slug>/unlock/', unlock, name='unlock'),
    path('t/<str:slug>/files/<uuid:file_id>/', download_file, name='download-file'),
    # A photo album (issue #491): the page itself is `t:download`.
    path('t/<str:slug>/album/', album_views.album_state, name='album'),
    path(
        't/<str:slug>/album/<uuid:file_id>/thumb/',
        album_views.album_image,
        {'size': 'thumb'},
        name='album-thumb',
    ),
    path(
        't/<str:slug>/album/<uuid:file_id>/low/',
        album_views.album_image,
        {'size': 'low'},
        name='album-low',
    ),
    path('t/<str:slug>/preview/<uuid:file_id>/', preview_file, name='preview'),
    path('t/<str:slug>/preview/<uuid:file_id>/status/', preview_status, name='preview-status'),
    path('t/<str:slug>/preview/<uuid:file_id>/full/', preview_full, name='preview-full'),
    path('t/<str:slug>/preview/<uuid:file_id>/page/<int:page>/', preview_page, name='preview-page'),
    path('t/<str:slug>/zip/', download_zip, name='download-zip'),
    path('t/<str:slug>/zip/status/', zip_status, name='zip-status'),
    path('t/<str:slug>/report/', report_transfer, name='report'),
    # A file request's upload page (issue #306): the page itself is `t:download` while it is open;
    # these are the JSON calls it makes, and "Mark as done".
    path('t/<str:slug>/upload/files/', request_upload.add_file, name='request-add-file'),
    path(
        't/<str:slug>/upload/files/<uuid:file_id>/parts/',
        request_upload.part_urls,
        name='request-part-urls',
    ),
    path(
        't/<str:slug>/upload/files/<uuid:file_id>/complete/',
        request_upload.complete_file,
        name='request-complete-file',
    ),
    path(
        't/<str:slug>/upload/files/<uuid:file_id>/remove/',
        request_upload.remove_file,
        name='request-remove-file',
    ),
    path(
        't/<str:slug>/upload/files/<uuid:file_id>/resume/',
        request_upload.resume_file,
        name='request-resume-file',
    ),
    path('t/<str:slug>/upload/done/', request_public.request_done, name='request-done'),
    path('t/<str:slug>/manage/<str:token>/', manage_views.manage_page, name='manage'),
    path(
        't/<str:slug>/manage/<str:token>/disable/',
        manage_views.manage_disable,
        name='manage-disable',
    ),
]
