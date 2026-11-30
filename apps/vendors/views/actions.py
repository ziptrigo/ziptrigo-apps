"""The actions on vendors: mark as vetted, delete, rename and merge.

Every rule lives in `apps.vendors.services`; these views gather input, call it and map
`ValidationError` to a 422. The rename and merge dialogs are fragments fetched on demand into a
`#vendor-modal` host (on the Vendors pages and on a receipt's page); their forms post back, a
refused one is re-rendered in place with status 422, and a successful one redirects (`HX-Redirect`)
to the `next` page with a flash message, so every count and name on it is fresh.
"""

from urllib.parse import parse_qs, urlparse

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core.field_errors import form_lines
from apps.core.htmx import hx_redirect, is_htmx

from .. import registry
from ..forms import VendorNameForm
from ..models import Vendor
from ..services import (
    VendorNameTaken,
    delete_vendor,
    list_vendors,
    merge_vendors,
    rename_vendor,
    set_vetted,
    with_alias_names,
)
from .common import (
    detail_url,
    list_url,
    message_response,
    next_url,
    own_vendor,
    refused,
    user_id,
)
from .listing import list_response

_RENAME_NAMES_SHOWN = 3

#: `then=detail` (from a vendor's own page): a merge that removes that vendor goes on to the page of
#: the vendor it was merged into.
THEN_DETAIL = 'detail'


def _then(request: AuthenticatedHttpRequest) -> str:
    """The `then` the page sent, normalised: `detail` or nothing, never anything else (it is
    written into links and a hidden input, so no other value is echoed)."""
    value = request.POST.get('then') or request.GET.get('then') or ''
    return THEN_DETAIL if value == THEN_DETAIL else ''


def _ids(values: list[str]) -> list[int]:
    """The distinct integers in `values`, in order; anything that isn't one is dropped."""
    return list(dict.fromkeys(int(value) for value in values if value.strip().isdecimal()))


# -- Vet and delete ------------------------------------------------------------------------------------


@login_required
@require_POST
def vendor_vet(request: AuthenticatedHttpRequest) -> HttpResponse:
    """Mark vendors as vetted (`vetted=0` un-vets them): `ids` is the vendors, from the Vendors
    page's row menu and bulk bar, or from a vendor's own page."""
    ids = request.POST.getlist('ids')
    vetted = request.POST.get('vetted', '1') != '0'
    if not ids:
        return refused(
            request, 'Select at least one vendor.', retarget='#vendor-msg', default=list_url()
        )
    try:
        changed = set_vetted(request.user, ids, vetted)
    except ValidationError as exc:
        return refused(request, exc.messages, retarget='#vendor-msg', default=list_url())
    verb = 'vetted' if vetted else 'not vetted'
    notice = f'Marked {changed} vendor{"" if changed == 1 else "s"} as {verb}.' if changed else ''
    return list_response(request, notice=notice)


@login_required
@require_POST
def vendor_delete(request: AuthenticatedHttpRequest, vendor_id: int) -> HttpResponse:
    """Delete a vendor nothing uses. A plain POST from the confirmation modal; the answer is a
    redirect with a flash message."""
    vendor = own_vendor(request, vendor_id)
    name = vendor.name
    target = next_url(request, list_url())
    try:
        delete_vendor(vendor)
    except ValidationError as exc:
        for line in exc.messages:
            messages.error(request, line)
    else:
        messages.success(request, f'Deleted {name}.')
        # (A vendor's own page is gone with it.)
        if urlparse(target).path == reverse('vendors:detail', args=[vendor_id]):
            target = list_url()
    return redirect(target)


# -- Rename --------------------------------------------------------------------------------------------


def _rename_context(
    request: AuthenticatedHttpRequest,
    vendor: Vendor,
    *,
    next_url: str,
    then: str = '',
    name: str | None = None,
    vetted: bool = True,
    errors: list[str] | None = None,
    clash: Vendor | None = None,
) -> dict:
    """The rename form's context: what uses the vendor and the names that keep matching it (the
    modal says so), and the clash with another vendor when there is one."""
    with_alias_names([vendor])
    known = [vendor.name, *getattr(vendor, 'also_read_as')[:_RENAME_NAMES_SHOWN]]
    usage = registry.usage_of(user_id(request), [vendor, *([clash] if clash is not None else [])])
    return {
        'vendor': vendor,
        'name': vendor.name if name is None else name,
        'vetted': vetted,
        'errors': errors or [],
        'clash': clash,
        'clash_usage': registry.usage_text(usage.get(clash.pk, [])) if clash is not None else '',
        'usage': registry.usage_text(usage.get(vendor.pk, [])),
        'known_names': known,
        'next_url': next_url,
        'then': then,
    }


@login_required
@require_http_methods(['GET', 'POST'])
def vendor_rename(request: AuthenticatedHttpRequest, vendor_id: int) -> HttpResponse:
    """GET: the rename dialog (a fragment). POST: rename the vendor; a name another vendor has
    comes back as a 422 offering to merge into it."""
    vendor = own_vendor(request, vendor_id)
    default = list_url()
    target = next_url(request, default)
    then = _then(request)

    if request.method == 'GET':
        if not is_htmx(request):
            return redirect(default)
        return render(
            request,
            'vendors/partials/rename_modal.html',
            _rename_context(request, vendor, next_url=target, then=then),
        )

    form = VendorNameForm(request.POST)
    if not form.is_valid():
        context = _rename_context(
            request,
            vendor,
            next_url=target,
            then=then,
            name=request.POST.get('name', ''),
            vetted=bool(request.POST.get('vetted')),
            errors=form_lines(form),
        )
        return _rename_refused(request, context)
    name, vetted = form.cleaned_data['name'], form.cleaned_data['vetted']
    try:
        rename_vendor(vendor, name, vetted=vetted)
    except VendorNameTaken as exc:
        context = _rename_context(
            request, vendor, next_url=target, then=then, name=name, vetted=vetted, clash=exc.other
        )
        return _rename_refused(request, context)
    except ValidationError as exc:
        context = _rename_context(
            request,
            vendor,
            next_url=target,
            then=then,
            name=name,
            vetted=vetted,
            errors=list(exc.messages),
        )
        return _rename_refused(request, context)
    messages.success(request, f'Renamed to {vendor.name}.')
    return hx_redirect(request, target)


def _rename_refused(request: AuthenticatedHttpRequest, context: dict) -> HttpResponse:
    """The rename form again, with what was wrong (htmx swaps it in place); without htmx a flash
    message and a redirect back."""
    if is_htmx(request):
        return render(request, 'vendors/partials/rename_form.html', context, status=422)
    if context['clash'] is not None:
        messages.error(request, f'You already have a vendor called {context["clash"].name}.')
    for line in context['errors']:
        messages.error(request, line)
    return redirect(context['next_url'])


# -- Merge ---------------------------------------------------------------------------------------------


def _merge_context(
    request: AuthenticatedHttpRequest,
    vendors: list[Vendor],
    *,
    next_url: str,
    then: str,
    into: bool,
    keep_id: int | None = None,
    errors: list[str] | None = None,
) -> dict:
    """The merge dialog's context. Merging a selection asks which of `vendors` to keep (the most
    used vetted one by default); with `into`, `vendors` is the one vendor to merge and the dialog
    asks for another of the user's vendors to merge it into."""
    user = request.user
    context: dict = {
        'next_url': next_url,
        'then': then,
        'errors': errors or [],
        'into': into,
        'keep_id': keep_id,
    }
    if into:
        source = vendors[0]
        # (The counts come with the vendors, in the same query.)
        targets = list(list_vendors(user, annotate=registry.annotate_usage).exclude(pk=source.pk))
        usage = registry.usage_of(user_id(request), [source, *targets])
        _describe(targets, usage)
        targets.sort(key=_merge_order)
        _describe([source], usage)
        context.update(
            {
                'vendor': source,
                'targets': targets,
                'total': getattr(source, 'usage_text'),
            }
        )
    else:
        usage = registry.usage_of(user_id(request), vendors)
        _describe(vendors, usage)
        ordered = sorted(vendors, key=_merge_order)
        context['vendors'] = ordered
        context['total'] = registry.usage_text(
            registry.merge_usage([usage.get(vendor.pk, []) for vendor in vendors])
        )
        if keep_id is None:
            context['keep_id'] = ordered[0].pk
    return context


def _describe(vendors: list[Vendor], usage: dict[int, list]) -> None:
    """Set `usage_text` ("3 receipts") and `usage_rows` (how many rows in all) on each vendor."""
    for vendor in vendors:
        pairs = usage.get(vendor.pk, [])
        setattr(vendor, 'usage_text', registry.usage_text(pairs))
        setattr(vendor, 'usage_rows', sum(rows for _use, rows in pairs))


def _merge_order(vendor: Vendor) -> tuple[bool, int, str]:
    """Vetted first, then the most used, then by name (what the merge dialogs offer first)."""
    return (not vendor.vetted, -getattr(vendor, 'usage_rows'), vendor.name.casefold())


@login_required
@require_http_methods(['GET', 'POST'])
def vendor_merge(request: AuthenticatedHttpRequest) -> HttpResponse:
    """GET: the merge dialog for `ids` (choose the name to keep), or for `source` (one vendor:
    choose the vendor to merge it into). POST (`keep`, `ids`, and `mode=into` for the second kind):
    merge the others into `keep`; a refusal comes back as the form again with a 422."""
    default = list_url()
    target = next_url(request, default)
    then = _then(request)

    if request.method == 'GET':
        if not is_htmx(request):
            return redirect(default)
        into = bool(request.GET.get('source'))
        ids = _ids(request.GET.getlist('source' if into else 'ids'))
        vendors = list(
            list_vendors(request.user, annotate=registry.annotate_usage).filter(pk__in=ids)
        )
        if len(vendors) != len(ids) or len(vendors) < (1 if into else 2):
            return HttpResponse(status=404)
        # `keep` (with `source`) preselects the vendor to merge into: the offer of a name that
        # already belongs to it (`vendors:alias-add`).
        preselected = _ids([request.GET.get('keep', '')]) if into else []
        return render(
            request,
            'vendors/partials/merge_modal.html',
            _merge_context(
                request,
                vendors,
                next_url=target,
                then=then,
                into=into,
                keep_id=preselected[0] if preselected else None,
            ),
        )

    into = request.POST.get('mode') == 'into'
    ids = _ids(request.POST.getlist('ids'))
    keep_ids = _ids([request.POST.get('keep', '')])
    keep_id = keep_ids[0] if keep_ids else None
    by_id = {
        vendor.pk: vendor
        for vendor in list_vendors(request.user, annotate=registry.annotate_usage).filter(
            pk__in={*ids, *keep_ids}
        )
    }
    selected = [by_id[pk] for pk in ids if pk in by_id]
    others = [vendor for vendor in selected if vendor.pk != keep_id]

    error = ''
    if keep_id is None or keep_id not in by_id:
        error = 'Choose which vendor to keep.'
    elif len(selected) != len(ids):
        error = 'Unknown vendor.'
    elif not others:
        error = 'Choose at least two vendors to merge.'
    else:
        # What is filed under them now (all of it shows the kept name afterwards), told before the
        # merge moves it.
        usage = registry.usage_of(user_id(request), [by_id[pk] for pk in {*ids, keep_id}])
        total = registry.usage_text(
            registry.merge_usage([usage.get(pk, []) for pk in {*ids, keep_id}])
        )
        try:
            keep = merge_vendors(by_id[keep_id], others)
        except ValidationError as exc:
            error = exc.messages[0]
        else:
            message = (
                f'Merged {len(others)} vendor{"" if len(others) == 1 else "s"} into {keep.name}.'
            )
            if total:
                message += f' {total} now show {keep.name}.'
            messages.success(request, message)
            if then == THEN_DETAIL:
                target = detail_url(keep.pk, _from_of(target))
            return hx_redirect(request, target)

    if not is_htmx(request):
        messages.error(request, error)
        return redirect(target)
    shown = selected if selected and (into or len(selected) > 1) else []
    if not shown:
        return message_response(request, error, retarget='#vendor-msg')
    context = _merge_context(
        request, shown, next_url=target, then=then, into=into, keep_id=keep_id, errors=[error]
    )
    return render(request, 'vendors/partials/merge_form.html', context, status=422)


def _from_of(url: str) -> str:
    """The `from` of a vendors page URL (so a merge started on one vendor's page carries it to the
    next), when it names an app that uses vendors."""
    label = (parse_qs(urlparse(url).query).get('from') or [''])[0]
    return label if label in {use.label for use in registry.uses()} else ''
