"""Template tags of the vendor pages, and the account menu's Vendors item."""

from django import template
from django.template import Context
from django.template.loader import render_to_string
from django.utils.safestring import SafeString, mark_safe

from apps.core.templatetags.core_ui import pill_html

from .. import registry

register = template.Library()


@register.simple_tag
def vendor_chip(vetted: bool, short: bool = False) -> str:
    """The "Vetted" / "New vendor" chip of a vendor (`short`: just "New", for the Vendors page).
    Neutral gray for a vendor nobody confirmed yet, so it doesn't read as a problem."""
    if vetted:
        return pill_html('green', 'Vetted', icon='fas fa-circle-check')
    return pill_html('gray', 'New' if short else 'New vendor', icon='fas fa-seedling')


@register.simple_tag(takes_context=True)
def vendors_menu_item(context: Context) -> SafeString:
    """The "Vendors" item of the account menu, for a signed-in user who has an app that uses
    vendors switched on (`core` can't know which apps do, so its template asks this tag; loading
    a tag library from another app's template is no import). Nothing otherwise."""
    request = context.get('request')
    user = getattr(request, 'user', None)
    if request is None or user is None or not getattr(user, 'is_authenticated', False):
        return mark_safe('')
    if not registry.visible_uses(user):
        return mark_safe('')
    match = getattr(request, 'resolver_match', None)
    current = match is not None and match.app_name == 'vendors'
    return mark_safe(
        render_to_string('vendors/partials/menu_item.html', {'current': current}, request=request)
    )
