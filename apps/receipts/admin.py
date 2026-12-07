"""Admin registrations for Receipts: the settings singleton (superusers only), and read-only
`ModelAdmin`s for support -- receipts, inbound messages and emails, accounts. The services layer
(`apps.receipts.services`) is the only sanctioned way to change a receipt: deleting one here would
orphan its S3 objects and leave the account's stored-bytes count wrong.
"""

from django import forms
from django.contrib import admin, messages
from django.http import HttpRequest

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core.admin_singleton import SingletonSettingsAdmin
from apps.core.admin_site import custom_admin_site

from .models import (
    InboundEmail,
    InboundMessage,
    InboxCode,
    Receipt,
    ReceiptExport,
    ReceiptExportPart,
    ReceiptPage,
    ReceiptsAccount,
    ReceiptsSettings,
)
from .services import shrinking
from .services.inbound import reset_message_for_retry


class ReadOnlyModelAdmin(admin.ModelAdmin):
    """No add, change or delete: everything is shown, nothing is edited."""

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj=None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj=None) -> bool:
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


class ReceiptsSettingsForm(forms.ModelForm):
    """The settings page's form, with a box to tick before "Keep originals for" deletes
    originals (issue #391): a change to 0 (every original is deleted at once from then on, and no
    shrink can be undone), or fewer days that put some of the originals kept now past their date."""

    confirm_no_undo = forms.BooleanField(
        required=False,
        label='Confirm deleting originals',
        help_text='Needed to change Keep originals for to 0, or to fewer days when that deletes '
        'some of the originals kept now.',
    )

    class Meta:
        model = ReceiptsSettings
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()
        days = cleaned.get('original_retention_days')
        before = self.initial.get('original_retention_days')
        if days is None or days == before or cleaned.get('confirm_no_undo'):
            return cleaned
        expiring = shrinking.originals_expiring(days)
        if days == 0 or expiring:
            self.add_error('confirm_no_undo', deletion_confirmation(days, expiring))
        return cleaned


class ReceiptsSettingsAdmin(SingletonSettingsAdmin):
    """Singleton settings page: there's only ever the one row `ReceiptsSettings.load()` creates.
    The storage price is on the Billing settings page, shared with file transfer.

    "Keep originals for" (issue #391) is the site's, for every user: a change goes through
    `shrinking.set_retention`, which moves the date of every original kept now; a change that
    deletes originals (to 0, or fewer days that expire some) needs `confirm_no_undo` ticked, and
    the page warns while it is 0."""

    form = ReceiptsSettingsForm

    def get_fields(self, request: HttpRequest, obj=None) -> list[str]:
        # The confirmation box right under the field it confirms, not at the end of the form.
        fields = [name for name in super().get_fields(request, obj) if name != 'confirm_no_undo']
        place = fields.index('original_retention_days') + 1
        return [*fields[:place], 'confirm_no_undo', *fields[place:]]

    def save_model(self, request: HttpRequest, obj: ReceiptsSettings, form, change) -> None:
        days = obj.original_retention_days
        # Everything else is saved as usual, with the days as they are now (read under a lock, in
        # the change view's transaction, so a concurrent save can't be written back stale); the
        # new days through the service, which moves the dates of the originals kept now.
        current = ReceiptsSettings.objects.select_for_update().get(pk=obj.pk)
        obj.original_retention_days = current.original_retention_days
        super().save_model(request, obj, form, change)
        expired = shrinking.originals_expiring(days)  # Before the change, against the old days.
        moved = shrinking.set_retention(days)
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

    def render_change_form(
        self, request: HttpRequest, context, add=False, change=False, form_url='', obj=None
    ):
        # Here, not in `change_view`: only a page that is really shown (permission checked) warns.
        if request.method == 'GET' and obj is not None and not obj.original_retention_days:
            self.message_user(request, NO_UNDO_WARNING, messages.WARNING)
        return super().render_change_form(request, context, add, change, form_url, obj)


class ReceiptPageInline(admin.TabularInline):
    """The pages after the first of a merged receipt (issue #383), read-only. The storage keys and
    the snapshot of the receipt the page came from are not shown."""

    model = ReceiptPage
    extra = 0
    can_delete = False
    fields = [
        'number',
        'original_filename',
        'content_type',
        'size_bytes',
        'auto_crop_checked',
        'shrink_state',
        'kept_until',
        'merged_at',
    ]
    readonly_fields = fields

    @admin.display(description='Shrink')
    def shrink_state(self, obj: ReceiptPage) -> str:
        return shrink_state_text(obj.shrink)

    def has_add_permission(self, request: HttpRequest, obj=None) -> bool:
        return False


class AutoCroppedFilter(admin.SimpleListFilter):
    """Receipts whose first page was cropped by auto-crop (issue #388): its edit is an automatic
    one (`"auto": true`)."""

    title = 'auto-cropped'
    parameter_name = 'auto_cropped'

    def lookups(self, request: HttpRequest, model_admin):
        return [('yes', 'Cropped automatically'), ('tried', 'Tried, not cropped')]

    def queryset(self, request: HttpRequest, queryset):
        if self.value() == 'yes':
            return queryset.filter(image_edit__auto=True)
        if self.value() == 'tried':
            return queryset.filter(auto_crop_checked=True).exclude(image_edit__auto=True)
        return queryset


def shrink_state_text(shrink: dict | None) -> str:
    """A page's shrink state in words (issue #391): what happened, or a dash."""
    state = (shrink or {}).get('state', '')
    return SHRINK_STATE_LABELS.get(state, state) or '-'


SHRINK_STATE_LABELS = {
    'shrunk': 'Shrunk',
    'kept': 'Kept as it was (too little gain)',
    'failed': 'Could not be shrunk',
    'undone': 'Shrink undone',
    'pending': 'Waiting to be shrunk',
}


class ShrinkFilter(admin.SimpleListFilter):
    """Receipts by what shrinking their first page came to (issue #391)."""

    title = 'shrink'
    parameter_name = 'shrink'

    def lookups(self, request: HttpRequest, model_admin):
        return [*SHRINK_STATE_LABELS.items(), ('none', 'Never shrunk')]

    def queryset(self, request: HttpRequest, queryset):
        value = self.value()
        if value == 'none':
            return queryset.filter(shrink={})
        if value in SHRINK_STATE_LABELS:
            return queryset.filter(shrink__state=value)
        return queryset


class ReceiptAdmin(ReadOnlyModelAdmin):
    list_display = [
        'id',
        'user',
        'vendor',
        'vendor_extracted',
        'amount',
        'currency',
        'receipt_date',
        'status',
        'failure_reason',
        'source',
        'size_bytes',
        'page_count',
        'created_at',
        'deleted_at',
    ]
    list_filter = [
        'status',
        'failure_reason',
        'source',
        'merge_kind',
        AutoCroppedFilter,
        ShrinkFilter,
        'created_at',
    ]
    search_fields = [
        'id',
        'user__email',
        'vendor',
        'vendor_extracted',
        'original_filename',
        'sha256',
    ]
    list_select_related = ['user']
    date_hierarchy = 'created_at'
    inlines = [ReceiptPageInline]


class ReceiptExportPartInline(admin.TabularInline):
    model = ReceiptExportPart
    extra = 0
    can_delete = False
    fields = ['number', 'key', 'size_bytes', 'file_count', 'built_at']
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj=None) -> bool:
        return False


class ReceiptExportAdmin(ReadOnlyModelAdmin):
    """Download-files exports (issue #315): who asked for what, the credits charged and refunded,
    and why a build failed. Read-only: an export's files and rows go through
    `services.exports` (deleting a row here would orphan its S3 objects)."""

    list_display = [
        'id',
        'user',
        'status',
        'layout',
        'file_count',
        'part_count',
        'skipped_count',
        'charged_credits',
        'refunded_credits',
        'created_at',
        'expires_at',
    ]
    list_filter = ['status', 'layout', 'created_at']
    search_fields = ['id', 'user__email', 'last_error']
    list_select_related = ['user']
    date_hierarchy = 'created_at'
    inlines = [ReceiptExportPartInline]


class InboundEmailInline(admin.TabularInline):
    model = InboundEmail
    extra = 0
    can_delete = False
    fields = ['user', 'recipient', 'from_address', 'subject', 'status', 'created_at']
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj=None) -> bool:
        return False


class InboundMessageAdmin(ReadOnlyModelAdmin):
    """The S3 objects found under `receipts/inbound/`: filter by status to find failures, read
    `last_error`, and retry."""

    list_display = [
        's3_key',
        'status',
        'attempts',
        'short_error',
        'next_attempt_at',
        'created_at',
        'processed_at',
    ]
    list_filter = ['status', 'created_at']
    search_fields = ['s3_key', 'last_error']
    inlines = [InboundEmailInline]
    actions = ['retry_action']

    @admin.display(description='Last error')
    def short_error(self, obj: InboundMessage) -> str:
        return obj.last_error[:80]

    def has_retry_permission(self, request: AuthenticatedHttpRequest) -> bool:
        # An action ignores `has_change_permission` (False above), so it needs its own check.
        return request.user.has_perm('receipts.change_inboundmessage')

    @admin.action(description='Retry selected failed messages', permissions=['retry'])
    def retry_action(self, request: AuthenticatedHttpRequest, queryset) -> None:
        count = sum(reset_message_for_retry(message) for message in queryset)
        messages.success(request, f'Reset {count} failed message(s) to pending.')


class InboundEmailAdmin(ReadOnlyModelAdmin):
    list_display = ['recipient', 'user', 'from_address', 'subject', 'status', 'note', 'created_at']
    list_filter = ['status', 'sender_authenticated', 'created_at']
    search_fields = ['recipient', 'from_address', 'envelope_sender', 'subject', 'user__email']
    list_select_related = ['user']


class InboxCodeInline(admin.TabularInline):
    model = InboxCode
    extra = 0
    can_delete = False
    fields = ['code', 'active', 'created_at', 'retired_at']
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj=None) -> bool:
        return False


class ReceiptsAccountAdmin(ReadOnlyModelAdmin):
    list_display = [
        'user',
        'stored_bytes',
        'auto_crop_on_upload',
        'shrink_new_files',
        'frozen_at',
        'last_billed_at',
        'billed_days',
    ]
    list_filter = [('frozen_at', admin.EmptyFieldListFilter)]
    search_fields = ['user__email']
    list_select_related = ['user']
    inlines = [InboxCodeInline]


custom_admin_site.register(ReceiptsSettings, ReceiptsSettingsAdmin)
custom_admin_site.register(Receipt, ReceiptAdmin)
custom_admin_site.register(ReceiptExport, ReceiptExportAdmin)
custom_admin_site.register(InboundMessage, InboundMessageAdmin)
custom_admin_site.register(InboundEmail, InboundEmailAdmin)
custom_admin_site.register(ReceiptsAccount, ReceiptsAccountAdmin)
