"""The inbox endpoints (`/api/w9/inbox`): the address W-9s can be emailed to, who may send to it,
and the latest emails it got. The twin of the Settings page's "Receive W-9s by email" section
(`apps.w9.views.inbox`), calling `apps.w9.services.inbox`. See `common.py` for the status codes."""

from django.core.exceptions import ValidationError

from apps.core.services.mail.addresses import parse_allowlist

from ..schemas import W9InboxSchema, W9InboxUpdateSchema
from ..services import inbox as services
from .common import charge, mapped_errors
from .router import router


def _inbox(user) -> dict:
    emails = services.recent_emails(user)
    return {
        'address': services.inbox_address_for(user),
        'sender_allowlist': list(services.get_account(user).sender_allowlist),
        'recent_emails': [
            {
                'id': email.pk,
                'from_address': email.from_address,
                'sender_authenticated': email.sender_authenticated,
                'subject': getattr(email, 'safe_subject', ''),
                'received_at': email.received_at,
                'status': email.status,
                'outcome': getattr(email, 'outcome', ''),
                'note': getattr(email, 'safe_note', ''),
                'form_ids': [form.pk for form in getattr(email, 'all_forms', [])],
            }
            for email in emails
        ],
    }


@router.get('/inbox', response=W9InboxSchema)
def get_inbox(request):
    """The inbox address, the accepted senders (an empty list accepts anyone) and the latest 20
    emails it received, with what became of each."""
    return _inbox(request.auth)


@router.patch('/inbox', response=W9InboxSchema)
def update_inbox(request, payload: W9InboxUpdateSchema):
    """Change the accepted senders: a list of addresses and `*@domain` wildcards (send `[]` to
    accept anyone). `null`, no body, or the list already stored changes nothing and spends nothing. 400 for an entry that
    isn't an address or wildcard, or too many; 429 over `W9_EDIT_USER`, which a refused request does
    not spend."""
    allowlist = payload.sender_allowlist
    if allowlist is not None:
        try:  # the entries first: a refused list spends nothing
            parsed = parse_allowlist(allowlist)
        except ValidationError as exc:
            with mapped_errors():
                raise ValidationError({'sender_allowlist': list(exc.messages)}) from exc
        if parsed != list(services.get_account(request.auth).sender_allowlist):
            charge(request, 'W9_EDIT_USER')  # the list already stored is no change: free
            with mapped_errors():
                services.update_inbox_settings(request.auth, sender_allowlist=allowlist)
    return _inbox(request.auth)


@router.post('/inbox/regenerate', response=W9InboxSchema)
def regenerate_inbox(request):
    """Retire the current address immediately and issue a new one. Mail still sent to the old
    address is dropped. 429 over `W9_REGENERATE_USER`."""
    charge(request, 'W9_REGENERATE_USER')
    services.regenerate_inbox_code(request.auth)
    return _inbox(request.auth)
