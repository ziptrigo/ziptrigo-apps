"""Admin registrations for the accounts app."""

from django.apps import apps as django_apps
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from apps.core.admin_site import custom_admin_site

from .forms.admin import UserAdminChangeForm, UserAdminCreationForm
from .http import AuthenticatedHttpRequest
from .models import RefreshToken, User
from .services import login_otp
from .services.email_change import notify_previous_address
from .services.email_confirmation import get_email_confirmation_service, send_email_confirmed
from .services.timezones import set_timezone

# Apps whose rows hang off a user with `on_delete=CASCADE` and are meant to go with it, although
# their own admins refuse delete (a ledger row must not be removed by hand, but deleting the
# account removes ledger and balance together, which keeps them consistent). Named by label because
# `accounts` can't import them. Receipts' files are deleted by its own `pre_delete(User)` receiver.
CASCADE_WITH_USER_APP_LABELS = (
    'billing',
    'receipts',
    'vendors',
    'short_url',
    'todo',
    'notes',
    'world_time',
    'w9',
)
# The same, for single models (`'<app label>.<model name>'`) of an app that has other models which
# must keep asking: `core` is a grab bag, so only its notifications and push subscriptions and
# answers (issue #239; all read-only in the admin) are listed, and a future `core` model with a
# user FK is not exempted without anyone deciding so. `qr_code` lists its share links, their
# recipients and their reports alone (issue #5): its other models have admins that allow delete.
CASCADE_WITH_USER_MODELS = (
    'core.notification',
    'core.pushsubscription',
    'core.pushaction',
    'accounts.refreshtoken',
    'qr_code.qrsharelink',
    'qr_code.qrsharerecipient',
    'qr_code.qrsharereport',
)


class UserAdmin(DjangoUserAdmin):
    """Admin interface for the custom User model.

    Built on Django's `UserAdmin`, so the password is shown as a read-only hash with a link to the
    change-password form, and new users get hashed passwords.
    """

    form = UserAdminChangeForm
    add_form = UserAdminCreationForm
    add_form_template = 'admin/accounts/user/add_form.html'

    list_display = [
        'email',
        'name',
        'email_confirmed',
        'is_staff',
        'is_active',
        'status',
    ]
    list_filter = ['status', 'email_confirmed', 'is_staff', 'is_active']
    search_fields = ['email', 'name']
    ordering = ['email']
    readonly_fields = [
        'google_sub',
        'microsoft_id',
        'theme',
        'color_scheme',
        'high_contrast',
        'date_format',
        'time_format',
        'app_order',
        'hidden_apps',
        'email_confirmed_at',
        'terms_version',
        'terms_accepted_at',
        'created_at',
        'updated_at',
    ]
    fieldsets = (
        (
            'Authentication',
            {'fields': ('email', 'password', 'google_sub', 'microsoft_id')},
        ),
        (
            'Personal info',
            {
                'fields': (
                    'name',
                    'timezone',
                    'theme',
                    'color_scheme',
                    'high_contrast',
                    'date_format',
                    'time_format',
                    'app_order',
                    'hidden_apps',
                )
            },
        ),
        (
            'Status',
            {
                'fields': (
                    'status',
                    'email_confirmed',
                    'email_confirmed_at',
                    'terms_version',
                    'terms_accepted_at',
                )
            },
        ),
        (
            'Permissions',
            {'fields': ('is_staff', 'is_superuser', 'is_active', 'groups', 'user_permissions')},
        ),
        (
            'Important dates',
            {'fields': ('last_login', 'created_at', 'updated_at')},
        ),
    )
    add_fieldsets = (
        (
            None,
            {
                'classes': ('wide',),
                'fields': ('email', 'name', 'usable_password', 'password1', 'password2'),
            },
        ),
    )

    def save_model(self, request, obj: User, form, change: bool) -> None:
        """Save the user, sending `timezone_changed` when staff changed the time zone.

        The zone is a plain field on the change form (the form has already validated it), but a
        product listening to the signal needs to hear about it however it was changed, so it is
        written back through `set_timezone` after the rest of the row.

        A changed email is handled like `PUT /api/account` handles one: confirmation links still
        out for the address being left are retired (one could otherwise confirm whatever account
        claims that address next), the account is un-confirmed and the new address is sent a
        confirmation email, and a confirmed old address gets the "email changed" notice. Only when
        staff tick "Email confirmed" in the same save is the new address taken as confirmed (and
        no confirmation email sent): a box that was already ticked says nothing about the new
        address.
        """
        new = obj.timezone
        if change and 'timezone' in form.changed_data:
            obj.timezone = form.initial.get('timezone', '')
        email_changed = change and 'email' in form.changed_data
        previous_email = form.initial.get('email', '') if email_changed else ''
        previous_confirmed = bool(form.initial.get('email_confirmed')) if email_changed else False
        staff_confirmed = (
            email_changed and 'email_confirmed' in form.changed_data and obj.email_confirmed
        )
        if email_changed and not staff_confirmed:
            obj.email_confirmed = False
            obj.email_confirmed_at = None
        super().save_model(request, obj, form, change)
        if obj.timezone != new:
            set_timezone(obj, new)
        if email_changed:
            service = get_email_confirmation_service()
            service.invalidate_pending_for_email(previous_email)
            login_otp.invalidate_pending(previous_email)
            if not staff_confirmed:
                service.send_confirmation_email(obj)
            if previous_confirmed:
                notify_previous_address(obj, previous_email)
        if change and 'email_confirmed' in form.changed_data and obj.email_confirmed:
            # Staff confirming an address by hand is a confirmation like any other: remember the
            # address and tell the apps that care (promo reservations, welcome credits).
            send_email_confirmed(obj)

    def get_deleted_objects(self, objs, request: AuthenticatedHttpRequest):
        """Don't let a cascaded row's read-only admin block deleting its user.

        Django's `get_deleted_objects` asks each cascaded object's own admin for
        `has_delete_permission(request, obj)` and refuses the whole delete when any says no.
        Billing's admins say no to everyone (the ledger is read-only), so deleting a user with
        credit history would be refused even for a superuser. For the models of
        `CASCADE_WITH_USER_APP_LABELS` (and the single ones in `CASCADE_WITH_USER_MODELS`) the
        question becomes whether the caller holds the model's `delete_<model>` permission, which is
        what the default `has_delete_permission` asked before they were made read-only: a
        superuser passes, staff still need it granted.
        """
        to_delete, model_count, perms_needed, protected = super().get_deleted_objects(objs, request)
        # `perms_needed` holds verbose names (see `django.contrib.admin.utils`), so map back.
        for model in django_apps.get_models():
            opts = model._meta
            exempt = (
                opts.app_label in CASCADE_WITH_USER_APP_LABELS
                or f'{opts.app_label}.{opts.model_name}' in CASCADE_WITH_USER_MODELS
            )
            if exempt and request.user.has_perm(f'{opts.app_label}.delete_{opts.model_name}'):
                perms_needed.discard(opts.verbose_name)
        return to_delete, model_count, perms_needed, protected


custom_admin_site.register(User, UserAdmin)


class _NullFieldFilter(admin.SimpleListFilter):
    """Yes/no filter on whether a nullable timestamp is set."""

    field = ''

    def lookups(self, request, model_admin):
        return [('yes', 'Yes'), ('no', 'No')]

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.filter(**{f'{self.field}__isnull': False})
        if self.value() == 'no':
            return queryset.filter(**{f'{self.field}__isnull': True})
        return queryset


class RevokedFilter(_NullFieldFilter):
    title = 'revoked'
    parameter_name = 'revoked'
    field = 'revoked_at'


class RotatedFilter(_NullFieldFilter):
    title = 'rotated'
    parameter_name = 'rotated'
    field = 'rotated_at'


class RefreshTokenAdmin(admin.ModelAdmin):
    """Read-only (issue #252): rows are written by login and refresh and purged by the daily job.
    Support can see a user's token families -- when each token was issued, replaced and revoked --
    to tell a replay (a revoked family) from an idle client. The tokens themselves are never
    stored. Deleting a user removes theirs (the cascade; `UserAdmin` accounts for that)."""

    list_display = ['created_at', 'user', 'family_short', 'expires_at', 'rotated_at', 'revoked_at']
    list_filter = [RevokedFilter, RotatedFilter, 'created_at']
    search_fields = ['user__email', 'user__name', 'family']
    list_select_related = ['user']
    ordering = ['-created_at']
    readonly_fields = [
        'jti',
        'user',
        'family',
        'created_at',
        'expires_at',
        'rotated_at',
        'revoked_at',
        'successor_count',
    ]

    @admin.display(description='Family')
    def family_short(self, obj: RefreshToken) -> str:
        return str(obj.family)[:8]

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


custom_admin_site.register(RefreshToken, RefreshTokenAdmin)
