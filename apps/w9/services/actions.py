"""What the user does with a W-9: fill in its fields (and file it under a vendor), mark it as sent
to accounting, move it to the Trash and back. Shared by the web views (and, later, an API), which
turn a `ValidationError` into a 422.

**The full taxpayer ID is never stored.** `tin_last4` takes exactly four digits; a longer number is
refused ("Only the last 4 digits are kept.") and never written, logged or echoed back. **Every
free-text field** (the names, "other", the codes, the address, the revision, the notes, a
sent note, a decision's note) refuses text shaped like a whole taxpayer ID (`services.tin`, the one
definition the AI path shares: any dash, space, dot, underscore, comma or middle dot between the
groups), keyed to the field.

**Vendors.** Saving a W-9 under a vendor confirms it (the vendor becomes vetted), and the legal and
business names become names the vendor is known by (aliases from `W9`), so receipts read as
"Northwind Studio" are filed under it too -- but never a name another vendor already holds
(`ensure_alias`, not `point_alias`). Lock order, as everywhere vendors are involved: the vendor row
first (`FOR NO KEY UPDATE`), then the W-9's.
"""

import logging
import re
import uuid
from collections.abc import Mapping
from datetime import date
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.billing.services import InsufficientCreditsError, get_balance
from apps.vendors.services import (
    check_name,
    clean_name,
    create_with_alias,
    drop_if_orphan,
    ensure_alias,
    find_vendor,
    lock_vendor,
    normalize_key,
    vet_vendor,
)

from ..models import (
    IN_PROGRESS_STATUSES,
    MAX_ADDRESS_LENGTH,
    MAX_NAME_LENGTH,
    MAX_NOTES_LENGTH,
    NOT_REPROCESSABLE,
    LlcTaxClass,
    TaxClassification,
    TinType,
    Vendor,
    VendorAliasSource,
    W9Form,
    W9Settings,
    W9Status,
)
from . import ai
from .accounts import is_frozen
from .errors import (
    AccountFrozenError,
    BeingReadError,
    ChangedElsewhereError,
    ReadingCostChangedError,
    StorageNotConfiguredError,
)
from .storage import is_configured as storage_is_configured
from .tin import contains_full_tin  # noqa: F401 (the one definition, re-exported)

logger = logging.getLogger(__name__)

#: The fields `update_w9` can change (the vendor aside, which has its own rules).
FIELDS = (
    'legal_name',
    'business_name',
    'tax_classification',
    'llc_tax_class',
    'other_classification',
    'exempt_payee_code',
    'fatca_code',
    'address',
    'tin_type',
    'tin_last4',
    'signed_on',
    'form_revision',
    'notes',
)

TIN_TOO_LONG = 'Only the last 4 digits are kept.'
TIN_MALFORMED = 'Enter the last 4 digits of the number.'
TIN_IN_TEXT = 'Only the last 4 digits are kept. Remove the full number.'
VENDOR_GONE = 'That vendor no longer exists. Reload the page and try again.'
CHANGED_ELSEWHERE = ChangedElsewhereError.MESSAGE
BEING_READ = 'This W-9 is being read. Wait a moment, then edit it.'
NOT_READY = 'Finish the W-9 (vendor and legal name) before marking it as sent.'

_TRASH_MESSAGE = 'Restore the W-9 before changing it.'
_ASCII_DIGITS = frozenset('0123456789')
_LAST4 = re.compile(r'[\s•*xX.\-]*([0-9]{4})')


def clean_tin_last4(value: object) -> str:
    """The last four digits of a taxpayer ID, or `''`. A number with more than four digits is
    refused (it is never kept), and so is anything that isn't four digits; the masks people copy
    from a form (`••4417`, `xx4417`, `***-4417`) are fine."""
    text = str(value or '').strip()
    if not text:
        return ''
    if sum(ch in _ASCII_DIGITS for ch in text) > 4:
        raise ValidationError({'tin_last4': TIN_TOO_LONG})
    match = _LAST4.fullmatch(text)
    if match is None:
        raise ValidationError({'tin_last4': TIN_MALFORMED})
    return match.group(1)


def refuse_full_tin(name: str, value: str) -> None:
    """Refuse free text that holds a whole taxpayer ID, keyed to the field `name`. The text is
    never put in the message."""
    if contains_full_tin(value):
        raise ValidationError({name: TIN_IN_TEXT})


def _text(data: Mapping[str, Any], name: str, maximum: int, label: str) -> str:
    value = ' '.join(str(data.get(name) or '').split())
    refuse_full_tin(name, value)  # first: that is the message that matters
    if len(value) > maximum:
        raise ValidationError({name: f'Keep {label} to {maximum} characters or fewer.'})
    return value


def clean_fields(data: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize the fields in `data` (only the keys present). Raises a
    `ValidationError` keyed by field."""
    cleaned: dict[str, Any] = {}
    for name in ('legal_name', 'business_name'):
        if name in data:
            cleaned[name] = _text(data, name, MAX_NAME_LENGTH, 'the name')
    if 'tax_classification' in data:
        value = str(data.get('tax_classification') or '')
        if value and value not in TaxClassification.values:
            raise ValidationError({'tax_classification': 'Choose one of the classifications.'})
        cleaned['tax_classification'] = value
    if 'llc_tax_class' in data:
        value = str(data.get('llc_tax_class') or '').lower()
        if value and value not in LlcTaxClass.values:
            raise ValidationError({'llc_tax_class': 'Choose C, S or P.'})
        cleaned['llc_tax_class'] = value
    if 'other_classification' in data:
        cleaned['other_classification'] = _text(data, 'other_classification', 100, 'this')
    for name in ('exempt_payee_code', 'fatca_code'):
        if name in data:
            cleaned[name] = _text(data, name, 10, 'the code').upper()
    if 'address' in data:
        lines = [' '.join(line.split()) for line in str(data.get('address') or '').splitlines()]
        address = '\n'.join(line for line in lines if line)
        refuse_full_tin('address', address)
        if len(address) > MAX_ADDRESS_LENGTH:
            raise ValidationError(
                {'address': f'Keep the address to {MAX_ADDRESS_LENGTH} characters or fewer.'}
            )
        cleaned['address'] = address
    if 'tin_type' in data:
        value = str(data.get('tin_type') or '').lower()
        if value and value not in TinType.values:
            raise ValidationError({'tin_type': 'Choose SSN or EIN.'})
        cleaned['tin_type'] = value
    if 'tin_last4' in data:
        cleaned['tin_last4'] = clean_tin_last4(data.get('tin_last4'))
    if 'signed_on' in data:
        signed_on = data.get('signed_on')
        if signed_on in (None, ''):
            cleaned['signed_on'] = None
        elif isinstance(signed_on, date):
            cleaned['signed_on'] = signed_on
        else:
            raise ValidationError({'signed_on': 'Enter a date.'})
    if 'form_revision' in data:
        cleaned['form_revision'] = _text(data, 'form_revision', 50, 'the revision')
    if 'notes' in data:
        notes = str(data.get('notes') or '').replace('\r\n', '\n').strip()
        if len(notes) > MAX_NOTES_LENGTH:
            raise ValidationError(
                {'notes': f'Keep the notes to {MAX_NOTES_LENGTH} characters or fewer.'}
            )
        refuse_full_tin('notes', notes)
        cleaned['notes'] = notes
    # What only makes sense with the classification it belongs to is cleared with it.
    classification = cleaned.get('tax_classification')
    if classification is not None:
        if classification != TaxClassification.LLC:
            cleaned['llc_tax_class'] = ''
        if classification != TaxClassification.OTHER:
            cleaned['other_classification'] = ''
    return cleaned


def resolve_vendor(user: User, name: object, vendor_id: object = None) -> Vendor | None:
    """The user's existing vendor a typed `name` (and the picked `vendor_id`, which counts only
    while the text is still that vendor's name) points at, or `None` when there is none yet. Reads
    only; an unknown or foreign id is a `ValidationError` keyed `vendor_id`."""
    text = str(name or '')
    cleaned = check_name(text) if clean_name(text) else ''
    if not cleaned:
        return None
    if vendor_id not in (None, ''):
        try:
            picked = Vendor.objects.filter(pk=int(str(vendor_id)), user=user).first()
        except ValueError:
            picked = None
        if picked is None:
            raise ValidationError({'vendor_id': 'Unknown vendor.'})
        if picked.name.casefold() == cleaned.casefold():
            return picked
    return find_vendor(user, cleaned, normalize_key(cleaned), VendorAliasSource.USER)


def settled_status(*, has_vendor: bool, legal_name: str) -> str:
    """`ready` with a vendor and a legal name, else `needs_review`: where a W-9 that nothing is
    reading any more (typed in, or the reading given up) belongs."""
    return W9Status.READY if has_vendor and legal_name.strip() else W9Status.NEEDS_REVIEW


def _status_for(form: W9Form, *, has_vendor: bool, legal_name: str) -> str:
    if form.status in IN_PROGRESS_STATUSES:
        return form.status  # being read: not ours to move
    return settled_status(has_vendor=has_vendor, legal_name=legal_name)


def may_take_over(form: W9Form) -> bool:
    """Whether the user's edit may take a W-9 out of the reading (locked `form`, in progress):

    - one *waiting for credits* always: nothing is being read and nothing was charged for it, so
      typing it in is the free way out;
    - when reading is off (switched off or the AI is not configured), one *received* (nobody will
      read it) and one *processing* that has been so long enough to have lost its worker.

    Anything else is being read right now: the result would overwrite or race the edit."""
    from .processing import STUCK_AFTER  # processing imports this module

    if form.status == W9Status.WAITING_FOR_CREDITS:
        return True
    if ai.reading_enabled():
        return False
    if form.status == W9Status.RECEIVED:
        return True
    started = form.processing_started_at
    return (
        form.status == W9Status.PROCESSING
        and started is not None
        and started < timezone.now() - STUCK_AFTER
    )


def check_update_w9(form: W9Form, data: Mapping[str, Any]) -> bool:
    """The refusals of `update_w9` that need no lock and no write (the fields, the vendor, a
    W-9 in the Trash, one that is being read), for a caller that charges a rate limit in between
    so that a refused request spends nothing. `update_w9` decides again under its locks.

    Returns whether the save would **create a vendor**: the typed name matches none of the user's
    (an `update_w9` with a name no vendor has makes a new, vetted one).

    Raises:
        ValidationError: as `update_w9`.
    """
    cleaned = clean_fields(data)
    if form.deleted_at is not None:
        raise ValidationError(_TRASH_MESSAGE)
    if not form.uploaded:
        raise ValidationError('This W-9 has not finished uploading.')
    if form.status in IN_PROGRESS_STATUSES and set(cleaned) - {'notes'} and not may_take_over(form):
        raise BeingReadError(BEING_READ)
    if 'vendor' not in data or not clean_name(data.get('vendor')):
        return False
    try:
        return resolve_vendor(form.user, data.get('vendor'), data.get('vendor_id')) is None
    except ValidationError as exc:
        if hasattr(exc, 'error_dict') and 'vendor_id' in exc.error_dict:
            raise
        raise ValidationError({'vendor': exc.messages}) from None


def update_w9(form: W9Form, data: Mapping[str, Any]) -> W9Form:
    """Save the fields in `data` (only the keys present; see `FIELDS`, plus `vendor`, the typed
    name, and `vendor_id`, the picked vendor) on `form` and file it under that vendor.

    An empty `vendor` takes the vendor off. A name no vendor has creates one, vetted (the user
    confirmed it), and a vendor typed or picked is vetted. The form is *ready* once it has a vendor
    and a legal name, else *needs review*. The vendor it leaves, if unvetted and unused, goes.

    Raises:
        ValidationError: keyed by field; a trashed W-9 can't be changed.
    """
    cleaned = clean_fields(data)
    user = form.user
    has_vendor_key = 'vendor' in data
    vendor = None
    typed = ''
    if has_vendor_key:
        typed = clean_name(data.get('vendor'))
        try:
            vendor = resolve_vendor(user, data.get('vendor'), data.get('vendor_id'))
        except ValidationError as exc:
            if hasattr(exc, 'error_dict') and 'vendor_id' in exc.error_dict:
                raise
            raise ValidationError({'vendor': exc.messages}) from None

    old_vendor_id = form.vendor_id
    with transaction.atomic():
        # The vendor first, then the form: a merge takes them in that order too. The vendor is
        # read again under its lock (a lookup made before the transaction can be stale: merged
        # away or deleted in another tab, which would leave a foreign key to nothing).
        expected_vendor_id: int | None = None
        if has_vendor_key:
            vendor_pk = vendor.pk if vendor is not None else None
        else:
            # No `vendor` sent: the W-9 keeps its vendor, and the aliases below are written for
            # it, so it is the one to lock. Read now and checked again once the form is locked.
            expected_vendor_id = (
                W9Form.objects.filter(pk=form.pk, user=user)
                .values_list('vendor_id', flat=True)
                .first()
            )
            vendor_pk = expected_vendor_id
        if vendor_pk is not None:
            vendor = lock_vendor(vendor_pk)
            if vendor is None or vendor.user_id != user.pk:
                raise ValidationError({'vendor_id': VENDOR_GONE})
        locked = W9Form.objects.select_for_update(of=('self',)).get(pk=form.pk, user=user)
        if locked.deleted_at is not None:
            raise ValidationError(_TRASH_MESSAGE)
        if not locked.uploaded:
            raise ValidationError('This W-9 has not finished uploading.')
        if not has_vendor_key and locked.vendor_id != expected_vendor_id:
            raise ChangedElsewhereError()  # merged between the read and the lock
        if locked.status in IN_PROGRESS_STATUSES and set(cleaned) - {'notes'}:
            # The reading owns the fields until it settles: an edit now could be overwritten by
            # (or race) the result being applied. The notes and the vendor are the user's alone.
            # Unless nothing is reading it (see `may_take_over`): then the user's edit takes
            # it out of the queue, and a charge for a reading that never came is returned.
            if not may_take_over(locked):
                raise BeingReadError(BEING_READ)
            from .processing import release_locked  # processing imports this module

            release_locked(locked)
            locked.status = W9Status.NEEDS_REVIEW  # provisional: `_status_for` decides below

        if has_vendor_key:
            if typed and vendor is None:
                vendor = create_with_alias(
                    user, typed, normalize_key(typed), vetted=True, source=VendorAliasSource.USER
                )
            if vendor is not None:
                vet_vendor(vendor)
            new_vendor_id = vendor.pk if vendor is not None else None
        else:
            new_vendor_id = locked.vendor_id

        changed = [name for name, value in cleaned.items() if getattr(locked, name) != value]
        for name, value in cleaned.items():
            setattr(locked, name, value)
        locked.vendor = vendor if new_vendor_id is not None else None
        locked.status = _status_for(
            locked, has_vendor=new_vendor_id is not None, legal_name=locked.legal_name
        )
        if locked.status != W9Status.FAILED:
            locked.failure_reason = ''  # the user has taken it from here
        if changed:
            edited = list(locked.user_edited_fields)
            locked.user_edited_fields = edited + [n for n in changed if n not in edited]
        locked.save()

        if vendor is not None:
            for name in (locked.legal_name, locked.business_name):
                key = normalize_key(name) if name else ''
                if key:
                    ensure_alias(vendor, key, name, VendorAliasSource.W9)
        if old_vendor_id is not None and old_vendor_id != new_vendor_id:
            drop_if_orphan(old_vendor_id)
    form.refresh_from_db()
    return form


def mark_sent(form: W9Form, note: str = '') -> bool:
    """Say accounting has this W-9 (it was sent another way): stamps `sent_at`, with an optional
    note. Returns whether this call did it (a W-9 that was already sent is left as it is).

    Only a *ready* W-9 (a vendor and a legal name) can be marked: one that needs review is not
    finished, so accounting would be told about a form nobody has read.

    Raises:
        ValidationError: the W-9 is in the Trash or isn't ready, or the note is too long.
    """
    note = ' '.join(note.split())
    if len(note) > 255:
        raise ValidationError({'sent_note': 'Keep the note to 255 characters or fewer.'})
    refuse_full_tin('sent_note', note)
    if form.deleted_at is not None:
        raise ValidationError(_TRASH_MESSAGE)
    if form.status != W9Status.READY:
        raise ValidationError(NOT_READY)
    now = timezone.now()
    won = W9Form.objects.filter(
        pk=form.pk,
        user_id=form.user_id,
        uploaded=True,
        status=W9Status.READY,
        deleted_at__isnull=True,
        sent_at__isnull=True,
    ).update(sent_at=now, sent_note=note, updated_at=now)
    if won:
        form.sent_at, form.sent_note = now, note
    else:
        # Lost to a change since `form` was read: say why when it is that it stopped being ready.
        current = (
            W9Form.objects.filter(pk=form.pk, user_id=form.user_id, sent_at__isnull=True)
            .values_list('status', flat=True)
            .first()
        )
        if current is not None and current != W9Status.READY:
            raise ValidationError(NOT_READY)
    return bool(won)


def mark_unsent(form: W9Form) -> bool:
    """Take the "sent" mark off (it was a mistake). Returns whether this call did it."""
    if form.deleted_at is not None:
        raise ValidationError(_TRASH_MESSAGE)
    won = W9Form.objects.filter(
        pk=form.pk, user_id=form.user_id, deleted_at__isnull=True, sent_at__isnull=False
    ).update(sent_at=None, sent_note='', updated_at=timezone.now())
    if won:
        form.sent_at, form.sent_note = None, ''
    return bool(won)


def mark_many_sent(user: User, ids: list[Any]) -> int:
    """Mark the user's live W-9s with these ids as sent (the bulk bar). Ids that aren't theirs, are
    in the Trash, are already sent or aren't ready (only ready ones are listed on To send) are
    ignored. Returns how many were marked."""
    wanted: set[UUID] = set()
    for value in ids:
        try:
            wanted.add(UUID(str(value)))
        except ValueError:
            continue
    if not wanted:
        return 0
    now = timezone.now()
    return W9Form.objects.filter(
        user=user,
        pk__in=wanted,
        uploaded=True,
        status=W9Status.READY,
        deleted_at__isnull=True,
        sent_at__isnull=True,
    ).update(sent_at=now, updated_at=now)


def trash(form: W9Form) -> bool:
    """Move the W-9 to the Trash (it still counts toward storage until it is purged). Returns
    whether this call did it. A zip of a share that holds it is made stale by this, in the same
    transaction (`share_zip.invalidate_rows`: the shares' zip generation goes up and a ready zip is
    dropped), so a build in flight can not turn `ready` with this W-9 in it."""
    now = timezone.now()
    keys: list[str] = []
    with transaction.atomic():
        won = W9Form.objects.filter(
            pk=form.pk, user_id=form.user_id, deleted_at__isnull=True
        ).update(deleted_at=now, updated_at=now)
        if won:
            keys = _stale_share_zips(form)
    if won:
        form.deleted_at = now
        _delete_stale_zips(keys)
    return bool(won)


def _stale_share_zips(form: W9Form) -> list[str]:
    """A W-9 left or came back to the places that list it: the zips of the shares that hold it no
    longer have what their page lists. Returns the objects to delete after the commit."""
    # Imported here: the sharing modules need not load for every edit.
    from .share_zip import invalidate_rows

    return invalidate_rows(form.pk)


def _delete_stale_zips(keys: list[str]) -> None:
    """Delete the dropped zips' objects. Never raises (a storage error is logged by `share_zip`;
    the purge job also cleans)."""
    from .share_zip import delete_objects

    delete_objects(keys)


def restore(form: W9Form) -> bool:
    """Take the W-9 out of the Trash. Returns whether this call did it (and, like `trash`, made
    the zips of the shares that hold it stale in the same transaction)."""
    keys: list[str] = []
    with transaction.atomic():
        won = W9Form.objects.filter(
            pk=form.pk, user_id=form.user_id, deleted_at__isnull=False
        ).update(deleted_at=None, updated_at=timezone.now())
        if won:
            keys = _stale_share_zips(form)
    if won:
        form.deleted_at = None
        _delete_stale_zips(keys)
        # A W-9 trashed before its reading started (it waits while trashed) is read now.
        if form.status == W9Status.RECEIVED and form.uploaded and ai.reading_enabled():
            from .processing import enqueue_processing  # processing imports this module

            enqueue_processing(form.pk)
    return bool(won)


FILL_IN_GONE = 'This W-9 is no longer waiting for credits.'


def fill_in_myself(form: W9Form) -> bool:
    """Cancel the pending reading of a W-9 *waiting for credits* and leave it to the user to fill
    in: a conditional write (`waiting_for_credits` -> `needs_review`, or `ready` when it already has
    a vendor and a legal name) under the row lock, so a worker that claimed it meanwhile wins and
    this is a no-op. Nothing is charged while a W-9 waits, so nothing is refunded (`release_locked`
    returns a charge for the attempt if there is one). Returns whether this call did it."""
    from .processing import release_locked  # processing imports this module

    if form.deleted_at is not None:
        raise ValidationError(_TRASH_MESSAGE)
    with transaction.atomic():
        locked = (
            W9Form.objects.select_for_update(of=('self',))
            .select_related('user')
            .filter(
                pk=form.pk,
                user_id=form.user_id,
                status=W9Status.WAITING_FOR_CREDITS,
                uploaded=True,
                deleted_at__isnull=True,
            )
            .first()
        )
        if locked is None:
            return False
        release_locked(locked)
        locked.status = settled_status(
            has_vendor=locked.vendor_id is not None, legal_name=locked.legal_name
        )
        won = W9Form.objects.filter(
            pk=locked.pk, status=W9Status.WAITING_FOR_CREDITS, attempt_id=locked.attempt_id
        ).update(
            status=locked.status,
            next_attempt_at=None,
            processing_started_at=None,
            queued_at=None,
            last_error='',
            updated_at=timezone.now(),
        )
    if won:
        form.refresh_from_db()
    return bool(won)


# -- Reading again --------------------------------------------------------------------------------

ALREADY_BEING_READ = 'This W-9 is already being read.'
READING_OFF = 'Reading W-9s is switched off on this site. Fill in the details yourself.'


def check_reprocess(form: W9Form, expected_cost: int | None = None) -> int:
    """Every refusal `reprocess` can make that needs no write or lock (the view runs this *before*
    it charges its rate limit, so a refused request spends none of it). Returns the price.
    `expected_cost` is what the caller confirmed (the API's query parameter; `None` accepts
    whatever it costs).

    Raises:
        ReadingCostChangedError: the price is not `expected_cost` (nothing was changed or charged).
        StorageNotConfiguredError: W-9 storage is not set up on this site.
        AccountFrozenError: storage is unpaid.
        InsufficientCreditsError: the balance can't cover the price (so a user gets an immediate
            answer instead of a W-9 silently waiting).
        ValidationError: it is in the Trash, already being read, or can't be read again (a file
            too large to read, one with nothing stored), or reading is off on this site
            (switched off by staff, or the AI is not configured).
    """
    if form.deleted_at is not None:
        raise ValidationError('Restore this W-9 from the Trash first.')
    if form.status in IN_PROGRESS_STATUSES:
        raise BeingReadError(ALREADY_BEING_READ)
    if form.failure_reason in NOT_REPROCESSABLE or not form.uploaded or not form.file_key:
        raise ValidationError('This file cannot be read again.')
    if not ai.reading_enabled():
        raise ValidationError(READING_OFF)
    if not storage_is_configured():
        raise StorageNotConfiguredError()
    if is_frozen(form.user):
        raise AccountFrozenError()
    price = W9Settings.load().price_per_file
    if expected_cost is not None and expected_cost != price:
        raise ReadingCostChangedError(price)
    if price > 0 and get_balance(form.user) < price:
        raise InsufficientCreditsError('Insufficient credits')
    return price


def reprocess(form: W9Form, expected_cost: int | None = None) -> W9Form:
    """Read the W-9 again. Costs `price_per_file` credits again; the fields the user typed and the
    notes are kept. It goes back to `received` with a new `attempt_id` and is queued.

    Raises what `check_reprocess` raises (decided again under the row lock, with `expected_cost`).
    """
    from .processing import enqueue_processing  # processing imports this module

    with transaction.atomic():
        locked = (
            W9Form.objects.select_for_update(of=('self',))
            .select_related('user')
            .get(pk=form.pk, user_id=form.user_id)
        )
        check_reprocess(locked, expected_cost)
        locked.attempt_id = uuid.uuid4()
        locked.attempts = 0
        locked.status = W9Status.RECEIVED
        locked.failure_reason = ''
        locked.next_attempt_at = None
        locked.processing_started_at = None
        locked.last_error = ''
        locked.refunded_at = None
        locked.credits_charged = 0
        locked.save(
            update_fields=[
                'attempt_id',
                'attempts',
                'status',
                'failure_reason',
                'next_attempt_at',
                'processing_started_at',
                'last_error',
                'refunded_at',
                'credits_charged',
                'updated_at',
            ]
        )
        enqueue_processing(locked.pk)
    form.refresh_from_db()
    return form
