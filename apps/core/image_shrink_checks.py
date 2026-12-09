"""System checks for the image shrink's child process (issue #403), run by `manage.py check`,
`migrate` and `runserver`. Warnings only: `migrate` runs the checks under `set -e`, and a tuning
mistake here must never stop the site from starting (a bad budget just makes shrinks fail or be
refused, which costs nothing)."""

from django.conf import settings
from django.core.checks import Warning, register

#: Below this, a 48 megapixel HEIC or a 40 megapixel PNG is refused as too complex.
MIN_MEMORY_MB = 512
#: The wall clock should be what catches a hang, so well above the CPU limit.
MIN_TIMEOUT_TO_CPU_RATIO = 1.5


@register()
def check_image_shrink_budget(*args, **kwargs):
    """Flag a budget that cannot work or would refuse ordinary images. Skipped when the child is
    off (`IMAGE_SHRINK_SANDBOX`)."""
    if not getattr(settings, 'IMAGE_SHRINK_SANDBOX', True):
        return []
    memory = settings.IMAGE_SHRINK_MEMORY_MB
    cpu = settings.IMAGE_SHRINK_CPU_SECONDS
    timeout = settings.IMAGE_SHRINK_TIMEOUT_SECONDS
    problems: list[Warning] = []
    if memory < MIN_MEMORY_MB:
        problems.append(
            Warning(
                f'IMAGE_SHRINK_MEMORY_MB is {memory}; below {MIN_MEMORY_MB} big images are '
                'refused as too complex (a value of 0 or less refuses every one).',
                hint='The default is 1024; the container also needs room for the worker.',
                id='core.W022',
            )
        )
    if cpu < 1 or timeout <= 0:
        problems.append(
            Warning(
                f'IMAGE_SHRINK_CPU_SECONDS is {cpu} and IMAGE_SHRINK_TIMEOUT_SECONDS {timeout}: '
                'the CPU limit is treated as at least 1 second and the timeout must be positive, '
                'or every shrink fails.',
                hint='The defaults are 20 and 45.',
                id='core.W023',
            )
        )
    elif timeout < MIN_TIMEOUT_TO_CPU_RATIO * cpu:
        problems.append(
            Warning(
                f'IMAGE_SHRINK_TIMEOUT_SECONDS ({timeout}) is less than '
                f'{MIN_TIMEOUT_TO_CPU_RATIO}x IMAGE_SHRINK_CPU_SECONDS ({cpu}).',
                hint='On a busy host the wall clock, not the CPU limit, would end the child and a '
                'file would count as a failed shrink instead of too complex; use 2-3x.',
                id='core.W023',
            )
        )
    return problems


@register()
def check_image_shrink_child(*args, **kwargs):
    """Run the real child on a tiny image and warn if it can't answer: a missing capability for
    the user switch, an unreadable virtualenv or a broken library import would otherwise show up
    only as every shrink failing. `migrate` (the container's entrypoint) runs the checks as the
    deployed user, so this is where it is seen. Skipped when the child is off and under `DEBUG`
    (a child start costs ~0.3 s, which every local `manage.py` command would pay)."""
    if settings.DEBUG or not getattr(settings, 'IMAGE_SHRINK_SANDBOX', True):
        return []
    from .services import image_shrink_child

    try:
        # A text is no image: the engine says "unsupported", which proves the whole round trip.
        outcome = image_shrink_child.shrink_in_child(b'not an image')
        if outcome.reason != 'unsupported':
            raise ValueError('unexpected answer')
    except Exception as exc:
        return [
            Warning(
                f'The image shrink child could not answer a test ({type(exc).__name__}: {exc}).',
                hint='Every image shrink will fail. Check the log for the reason, '
                'IMAGE_SHRINK_CHILD_USER and the memory/CPU settings.',
                id='core.W024',
            )
        ]
    return []
