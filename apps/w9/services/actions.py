"""What the user does with a W-9: fill in its fields (and file it under a vendor), mark it as sent
to accounting, move it to the Trash and back. Shared by the web views (and, later, an API), which
turn a `ValidationError` into a 422.

**The full taxpayer ID is never stored.** `tin_last4` takes exactly four digits; a longer number is
refused ("Only the last 4 digits are kept.") and never written, logged or echoed back.

**Vendors.** Saving a W-9 under a vendor confirms it (the vendor becomes vetted), and the legal and
business names become names the vendor is known by (aliases from `W9`), so receipts read as
"Northwind Studio" are filed under it too -- but never a name another vendor already holds
(`ensure_alias`, not `point_alias`). Lock order, as everywhere vendors are involved: the vendor row
first (`FOR NO KEY UPDATE`), then the W-9's.
"""

import re
from collections.abc import Mapping
from datetime import date
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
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
    MAX_ADDRESS_LENGTH,
    MAX_NAME_LENGTH,
    MAX_NOTES_LENGTH,
    LlcTaxClass,
    TaxClassification,
    TinType,
    Vendor,
    VendorAliasSource,
    W9Form,
    W9Status,
)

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


def _text(data: Mapping[str, Any], name: str, maximum: int, label: str) -> str:
    value = ' '.join(str(data.get(name) or '').split())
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


def _status_for(form: W9Form, *, has_vendor: bool, legal_name: str) -> str:
    if form.status in (W9Status.RECEIVED, W9Status.PROCESSING):
        return form.status  # being read (a later release): not ours to move
    return W9Status.READY if has_vendor and legal_name.strip() else W9Status.NEEDS_REVIEW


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
        if vendor is not None:
            lock_vendor(vendor.pk)  # the vendor first, then the form: a merge takes them so too
        locked = W9Form.objects.select_for_update(of=('self',)).get(pk=form.pk, user=user)
        if locked.deleted_at is not None:
            raise ValidationError(_TRASH_MESSAGE)
        if not locked.uploaded:
            raise ValidationError('This W-9 has not finished uploading.')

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
            vendor = locked.vendor

        changed = [name for name, value in cleaned.items() if getattr(locked, name) != value]
        for name, value in cleaned.items():
            setattr(locked, name, value)
        locked.vendor = vendor if new_vendor_id is not None else None
        locked.status = _status_for(
            locked, has_vendor=new_vendor_id is not None, legal_name=locked.legal_name
        )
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

    Raises:
        ValidationError: the W-9 is in the Trash, or the note is too long.
    """
    note = ' '.join(note.split())
    if len(note) > 255:
        raise ValidationError({'sent_note': 'Keep the note to 255 characters or fewer.'})
    if form.deleted_at is not None:
        raise ValidationError(_TRASH_MESSAGE)
    now = timezone.now()
    won = W9Form.objects.filter(
        pk=form.pk,
        user_id=form.user_id,
        uploaded=True,
        deleted_at__isnull=True,
        sent_at__isnull=True,
    ).update(sent_at=now, sent_note=note, updated_at=now)
    if won:
        form.sent_at, form.sent_note = now, note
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
    in the Trash or are already sent are ignored. Returns how many were marked."""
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
        user=user, pk__in=wanted, uploaded=True, deleted_at__isnull=True, sent_at__isnull=True
    ).update(sent_at=now, updated_at=now)


def trash(form: W9Form) -> bool:
    """Move the W-9 to the Trash (it still counts toward storage until it is purged). Returns
    whether this call did it."""
    now = timezone.now()
    won = W9Form.objects.filter(pk=form.pk, user_id=form.user_id, deleted_at__isnull=True).update(
        deleted_at=now, updated_at=now
    )
    if won:
        form.deleted_at = now
    return bool(won)


def restore(form: W9Form) -> bool:
    """Take the W-9 out of the Trash. Returns whether this call did it."""
    won = W9Form.objects.filter(pk=form.pk, user_id=form.user_id, deleted_at__isnull=False).update(
        deleted_at=None, updated_at=timezone.now()
    )
    if won:
        form.deleted_at = None
    return bool(won)
