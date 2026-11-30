"""Admin registrations for W-9 Tracker: the settings singleton (superusers only), and read-only
`ModelAdmin`s for support. The services layer (`apps.w9.services`) is the only sanctioned way to
change a W-9: deleting a row here would orphan its S3 object and leave the account's stored-bytes
count wrong. **The file's key is never shown**, and there is no full taxpayer ID to show (only its
last four digits are kept)."""

from django.contrib import admin
from django.http import HttpRequest

from apps.core.admin_singleton import SingletonSettingsAdmin
from apps.core.admin_site import custom_admin_site

from .models import W9Account, W9Decision, W9Form, W9Settings


class ReadOnlyModelAdmin(admin.ModelAdmin):
    """No add, change or delete: everything is shown, nothing is edited."""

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
        'failure_reason',
        'tax_classification',
        ('deleted_at', admin.EmptyFieldListFilter),
        ('sent_at', admin.EmptyFieldListFilter),
        'created_at',
    ]
    search_fields = ['id', 'user__email', 'legal_name', 'business_name', 'vendor__name']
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


class W9AccountAdmin(ReadOnlyModelAdmin):
    list_display = ['user', 'stored_bytes', 'frozen_at', 'last_billed_at', 'billed_days']
    list_filter = [('frozen_at', admin.EmptyFieldListFilter)]
    search_fields = ['user__email']
    list_select_related = ['user']


custom_admin_site.register(W9Settings, W9SettingsAdmin)
custom_admin_site.register(W9Form, W9FormAdmin)
custom_admin_site.register(W9Decision, W9DecisionAdmin)
custom_admin_site.register(W9Account, W9AccountAdmin)
