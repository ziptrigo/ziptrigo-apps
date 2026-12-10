"""Whether a note may be changed: the one check (and its messages) every write of a note's text,
tags, links or images shares. Its own module so the image services and `services.notes` can both
use it without importing each other."""

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError

from ..models import Note
from .errors import NoteLockedError, NoteTakenDownError

IN_TRASH_MESSAGE = 'This note is in the Trash.'
LOCKED_MESSAGE = 'This note is locked until its renewal is paid.'
TAKEN_DOWN_MESSAGE = 'This note was taken down and can no longer be changed.'


def require_writable(note: Note) -> None:
    """Refuse a change to a note that is read-only (in the Trash, locked for an unpaid renewal, or
    taken down by staff). A takedown is checked before the lock: it is final, and paying a renewal
    will never make such a note editable."""
    if note.is_trashed:
        raise ValidationError({NON_FIELD_ERRORS: IN_TRASH_MESSAGE})
    if note.is_taken_down:
        raise NoteTakenDownError(TAKEN_DOWN_MESSAGE)
    if note.is_locked:
        raise NoteLockedError(LOCKED_MESSAGE)
