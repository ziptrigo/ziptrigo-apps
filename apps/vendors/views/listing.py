"""The Vendors page (`/vendors/`) and its htmx list.

The page and its list partial follow the receipts dashboard's pattern: a filter or tab change
re-fetches `vendors:list-partial` into `#vendor-list` and `HX-Push-Url` keeps the page's own URL
in the address bar. What each app shows about a vendor is its column (`apps.vendors.registry`).
"""

import logging
from collections.abc import Sequence
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core.htmx import is_htmx

from .. import registry
from ..forms import DEFAULT_VENDOR_TAB, VENDOR_PAGE_SIZE, VENDOR_TABS, ParsedVendorFilters
from ..models import Vendor
from ..services import list_vendors, vendor_counts, with_alias_names
from ..services.providers import attach_cells, grid_template, list_columns
from .common import back_link, current_query, list_url, next_url, parse, user_id, with_query

logger = logging.getLogger(__name__)

_ALSO_READ_AS_SHOWN = 3


def in_use_nouns() -> str:
    """What the registered apps call their rows ("receipts"), for "only a vendor with no receipts
    can be deleted"."""
    nouns = [use.noun for use in registry.uses()]
    if len(nouns) > 1:
        return f'{", ".join(nouns[:-1])} or {nouns[-1]}'
    return nouns[0] if nouns else 'records'


def _page_of(queryset, page: str | None) -> tuple[Any, list[Vendor]]:
    """One page of `queryset`, evaluated now (so a queryset that fails does it here)."""
    page_obj = Paginator(queryset, VENDOR_PAGE_SIZE).get_page(page)
    return page_obj, list(page_obj.object_list)


def _tab_counts(
    user, extra: Sequence[tuple[registry.VendorUse, registry.VendorTab]]
) -> dict[str, tuple[registry.VendorTab, int]]:
    """Each extra tab with the number of vendors it lists. A tab whose `narrow` raises, or whose
    queryset fails when counted, is logged and left out."""
    base = Vendor.objects.filter(user=user)
    found: dict[str, tuple[registry.VendorTab, int]] = {}
    for use, tab in extra:
        try:
            found[tab.key] = (tab, tab.narrow(base).count())
        except Exception:
            logger.exception('Vendor tab %s of %s failed', tab.key, use.label)
    return found


def list_context(
    request: AuthenticatedHttpRequest,
    parsed: ParsedVendorFilters,
    page: str | None,
    extra: Sequence[tuple[registry.VendorUse, registry.VendorTab]],
) -> dict:
    """The list's context. `extra` is the apps' extra tabs (`registry.extra_tabs`, asked once per
    request by the caller). Apps' tabs are guarded: one that fails is left out and, when it was the
    one asked for, the list falls back to All."""
    user = request.user
    extra_tabs = _tab_counts(user, extra)
    if parsed.status not in extra_tabs and parsed.status not in dict(VENDOR_TABS):
        parsed.reset_status()  # an extra tab that failed above

    # (The apps' counts ride along in the same query: `in_use` and the merge dialogs read them.)
    def plain():
        return list_vendors(
            user, status=parsed.status, q=parsed.q, annotate=registry.annotate_usage
        )

    page_obj = vendors = None
    if parsed.status in extra_tabs:
        tab = extra_tabs[parsed.status][0]
        base = list_vendors(
            user, status=DEFAULT_VENDOR_TAB, q=parsed.q, annotate=registry.annotate_usage
        )
        try:
            page_obj, vendors = _page_of(tab.narrow(base), page)
        except Exception:
            logger.exception('Vendor tab %s failed when listing', tab.key)
            del extra_tabs[parsed.status]
            parsed.reset_status()
    if page_obj is None or vendors is None:
        page_obj, vendors = _page_of(plain(), page)

    with_alias_names(vendors)
    for vendor in vendors:
        names = getattr(vendor, 'also_read_as')
        setattr(vendor, 'also_shown', names[:_ALSO_READ_AS_SHOWN])
        setattr(vendor, 'also_more', max(len(names) - _ALSO_READ_AS_SHOWN, 0))
    in_use = registry.usage_of(user_id(request), vendors)
    for vendor in vendors:
        setattr(vendor, 'in_use', vendor.pk in in_use)
    columns = list_columns(user, vendors)
    attach_cells(vendors, columns)

    counts = vendor_counts(user)
    tab_defs = [(key, label, counts[key]) for key, label in VENDOR_TABS]
    tab_defs += [(tab.key, tab.label, count) for tab, count in extra_tabs.values()]
    tabs = []
    for key, label, count in tab_defs:
        query = parsed.query(status=None if key == DEFAULT_VENDOR_TAB else key)
        tabs.append(
            {
                'key': key,
                'label': label,
                'count': count,
                'active': parsed.status == key,
                'href': with_query(reverse('vendors:list'), query),
                'list_url': with_query(reverse('vendors:list-partial'), query),
            }
        )
    page_query = parsed.query(page=page_obj.number if page_obj.number > 1 else None)
    return {
        'vendors': vendors,
        'page_obj': page_obj,
        'parsed': parsed,
        'tabs': tabs,
        'columns': columns,
        'grid_columns': grid_template(columns),
        'back': back_link(user, parsed.from_label),
        'vendors_url': reverse('vendors:list'),
        'list_url': reverse('vendors:list-partial'),
        'self_url': with_query(reverse('vendors:list'), page_query),
        'prev_query': parsed.query(page=page_obj.previous_page_number())
        if page_obj.has_previous()
        else '',
        'next_query': parsed.query(page=page_obj.next_page_number()) if page_obj.has_next() else '',
        'page_query': page_query,
        'in_use_nouns': in_use_nouns(),
        'has_apps': bool(registry.uses()),
    }


@login_required
@require_GET
@ensure_csrf_cookie
def vendors_page(request: AuthenticatedHttpRequest) -> HttpResponse:
    extra = registry.extra_tabs(request.user)
    parsed = parse(request.GET, extra)
    return render(
        request, 'vendors/list.html', list_context(request, parsed, request.GET.get('page'), extra)
    )


@login_required
@require_GET
def vendor_list(request: AuthenticatedHttpRequest) -> HttpResponse:
    """The list partial. Opened directly (not by htmx) it goes to the full page instead."""
    extra = registry.extra_tabs(request.user)
    parsed = parse(request.GET, extra)
    page = request.GET.get('page')
    if not is_htmx(request):
        return redirect(with_query(reverse('vendors:list'), parsed.query(page=page)))

    context = list_context(request, parsed, page, extra)
    context['oob_tabs'] = True
    response = render(request, 'vendors/partials/list.html', context)
    response['HX-Push-Url'] = with_query(reverse('vendors:list'), context['page_query'])
    return response


def list_response(request: AuthenticatedHttpRequest, *, notice: str = '') -> HttpResponse:
    """The list as the user is looking at it (from `HX-Current-URL`), refreshed after an action
    on it; a flash message and a redirect to the page without htmx."""
    if not is_htmx(request):
        if notice:
            messages.success(request, notice)
        return redirect(next_url(request, list_url()))
    data = current_query(request)
    extra = registry.extra_tabs(request.user)
    context = list_context(request, parse(data, extra), data.get('page'), extra)
    context['notice'] = notice
    context['oob_tabs'] = True
    return render(request, 'vendors/partials/list.html', context)
