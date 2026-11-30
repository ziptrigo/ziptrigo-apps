"""Template tags of the vendor pages."""

from django import template

from apps.core.templatetags.core_ui import pill_html

register = template.Library()


@register.simple_tag
def vendor_chip(vetted: bool, short: bool = False) -> str:
    """The "Vetted" / "New vendor" chip of a vendor (`short`: just "New", for the Vendors page).
    Neutral gray for a vendor nobody confirmed yet, so it doesn't read as a problem."""
    if vetted:
        return pill_html('green', 'Vetted', icon='fas fa-circle-check')
    return pill_html('gray', 'New' if short else 'New vendor', icon='fas fa-seedling')
