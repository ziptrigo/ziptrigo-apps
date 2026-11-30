"""Admin registrations for W-9 Tracker: the settings singleton (superusers only), and read-only
`ModelAdmin`s for support. The services layer (`apps.w9.services`) is the only sanctioned way to
change a W-9: deleting a row here would orphan its S3 object and leave the account's stored-bytes
count wrong. **The file's key is never shown**, and there is no full taxpayer ID to show (only its
last four digits are kept)."""

import re

from django.contrib import admin, messages
from django.db.models import Count, Q
from django.db.models.constants import LOOKUP_SEP
from django.http import HttpRequest

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core import admin_log
from apps.core.admin_singleton import SingletonSettingsAdmin
from apps.core.admin_site import custom_admin_site

from .models import (
    W9Account,
    W9Contact,
    W9Decision,
    W9Export,
    W9ExportPart,
    W9Form,
    W9InboundEmail,
    W9InboundMessage,
    W9InboxCode,
    W9NotNeeded,
    W9ReportStatus,
    W9Request,
    W9RequestReport,
    W9Settings,
    W9Share,
    W9ShareDownload,
    W9ShareRecipient,
    W9VendorEmail,
)
from .services import request_reports, vendor_requests
from .services import shares as share_services
from .services.inbound import reset_message_for_retry


class ReadOnlyModelAdmin(admin.ModelAdmin):
    """No add, change or delete: everything is shown, nothing is edited.

    **No lookup may reach a share's code** (`lookup_allowed`): Django accepts any lookup on a
    model's own fields from the query string, so `?code__startswith=Ab` on the share list (or
    `?shares__code__startswith=` on the W-9 list) would narrow a full code down one character at
    a time, however little the page shows of it. Every W-9 Tracker admin refuses a lookup with a
    `code` part, on the model itself or through a relation (the way Notes' admin does)."""

    def lookup_allowed(self, lookup: str, value, request: HttpRequest | None = None) -> bool:
        if 'code' in lookup.split(LOOKUP_SEP):
            return False
        return super().lookup_allowed(lookup, value, request)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj=None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj=None) -> bool:
        return False


class W9SettingsAdmin(SingletonSettingsAdmin):
    """Singleton settings page: there's only ever the one row `W9Settings.load()` creates. The
    storage price is on the Billing settings page, shared by every product."""


class W9FormAdmin(ReadOnlyModelAdmin):
    list_display = [
        'id',
        'user',
        'legal_name',
        'vendor',
        'tax_classification',
        'status',
        'source',
        'failure_reason',
        'tin_text',
        'signed_on',
        'sent_at',
        'size_bytes',
        'created_at',
        'deleted_at',
    ]
    list_filter = [
        'status',
        'source',
        'failure_reason',
        'tax_classification',
        ('deleted_at', admin.EmptyFieldListFilter),
        ('sent_at', admin.EmptyFieldListFilter),
        'created_at',
    ]
    search_fields = [
        'id',
        'user__email',
        'legal_name',
        'business_name',
        'vendor__name',
        'email_from',
    ]
    list_select_related = ['user', 'vendor']
    date_hierarchy = 'created_at'
    # Everything but the file's location (and the preview made from a HEIC), which says where a
    # taxpayer's document is. The reply of the AI is not kept, so there is nothing raw to hide.
    exclude = ['file_key', 'preview_key', 'sha256', 'upload_checksum_sha256']

    @admin.display(description='Taxpayer ID')
    def tin_text(self, obj: W9Form) -> str:
        return obj.tin_text


class W9DecisionAdmin(ReadOnlyModelAdmin):
    list_display = ['user', 'vendor', 'tax_year', 'decision', 'decided_at']
    list_filter = ['decision', 'tax_year']
    search_fields = ['user__email', 'vendor__name']
    list_select_related = ['user', 'vendor']


class W9NotNeededAdmin(ReadOnlyModelAdmin):
    list_display = ['user', 'vendor', 'created_at']
    search_fields = ['user__email', 'vendor__name']
    list_select_related = ['user', 'vendor']


class W9InboxCodeInline(admin.TabularInline):
    """The account's `w9+<code>@...` addresses, the retired ones included. Read-only."""

    model = W9InboxCode
    extra = 0
    can_delete = False
    fields = ['code', 'active', 'created_at', 'retired_at']
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj=None) -> bool:
        return False


class W9AccountAdmin(ReadOnlyModelAdmin):
    list_display = ['user', 'stored_bytes', 'frozen_at', 'last_billed_at', 'billed_days']
    list_filter = [('frozen_at', admin.EmptyFieldListFilter)]
    search_fields = ['user__email']
    list_select_related = ['user']
    inlines = [W9InboxCodeInline]


class W9ContactAdmin(ReadOnlyModelAdmin):
    list_display = ['name', 'email', 'user', 'position', 'created_at']
    search_fields = ['name', 'email', 'user__email']
    list_select_related = ['user']


class _ReadOnlyInline(admin.TabularInline):
    can_delete = False
    extra = 0

    def has_add_permission(self, request: HttpRequest, obj=None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj=None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj=None) -> bool:
        return False


class W9ShareRecipientInline(_ReadOnlyInline):
    model = W9ShareRecipient
    fields = ['email', 'last_sent_at', 'created_at']
    readonly_fields = fields


class W9ShareDownloadInline(_ReadOnlyInline):
    """The download log, with the visitor's IP (kept 90 days by `w9.purge_share_ips`)."""

    model = W9ShareDownload
    fields = ['created_at', 'email', 'label', 'is_zip', 'ip']
    readonly_fields = fields


class W9ShareFormInline(_ReadOnlyInline):
    """The W-9s of the share: links to them, never a taxpayer ID or a file key."""

    model = W9Share.forms.through
    verbose_name = 'W-9'
    verbose_name_plural = 'W-9s'
    fields = ['w9form']
    readonly_fields = fields


class W9ShareAdmin(ReadOnlyModelAdmin):
    """Shares for support. **Never a full code**: only its first 6 characters are shown (and
    the code is in no search and no lookup, see `ReadOnlyModelAdmin`)."""

    list_display = [
        'code_preview',
        'user',
        'created_at',
        'expires_at',
        'revoked_at',
        'recipient_count',
        'zip_status',
    ]
    list_filter = [('revoked_at', admin.EmptyFieldListFilter), 'zip_status', 'created_at']
    search_fields = ['id', 'user__email']
    list_select_related = ['user']
    date_hierarchy = 'created_at'
    exclude = ['code', 'zip_key', 'forms']
    readonly_fields = ['code_preview']
    inlines = [W9ShareRecipientInline, W9ShareFormInline, W9ShareDownloadInline]
    actions = ['revoke_action']

    def has_revoke_share_permission(self, request: AuthenticatedHttpRequest) -> bool:
        """The check behind the action's `permissions=['revoke_share']`: an admin *action* ignores
        `has_change_permission` (this admin is read-only), so without it any staff user who could
        merely view the list could kill a share."""
        return request.user.has_perm('w9.revoke_share')

    @admin.action(description='Revoke selected shares', permissions=['revoke_share'])
    def revoke_action(self, request: AuthenticatedHttpRequest, queryset) -> None:
        """Revoke the links of the selected shares (final, like the owner's Revoke: the zip goes
        too), skipping ones already revoked. No email or notice to the owner. Each is logged in
        the share's History."""
        if not self.has_revoke_share_permission(request):  # also asked of a hand-made post
            self.message_user(request, 'You may not revoke shares.', messages.ERROR)
            return
        revoked = [
            share for share in queryset.select_related('user') if share_services.revoke_share(share)
        ]
        admin_log.log_change(request, revoked, 'Revoked the share from the admin.')
        message = f'Revoked {len(revoked)} share(s).'
        skipped = queryset.count() - len(revoked)
        if skipped:
            message += f' {skipped} had already been revoked.'
        self.message_user(request, message, messages.SUCCESS)

    def get_queryset(self, request: HttpRequest):
        from django.db.models import Count

        return super().get_queryset(request).annotate(_recipients=Count('recipients'))

    @admin.display(description='Code', ordering='created_at')
    def code_preview(self, obj: W9Share) -> str:
        return obj.code_preview

    @admin.display(description='Recipients', ordering='_recipients')
    def recipient_count(self, obj: W9Share) -> int:
        return getattr(obj, '_recipients', 0)


class W9RequestAdmin(ReadOnlyModelAdmin):
    """Requests for a W-9 for support. **Never a full code**: only its first 6 characters are shown
    (and the code is in no search and no lookup, see `ReadOnlyModelAdmin`). The vendor's email
    address is shown, as the owner typed it; the message is not (free text meant for the vendor)."""

    list_display = [
        'code_preview',
        'user',
        'vendor_name',
        'email',
        'state_text',
        'created_at',
        'expires_at',
        'fulfilled_at',
        'revoked_at',
        'pending_reports',
    ]
    list_filter = [
        ('revoked_at', admin.EmptyFieldListFilter),
        ('fulfilled_at', admin.EmptyFieldListFilter),
        'created_at',
    ]
    search_fields = ['id', 'user__email', 'vendor_name', 'email']
    list_select_related = ['user']
    date_hierarchy = 'created_at'
    exclude = ['code', 'message']
    readonly_fields = ['code_preview']
    actions = ['revoke_action']

    def has_revoke_request_permission(self, request: AuthenticatedHttpRequest) -> bool:
        """The check behind the action's `permissions=['revoke_request']`: an admin *action*
        ignores `has_change_permission` (this admin is read-only), so without it any staff user who
        could merely view the list could kill a request."""
        return request.user.has_perm('w9.revoke_request')

    @admin.action(description='Revoke selected requests', permissions=['revoke_request'])
    def revoke_action(self, request: AuthenticatedHttpRequest, queryset) -> None:
        """Revoke the links of the selected requests (final, like the owner's Revoke), skipping
        ones already revoked. No email or notice to the owner. Each is logged in the request's
        History."""
        if not self.has_revoke_request_permission(request):  # also asked of a hand-made post
            self.message_user(request, 'You may not revoke requests.', messages.ERROR)
            return
        revoked = [
            found
            for found in queryset.select_related('user')
            if vendor_requests.revoke_request(found)
        ]
        admin_log.log_change(request, revoked, 'Revoked the request from the admin.')
        message = f'Revoked {len(revoked)} request(s).'
        skipped = queryset.count() - len(revoked)
        if skipped:
            message += f' {skipped} had already been revoked.'
        self.message_user(request, message, messages.SUCCESS)

    def get_queryset(self, request: HttpRequest):
        return (
            super()
            .get_queryset(request)
            .annotate(
                _pending_reports=Count(
                    'reports', filter=Q(reports__status=W9ReportStatus.PENDING), distinct=True
                )
            )
        )

    @admin.display(description='Code', ordering='created_at')
    def code_preview(self, obj: W9Request) -> str:
        return obj.code_preview

    @admin.display(description='State')
    def state_text(self, obj: W9Request) -> str:
        return obj.state

    @admin.display(description='Pending reports', ordering='_pending_reports')
    def pending_reports(self, obj: W9Request) -> int:
        return getattr(obj, '_pending_reports', 0)


class W9RequestReportAdmin(ReadOnlyModelAdmin):
    """The reports made from the public page of a request. Read-only. **Never a full code** (only
    the request's first 6 characters, and no lookup on a code, see `ReadOnlyModelAdmin`). The owner
    is never told. Both actions need `w9.revoke_request`: an admin *action* ignores
    `has_change_permission`, so without it any staff user who could merely view the list could
    kill a request or bury a report. Each is logged in History."""

    list_display = [
        'request_code',
        'owner',
        'vendor_name',
        'reason',
        'status',
        'reporter_email',
        'reporter_ip',
        'created_at',
    ]
    list_filter = ['status', 'reason', 'created_at']
    search_fields = ['request__vendor_name', 'request__user__email', 'reporter_email', 'details']
    list_select_related = ['request', 'request__user']
    date_hierarchy = 'created_at'
    exclude = ['request']
    readonly_fields = ['request_code', 'owner', 'vendor_name']
    actions = ['dismiss_action', 'revoke_action']

    def has_revoke_request_permission(self, request: AuthenticatedHttpRequest) -> bool:
        return request.user.has_perm('w9.revoke_request')

    @admin.display(description='Request')
    def request_code(self, obj: W9RequestReport) -> str:
        return obj.request.code_preview

    @admin.display(description='Owner')
    def owner(self, obj: W9RequestReport) -> str:
        return obj.request.user.email

    @admin.display(description='Vendor')
    def vendor_name(self, obj: W9RequestReport) -> str:
        return obj.request.vendor_name

    @admin.action(description='Dismiss selected report(s)', permissions=['revoke_request'])
    def dismiss_action(self, request: AuthenticatedHttpRequest, queryset) -> None:
        if not self.has_revoke_request_permission(request):  # also asked of a hand-made post
            self.message_user(request, 'You may not review reports.', messages.ERROR)
            return
        dismissed = [
            report for report in queryset if request_reports.dismiss_report(report, by=request.user)
        ]
        admin_log.log_change(request, dismissed, 'Dismissed the report from the admin.')
        message = f'Dismissed {len(dismissed)} report(s).'
        skipped = queryset.count() - len(dismissed)
        if skipped:
            message += f' {skipped} had already been reviewed.'
        self.message_user(request, message, messages.SUCCESS)

    @admin.action(description='Revoke the reported request(s)', permissions=['revoke_request'])
    def revoke_action(self, request: AuthenticatedHttpRequest, queryset) -> None:
        """Revoke the request of each selected report (final: its link stops working), once
        however many of its reports are selected, and mark its pending reports actioned. A request
        that had already been revoked is skipped and said so. No email or notice to the owner."""
        if not self.has_revoke_request_permission(request):
            self.message_user(request, 'You may not revoke requests.', messages.ERROR)
            return
        found = {
            report.request_id: report.request
            for report in queryset.select_related('request', 'request__user')
        }
        revoked = [
            target
            for target in found.values()
            if request_reports.revoke_reported(target, by=request.user)
        ]
        admin_log.log_change(request, revoked, 'Revoked the request after a report.')
        message = f'Revoked {len(revoked)} request(s).'
        skipped = len(found) - len(revoked)
        if skipped:
            message += f' {skipped} had already been revoked.'
        self.message_user(request, message, messages.SUCCESS)


class W9VendorEmailAdmin(ReadOnlyModelAdmin):
    """The address remembered for a vendor's W-9 requests."""

    list_display = ['user', 'vendor', 'email', 'updated_at']
    search_fields = ['user__email', 'vendor__name', 'email']
    list_select_related = ['user', 'vendor']


class W9InboundEmailInline(admin.TabularInline):
    model = W9InboundEmail
    extra = 0
    can_delete = False
    fields = ['recipient', 'user', 'from_address', 'subject', 'status', 'note', 'created_at']
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj=None) -> bool:
        return False


class W9InboundMessageAdmin(ReadOnlyModelAdmin):
    """The messages found under `w9/inbound/`: filter by status to find failures, read
    `last_error`, and retry. **Never the S3 keys** (`s3_key`, `failed_key`): they locate raw
    emails whose attachments may hold full taxpayer IDs, so, like a W-9's file key, they are in no
    list, page, search or query-string lookup."""

    list_display = [
        'message_number',
        'status',
        'attempts',
        'short_error',
        'next_attempt_at',
        'created_at',
        'processed_at',
    ]
    list_filter = ['status', 'created_at']
    search_fields = ['last_error']
    exclude = ['s3_key', 'failed_key']
    inlines = [W9InboundEmailInline]
    actions = ['retry_action']

    def lookup_allowed(self, lookup: str, value, request: HttpRequest | None = None) -> bool:
        if lookup.split(LOOKUP_SEP)[0] in ('s3_key', 'failed_key'):
            return False
        return super().lookup_allowed(lookup, value, request)

    @admin.display(description='Message', ordering='pk')
    def message_number(self, obj: W9InboundMessage) -> str:
        return f'Message {obj.pk}'

    @admin.display(description='Last error')
    def short_error(self, obj: W9InboundMessage) -> str:
        return obj.last_error[:80]

    def has_retry_permission(self, request: AuthenticatedHttpRequest) -> bool:
        # An action ignores `has_change_permission` (False above), so it needs its own check.
        return request.user.has_perm('w9.change_w9inboundmessage')

    @admin.action(description='Retry selected failed messages', permissions=['retry'])
    def retry_action(self, request: AuthenticatedHttpRequest, queryset) -> None:
        count = sum(reset_message_for_retry(message) for message in queryset)
        messages.success(request, f'Reset {count} failed message(s) to pending.')


class W9InboundEmailAdmin(ReadOnlyModelAdmin):
    list_display = ['recipient', 'user', 'from_address', 'subject', 'status', 'note', 'created_at']
    list_filter = ['status', 'created_at']
    search_fields = ['recipient', 'from_address', 'envelope_sender', 'subject', 'user__email']
    list_select_related = ['user']


class W9ExportPartInline(admin.TabularInline):
    """The zip files of an export (the key of each is shown by number, never as a path)."""

    model = W9ExportPart
    extra = 0
    can_delete = False
    fields = ['number', 'size_bytes', 'file_count', 'built_at']
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj=None) -> bool:
        return False


class W9ExportAdmin(ReadOnlyModelAdmin):
    """Download-files exports (issue #360, phase 5c): who asked for what, the credits charged and
    refunded, and why a build failed. Read-only: an export's files and rows go through
    `services.exports` (deleting a row here would orphan its S3 objects). **No object key is
    shown**, and so neither is `last_error`: an S3 error's text can name the keys it failed on, so
    only the exception's type is displayed (`error_type`) and nothing searches the text."""

    list_display = [
        'id',
        'user',
        'status',
        'file_count',
        'part_count',
        'skipped_count',
        'charged_credits',
        'refunded_credits',
        'created_at',
        'expires_at',
    ]
    list_filter = ['status', 'created_at']
    search_fields = ['id', 'user__email']
    list_select_related = ['user']
    date_hierarchy = 'created_at'
    inlines = [W9ExportPartInline]
    exclude = ['last_error']
    readonly_fields = ['error_type']

    @admin.display(description='Last error (type)')
    def error_type(self, obj: W9Export) -> str:
        """`RuntimeError` of `RuntimeError: could not delete w9/users/...`: the name alone."""
        match = re.match(r'[A-Za-z_][\w.]*(?=:|$)', obj.last_error or '')
        return match.group() if match else ('-' if not obj.last_error else 'Error')


custom_admin_site.register(W9Settings, W9SettingsAdmin)
custom_admin_site.register(W9Form, W9FormAdmin)
custom_admin_site.register(W9Decision, W9DecisionAdmin)
custom_admin_site.register(W9NotNeeded, W9NotNeededAdmin)
custom_admin_site.register(W9Export, W9ExportAdmin)
custom_admin_site.register(W9Account, W9AccountAdmin)
custom_admin_site.register(W9Contact, W9ContactAdmin)
custom_admin_site.register(W9Share, W9ShareAdmin)
custom_admin_site.register(W9Request, W9RequestAdmin)
custom_admin_site.register(W9RequestReport, W9RequestReportAdmin)
custom_admin_site.register(W9VendorEmail, W9VendorEmailAdmin)
custom_admin_site.register(W9InboundMessage, W9InboundMessageAdmin)
custom_admin_site.register(W9InboundEmail, W9InboundEmailAdmin)
