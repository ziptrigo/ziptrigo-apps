from django.apps import AppConfig


class VendorsConfig(AppConfig):
    """Vendors shared by the products that use them (Receipts today). **Not a product**: it
    registers no `ProductApp`, so it is not in the menu, on the home page or in Settings > Apps.
    The apps that use vendors register a `apps.vendors.registry.VendorUse` from their own
    `ready()`. It adds one item to the account menu (`apps.core.account_menu`)."""

    name = 'apps.vendors'
    label = 'vendors'

    def ready(self):
        from apps.core.account_menu import AccountMenuItem, register

        from . import registry

        register(
            AccountMenuItem(
                label='Vendors',
                url_name='vendors:list',
                icon='fas fa-store',
                # Shown while an app that uses vendors is switched on for the user.
                visible=lambda user: bool(registry.visible_uses(user)),
                active_app_name='vendors',
            )
        )
