"""The names a vendor is known by, on its page (`#vendor-aliases`): add one by hand, remove one.

Adding a name makes anything read under it (a receipt's vendor, a W-9's business name) be filed
under this vendor from then on; nothing already filed moves (a rename or a merge does that).
A name another of the user's vendors already has is refused with that vendor named and an offer to
merge into it (the rename's clash, `AliasTaken`). The rules live in `apps.vendors.services`
(`add_alias`, `remove_alias`); these views gather input and answer the section again (htmx) or a
flash message and a redirect. Like the other writes on the user's own vendor list they have no rate
limit of their own: one row, bounded by `MAX_ALIASES_PER_VENDOR`.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core.field_errors import form_lines
from apps.core.htmx import is_htmx

from ..forms import ALIAS_INPUT_MAX, VendorAliasForm
from ..models import Vendor, VendorAlias
from ..services import MAX_ALIASES_PER_VENDOR, AliasTaken, add_alias, normalize_key, remove_alias
from .common import detail_url, from_label_of, own_vendor

#: How the page says where a name came from (`VendorAliasSource`); a source added later falls back
#: to its own label.
SOURCE_WORDS = {
    'extracted': 'read on a receipt',
    'user': 'set by you',
    'merge': 'merged',
    'w9': 'from a W-9',
}


def alias_rows(vendor: Vendor) -> list[dict]:
    """The other names `vendor` is known by (not the one for its own name), oldest first."""
    own_key = normalize_key(vendor.name)
    return [
        {
            'id': alias.pk,
            'name': alias.name,
            'source': SOURCE_WORDS.get(alias.source, alias.get_source_display().lower()),
        }
        for alias in VendorAlias.objects.filter(vendor=vendor).order_by('created_at', 'pk')
        if alias.key != own_key
    ]


def aliases_context(
    vendor: Vendor,
    from_label: str,
    *,
    value: str = '',
    errors: list[str] | None = None,
    clash: Vendor | None = None,
    notice: str = '',
) -> dict:
    """The names section's context: the names, what was typed, why it was refused (`errors`, or
    `clash`: the other vendor that has the name) or what happened (`notice`)."""
    rows = alias_rows(vendor)
    return {
        'vendor': vendor,
        'aliases': rows,
        'alias_value': value,
        'alias_errors': errors or [],
        'alias_clash': clash,
        'alias_notice': notice,
        'alias_full': len(rows) >= MAX_ALIASES_PER_VENDOR,
        'max_aliases': MAX_ALIASES_PER_VENDOR,
        'alias_maxlength': ALIAS_INPUT_MAX,
        'from_label': from_label,
        'self_url': detail_url(vendor.pk, from_label),
    }


def _section(request: AuthenticatedHttpRequest, context: dict, status: int = 200) -> HttpResponse:
    return render(request, 'vendors/partials/aliases.html', context, status=status)


@login_required
@require_POST
def vendor_alias_add(request: AuthenticatedHttpRequest, vendor_id: int) -> HttpResponse:
    """Add a name the vendor is known by. A refusal is the section again with a 422."""
    vendor = own_vendor(request, vendor_id)
    from_label = from_label_of(request.POST)
    page = detail_url(vendor.pk, from_label)
    form = VendorAliasForm(request.POST)
    value = request.POST.get('alias', '')
    errors: list[str] = []
    clash: Vendor | None = None
    if not form.is_valid():
        errors = list(form_lines(form))
    else:
        value = form.cleaned_data['alias']
        try:
            alias, added = add_alias(vendor, value)
        except AliasTaken as exc:
            clash = exc.other
            errors = [exc.messages[0]]
        except ValidationError as exc:
            errors = list(exc.messages)
        except Vendor.DoesNotExist:
            raise Http404('Vendor not found') from None  # merged away or deleted meanwhile
        else:
            notice = (
                f'Added "{alias.name}".'
                if added
                else f'{vendor.name} is already known as "{alias.name}".'
            )
            if not is_htmx(request):
                messages.success(request, notice)
                return redirect(page)
            return _section(request, aliases_context(vendor, from_label, notice=notice))

    if not is_htmx(request):
        for line in errors:
            messages.error(request, line)
        return redirect(page)
    context = aliases_context(vendor, from_label, value=value, errors=errors, clash=clash)
    return _section(request, context, status=422)


@login_required
@require_POST
def vendor_alias_remove(
    request: AuthenticatedHttpRequest, vendor_id: int, alias_id: int
) -> HttpResponse:
    """Remove one of the vendor's other names. One that is already gone (another tab) is fine; one
    that is another of the user's vendors' is a 404. The name of the vendor itself stays."""
    vendor = own_vendor(request, vendor_id)
    from_label = from_label_of(request.POST)
    page = detail_url(vendor.pk, from_label)
    # A name of someone else's reads as gone, so an id can't be used to tell.
    alias = VendorAlias.objects.filter(pk=alias_id, user=request.user).first()
    if alias is not None and alias.vendor_id != vendor.pk:
        raise Http404('Name not found')
    name = alias.name if alias is not None else ''
    try:
        removed = remove_alias(vendor, alias_id) if alias is not None else False
    except ValidationError as exc:
        if not is_htmx(request):
            for line in exc.messages:
                messages.error(request, line)
            return redirect(page)
        context = aliases_context(vendor, from_label, errors=list(exc.messages))
        return _section(request, context, status=422)
    except Vendor.DoesNotExist:
        raise Http404('Vendor not found') from None
    notice = f'Removed "{name}".' if removed else ''
    if not is_htmx(request):
        if notice:
            messages.success(request, notice)
        return redirect(page)
    return _section(request, aliases_context(vendor, from_label, notice=notice))
