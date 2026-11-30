"""Accounting contacts (issue #360, phase 4): the people the user sends W-9s to, kept as a short
ordered list (`W9Contact`) that the send dialog offers as checkboxes.

Every write that counts or orders the contacts takes the user's `W9Account` row first
(`accounts.lock_account`), so two requests can't both pass the cap. Refusals are
`ValidationError`s keyed by field (`name`, `email`; `__all__` for none). The cheap field checks
(`clean_name`, `clean_email`) are separate from the writes so a view can make them *before* it
charges a rate limit: a refused form spends nothing.
"""

from collections.abc import Iterable
from uuid import UUID

from django.contrib.auth.base_user import BaseUserManager
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction

from apps.accounts.models import User

from ..limits import CONTACT_EMAIL_MAX, CONTACT_NAME_MAX, MAX_CONTACTS_PER_USER
from ..models import W9Contact
from .accounts import lock_account
from .text import clean_line

TOO_MANY_MESSAGE = 'You have too many contacts. Delete one first.'
DUPLICATE_MESSAGE = 'You already have a contact with this email address.'


def normalize_email(email: str) -> str:
    """An address as stored: surrounding space dropped, the domain lower-cased (the local part is
    kept as typed)."""
    return BaseUserManager.normalize_email(email.strip())


def clean_name(value: object) -> str:
    name = clean_line(value)
    if not name:
        raise ValidationError({'name': 'Give the contact a name.'})
    if len(name) > CONTACT_NAME_MAX:
        raise ValidationError({'name': f'Keep the name to {CONTACT_NAME_MAX} characters or fewer.'})
    return name


def clean_email(value: object) -> str:
    email = str(value or '').strip()
    if not email:
        raise ValidationError({'email': "Enter the contact's email address."})
    if len(email) > CONTACT_EMAIL_MAX:
        raise ValidationError({'email': 'Enter a valid email address.'})
    try:
        validate_email(email)
    except ValidationError:
        raise ValidationError({'email': 'Enter a valid email address.'}) from None
    return normalize_email(email)


def list_contacts(user: User) -> list[W9Contact]:
    return list(W9Contact.objects.filter(user=user))


def contacts_by_id(user: User, ids: Iterable[object]) -> list[W9Contact]:
    """The user's contacts with these ids, in the order the user keeps them. An id that is not a
    contact of theirs (or not an id) is a refusal keyed `contacts`: the dialog only offers their
    own, so it can only come from a page out of date or a hand-made request."""
    wanted: set[UUID] = set()
    for value in ids:
        try:
            wanted.add(UUID(str(value)))
        except ValueError:
            raise ValidationError({'contacts': 'Choose your own contacts.'}) from None
    if not wanted:
        return []
    found = list(W9Contact.objects.filter(user=user, pk__in=wanted))
    if len(found) != len(wanted):
        raise ValidationError({'contacts': 'Choose your own contacts.'})
    return found


def check_new_contact(user: User, email: str) -> None:
    """The refusals of adding a contact that need no lock and no write: `MAX_CONTACTS_PER_USER`
    already, or this (cleaned) address on another contact ignoring case. `create_contact` decides
    again under the lock; this is for a caller that charges a rate limit in between, so that a
    refused request spends nothing."""
    existing = W9Contact.objects.filter(user=user)
    if existing.count() >= MAX_CONTACTS_PER_USER:
        raise ValidationError({'__all__': TOO_MANY_MESSAGE})
    if existing.filter(email__iexact=email).exists():
        raise ValidationError({'email': DUPLICATE_MESSAGE})


def check_update_contact(contact: W9Contact, email: str | None) -> None:
    """The lock-free refusal of `update_contact`: a (cleaned) new address another contact has."""
    if email is None or email.lower() == contact.email.lower():
        return
    clash = W9Contact.objects.filter(user=contact.user_id, email__iexact=email)
    if clash.exclude(pk=contact.pk).exists():
        raise ValidationError({'email': DUPLICATE_MESSAGE})


def create_contact(user: User, name: object, email: object) -> W9Contact:
    """Add a contact at the end of the list.

    Raises:
        ValidationError: no name or one too long, a bad address, the same address as another
            contact ignoring case, or `MAX_CONTACTS_PER_USER` contacts already.
    """
    cleaned_name, cleaned_email = clean_name(name), clean_email(email)
    with transaction.atomic():
        lock_account(user)
        check_new_contact(user, cleaned_email)
        last = (
            W9Contact.objects.filter(user=user)
            .order_by('-position')
            .values_list('position', flat=True)
            .first()
        )
        try:
            with transaction.atomic():
                return W9Contact.objects.create(
                    user=user,
                    name=cleaned_name,
                    email=cleaned_email,
                    position=0 if last is None else last + 1,
                )
        except IntegrityError:
            raise ValidationError({'email': DUPLICATE_MESSAGE}) from None


def update_contact(contact: W9Contact, *, name: object = None, email: object = None) -> W9Contact:
    """Change a contact's name and/or email (`None` leaves a field as it is).

    Raises:
        ValidationError: as `create_contact`.
    """
    cleaned_name = clean_name(name) if name is not None else None
    cleaned_email = clean_email(email) if email is not None else None
    with transaction.atomic():
        lock_account(contact.user)
        fresh = W9Contact.objects.select_for_update().filter(pk=contact.pk).first()
        if fresh is None:
            raise ValidationError({'__all__': 'This contact no longer exists.'})
        check_update_contact(fresh, cleaned_email)
        if cleaned_name is not None:
            fresh.name = cleaned_name
        if cleaned_email is not None:
            fresh.email = cleaned_email
        try:
            with transaction.atomic():
                fresh.save(update_fields=['name', 'email'])
        except IntegrityError:
            raise ValidationError({'email': DUPLICATE_MESSAGE}) from None
    contact.name, contact.email = fresh.name, fresh.email
    return contact


def delete_contact(contact: W9Contact) -> None:
    """Remove a contact. A link already sent to its address keeps working: it never pointed at the
    contact."""
    W9Contact.objects.filter(pk=contact.pk, user_id=contact.user_id).delete()


def reorder_contacts(user: User, ids: list[UUID]) -> None:
    """Write the order a drag posted: the contacts named take, in the order given, the positions
    the named ones already hold, so a list from a page that is out of date can't tie two
    contacts. Ids that are not the user's contacts are ignored. Equal positions (a list never
    ordered by hand) are numbered first, so the swap is real."""
    with transaction.atomic():
        lock_account(user)
        everyone = list(W9Contact.objects.filter(user=user))
        if len({c.position for c in everyone}) != len(everyone):
            for index, contact in enumerate(everyone):
                contact.position = index
            W9Contact.objects.bulk_update(everyone, ['position'])
        by_id = {c.pk: c for c in everyone}
        named = [by_id[i] for i in dict.fromkeys(ids) if i in by_id]
        positions = sorted(c.position for c in named)
        changed = []
        for contact, position in zip(named, positions, strict=True):
            if contact.position != position:
                contact.position = position
                changed.append(contact)
        if changed:
            W9Contact.objects.bulk_update(changed, ['position'])
