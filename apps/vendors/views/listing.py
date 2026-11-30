"""The Vendors page (`/vendors/`) and its htmx list.

The page and its list partial follow the receipts dashboard's pattern: a filter or tab change
re-fetches `vendors:list-partial` into `#vendor-list` and `HX-Push-Url` keeps the page's own URL
in the address bar. What each app shows about a vendor is its column (`apps.vendors.registry`).
"""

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

_ALSO_READ_AS_SHOWN = 3


def in_use_nouns() -> str:
    """What the registered apps call their rows ("receipts"), for "only a vendor with no receipts
    can be deleted"."""
    nouns = [use.noun for use in registry.uses()]
    if len(nouns) > 1:
        return f'{", ".join(nouns[:-1])} or {nouns[-1]}'
    return nouns[0] if nouns else 'records'


def list_context(
    request: AuthenticatedHttpRequest, parsed: ParsedVendorFilters, page: str | None
) -> dict:
    user = request.user
    extra = registry.extra_tabs(user)
    extra_by_key = {tab.key: tab for _use, tab in extra}

    builtin = parsed.status if parsed.status not in extra_by_key else DEFAULT_VENDOR_TAB
    queryset = list_vendors(user, status=builtin, q=parsed.q)
    if parsed.status in extra_by_key:
        queryset = extra_by_key[parsed.status].narrow(queryset)
    page_obj = Paginator(queryset, VENDOR_PAGE_SIZE).get_page(page)
    vendors: list[Vendor] = list(page_obj.object_list)

    with_alias_names(vendors)
    for vendor in vendors:
        names = getattr(vendor, 'also_read_as')
        setattr(vendor, 'also_shown', names[:_ALSO_READ_AS_SHOWN])
        setattr(vendor, 'also_more', max(len(names) - _ALSO_READ_AS_SHOWN, 0))
    in_use = registry.usage_by_vendor(user_id(request), [vendor.pk for vendor in vendors])
    for vendor in vendors:
        setattr(vendor, 'in_use', vendor.pk in in_use)
    columns = list_columns(user, vendors)
    attach_cells(vendors, columns)

    counts = vendor_counts(user)
    tab_defs = [(key, label, counts[key]) for key, label in VENDOR_TABS]
    base = Vendor.objects.filter(user=user)
    tab_defs += [(tab.key, tab.label, tab.narrow(base).count()) for _use, tab in extra]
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
    parsed = parse(request.GET, request.user)
    return render(
        request, 'vendors/list.html', list_context(request, parsed, request.GET.get('page'))
    )


@login_required
@require_GET
def vendor_list(request: AuthenticatedHttpRequest) -> HttpResponse:
    """The list partial. Opened directly (not by htmx) it goes to the full page instead."""
    parsed = parse(request.GET, request.user)
    page = request.GET.get('page')
    if not is_htmx(request):
        return redirect(with_query(reverse('vendors:list'), parsed.query(page=page)))

    context = list_context(request, parsed, page)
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
    context = list_context(request, parse(data, request.user), data.get('page'))
    context['notice'] = notice
    context['oob_tabs'] = True
    return render(request, 'vendors/partials/list.html', context)
