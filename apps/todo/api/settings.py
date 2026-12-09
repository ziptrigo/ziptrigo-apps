"""The settings and inbox endpoints (`/api/todo/settings`, `/api/todo/inbox`): the default due time,
the default reminder, who may add tasks by email, what the account has used this month and what its
attachments cost, and the address tasks can be emailed to. Each calls the service the Settings page
uses; changes spend `TODO_EDIT_USER`, regenerating the address `TODO_REGENERATE_USER`.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.accounts.models import User
from apps.billing.services import get_balance
from apps.core.services.retention import retention_days

from .. import services
from ..models import TodoAccount, TodoSettings
from ..schemas import InboxSchema, SettingsSchema, SettingsUpdateSchema
from ..services import reminders
from ..services.accounts import (
    clean_default_view,
    clean_muted_overdue,
    set_default_view,
    set_muted_overdue,
)
from ..services.recent_emails import recent_emails
from .common import charge, mapped_errors
from .router import router


def _settings(user: User) -> dict:
    account = services.get_account(user)
    config = TodoSettings.load()
    used, free = services.month_usage(account, config)
    return {
        'default_due_time': account.default_due_time,
        'default_reminder_minutes': account.default_reminder_minutes,
        'default_reminder_channel': account.default_reminder_channel,
        'snooze_minutes': account.snooze_minutes,
        'muted_overdue': account.muted_overdue,
        'default_view': account.default_view,
        'sender_allowlist': list(account.sender_allowlist),
        'shrink_new_images': account.shrink_new_images,
        'original_retention_days': retention_days(),
        'tasks_created_this_month': used,
        'free_tasks_per_month': free,
        'task_price': config.task_price,
        'creation_blocked': account.is_blocked,
        'stored_bytes': account.stored_bytes,
        'storage_credits_per_day': f'{services.daily_storage_rate(account.stored_bytes):f}',
        'storage_frozen': account.is_frozen,
        'credits_balance': get_balance(user),
        'max_attachment_bytes': config.max_attachment_bytes,
        'max_attachments_per_task': config.max_attachments_per_task,
    }


def _save(account: TodoAccount, user: User, changes: dict) -> None:
    """Apply the changes, all or none (a refusal rolls the others back)."""
    with transaction.atomic():
        if 'default_due_time' in changes:
            if changes['default_due_time'] is None:
                raise ValidationError({'default_due_time': 'Enter a time.'})
            services.update_default_due_time(account, changes['default_due_time'])
        if 'default_reminder_minutes' in changes or 'default_reminder_channel' in changes:
            minutes = (
                changes['default_reminder_minutes']
                if 'default_reminder_minutes' in changes
                else account.default_reminder_minutes
            )
            channel = (
                changes['default_reminder_channel']
                if 'default_reminder_channel' in changes
                else account.default_reminder_channel
            )
            reminders.set_defaults(account, minutes=minutes, channel=channel or '')
        if 'snooze_minutes' in changes:
            reminders.set_snooze(account, changes['snooze_minutes'])
        if 'muted_overdue' in changes:
            set_muted_overdue(account, changes['muted_overdue'])
        if 'default_view' in changes:
            set_default_view(account, changes['default_view'])
        if 'sender_allowlist' in changes:
            services.update_inbox_settings(user, sender_allowlist=changes['sender_allowlist'] or [])
        if (
            'shrink_new_images' in changes
            and account.shrink_new_images != (changes['shrink_new_images'])
        ):
            account.shrink_new_images = changes['shrink_new_images']
            account.save(update_fields=['shrink_new_images'])


def _check(changes: dict) -> None:
    """The refusals of `_save` that need no database, told before the budget is spent."""
    if 'default_due_time' in changes and changes['default_due_time'] is None:
        raise ValidationError({'default_due_time': 'Enter a time.'})
    if changes.get('default_reminder_minutes') is not None:
        reminders.clean_minutes(changes['default_reminder_minutes'])
    if 'default_reminder_channel' in changes:
        reminders.clean_channel(changes['default_reminder_channel'] or '')
    if 'snooze_minutes' in changes:
        reminders.clean_snooze(changes['snooze_minutes'])
    if 'muted_overdue' in changes:
        clean_muted_overdue(changes['muted_overdue'])
    if 'default_view' in changes:
        clean_default_view(changes['default_view'])
    if 'shrink_new_images' in changes and changes['shrink_new_images'] is None:
        raise ValidationError({'shrink_new_images': 'Choose true or false.'})


@router.get('/settings', response=SettingsSchema)
def get_settings(request):
    """The account's settings and, read-only, its usage this month, its storage and the credit
    balance (`credits_balance`)."""
    return _settings(request.auth)


@router.patch('/settings', response=SettingsSchema)
def update_settings(request, payload: SettingsUpdateSchema):
    """Change the default due time, the default reminder (`default_reminder_minutes` and
    `default_reminder_channel`; `null` minutes: no default reminder), how long Snooze waits on a
    pushed reminder (`snooze_minutes`: 15, 60, 480 or 1440), where an overdue task that is On hold
    or Blocked shows on Today (`muted_overdue`: `dimmed`, `hidden` or `section`), the list To-do
    opens on (`default_view`: `today`, `upcoming` or `all`) and/or who may add tasks by
    email (`sender_allowlist`; `[]` or `null`: anyone). Only the fields present are applied, all or
    none. They apply to tasks created (or first given a date) afterwards; changing the default due
    time moves the reminders of date-only tasks.

    A missing due time, a reminder time outside 0 to 43,200 minutes, an unknown channel and a
    snooze that isn't one of the four, a `muted_overdue` or a `default_view` that isn't one of the
    three (`null` included) and a `null` `shrink_new_images` are refused before
    `TODO_EDIT_USER` is spent; a sender allowlist the service then refuses still spends one.
    `shrink_new_images` (whether new images are shrunk after upload; see `GET /settings`) set to the
    value it already has is a no-op and spends nothing; `original_retention_days` is read-only (a
    422)."""
    changes = payload.model_dump(exclude_unset=True)
    account = services.get_account(request.auth)
    if 'shrink_new_images' in changes and changes['shrink_new_images'] == account.shrink_new_images:
        del changes['shrink_new_images']  # already so: nothing to save, nothing to spend
    if changes:
        with mapped_errors():
            _check(changes)
            charge(request, 'TODO_EDIT_USER')
            _save(account, request.auth, changes)
    return _settings(request.auth)


def _inbox(user: User) -> dict:
    account = services.get_account(user)
    return {
        'address': services.inbox_address(services.active_inbox_code(account).code),
        'sender_allowlist': list(account.sender_allowlist),
        'recent_emails': [
            {
                'id': email.pk,
                'from_address': email.from_address,
                'sender_authenticated': email.sender_authenticated,
                'subject': email.subject,
                'received_at': email.received_at,
                'status': email.status,
                'note': email.note,
                'task': email.task.number if email.task is not None else None,
            }
            for email in recent_emails(user)
        ],
    }


@router.get('/inbox', response=InboxSchema)
def get_inbox(request):
    """The address tasks can be emailed to (`todo+<code>@...`: the subject becomes the title, the
    body the description and the attachments the task's attachments) and who may send to it (an
    empty list accepts anyone; change it with `PATCH /settings`) and, as `recent_emails`, the 20
    emails that reached it most recently (accepted or rejected, newest first), as the website's
    Settings page lists them."""
    return _inbox(request.auth)


@router.post('/inbox/regenerate', response=InboxSchema)
def regenerate_inbox(request):
    """Retire the current address immediately and issue a new one. Mail still sent to the old
    address is dropped."""
    charge(request, 'TODO_REGENERATE_USER')
    services.regenerate_inbox_code(request.auth)
    return _inbox(request.auth)
