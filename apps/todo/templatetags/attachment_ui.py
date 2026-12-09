"""Template helpers for a file's row: what it says about shrinking (issue #403).

Load with `{% load attachment_ui %}`.
"""

from django import template

from ..models import Attachment, Task
from ..services import shrinking

register = template.Library()


@register.simple_tag
def attachment_shrink_info(
    file: Attachment, task: Task, frozen: object = False, polls: object = 0
) -> dict | None:
    """What `file`'s row says about shrinking (`services.shrinking.describe`), or `None`: the
    sizes of a shrunk file and until when its original is kept (Download original, Undo), that it
    is being shrunk (`poll_url` asks again until it is done), why it was left as it is, and the
    Shrink button where it is offered. `polls` counts the asks made so far."""
    try:
        count = int(polls) if polls else 0  # ty: ignore[invalid-argument-type]
    except TypeError, ValueError:
        count = 0
    return shrinking.describe(file, task_=task, frozen=bool(frozen), polls=count)
