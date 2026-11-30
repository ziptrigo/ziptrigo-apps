"""The vendor field's suggestions (a receipt's page, and any app's page that has the field)."""

from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.accounts.http import AuthenticatedHttpRequest

from .. import registry
from ..models import MAX_VENDOR_NAME_LENGTH, Vendor
from ..services import clean_name, suggest_vendors
from .common import user_id


def _highlight(name: str, term: str) -> tuple[str, str, str]:
    """`name` split around the first case-insensitive occurrence of `term` (for the bold match in
    the suggestions); the whole name first when it doesn't contain it."""
    index = name.casefold().find(term.casefold()) if term else -1
    if index < 0 or len(name.casefold()) != len(name):  # (casefolding can change the length)
        return name, '', ''
    return name[:index], name[index : index + len(term)], name[index + len(term) :]


@login_required
@require_GET
def vendor_suggest(request: AuthenticatedHttpRequest) -> HttpResponse:
    """The vendor field's list: the user's vendors matching what is typed (`q`, or `vendor`, the
    field's own name), vetted ones first, then the ones the apps use most, plus an entry for using
    the text as a new vendor."""
    term = clean_name(request.GET.get('q') or request.GET.get('vendor'))[:MAX_VENDOR_NAME_LENGTH]
    popular = any(use.annotate is not None for use in registry.uses())
    found = suggest_vendors(
        request.user,
        term,
        annotate=registry.annotate_usage,
        popularity='usage_total' if popular else None,
    )
    usage = registry.usage_of(user_id(request), found)  # (the counts came with the vendors)
    entries: list[dict[str, Any]] = [
        {
            'vendor': vendor,
            'parts': _highlight(vendor.name, term),
            'usage': registry.usage_text(usage.get(vendor.pk, [])),
        }
        for vendor in found
    ]
    exists = bool(term) and Vendor.objects.filter(user=request.user, name__iexact=term).exists()
    return render(
        request,
        'vendors/partials/suggestions.html',
        {
            'vetted': [e for e in entries if e['vendor'].vetted],
            'unvetted': [e for e in entries if not e['vendor'].vetted],
            'term': term,
            'offer_new': bool(term) and not exists,
        },
    )
