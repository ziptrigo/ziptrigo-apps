"""System checks for the Notes app, run by `manage.py check` and at `runserver` startup."""

from django.conf import settings
from django.core.checks import Warning, register


@register()
def check_notes_storage_configuration(*args, **kwargs):
    """Warn about a half-configured image storage (issue #407). Everything empty is fine -- images
    are then off and the editor says so -- and so is everything set. A bucket without credentials,
    or credentials without a bucket, is a forgotten variable that would otherwise only show up as
    a missing "Add image" button. A Warning, never an Error: `migrate` runs the checks and the
    deployed container's entrypoint stops on an Error."""
    has_keys = bool(settings.NOTES_AWS_ACCESS_KEY_ID and settings.NOTES_AWS_SECRET_ACCESS_KEY)
    some_key = bool(settings.NOTES_AWS_ACCESS_KEY_ID or settings.NOTES_AWS_SECRET_ACCESS_KEY)
    bucket = bool(settings.NOTES_S3_BUCKET)
    if (bucket and not has_keys) or (has_keys and not bucket) or (some_key and not has_keys):
        return [
            Warning(
                'Notes image storage is only partly configured: set NOTES_S3_BUCKET, '
                'NOTES_AWS_ACCESS_KEY_ID and NOTES_AWS_SECRET_ACCESS_KEY (or none of them).',
                hint='Until then images in notes are switched off (any key works for Floci).',
                id='notes.W001',
            )
        ]
    return []
