"""System checks for the W-9 Tracker app, run by `manage.py check` and at `runserver` startup."""

from django.conf import settings
from django.core.checks import Error, Warning, register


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


@register()
def check_w9_ai(*args, **kwargs):
    """Warn about an API key without a model for reading W-9s. Everything empty is fine -- reading
    is then simply off and the user types the details in -- and so is key and model set. A
    Warning, never an Error: `migrate` runs the checks and the deployed container's entrypoint
    stops on an Error."""
    if settings.OPENAI_API_KEY and not settings.OPENAI_W9_MODEL:
        return [
            Warning(
                'OPENAI_API_KEY is set but no model resolves for reading W-9s: set OPENAI_W9_MODEL '
                '(or OPENAI_RECEIPTS_MODEL, which it falls back to).',
                hint='Until then W-9s are not read automatically: the details are typed in.',
                id='w9.W002',
            )
        ]
    return []


#: Below this a legitimate file can fail: ordinary files map 96-128 MB, a 48-megapixel HEIC or a
#: 50-megapixel PNG up to ~430 MB and pass at 512 (see `services.documents`).
MIN_DOCUMENT_MEMORY_MB = 512
#: The wall-clock timeout should be this many times the CPU limit or more: the CPU limit does not
#: grow with the load on the host, so it should be what refuses a CPU-heavy file.
MIN_TIMEOUT_TO_CPU_RATIO = 1.5


@register()
def check_document_budget(*args, **kwargs):
    """Flag a bad budget for reading W-9 files (`services.documents`). Skipped when the child is
    switched off (`W9_DOCUMENT_SANDBOX`).

    Only a value that cannot work at all is an Error (memory or timeout not positive): an Error
    stops `manage.py migrate`, i.e. the deployed container's start, over a W-9 tuning mistake. The
    rest are Warnings -- a budget that is too small fails or retries W-9s, which is refunded, but
    it is no reason to take QR codes and file transfer down."""
    if not getattr(settings, 'W9_DOCUMENT_SANDBOX', True):
        return []
    memory = settings.W9_DOCUMENT_MEMORY_MB
    cpu = settings.W9_DOCUMENT_CPU_SECONDS
    timeout = settings.W9_DOCUMENT_TIMEOUT_SECONDS
    problems: list[Error | Warning] = []
    if memory <= 0:
        problems.append(
            Error(
                f'W9_DOCUMENT_MEMORY_MB is {memory}; it must be positive.',
                hint='A large photo needs ~430 MB of address space; the default is 1024.',
                id='w9.E001',
            )
        )
    elif memory < MIN_DOCUMENT_MEMORY_MB:
        problems.append(
            Warning(
                f'W9_DOCUMENT_MEMORY_MB is {memory}; below {MIN_DOCUMENT_MEMORY_MB} large '
                'photos (48 MP) are refused for good as too large.',
                hint='The default is 1024.',
                id='w9.W003',
            )
        )
    if timeout <= 0:
        problems.append(
            Error(
                f'W9_DOCUMENT_TIMEOUT_SECONDS is {timeout}; it must be positive.',
                id='w9.E002',
            )
        )
    if cpu < 1:
        problems.append(
            Warning(
                f'W9_DOCUMENT_CPU_SECONDS is {cpu}; it is treated as 1.',
                hint='Ordinary files take 0.1-3 CPU seconds; the default is 25.',
                id='w9.W004',
            )
        )
    if timeout > 0 and cpu >= 1 and timeout < MIN_TIMEOUT_TO_CPU_RATIO * cpu:
        problems.append(
            Warning(
                f'W9_DOCUMENT_TIMEOUT_SECONDS ({timeout}) is less than '
                f'{MIN_TIMEOUT_TO_CPU_RATIO}x W9_DOCUMENT_CPU_SECONDS ({cpu}).',
                hint='On a busy host the wall clock, not the CPU limit, would end the child and '
                'the W-9 would be retried instead of refused; use 2-3x.',
                id='w9.W005',
            )
        )
    return problems


@register()
def check_document_child(*args, **kwargs):
    """Run the real document child on a tiny image and warn if it can't read it: a missing
    capability for the user switch, an unreadable virtualenv or a broken library import would
    otherwise show up only as every W-9 being retried and finally failed. `migrate` (the deployed
    container's entrypoint) runs the checks as the deployed user, so this is where it is seen.
    Skipped when the child is off and under `DEBUG` (a child start costs ~0.3 s, which every
    local `manage.py` command would pay)."""
    if settings.DEBUG or not getattr(settings, 'W9_DOCUMENT_SANDBOX', True):
        return []
    import io

    from PIL import Image

    from .services import documents

    try:
        buffer = io.BytesIO()
        Image.new('RGB', (8, 8), 'white').save(buffer, 'PNG')
        prepared = documents.prepare_input(buffer.getvalue(), documents.PNG)
        if len(prepared.images) != 1:
            raise ValueError('unexpected answer')
    except Exception as exc:
        return [
            Warning(
                f'The W-9 document child could not read a test image ({type(exc).__name__}: {exc}).',
                hint='Every W-9 will be retried and finally fail. Check the log for the reason, '
                'W9_DOCUMENT_CHILD_USER and the memory/CPU settings.',
                id='w9.W006',
            )
        ]
    return []
