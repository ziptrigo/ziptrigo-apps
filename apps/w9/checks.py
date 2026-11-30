"""System checks for the W-9 Tracker app, run by `manage.py check` and at `runserver` startup."""

from django.conf import settings
from django.core.checks import Warning, register


@register()
def check_w9_configuration(*args, **kwargs):
    """Warn about a half-configured W-9 storage setup. Everything empty is fine -- W-9 uploads are
    then off and the pages say so -- and so is everything set. A bucket without credentials, or
    credentials without a bucket, is a forgotten variable that would otherwise only show up as a
    failing upload. A Warning, never an Error: `migrate` runs the checks and the deployed
    container's entrypoint stops on an Error."""
    has_keys = bool(settings.W9_AWS_ACCESS_KEY_ID and settings.W9_AWS_SECRET_ACCESS_KEY)
    some_key = bool(settings.W9_AWS_ACCESS_KEY_ID or settings.W9_AWS_SECRET_ACCESS_KEY)
    bucket = bool(settings.W9_S3_BUCKET)
    if (bucket and not has_keys) or (has_keys and not bucket) or (some_key and not has_keys):
        return [
            Warning(
                'W-9 storage is only partly configured: set W9_S3_BUCKET, W9_AWS_ACCESS_KEY_ID '
                'and W9_AWS_SECRET_ACCESS_KEY (or none of them).',
                hint='Until then W-9 uploads are switched off (any key works for Floci).',
                id='w9.W001',
            )
        ]
    return []
