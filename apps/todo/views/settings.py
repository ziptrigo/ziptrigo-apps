"""`/todo/settings/`: the list To-do opens on, the default due time, the default reminder, where an overdue On hold or Blocked task shows on
Today, the free-tasks line and the price,
the storage line and the email address tasks can be sent to (`views.inbox`).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core.htmx import is_htmx
from apps.core.services import retention

from ..forms import SettingsForm, ShrinkSettingsForm
from ..forms.reminder import UNITS as REMINDER_UNITS
from ..models import DefaultView, MutedOverdue, ReminderChannel, SnoozeChoice, TodoSettings
from ..services import (
    daily_storage_rate,
    describe_daily_rate,
    get_account,
    reminders,
    update_default_due_time,
)
from ..services.accounts import set_default_view, set_muted_overdue
from ..services.reminders import split_offset
from .common import (
    form_error_lines,
    free_line,
    limited,
    message_response,
    refuse,
    render_page,
    validation_lines,
)
from .inbox import inbox_context

SLOT = '#settings-msg'
SHRINK_SLOT = '#shrink-settings-msg'


def _form_context(request: AuthenticatedHttpRequest, *, saved: bool = False) -> dict:
    account = get_account(request.user)
    config = TodoSettings.load()
    minutes = account.default_reminder_minutes
    amount, unit = split_offset(minutes) if minutes is not None else (5, 'minutes')
    used, free = free_line(account, config)
    return {
        'account': account,
        'free_used': used,
        'free_total': free,
        'task_price': config.task_price,
        'stored_bytes': account.stored_bytes,
        'storage_daily_text': describe_daily_rate(daily_storage_rate(account.stored_bytes)),
        'storage_frozen': account.is_frozen,
        'saved': saved,
        'reminder_amount': amount,
        'reminder_unit': unit,
        'reminder_units': REMINDER_UNITS,
        'reminder_channels': ReminderChannel.choices,
        'snooze_choices': SnoozeChoice.choices,
        'muted_overdue_choices': MutedOverdue.choices,
        'default_view_choices': DefaultView.choices,
        **shrink_context(account),
    }


def shrink_context(account, *, saved: bool = False) -> dict:
    """What the "Shrink new images" section needs: the account's choice and how long the site
    keeps originals."""
    return {
        'shrink_new_images': account.shrink_new_images,
        'original_retention_days': retention.retention_days(),
        'shrink_saved': saved,
    }


@login_required
@require_http_methods(['GET', 'POST'])
@ensure_csrf_cookie
def settings_page(request: AuthenticatedHttpRequest) -> HttpResponse:
    """GET: the page. POST: save the list To-do opens on, the default due time, the default
    reminder, how long Snooze waits and where an overdue muted task shows."""
    if request.method == 'POST':
        return _save(request)
    context = {**_form_context(request), **inbox_context(request.user)}
    return render_page(request, 'todo/settings.html', context, nav='settings')


def _save(request: AuthenticatedHttpRequest) -> HttpResponse:
    form = SettingsForm(request.POST)
    fallback = reverse('todo:settings')
    if not form.is_valid():
        return refuse(request, form_error_lines(form), retarget=SLOT, fallback=fallback)
    if (response := limited(request, 'TODO_EDIT_USER', retarget=SLOT)) is not None:
        return response
    account = get_account(request.user)
    try:
        with transaction.atomic():  # every setting is saved, or none
            if form.cleaned_data.get('default_view'):
                set_default_view(account, form.cleaned_data['default_view'])
            update_default_due_time(account, form.cleaned_data['default_due_time'])
            if form.reminder_defaults is not None:
                reminders.set_defaults(
                    account, minutes=form.reminder_defaults[0], channel=form.reminder_defaults[1]
                )
            if form.cleaned_data.get('snooze_minutes') is not None:
                reminders.set_snooze(account, form.cleaned_data['snooze_minutes'])
            if form.cleaned_data.get('muted_overdue'):
                set_muted_overdue(account, form.cleaned_data['muted_overdue'])
    except ValidationError as exc:
        return refuse(request, validation_lines(exc), retarget=SLOT, fallback=fallback)
    if not is_htmx(request):
        messages.success(request, 'Saved.')
        return redirect(fallback)
    return render(request, 'todo/partials/settings_form.html', _form_context(request, saved=True))


@login_required
@require_POST
def settings_shrink(request: AuthenticatedHttpRequest) -> HttpResponse:
    """`POST /todo/settings/shrink/`: save "Shrink new images" (issue #403), on change. Validated
    first, then `TODO_EDIT_USER` is charged; a 422 into `#shrink-settings-msg`."""
    fallback = reverse('todo:settings')
    form = ShrinkSettingsForm(request.POST)
    if not form.is_valid():
        lines = form_error_lines(form)
        if is_htmx(request):
            return message_response(request, lines, retarget=SHRINK_SLOT)
        for line in lines:
            messages.error(request, line)
        return redirect(fallback)
    if (response := limited(request, 'TODO_EDIT_USER', retarget=SHRINK_SLOT)) is not None:
        return response
    account = get_account(request.user)
    wanted = form.cleaned_data['shrink_new_images']
    if account.shrink_new_images != wanted:
        account.shrink_new_images = wanted
        account.save(update_fields=['shrink_new_images'])
    if not is_htmx(request):
        messages.success(request, 'Saved.')
        return redirect(fallback)
    return render(
        request,
        'todo/partials/settings_shrink_form.html',
        shrink_context(account, saved=True),
    )
