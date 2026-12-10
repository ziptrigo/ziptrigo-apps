"""Notes: creating, saving (with conflicts), checklists, tags, archive, Trash, restore, duplicate
and manual order.

Refusals are `django.core.exceptions.ValidationError`s keyed by field (`__all__` for none). Lock
order in every write: the user's `NotesAccount` row (`accounts.lock_account`), then the note row.
Nothing is ever refunded.

A note's images (issue #407, `services.images`) are kept while it is in the Trash, deleted with it
for good, and copied with it when it is duplicated (`services.image_files`).
"""

import logging
from collections.abc import Iterable, Sequence
from datetime import timedelta
from uuid import UUID

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from django.db.models import Min
from django.utils import timezone

from apps.accounts.models import User
from apps.billing.services import InsufficientCreditsError, get_balance, spend_credits
from apps.core.markdown import count_checklist_items, toggle_checklist_item

from ..limits import CONTENT_MAX, TITLE_MAX
from ..models import EditorKind, LinkMode, Note, NotesSettings, NoteVersion, ShareLink, Tag
from . import image_files, notices, versions
from .accounts import get_account, lock_account
from .errors import (
    CostChangedError,
    LinkUnavailableError,
    NoteConflictError,
    NoteTakenDownError,
)

# The messages and `require_writable` live in `guards` and are re-exported here.
from .guards import IN_TRASH_MESSAGE as IN_TRASH_MESSAGE
from .guards import LOCKED_MESSAGE as LOCKED_MESSAGE
from .guards import TAKEN_DOWN_MESSAGE as TAKEN_DOWN_MESSAGE
from .guards import require_writable as require_writable
from .versions import Editor

logger = logging.getLogger(__name__)

COPY_TAKEN_DOWN_MESSAGE = 'This note was taken down and cannot be copied.'
TOO_MANY_NOTES_MESSAGE = 'You have too many notes. Delete some first.'
COPY_SUFFIX = ' (copy)'


def _error(field: str, message: str) -> ValidationError:
    return ValidationError({field: message})


# -- Fields -------------------------------------------------------------------------------------


def clean_title(title: object) -> str:
    cleaned = str(title or '').strip()
    if not cleaned:
        raise _error('title', 'Give the note a title.')
    if len(cleaned) > TITLE_MAX:
        raise _error('title', f'Keep the title to {TITLE_MAX} characters or fewer.')
    return cleaned


def clean_content(content: object) -> str:
    cleaned = str(content or '').replace('\r\n', '\n').replace('\r', '\n')
    if len(cleaned) > CONTENT_MAX:
        raise _error('content', f'Keep the note to {CONTENT_MAX:,} characters or fewer.')
    return cleaned


def _own_tags(user: User, tag_ids: Iterable[UUID | str]) -> list[Tag]:
    """The user's tags with these ids (each once). Raises when an id isn't one of theirs."""
    wanted = list(dict.fromkeys(str(tag_id) for tag_id in tag_ids))
    if not wanted:
        return []
    try:
        found = list(Tag.objects.filter(user=user, pk__in=wanted))
    except ValueError, ValidationError:
        raise _error('tags', 'Choose your own tags.') from None
    if len(found) != len(wanted):
        raise _error('tags', 'Choose your own tags.')
    return found


def check_tags(note: Note, tag_ids: Iterable[UUID | str]) -> None:
    """The refusals `set_tags` would make for the note's state and the tag ids, without locking or
    writing anything: the web checks them before it charges the rate limit. (`set_tags` decides
    again under the lock.)"""
    require_writable(note)
    _own_tags(note.user, tag_ids)


def check_toggle(note: Note, index: int) -> None:
    """The refusals `toggle_checklist` would make (read-only note, no such item), without locking
    or writing anything."""
    require_writable(note)
    try:
        count = count_checklist_items(note.content, profile='extended')
    except ValueError:
        count = 0
    if not 0 <= index < count:
        raise _error('index', 'That checklist item no longer exists.')


def _locked_note(note: Note) -> Note:
    """The note's row, locked. Call inside a transaction, after `lock_account`."""
    return Note.objects.select_for_update().get(pk=note.pk)


def _lock_editing_link(link: ShareLink, note: Note) -> ShareLink:
    """The share link a save came through, locked and re-read: it must still be an active,
    editable link of this note, or `LinkUnavailableError` (a revoke or an expiry that landed
    while the request was on its way). Call inside a transaction, after the note's lock."""
    fresh = ShareLink.objects.select_for_update().filter(pk=link.pk, note_id=note.pk).first()
    if fresh is None or fresh.mode != LinkMode.EDIT or not fresh.is_active():
        raise LinkUnavailableError
    return fresh


def _after_link_edit(note: Note, owner: User, editor: Editor, link: ShareLink) -> None:
    """What an edit through a share link leaves behind: the link's `last_edited_at` and, unless the
    owner made it, the owner's "edited through a shared link" notice."""
    link.last_edited_at = timezone.now()
    link.save(update_fields=['last_edited_at'])
    if editor.kind != EditorKind.OWNER:
        notices.notify_edited(owner, note.pk, note.title)


# -- Free slots and costs ------------------------------------------------------------------------


def free_slots_used(user: User) -> int:
    """How many of the user's free notes are outside the Trash (archived ones count)."""
    return Note.objects.filter(user=user, is_free=True, deleted_at__isnull=True).count()


def _slot_open(user: User, config: NotesSettings) -> bool:
    return free_slots_used(user) < config.free_notes


def quote_create(user: User) -> int:
    """What creating a note costs the user now: 0 when a free slot is open, else the creation
    price."""
    config = NotesSettings.load()
    return 0 if _slot_open(user, config) else config.creation_price


def _check_cap(user: User, config: NotesSettings) -> None:
    """Refuse when the user already has the most notes outside the Trash. Lock-free when called on
    its own (`check_can_create`, `check_restorable`); the writes call it again under the lock."""
    if Note.objects.filter(user=user, deleted_at__isnull=True).count() >= config.max_notes_per_user:
        raise _error(NON_FIELD_ERRORS, TOO_MANY_NOTES_MESSAGE)


def check_can_afford(user: User, cost: int) -> None:
    """Raise `InsufficientCreditsError` when `cost` is above the balance, without locking or
    charging anything: the API checks it before it spends a rate-limit hit on a request that could
    only end in a 402. (The charge itself decides again, atomically.)"""
    if cost > 0 and get_balance(user) < cost:
        raise InsufficientCreditsError('Insufficient credits')


def _copy_title(title: str) -> str:
    if len(title) + len(COPY_SUFFIX) <= TITLE_MAX:
        return f'{title}{COPY_SUFFIX}'
    return f'{title[: TITLE_MAX - len(COPY_SUFFIX)].rstrip()}{COPY_SUFFIX}'


def _description(prefix: str, title: str) -> str:
    return f'{prefix}: "{title[: notices.TITLE_CUT]}"'


def renewal_description(title: str) -> str:
    """The ledger line of a renewal, charged by the daily job, by `resume` and by `restore`."""
    return _description('Notes renewal', title)


# -- Creating ------------------------------------------------------------------------------------


def create_note(
    user: User,
    *,
    title: str,
    content: str = '',
    tags: Iterable[UUID | str] = (),
    expected_cost: int | None = None,
    source: str = 'web',
) -> Note:
    """Create a note (first in the user's manual order) and its version 1.

    A free slot makes a free note; otherwise it costs `creation_price` and is paid through
    `renewal_days` from now. `expected_cost`, when given, is what the caller confirmed: the cost
    is worked out again under the account lock and `CostChangedError` raised (nothing charged or
    created) when it differs. `InsufficientCreditsError` rolls everything back. `source` is the
    channel (`web` or `api`); it is not stored.

    Raises:
        ValidationError: the title, the content, the tags or the cap on notes.
        CostChangedError, apps.billing.services.InsufficientCreditsError
    """
    cleaned_title = clean_title(title)
    cleaned_content = clean_content(content)
    get_account(user)
    with transaction.atomic():
        lock_account(user.pk)
        config = NotesSettings.load()  # after the lock: the cost is worked out as late as possible
        chosen = _own_tags(user, tags)
        _check_cap(user, config)
        free = _slot_open(user, config)
        cost = 0 if free else config.creation_price
        if expected_cost is not None and expected_cost != cost:
            raise CostChangedError(cost)
        now = timezone.now()
        if cost:
            spend_credits(
                user, cost, source='notes', description=_description('Notes', cleaned_title)
            )
        lowest = Note.objects.filter(user=user).aggregate(low=Min('position'))['low']
        note = Note.objects.create(
            user=user,
            title=cleaned_title,
            content=cleaned_content,
            position=0 if lowest is None else lowest - 1,
            is_free=free,
            paid_through=None if free else now + timedelta(days=config.renewal_days),
            charged_credits=cost,
            updated_at=now,
        )
        if chosen:
            note.tags.set(chosen)
        versions.record(note, Editor.for_user(note, user))
    return note


def check_can_create(
    user: User, *, title: str, content: str = '', tags: Iterable[UUID | str] = ()
) -> None:
    """The refusals `create_note` would make for the fields and the cap, without writing or
    locking anything: the web checks them before asking the person to confirm a cost, so credits are
    never asked for a note that can't be made. (A race for the last slot is still decided by
    `create_note` under the lock.)"""
    clean_title(title)
    clean_content(content)
    _own_tags(user, tags)
    _check_cap(user, NotesSettings.load())


def check_restorable(note: Note) -> None:
    """The cap `restore` would apply, without locking or writing anything: bringing a note out of
    the Trash puts it back among the counted ones, so a user at the cap is refused. A note that is
    not in the Trash is never refused (restoring it does nothing). Checked before a rate-limit hit
    is spent; `restore` decides again under the lock."""
    if note.is_trashed:
        _check_cap(note.user, NotesSettings.load())


def check_duplicable(note: Note) -> None:
    """Refuse copying a note that was taken down (read afresh: a takedown is final, but the
    instance may predate it)."""
    if note.is_taken_down or Note.objects.filter(pk=note.pk, taken_down_at__isnull=False).exists():
        raise NoteTakenDownError(COPY_TAKEN_DOWN_MESSAGE)


def check_copy_images(note: Note, user: User) -> None:
    """Refuse copying a note that has images while `user`'s image storage is paused, without
    writing anything: the views and the API ask before they spend a rate-limit hit.

    Raises:
        StorageFrozenError
    """
    image_files.check_can_copy(image_files.images_to_copy(note, note.content, user.pk), user.pk)


def count_copy_images(note: Note, user: User) -> int:
    """How many images a copy of `note` into `user`'s account would take."""
    return len(image_files.images_to_copy(note, note.content, user.pk))


def _copy_image_files(
    source: Note, user: User, *, title: str, expected_cost: int | None
) -> list[image_files.ImageCopy]:
    """Copy the files of the images the source's text shows, before the transaction that creates
    the copy (no storage call is made while it holds locks). The refusals that would end it anyway
    are made first, so nothing is copied for a note that can't be made."""
    images = image_files.images_to_copy(source, source.content, user.pk)
    if not images:
        return []
    image_files.check_can_copy(images, user.pk)
    check_can_create(user, title=title, content=source.content)
    cost = quote_create(user)
    if expected_cost is not None and expected_cost != cost:
        raise CostChangedError(cost)
    check_can_afford(user, cost)
    return image_files.copy_files(images, user.pk)


def duplicate(
    note: Note, user: User, *, expected_cost: int | None = None, keep_title: bool = False
) -> Note:
    """A new note in `user`'s account with `note`'s content and images, and no tags, share links or
    history. It is a normal note (free if a slot is open, else the creation price). The title is
    the source's when `keep_title` (a visitor's copy of a shared note), else `<title> (copy)`. A
    note staff took down can't be copied, and one with images can't be copied while the copier's
    image storage is paused (nothing is created or charged).

    Raises:
        NoteTakenDownError, ValidationError, CostChangedError, StorageFrozenError,
        ImageStorageError, apps.billing.services.InsufficientCreditsError
    """
    check_duplicable(note)
    title = note.title if keep_title else _copy_title(note.title)
    copies = _copy_image_files(note, user, title=title, expected_cost=expected_cost)
    created = False
    try:
        with transaction.atomic():
            content = image_files.rewrite_references(note.content, copies)
            copy = create_note(user, title=title, content=content, expected_cost=expected_cost)
            image_files.attach_copies(copy, copies)
        created = True
    finally:
        if not created:
            image_files.discard_copies(copies)
    return copy


def duplicate_shared(link: ShareLink, user: User, *, expected_cost: int | None = None) -> Note:
    """Copy the note a share link points to into `user`'s account (title, content and images, no
    tags, links or history): a normal new note, like `duplicate` with `keep_title`.

    Whether the link works is decided here, on a fresh read, not on what the caller saw when it
    looked the link up: the user's account is locked first (the order of every write), then the
    source note's row, then the link is re-read and checked (`links.is_available`: active, and the
    note out of the Trash, not locked, not taken down). A takedown, a Trash, a lock, a revoke or an
    expiry that landed in between is `LinkUnavailableError`, which callers answer as they answer an
    unknown code (the API a 404, the website the neutral page): nothing reveals the note's state.

    Raises:
        LinkUnavailableError, ValidationError, CostChangedError, StorageFrozenError,
        ImageStorageError, apps.billing.services.InsufficientCreditsError
    """
    from .links import is_available  # links imports this module

    get_account(user)
    # A first look, outside any lock, to copy the image files before the transaction.
    seen = ShareLink.objects.select_related('note__user').filter(pk=link.pk).first()
    if seen is None or not is_available(seen):
        raise LinkUnavailableError
    copies = _copy_image_files(seen.note, user, title=seen.note.title, expected_cost=expected_cost)
    used: list[image_files.ImageCopy] = []
    created = False
    try:
        with transaction.atomic():
            lock_account(user.pk)
            source = Note.objects.select_for_update().filter(pk=link.note_id).first()
            fresh = ShareLink.objects.filter(pk=link.pk).first()
            if source is None or fresh is None:
                raise LinkUnavailableError
            fresh.note = source
            if not is_available(fresh):
                raise LinkUnavailableError
            # The text may have changed since the images were copied: take the ones it shows now.
            shown = set(image_files.referenced_ids(source.content))
            used = [item for item in copies if item.source.pk in shown]
            copy = create_note(
                user,
                title=source.title,
                content=image_files.rewrite_references(source.content, used),
                expected_cost=expected_cost,
            )
            image_files.attach_copies(copy, used)
        created = True
    finally:
        image_files.discard_copies([item for item in copies if not created or item not in used])
    return copy


# -- Saving --------------------------------------------------------------------------------------


def save_note(
    note: Note,
    *,
    editor: Editor,
    title: str | None = None,
    content: str | None = None,
    base_version: int,
    link: ShareLink | None = None,
    coalesce: bool = True,
) -> Note:
    """Change the title and/or content: the one function that does, for the owner and for share
    link editors. `base_version` is the `Note.version` the editor opened; a different stored one is
    a `NoteConflictError` (nothing written). Nothing changed is not a save: the note is returned
    as it is. Returns the saved note (re-read under the lock). `coalesce=False` always records a new
    version (see `versions.record`); the web passes it for "Save mine anyway", so the text it
    overwrote stays in the history.

    `link` is the share link the save came through (an editable one): it is re-checked under the
    locks (`LinkUnavailableError`), its `last_edited_at` is set and, unless the owner made the
    change, the owner gets the "edited through a shared link" notice.

    Raises:
        ValidationError: the note is read-only, or a field is invalid.
        NoteConflictError, LinkUnavailableError
    """
    if link is not None and editor.link is None:
        editor = Editor(editor.kind, editor.user, link)
    new_title = clean_title(title) if title is not None else None
    new_content = clean_content(content) if content is not None else None
    get_account(note.user)
    with transaction.atomic():
        lock_account(note.user_id)
        locked = _locked_note(note)
        require_writable(locked)
        used_link = _lock_editing_link(editor.link, locked) if editor.link is not None else None
        next_title = locked.title if new_title is None else new_title
        next_content = locked.content if new_content is None else new_content
        if next_title == locked.title and next_content == locked.content:
            return locked
        if base_version != locked.version:
            raise NoteConflictError(
                current_version=locked.version,
                current_title=locked.title,
                current_content=locked.content,
            )
        before = (locked.title, locked.content)
        locked.title = next_title
        locked.content = next_content
        locked.version += 1
        locked.updated_at = timezone.now()
        locked.save(update_fields=['title', 'content', 'version', 'updated_at'])
        versions.record(locked, editor, coalesce=coalesce, before=before)
        if used_link is not None:
            _after_link_edit(locked, note.user, editor, used_link)
    return locked


def toggle_checklist(
    note: Note, index: int, checked: bool, *, editor: Editor, link: ShareLink | None = None
) -> Note:
    """Tick or untick the `index`th checklist box of the content as it is now (read under the row
    lock, so two boxes ticked at once both survive; no `base_version`). Records a version like a
    save; `link` works as in `save_note`. Returns the note."""
    if link is not None and editor.link is None:
        editor = Editor(editor.kind, editor.user, link)
    get_account(note.user)
    with transaction.atomic():
        lock_account(note.user_id)
        locked = _locked_note(note)
        require_writable(locked)
        used_link = _lock_editing_link(editor.link, locked) if editor.link is not None else None
        try:
            content = toggle_checklist_item(locked.content, index, checked, profile='extended')
        except IndexError:
            raise _error('index', 'That checklist item no longer exists.') from None
        if content == locked.content:
            return locked
        before = (locked.title, locked.content)
        locked.content = content
        locked.version += 1
        locked.updated_at = timezone.now()
        locked.save(update_fields=['content', 'version', 'updated_at'])
        versions.record(locked, editor, before=before)
        if used_link is not None:
            _after_link_edit(locked, note.user, editor, used_link)
    return locked


def restore_version(note: Note, version: NoteVersion) -> Note:
    """Make an earlier version the note's content again (owner only: a new save, so the history
    keeps what it replaced). Returns the note."""
    if version.note_id != note.pk:
        raise _error(NON_FIELD_ERRORS, 'That version does not belong to this note.')
    current = Note.objects.values_list('version', flat=True).get(pk=note.pk)
    return save_note(
        note,
        editor=Editor.for_user(note, note.user),
        title=version.title,
        content=version.content,
        base_version=current,
        coalesce=False,
    )


# -- Tags, archive, Trash ------------------------------------------------------------------------


def set_tags(note: Note, tag_ids: Iterable[UUID | str]) -> Note:
    """Replace the note's tags with these (the user's own). Doesn't move `updated_at`."""
    get_account(note.user)
    with transaction.atomic():
        lock_account(note.user_id)
        locked = _locked_note(note)
        require_writable(locked)
        locked.tags.set(_own_tags(note.user, tag_ids))
    return locked


def archive(note: Note) -> Note:
    """Hide the note from the main list (its links, if any, keep working). Idempotent."""
    return _set_archived(note, timezone.now())


def unarchive(note: Note) -> Note:
    return _set_archived(note, None)


def _set_archived(note: Note, value) -> Note:
    get_account(note.user)
    with transaction.atomic():
        lock_account(note.user_id)
        locked = _locked_note(note)
        require_writable(locked)
        if (locked.archived_at is None) != (value is None):
            locked.archived_at = value
            locked.save(update_fields=['archived_at'])
    return locked


def trash(note: Note) -> Note:
    """Move the note to the Trash (always allowed, even locked). Trashing a free note frees its
    slot. Idempotent."""
    get_account(note.user)
    with transaction.atomic():
        lock_account(note.user_id)
        locked = _locked_note(note)
        if locked.deleted_at is None:
            locked.deleted_at = timezone.now()
            locked.save(update_fields=['deleted_at'])
    return locked


def _restore_plan(
    note: Note, config: NotesSettings, slot_open: bool | None = None
) -> tuple[int, bool, bool]:
    """`(cost, becomes_paid, renews)` of restoring `note` now: a free note with no free slot open
    becomes paid and costs the creation price; a paid note whose renewal date has passed is renewed
    for the renewal price; else it costs nothing. `slot_open` (whether the owner has a free slot
    open) is looked up when not given; a list of many notes passes it once."""
    now = timezone.now()
    if note.is_free:
        if slot_open is None:
            slot_open = _slot_open(note.user, config)
        if slot_open:
            return 0, False, False
        return config.creation_price, True, False
    if note.paid_through is not None and note.paid_through <= now:
        return config.renewal_price, False, True
    return 0, False, False


def quote_restore(note: Note) -> int:
    """What restoring the trashed `note` would cost now (see `_restore_plan`)."""
    return _restore_plan(note, NotesSettings.load())[0]


def free_slot_open(user: User, config: NotesSettings) -> bool:
    """Whether the user has a free slot open (one query)."""
    return _slot_open(user, config)


def restore_cost_for(note: Note, config: NotesSettings, slot_open: bool) -> int:
    """What restoring the trashed `note` costs, given the settings and whether its owner has a free
    slot open (`free_slot_open`): `quote_restore` without its queries, for a list of notes."""
    return _restore_plan(note, config, slot_open)[0]


def restore(note: Note, expected_cost: int | None = None) -> Note:
    """Take the note out of the Trash. A free note with no free slot left becomes a paid note
    (creation price, paid through `renewal_days`); a paid note whose renewal date passed while it
    was in the Trash is renewed (renewal price) and unlocked. `expected_cost` works as in
    `create_note`. The cap on notes applies. Returns the note.

    Raises:
        ValidationError, CostChangedError, apps.billing.services.InsufficientCreditsError
    """
    get_account(note.user)
    with transaction.atomic():
        lock_account(note.user_id)
        config = NotesSettings.load()
        locked = _locked_note(note)
        if locked.deleted_at is None:
            return locked
        _check_cap(note.user, config)
        cost, becomes_paid, renews = _restore_plan(locked, config)
        if expected_cost is not None and expected_cost != cost:
            raise CostChangedError(cost)
        was_locked = locked.locked_at is not None
        now = timezone.now()
        if cost:
            description = (
                renewal_description(locked.title) if renews else _description('Notes', locked.title)
            )
            spend_credits(note.user, cost, source='notes', description=description)
        fields = ['deleted_at']
        if becomes_paid or renews:
            if becomes_paid:
                locked.is_free = False
            locked.paid_through = now + timedelta(days=config.renewal_days)
            locked.locked_at = None
            fields += ['is_free', 'paid_through', 'locked_at']
            if becomes_paid:
                locked.charged_credits += cost
                fields.append('charged_credits')
        locked.deleted_at = None
        locked.save(update_fields=fields)
        if was_locked and renews:
            # The renewal it skipped is paid: the "locked" notice is stale.
            notices.clear_locked(note.user_id, locked.pk)
    return locked


def delete_forever(note: Note) -> None:
    """Delete a note that is in the Trash, with its versions and images. Nothing is refunded.

    Raises:
        ValidationError: the note isn't in the Trash; `ImageStorageError` when its images could
        not be deleted (the note stays).
    """
    get_account(note.user)
    with transaction.atomic():
        lock_account(note.user_id)
        locked = _locked_note(note)
        if locked.deleted_at is None:
            raise _error(NON_FIELD_ERRORS, 'Only a note in the Trash can be deleted for good.')
        was_locked = locked.locked_at is not None
        note_pk, user_id = locked.pk, locked.user_id
        image_files.delete_for_notes([note_pk])
        locked.delete()
        if was_locked:
            notices.clear_locked(user_id, note_pk)


def purge_trash() -> int:
    """Delete the notes trashed more than `NotesSettings.trash_days` ago (the daily job), with
    their images, in batches of 200. One bad row (a note whose images can't be deleted right now
    included) is logged and skipped, so it is tried again at the next run. Returns how many were
    deleted."""
    cutoff = timezone.now() - timedelta(days=NotesSettings.load().trash_days)
    deleted = 0
    failed: set[UUID] = set()
    while True:
        batch = list(
            Note.objects.filter(deleted_at__lt=cutoff)
            .exclude(pk__in=failed)
            .order_by('deleted_at')
            .values_list('pk', 'user_id', 'locked_at')[:200]
        )
        if not batch:
            return deleted
        for pk, user_id, locked_at in batch:
            try:
                with transaction.atomic():
                    lock_account(user_id)
                    # Re-checked under the lock: a note restored meanwhile stays.
                    note = (
                        Note.objects.select_for_update()
                        .filter(pk=pk, deleted_at__lt=cutoff)
                        .first()
                    )
                    if note is None:
                        continue
                    image_files.delete_for_notes([pk])
                    note.delete()
                    deleted += 1
                    if locked_at is not None:
                        notices.clear_locked(user_id, pk)
            except Exception:
                failed.add(pk)
                logger.exception('Could not purge note %s', pk)


# -- Manual order --------------------------------------------------------------------------------


def _renumber(user: User) -> None:
    """Give all the user's notes (the Trash's too: a restored note keeps its place) the distinct
    positions 0, 1, 2, ... in their current manual order. Called inside the lock when notes share a
    position, which would make a dragged order impossible to write."""
    notes = list(Note.objects.filter(user=user).order_by('position', '-created_at', 'pk'))
    changed = []
    for index, note in enumerate(notes):
        if note.position != index:
            note.position = index
            changed.append(note)
    Note.objects.bulk_update(changed, ['position'], batch_size=500)


def reorder(user: User, ids: Sequence[UUID]) -> int:
    """Put the user's notes with these ids in the order given: of the ids that are the user's
    non-trashed notes, take their current positions, sort them and hand them out in the order sent
    (so they never move onto a position a note outside the request holds). Other ids are ignored
    (the notes not listed keep their places). If the listed notes share a position, all the user's
    notes are renumbered first (same order, distinct positions). Returns how many were
    positioned."""
    wanted = list(dict.fromkeys(ids))
    get_account(user)
    with transaction.atomic():
        lock_account(user.pk)

        def load() -> list[Note]:
            own = {
                note.pk: note
                for note in Note.objects.filter(user=user, pk__in=wanted, deleted_at__isnull=True)
            }
            return [own[pk] for pk in wanted if pk in own]

        ordered = load()
        positions = sorted(note.position for note in ordered)
        if len(set(positions)) != len(positions):
            _renumber(user)
            ordered = load()
            positions = sorted(note.position for note in ordered)
        changed = []
        for note, position in zip(ordered, positions, strict=True):
            if note.position != position:
                note.position = position
                changed.append(note)
        Note.objects.bulk_update(changed, ['position'])
    return len(ordered)
