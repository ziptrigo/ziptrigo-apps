"""Marking a vendor "W-9 not needed" (issue #381), or undoing it. Posted from a row of the
dashboard's Missing W-9 list (`ctx=list`: answers the list as the user was looking at it) and from
the W-9 card of a vendor's page (`ctx=vendor`: answers the card). Without htmx it is a flash message
and a redirect.

`not_needed=1` marks, `not_needed=0` undoes. Validated first (another user's vendor is a 404) and
charged after: `W9_EDIT_USER` is spent only when the vendor's state looks different from what is
asked (read without a lock), so repeating what is already true (a second tab) spends nothing. Only a
race (another tab changing it, or the vendor going, between that read and the write) can cost a hit
for nothing."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core import ratelimit
from apps.core.htmx import is_htmx

from ..forms import parse_filters
from ..services import UnknownVendorError, current_tax_year
from ..services.not_needed import is_not_needed, set_not_needed
from ..services.tin import redact_full_tin
from ..services.vendors import section_context
from .common import owned_vendor
from .dashboard import _current_data, list_context

CTX_LIST = 'list'


def _back(request: AuthenticatedHttpRequest, vendor_id: int) -> str:
    target = request.POST.get('next', '')
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return reverse('vendors:detail', args=[vendor_id]) + '?from=w9'


@login_required
@require_POST
def not_needed_set(request: AuthenticatedHttpRequest, vendor_id: int) -> HttpResponse:
    vendor = owned_vendor(request, vendor_id)
    wanted = request.POST.get('not_needed', '1') != '0'
    context = request.POST.get('ctx', 'vendor')
    slot = '#w9-msg' if context == CTX_LIST else '#w9-vendor-msg'
    name = redact_full_tin(vendor.name)

    changed = False
    if is_not_needed(request.user, vendor.pk) != wanted:
        result = ratelimit.hit_user(request.user, 'W9_EDIT_USER')
        if not result.allowed:
            return ratelimit.web_response(request, result, retarget=slot)
        try:
            changed = set_not_needed(request.user, vendor, wanted)
        except UnknownVendorError:
            # Merged away or deleted in another tab since the page was drawn.
            raise Http404('Vendor not found') from None
    notice = (
        (f'{name}: W-9 not needed.' if wanted else f'{name} needs a W-9 again.') if changed else ''
    )

    if not is_htmx(request):
        if notice:
            messages.success(request, notice)
        return redirect(_back(request, vendor.pk))
    if context == CTX_LIST:
        data = _current_data(request)
        parsed = parse_filters(data, current_year=current_tax_year(request.user))
        page_context = list_context(request, parsed, data.get('page'))
        page_context['oob_tabs'] = True
        page_context['notice'] = notice
        if changed and wanted:
            page_context['undo_vendor'] = vendor.pk
        return render(request, 'w9/partials/w9_list.html', page_context)
    return render(request, 'w9/partials/vendor_section.html', section_context(request.user, vendor))
