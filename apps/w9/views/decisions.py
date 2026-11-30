"""Setting a vendor's 1099 decision for a tax year. Posted from two places: a W-9's page (the
current year's, `ctx=page`, answers the "Accounting" box) and the W-9 card of a vendor's page
(any of the last five years, `ctx=vendor`, answers the card). Both save on change (htmx); without
htmx it is a flash message and a redirect to the page the form came from.

Not rate limited, like the other single-row owner writes (one `UPDATE` or `DELETE`)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core.field_errors import form_lines, validation_lines
from apps.core.htmx import is_htmx

from ..forms import DecisionForm
from ..models import Decision, Vendor
from ..services import UnknownVendorError, current_tax_year, decisions_for, set_decision
from ..services.vendors import section_context
from .common import message_response, owned_vendor

_LABELS = {'decision': 'Decision', 'tax_year': 'Tax year', 'note': 'Note', 'vendor': 'Vendor'}


def _back(request: AuthenticatedHttpRequest, vendor: Vendor) -> str:
    target = request.POST.get('next', '')
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return reverse('vendors:detail', args=[vendor.pk]) + '?from=w9'


@login_required
@require_POST
def decision_set(request: AuthenticatedHttpRequest) -> HttpResponse:
    form = DecisionForm(request.POST)
    context = request.POST.get('ctx', 'page')
    slot = '#w9-vendor-msg' if context == 'vendor' else '#w9-decision-msg'
    if not form.is_valid():
        if is_htmx(request):
            return message_response(request, form_lines(form), retarget=slot)
        messages.error(request, 'Could not save the decision.')
        return redirect('w9:dashboard')
    vendor = owned_vendor(request, form.cleaned_data['vendor'])
    try:
        set_decision(
            request.user,
            vendor,
            form.cleaned_data['tax_year'],
            form.cleaned_data['decision'],
            form.cleaned_data['note'],
        )
    except UnknownVendorError:
        # Merged away or deleted in another tab since the page was drawn.
        raise Http404('Vendor not found') from None
    except ValidationError as exc:
        lines = validation_lines(exc, _LABELS)
        if is_htmx(request):
            return message_response(request, lines, retarget=slot)
        for line in lines:
            messages.error(request, line)
        return redirect(_back(request, vendor))

    if not is_htmx(request):
        messages.success(request, 'Saved.')
        return redirect(_back(request, vendor))
    if context == 'vendor':
        return render(
            request, 'w9/partials/vendor_section.html', section_context(request.user, vendor)
        )
    year = current_tax_year(request.user)
    decision = decisions_for(request.user, [vendor.pk], [year]).get((vendor.pk, year))
    return render(
        request,
        'w9/partials/decision_box.html',
        {
            'vendor': vendor,
            'decision': decision,
            'decision_year': year,
            'decision_choices': Decision.choices,
        },
    )
