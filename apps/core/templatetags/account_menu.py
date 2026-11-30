"""`{% account_menu_items %}`: the apps' extra items of the account menu (`apps.core.account_menu`)."""

import logging

from django import template
from django.template import Context
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils.safestring import SafeString, mark_safe

from apps.core import account_menu

register = template.Library()
logger = logging.getLogger(__name__)


@register.simple_tag(takes_context=True)
def account_menu_items(context: Context) -> SafeString:
    """The registered items the signed-in user may see, as links; nothing otherwise."""
    request = context.get('request')
    user = getattr(request, 'user', None)
    if request is None or user is None:
        return mark_safe('')
    match = getattr(request, 'resolver_match', None)
    current_app = getattr(match, 'app_name', None)
    entries = []
    for item in account_menu.items_for(user):
        try:
            url = reverse(item.url_name)
        except NoReverseMatch:
            logger.exception('Account menu item %s has no URL', item.url_name)
            continue
        entries.append(
            {
                'label': item.label,
                'icon': item.icon,
                'url': url,
                'current': item.active_app_name is not None and item.active_app_name == current_app,
            }
        )
    if not entries:
        return mark_safe('')
    # (No request: the partial needs none, and a context processor would run for nothing.)
    return mark_safe(render_to_string('core/partials/account_menu_items.html', {'items': entries}))
