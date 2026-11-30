"""One vendor's page (`/vendors/<id>/`): its name, the names it is known by, the actions on it, and
a section from each app that uses it (`apps.vendors.registry`)."""

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from apps.accounts.http import AuthenticatedHttpRequest

from .. import registry
from ..models import VendorAlias
from ..services import normalize_key
from ..services.providers import page_sections
from .common import detail_url, from_label_of, list_url, own_vendor, user_id
from .listing import in_use_nouns

#: How the page says where a name came from (`VendorAliasSource`); a source added later falls back
#: to its own label.
SOURCE_WORDS = {
    'extracted': 'read on a receipt',
    'user': 'set by you',
    'merge': 'merged',
    'w9': 'from a W-9',
}


@login_required
@require_GET
@ensure_csrf_cookie
def vendor_detail(request: AuthenticatedHttpRequest, vendor_id: int) -> HttpResponse:
    vendor = own_vendor(request, vendor_id)
    from_label = from_label_of(request.GET)
    own_key = normalize_key(vendor.name)
    aliases = [
        {
            'name': alias.name,
            'source': SOURCE_WORDS.get(alias.source, alias.get_source_display().lower()),
        }
        for alias in VendorAlias.objects.filter(vendor=vendor).order_by('created_at', 'pk')
        if alias.key != own_key
    ]
    sections = page_sections(request, request.user, vendor)
    scripts: list[str] = []
    for section in sections:
        scripts.extend(path for path in section.scripts if path not in scripts)
    in_use = registry.is_in_use(user_id(request), vendor.pk)
    return render(
        request,
        'vendors/detail.html',
        {
            'vendor': vendor,
            'aliases': aliases,
            'sections': sections,
            'scripts': scripts,
            'from_label': from_label,
            'in_use': in_use,
            'in_use_nouns': in_use_nouns(),
            'self_url': detail_url(vendor.pk, from_label),
            'list_url': list_url(from_label),
            'vendors_url': reverse('vendors:list'),
        },
    )
