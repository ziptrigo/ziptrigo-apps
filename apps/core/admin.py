"""Admin registrations for `core`'s own models: the scheduler's job status, the singleton
`CoreSettings` page (issue #58, mirrors `apps.file_transfer.admin.FileTransferSettingsAdmin`),
a read-only `EmailVerification` admin for support, a read-only `RateLimitCounter` admin
(issue #53 code review) for debugging which rules are actually tripping, and a read-only
`Notification` admin (issue #169), and read-only push subscriptions and answers (issue #239).
"""

from urllib.parse import urlsplit

from django import forms
from django.contrib import admin, messages

from .admin_singleton import SingletonSettingsAdmin
from .admin_site import custom_admin_site
from .models import (
    CoreSettings,
    EmailVerification,
    Notification,
    PushAction,
    PushSubscription,
    RateLimitCounter,
    ScheduledJob,
)
from .services import push, retention

#: Every field on `EmailVerification` except its code/token hashes -- spelled out rather than
#: introspected from `EmailVerification._meta` (`ty` has no insight into that metaclass-populated
#: attribute; see the class-level comment in `apps/qr_code/models/qrcode.py`).
_EMAIL_VERIFICATION_FIELDS = [
    'id',
    'email',
    'purpose',
    'attempts',
    'confirmed_at',
    'invalidated_at',
    'expires_at',
    'created_at',
]


class ScheduledJobAdmin(admin.ModelAdmin):
    """Read-only: job status is written by the scheduler runner, never edited by hand. The change
    page shows the job's `JobSpec.description` above the fields
    (`admin/core/scheduledjob/change_form.html`)."""

    change_form_template = 'admin/core/scheduledjob/change_form.html'

    list_display = [
        'name',
        'interval_seconds',
        'last_started_at',
        'last_finished_at',
        'last_success_at',
        'run_count',
        'locked_until',
    ]
    readonly_fields = [
        'name',
        'interval_seconds',
        'locked_until',
        'last_started_at',
        'last_finished_at',
        'last_success_at',
        'last_error',
        'run_count',
    ]

    def change_view(self, request, object_id, form_url='', extra_context=None):
        from .scheduler import get_job

        obj = self.get_object(request, object_id)
        job = get_job(obj.name) if obj is not None else None
        extra_context = {
            **(extra_context or {}),
            'job_registered': job is not None,
            'job_description': job.description if job is not None else '',
        }
        return super().change_view(request, object_id, form_url, extra_context)

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


#: What the settings page says while originals are not kept, and why a change to 0 asks first.
NO_UNDO_WARNING = (
    'Keep originals for is 0 days: every original is deleted as soon as its file is shrunk, and '
    'nobody can undo a shrink.'
)


def _originals(count: int) -> str:
    return f'{count} original{"" if count == 1 else "s"}'


def deletion_confirmation(days: int, expiring: int) -> str:
    """The error that asks staff to confirm a "Keep originals for" that deletes originals: 0 days
    (no undo from then on), or fewer days that put some kept now past their date."""
    gone = (
        f' The {_originals(expiring)} kept now that '
        f'{"is" if expiring == 1 else "are"} then past {"its" if expiring == 1 else "their"} date '
        f'{"is" if expiring == 1 else "are"} deleted at the next daily run, with no undo.'
        if expiring
        else ''
    )
    first = NO_UNDO_WARNING if days == 0 else f'Keep originals for {days} days deletes originals.'
    return f'{first}{gone} Tick this box to save it anyway.'


class CoreSettingsForm(forms.ModelForm):
    """The settings page's form, with a box to tick before "Keep originals for" deletes
    originals (issues #391 and #403): a change to 0 (every original is deleted at once from then
    on, and no shrink can be undone), or fewer days that put some of the originals kept now, in any
    app, past their date."""

    confirm_no_undo = forms.BooleanField(
        required=False,
        label='Confirm deleting originals',
        help_text='Needed to change Keep originals for to 0, or to fewer days when that deletes '
        'some of the originals kept now.',
    )

    class Meta:
        model = CoreSettings
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()
        days = cleaned.get('original_retention_days')
        before = self.initial.get('original_retention_days')
        if days is None or days == before or cleaned.get('confirm_no_undo'):
            return cleaned
        expiring = retention.originals_expiring(days)
        if days == 0 or expiring:
            self.add_error('confirm_no_undo', deletion_confirmation(days, expiring))
        return cleaned


class CoreSettingsAdmin(SingletonSettingsAdmin):
    """Singleton settings page (issue #58): there's only ever the one row `CoreSettings.load()`
    creates.

    "Keep originals for" (issues #391 and #403) is the site's, for every app that shrinks files:
    a change goes through `retention.set_retention`, which moves the date of every original kept
    now, in every app; a change that deletes originals (to 0, or fewer days that expire some)
    needs `confirm_no_undo` ticked, and the page warns while it is 0."""

    form = CoreSettingsForm

    def get_fields(self, request, obj=None) -> list[str]:
        # The confirmation box right under the field it confirms, not at the end of the form.
        fields = [name for name in super().get_fields(request, obj) if name != 'confirm_no_undo']
        place = fields.index('original_retention_days') + 1
        return [*fields[:place], 'confirm_no_undo', *fields[place:]]

    def save_model(self, request, obj: CoreSettings, form, change) -> None:
        days = obj.original_retention_days
        # Everything else is saved as usual, with the days as they are now (read under a lock, in
        # the change view's transaction, so a concurrent save can't be written back stale); the
        # new days through the service, which moves the dates of the originals kept now.
        current = CoreSettings.objects.select_for_update().get(pk=obj.pk)
        obj.original_retention_days = current.original_retention_days
        super().save_model(request, obj, form, change)
        expired = retention.originals_expiring(days)  # Before the change, against the old days.
        moved = retention.set_retention(days)
        obj.original_retention_days = days
        if not moved or not days:
            return  # Unchanged, nothing kept, or 0: the page warns about 0 when it opens again.
        self.message_user(
            request,
            f'The {_originals(moved)} kept now {"is" if moved == 1 else "are"} kept for {days} '
            f'day{"" if days == 1 else "s"} from when each file was shrunk'
            + (
                f'; {expired} of them {"is" if expired == 1 else "are"} past that and '
                f'{"is" if expired == 1 else "are"} deleted at the next daily run.'
                if expired
                else '.'
            ),
            messages.INFO,
        )

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        # Here, not in `change_view`: only a page that is really shown (permission checked) warns.
        if request.method == 'GET' and obj is not None and not obj.original_retention_days:
            self.message_user(request, NO_UNDO_WARNING, messages.WARNING)
        return super().render_change_form(request, context, add, change, form_url, obj)


class EmailVerificationAdmin(admin.ModelAdmin):
    """Read-only: support can look verifications up, but the service layer
    (`apps.core.services.email_verification`) is the only sanctioned way to change one."""

    list_display = [
        'id',
        'email',
        'purpose',
        'attempts',
        'confirmed_at',
        'expires_at',
        'created_at',
    ]
    list_filter = ['purpose', 'created_at']
    search_fields = ['id', 'email']
    fields = _EMAIL_VERIFICATION_FIELDS
    readonly_fields = _EMAIL_VERIFICATION_FIELDS

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


class RateLimitCounterAdmin(admin.ModelAdmin):
    """Read-only: rows are written only by `apps.core.ratelimit`'s atomic upsert and cleaned up
    only by the `purge_expired_rate_limit_counters` scheduler job. `key` is already a hash (see
    the model docstring) -- nothing here identifies which account, email, IP or transfer a row
    belongs to, only which *rule* and roughly how close to its limit it is."""

    list_display = ['key', 'count', 'expires_at']
    list_filter = ['expires_at']
    search_fields = ['key']
    readonly_fields = ['key', 'count', 'expires_at']

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


class ReadStateFilter(admin.SimpleListFilter):
    """New (never read) or read."""

    title = 'read state'
    parameter_name = 'read'

    def lookups(self, request, model_admin):
        return [('no', 'New (unread)'), ('yes', 'Read')]

    def queryset(self, request, queryset):
        if self.value() == 'no':
            return queryset.filter(read_at__isnull=True)
        if self.value() == 'yes':
            return queryset.filter(read_at__isnull=False)
        return queryset


class DismissedStateFilter(admin.SimpleListFilter):
    """Dismissed by the user or still listed."""

    title = 'dismissed'
    parameter_name = 'dismissed'

    def lookups(self, request, model_admin):
        return [('no', 'Not dismissed'), ('yes', 'Dismissed')]

    def queryset(self, request, queryset):
        if self.value() == 'no':
            return queryset.filter(dismissed_at__isnull=True)
        if self.value() == 'yes':
            return queryset.filter(dismissed_at__isnull=False)
        return queryset


class NotificationAdmin(admin.ModelAdmin):
    """Read-only (issue #169): notifications are created by products through
    `apps.core.services.notifications.notify` and changed only by their recipient. Support can
    look one up by who it was for. Deleting a user still removes theirs (the foreign key cascades;
    `accounts`' `UserAdmin` accounts for that)."""

    list_display = ['created_at', 'user', 'source', 'title', 'read_at', 'opened_at', 'dismissed_at']
    list_filter = ['source', ReadStateFilter, DismissedStateFilter, 'created_at']
    search_fields = ['user__email', 'user__name', 'title']
    list_select_related = ['user']
    ordering = ['-created_at']
    readonly_fields = [
        'id',
        'user',
        'source',
        'title',
        'body',
        'url',
        'created_at',
        'read_at',
        'opened_at',
        'dismissed_at',
    ]

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


class PushSubscriptionAdmin(admin.ModelAdmin):
    """Read-only (issue #239): a browser subscribes and unsubscribes itself, and a gone one is
    deleted when the push service says so. The endpoint is a capability URL (anyone holding it
    and the keys can push to that browser), so only its push service's host is shown.

    "Send test notification" queues the Yes / No test for the users of the selected subscriptions
    (every device of theirs), superusers only: it reaches a person's phone."""

    list_display = ['user', 'push_service', 'user_agent', 'created_at', 'last_success_at']
    list_filter = ['created_at', 'last_success_at']
    search_fields = ['user__email', 'user__name']
    list_select_related = ['user']
    ordering = ['-created_at']
    fields = ['id', 'user', 'push_service', 'user_agent', 'created_at', 'last_success_at']
    readonly_fields = fields
    actions = ['send_test_notification']

    @admin.display(description='Push service')
    def push_service(self, obj: PushSubscription) -> str:
        return urlsplit(obj.endpoint).hostname or ''

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    def has_send_test_permission(self, request) -> bool:
        return request.user.is_superuser

    @admin.action(description='Send test notification', permissions=['send_test'])
    def send_test_notification(self, request, queryset):
        if not push.is_configured():
            self.message_user(
                request, 'Push is not configured (VAPID_* settings).', level=messages.ERROR
            )
            return
        users = {subscription.user for subscription in queryset.select_related('user')}
        # Queued, not sent here: each device is a call to its push service, and a request that
        # waits on many of them can outlast the worker timeout.
        for user in users:
            push.queue_test_push(user)
        self.message_user(
            request,
            f'Test notification queued for {len(users)} user(s), every device of theirs. The '
            'push answers list shows the replies.',
            level=messages.SUCCESS,
        )


class PushActionAdmin(admin.ModelAdmin):
    """Read-only (issue #239): the answers users gave with a notification's buttons."""

    list_display = ['created_at', 'user', 'kind', 'action']
    list_filter = ['kind', 'action', 'created_at']
    search_fields = ['user__email', 'user__name', 'kind']
    list_select_related = ['user']
    ordering = ['-created_at']
    fields = ['id', 'user', 'push_id', 'kind', 'action', 'created_at']
    readonly_fields = fields

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


custom_admin_site.register(ScheduledJob, ScheduledJobAdmin)
custom_admin_site.register(CoreSettings, CoreSettingsAdmin)
custom_admin_site.register(EmailVerification, EmailVerificationAdmin)
custom_admin_site.register(RateLimitCounter, RateLimitCounterAdmin)
custom_admin_site.register(Notification, NotificationAdmin)
custom_admin_site.register(PushSubscription, PushSubscriptionAdmin)
custom_admin_site.register(PushAction, PushActionAdmin)
