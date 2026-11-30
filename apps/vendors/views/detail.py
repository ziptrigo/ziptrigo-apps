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
from ..services.providers import page_sections
from .aliases import aliases_context
from .common import detail_url, from_label_of, list_url, own_vendor, user_id
from .listing import in_use_nouns


@login_required
@require_GET
@ensure_csrf_cookie
def vendor_detail(request: AuthenticatedHttpRequest, vendor_id: int) -> HttpResponse:
    vendor = own_vendor(request, vendor_id)
    from_label = from_label_of(request.GET)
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
            **aliases_context(vendor, from_label),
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
