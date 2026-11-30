"""Admin for vendors: read-only, to see why a row of an app landed under a vendor. Renaming and
merging go through the services, which keep every app's rows and the aliases in step."""

from django.contrib import admin
from django.db.models import ExpressionWrapper, F, IntegerField, QuerySet, Value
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

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        """Each app's own counts (`VendorUse.annotate`, one subquery each) and their sum, so the
        "In use" column costs no query per row and sorts."""
        queryset = super().get_queryset(request)
        total = Value(0)
        for use in registry.uses():
            if use.annotate is not None:
                queryset = use.annotate(queryset)
                total = total + F(use.count_field)
        return queryset.annotate(
            _in_use_total=ExpressionWrapper(total, output_field=IntegerField())
        )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj=None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj=None) -> bool:
        return False

    @admin.display(boolean=True, description='Vetted', ordering='vetted_at')
    def vetted(self, obj: Vendor) -> bool:
        return obj.vetted

    @admin.display(description='In use', ordering='_in_use_total')
    def in_use(self, obj: Vendor) -> str:
        """How many rows each app has under the vendor, from the annotations of `get_queryset`
        (an app with no `annotate` hook is counted here, one query for the row)."""
        counts = []
        for use in registry.uses():
            if use.annotate is not None:
                rows = getattr(obj, use.count_field, 0)
            else:
                rows = use.count(obj.user_id, [obj.pk]).get(obj.pk, 0)
            if rows:
                counts.append(f'{use.noun}: {rows}')
        return ', '.join(counts) or '-'


custom_admin_site.register(Vendor, VendorAdmin)
