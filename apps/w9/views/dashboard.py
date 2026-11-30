"""The W-9 Tracker dashboard (`/w9/`): tabs with counts (To send, Sent, Missing W-9, All), the
search, the list and its bulk "Mark as sent".

The page and `w9_list` (its htmx partial) are built from the same context. A tab or search change
re-fetches the partial into `#w9-list` and the response's `HX-Push-Url` puts the *dashboard* URL in
the address bar, so a reload or a shared link renders the full page. Same pattern as Receipts'
dashboard and the Vendors page.

"This year" is the user's own calendar year (`current_tax_year`): what the receipts column and the
"Missing W-9" tab are about, unless `?year=` says another.
"""

from urllib.parse import parse_qs, urlparse

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponse, QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core.htmx import is_htmx

from ..forms import PAGE_SIZE, ParsedFilters, parse_filters
from ..models import W9Status
from ..services import current_tax_year, decisions_for, mark_many_sent
from ..services.listing import (
    TAB_MISSING,
    TABS,
    activity_for,
    filter_forms,
    form_counts,
    missing_count,
    missing_vendors,
    year_choices,
)
from ..services.storage import is_configured
from .common import message_response, render_page

#: The most W-9s one bulk action takes (the page shows at most `PAGE_SIZE`).
MAX_BULK = 200

#: How many times the list asks again (every 3 s) while a W-9 on the page is still being read.
_MAX_AUTO_POLLS = 40


def _with_query(url: str, query: str) -> str:
    return f'{url}?{query}' if query else url


def _tab_counts(counts: dict[str, int], missing: int) -> dict[str, int]:
    return {
        'to_send': counts['to_send'],
        'sent': counts['sent'],
        'all': counts['all'],
        'missing': missing,
    }


def list_context(
    request: AuthenticatedHttpRequest, parsed: ParsedFilters, page: str | None
) -> dict:
    """The list's context: the tabs with their counts, and the page of W-9s (or of vendors with no
    W-9) the tab shows."""
    user = request.user
    this_year = current_tax_year(user)
    year = parsed.year or this_year
    counts = form_counts(user)
    # The rows (and their totals) only for the Missing tab; the others need just the number.
    missing_rows: list = []
    if parsed.tab == TAB_MISSING:
        missing_rows = missing_vendors(user, year, vetted_only=parsed.vetted_only)
        missing_total = len(missing_rows)
    else:
        missing_total = missing_count(user, year, vetted_only=parsed.vetted_only)
    tab_counts = _tab_counts(counts, missing_total)

    context: dict = {
        'parsed': parsed,
        'year': year,
        'this_year': this_year,
        'years': year_choices(this_year),
        'counts': counts,
        'list_url': reverse('w9:list'),
        'dashboard_url': reverse('w9:dashboard'),
        'upload_url': reverse('w9:upload'),
        'bulk_url': reverse('w9:bulk-sent'),
        'share_new_url': reverse('w9:share-new'),
        'request_new_url': reverse('w9:request-new'),
        'uploads_off': not is_configured(),
    }
    if parsed.tab == TAB_MISSING:
        page_obj = Paginator(missing_rows, PAGE_SIZE).get_page(page)
        context.update({'missing': list(page_obj.object_list), 'forms': []})
    else:
        page_obj = Paginator(filter_forms(user, parsed.tab, parsed.q), PAGE_SIZE).get_page(page)
        forms = list(page_obj.object_list)
        vendor_ids = sorted({f.vendor_id for f in forms if f.vendor_id is not None})
        activity = activity_for(user, year, vendor_ids)
        decisions = decisions_for(user, vendor_ids, [year])
        for form in forms:
            setattr(form, 'activity', activity.get(form.vendor_id) if form.vendor_id else None)
            setattr(form, 'decision', decisions.get((form.vendor_id, year)))
        context.update({'forms': forms, 'missing': []})

    tabs = []
    for key, label in TABS:
        query = parsed.query(status=None if key == 'to_send' else key)
        tabs.append(
            {
                'key': key,
                'label': label,
                'count': tab_counts[key],
                'active': parsed.tab == key,
                'href': _with_query(reverse('w9:dashboard'), query),
                'list_url': _with_query(reverse('w9:list'), query),
            }
        )
    page_query = parsed.query(page=page_obj.number if page_obj.number > 1 else None)
    try:
        polls = max(int(request.GET.get('polls', '0')), 0)
    except ValueError:
        polls = 0
    poll_url = ''
    if polls < _MAX_AUTO_POLLS and any(
        f.status in (W9Status.RECEIVED, W9Status.PROCESSING) and not f.retry_scheduled
        for f in context['forms']
    ):
        poll_url = _with_query(
            reverse('w9:list'),
            parsed.query(page=page_obj.number if page_obj.number > 1 else None, polls=polls + 1),
        )
    context.update(
        {
            'poll_url': poll_url,
            'tabs': tabs,
            'page_obj': page_obj,
            'page_query': page_query,
            'prev_query': parsed.query(page=page_obj.previous_page_number())
            if page_obj.has_previous()
            else '',
            'next_query': parsed.query(page=page_obj.next_page_number())
            if page_obj.has_next()
            else '',
        }
    )
    return context


@login_required
@require_GET
@ensure_csrf_cookie
def dashboard(request: AuthenticatedHttpRequest) -> HttpResponse:
    parsed = parse_filters(request.GET, current_year=current_tax_year(request.user))
    return render_page(
        request, 'w9/dashboard.html', list_context(request, parsed, request.GET.get('page'))
    )


@login_required
@require_GET
def w9_list(request: AuthenticatedHttpRequest) -> HttpResponse:
    """The list partial. Opened directly (not by htmx) it goes to the full page instead."""
    parsed = parse_filters(request.GET, current_year=current_tax_year(request.user))
    page = request.GET.get('page')
    if not is_htmx(request):
        return redirect(_with_query(reverse('w9:dashboard'), parsed.query(page=page)))
    context = list_context(request, parsed, page)
    context['oob_tabs'] = True
    # Plain `render`, not `render_page`: the partial needs neither the account nor the banners.
    response = render(request, 'w9/partials/w9_list.html', context)
    response['HX-Push-Url'] = _with_query(reverse('w9:dashboard'), context['page_query'])
    return response


def _current_data(request: AuthenticatedHttpRequest) -> QueryDict:
    """The query string of the page an htmx request was made from (`HX-Current-URL`): a bulk
    action refreshes the list as it was filtered, without every form carrying the filters."""
    query = urlparse(request.headers.get('HX-Current-URL', '')).query
    data = QueryDict(mutable=True)
    for key, values in parse_qs(query).items():
        data.setlist(key, values)
    return data


@login_required
@require_POST
def bulk_mark_sent(request: AuthenticatedHttpRequest) -> HttpResponse:
    """Mark the ticked W-9s (`ids`) as sent to accounting. htmx gets the list as the user is
    looking at it, with a notice; without htmx a flash message and a redirect to the dashboard."""
    ids = request.POST.getlist('ids')[:MAX_BULK]
    if not ids:
        if is_htmx(request):
            return message_response(request, 'Select at least one W-9.', retarget='#w9-msg')
        messages.error(request, 'Select at least one W-9.')
        return redirect('w9:dashboard')
    count = mark_many_sent(request.user, ids)
    notice = (
        f'Marked {count} W-9{"" if count == 1 else "s"} as sent.'
        if count
        else 'Those W-9s were already marked as sent.'
    )
    if not is_htmx(request):
        messages.success(request, notice)
        return redirect('w9:dashboard')
    data = _current_data(request)
    parsed = parse_filters(data, current_year=current_tax_year(request.user))
    context = list_context(request, parsed, data.get('page'))
    context['oob_tabs'] = True
    context['notice'] = notice
    return render(request, 'w9/partials/w9_list.html', context)
