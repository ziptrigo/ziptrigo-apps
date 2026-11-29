"""Admin for vendors: read-only, to see why a row of an app landed under a vendor. Renaming and
merging go through the services, which keep every app's rows and the aliases in step."""

from django.contrib import admin
from django.http import HttpRequest

from apps.core.admin_site import custom_admin_site

from . import registry
from .models import Vendor, VendorAlias


class VendorAliasInline(admin.TabularInline):
    model = VendorAlias
    extra = 0
    can_delete = False
    fields = ['name', 'key', 'source', 'created_at']
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj=None) -> bool:
        return False


class VendorAdmin(admin.ModelAdmin):
    """A user's vendors with the names they are known by. Read-only."""

    list_display = ['name', 'user', 'vetted', 'in_use', 'created_at']
    list_filter = [('vetted_at', admin.EmptyFieldListFilter), 'created_at']
    search_fields = ['name', 'user__email', 'aliases__name']
    list_select_related = ['user']
    inlines = [VendorAliasInline]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj=None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj=None) -> bool:
        return False

    @admin.display(boolean=True, description='Vetted', ordering='vetted_at')
    def vetted(self, obj: Vendor) -> bool:
        return obj.vetted

    @admin.display(description='In use')
    def in_use(self, obj: Vendor) -> str:
        """How many rows each app has under the vendor (one query per app and row: a page is
        100 vendors at most)."""
        counts = [
            f'{use.noun}: {rows}'
            for use in registry.uses()
            if (rows := use.count(obj.user_id, [obj.pk]).get(obj.pk, 0))
        ]
        return ', '.join(counts) or '-'


custom_admin_site.register(Vendor, VendorAdmin)
