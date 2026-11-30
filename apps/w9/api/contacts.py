"""The accounting contact endpoints (`/api/w9/contacts`): the short, ordered list of people you
send W-9s to (the website's Settings page). The same `apps.w9.services.contacts` the page calls.

Every change spends `W9_EDIT_USER`, charged after the fields were checked, so a refused request
spends nothing. See `common.py` for the status codes."""

from uuid import UUID

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404

from ..models import W9Contact
from ..schemas import (
    W9ContactCreateSchema,
    W9ContactOrderSchema,
    W9ContactSchema,
    W9ContactUpdateSchema,
)
from ..services import contacts
from .common import charge, mapped_errors
from .router import router


def _check(*, name: object = None, email: object = None) -> dict[str, str]:
    """The cheap checks of the fields given (no lock, no write), every refusal together; the
    cleaned values."""
    errors: dict[str, list[str]] = {}
    cleaned: dict[str, str] = {}
    for check, value, field in (
        (contacts.clean_name, name, 'name'),
        (contacts.clean_email, email, 'email'),
    ):
        if value is None:
            continue
        try:
            cleaned[field] = check(value)
        except ValidationError as exc:
            errors.setdefault(field, []).extend(exc.message_dict[field])
    if errors:
        with mapped_errors():
            raise ValidationError(errors)
    return cleaned


def _owned(request, contact_id: UUID) -> W9Contact:
    return get_object_or_404(W9Contact, pk=contact_id, user=request.auth)


@router.get('/contacts', response=list[W9ContactSchema])
def list_contacts(request):
    """Your accounting contacts, in your order (at most 20)."""
    return contacts.list_contacts(request.auth)


@router.post('/contacts', response={201: W9ContactSchema})
def create_contact(request, payload: W9ContactCreateSchema):
    """Add a contact at the end of the list. 400 for a missing name or a bad address, the same
    address as another contact (ignoring case) or too many contacts: all of them refused before
    the budget is charged."""
    cleaned = _check(name=payload.name, email=payload.email)
    with mapped_errors():
        contacts.check_new_contact(request.auth, cleaned['email'])
    charge(request, 'W9_EDIT_USER')
    with mapped_errors():
        return 201, contacts.create_contact(request.auth, payload.name, payload.email)


@router.post('/contacts/reorder', response=list[W9ContactSchema])
def reorder_contacts(request, payload: W9ContactOrderSchema):
    """Set the order: the contacts named take, in the order given, the places the named ones
    already hold (ids that are not yours are ignored). Answers every contact in the new order. An
    empty list changes nothing and spends nothing."""
    if payload.ids:
        charge(request, 'W9_EDIT_USER')
        contacts.reorder_contacts(request.auth, payload.ids)
    return contacts.list_contacts(request.auth)


@router.patch('/contacts/{contact_id}', response=W9ContactSchema)
def update_contact(request, contact_id: UUID, payload: W9ContactUpdateSchema):
    """Change a contact's name and/or email (only the keys present; `null` leaves one as it is). A
    link already sent to the old address keeps working: it never pointed at the contact. A body
    that changes nothing (or sends the values already stored) spends nothing."""
    contact = _owned(request, contact_id)
    sent = {k: v for k, v in payload.dict(exclude_unset=True).items() if v is not None}
    cleaned = _check(**sent)
    # What is already stored is not a change: a body of those values spends nothing.
    changes = {k: v for k, v in cleaned.items() if v != getattr(contact, k)}
    if not changes:
        return contact
    with mapped_errors():
        contacts.check_update_contact(contact, changes.get('email'))
    charge(request, 'W9_EDIT_USER')
    with mapped_errors():
        return contacts.update_contact(contact, **changes)


@router.delete('/contacts/{contact_id}', response={204: None})
def delete_contact(request, contact_id: UUID):
    """Delete a contact. W-9s already sent to them are unchanged."""
    contact = _owned(request, contact_id)
    charge(request, 'W9_EDIT_USER')
    contacts.delete_contact(contact)
    return 204, None
