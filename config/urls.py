"""
URL configuration for the ZipTrigo site.

Each app owns its URLs and is mounted under its own prefix here. See `CLAUDE.md` for the full URL
map.
"""

from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path

from apps.core.admin_site import custom_admin_site

from .api import api

urlpatterns = [
    path('admin/', custom_admin_site.urls),
    path('api/', api.urls),  # Django Ninja API with built-in docs at /api/docs
    path('account/', include('apps.accounts.urls')),
    # "Sign in with Google" (issue #91): `/auth/google/login` and `/auth/google/callback`. The
    # callback is a registered redirect URI at Google, so the path must stay exactly as is.
    path('auth/google/', include('apps.accounts.google_urls')),
    # "Sign in with Microsoft" (issue #156): `/auth/microsoft/login` and `/auth/microsoft/callback`,
    # the latter a registered redirect URI at Microsoft, so its path must stay exactly as is.
    path('auth/microsoft/', include('apps.accounts.microsoft_urls')),
    path('billing/', include('apps.billing.urls')),
    path('qr/', include('apps.qr_code.urls')),
    path('transfer/', include('apps.file_transfer.urls')),
    path('receipts/', include('apps.receipts.urls')),
    # The vendors the apps share (not a product): one page for Receipts and any app that uses them.
    path('vendors/', include('apps.vendors.urls')),
    path('feedback/', include('apps.feedback.urls')),
    path('links/', include('apps.short_url.urls')),
    path('todo/', include('apps.todo.urls')),
    path('notes/', include('apps.notes.urls')),
    path('time/', include('apps.world_time.urls')),
    path('w9/', include('apps.w9.urls')),
    # QR code short links live at the root (`/go/<code>`), outside the `qr/` prefix: they're
    # printed on physical QR codes, so they must stay short and never move.
    path('', include('apps.qr_code.redirect_urls')),
    # File transfer download links live at the root (`/t/<slug>/`) for the same reason: they go
    # out in emails and must stay short.
    path('', include('apps.file_transfer.download_urls')),
    # Short links live at the root (`/s/<code>`) too, for the same reason.
    path('', include('apps.short_url.redirect_urls')),
    # Shared notes live at the root (`/n/<code>`) as well: the address of a share link.
    path('', include('apps.notes.public_urls')),
    # Shared World Time events live at the root too (`/w/<code>`).
    path('', include('apps.world_time.public_urls')),
    # Shared QR codes live at the root too (`/q/<code>`, issue #5).
    path('', include('apps.qr_code.public_urls')),
    # W-9s sent to accounting live at the root too (`/w9s/<code>`, issue #360 phase 4).
    path('', include('apps.w9.public_urls')),
    # The page a vendor opens to send a W-9 (`/w9r/<code>`, issue #360 phase 5b).
    path('', include('apps.w9.request_urls')),
    path('', include('apps.core.urls')),
]

# Serve media files. WhiteNoise handles static files; in production, media files should come from
# object storage or a proper web server instead.
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
