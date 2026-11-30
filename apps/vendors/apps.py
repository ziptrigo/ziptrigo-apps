from django.apps import AppConfig


class VendorsConfig(AppConfig):
    """Vendors shared by the products that use them (Receipts today). **Not a product**: it
    registers no `ProductApp`, so it is not in the menu, on the home page or in Settings > Apps.
    The apps that use vendors register a `apps.vendors.registry.VendorUse` from their own
    `ready()`."""

    name = 'apps.vendors'
    label = 'vendors'
