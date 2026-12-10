"""The real URLconf plus the fake bucket (see `receipts_e2e_settings.py`)."""

from django.urls import include, path

from . import receipts_fakes, site_fakes

urlpatterns = [
    path('__e2e__/s3/<path:key>', receipts_fakes.fake_bucket),
    path('__e2e__/ft-s3/<path:key>', site_fakes.ft_fake_bucket),
    path('__e2e__/todo-s3/<path:key>', site_fakes.todo_fake_bucket),
    path('__e2e__/w9-s3/<path:key>', site_fakes.w9_fake_bucket),
    path('__e2e__/notes-s3/<path:key>', site_fakes.notes_fake_bucket),
    path('__e2e__/mail/', site_fakes.mailbox_view),
    path('__e2e__/preflight/', site_fakes.preflight_view),
    path('', include('config.urls')),
]
