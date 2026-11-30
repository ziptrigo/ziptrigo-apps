"""What the vendor views share: ownership, the page a user came from, where an action goes next,
and the 422 message responses."""

from collections.abc import Sequence
from typing import cast
from urllib.parse import parse_qs, urlparse
from uuid import UUID

from django.contrib import messages
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core.htmx import is_htmx
from apps.core.products import get_products

from .. import registry
from ..forms import FROM_PARAM, ParsedVendorFilters, parse_vendor_filters
from ..models import Vendor


def user_id(request: HttpRequest) -> UUID:
    """The signed-in user's id, typed (`pk` is the field itself for the type checker)."""
    return cast(UUID, request.user.pk)  # ty: ignore[missing-attribute]


def with_query(url: str, query: str) -> str:
    return f'{url}?{query}' if query else url


def own_vendor(request: AuthenticatedHttpRequest, vendor_id: int) -> Vendor:
    """The requester's vendor, or a 404 (never a 403, so an id can't be probed)."""
    return get_object_or_404(Vendor, pk=vendor_id, user=request.user)


def parse(
    request_data, extra: Sequence[tuple[registry.VendorUse, registry.VendorTab]]
) -> ParsedVendorFilters:
    """The tab, search and `from` of a query string (or of the page an htmx request was made
    from). `extra` is the apps' extra tabs (`registry.extra_tabs(user)`, asked once per request by
    the caller: each provider is called, and logged when it fails, once)."""
    return parse_vendor_filters(
        request_data,
        tabs=[tab.key for _use, tab in extra],
        from_labels=[use.label for use in registry.uses()],
    )


def from_label_of(request_data) -> str:
    """The `from` of a query string alone (a page that has no tabs: a vendor's own)."""
    return parse_vendor_filters(
        request_data, from_labels=[use.label for use in registry.uses()]
    ).from_label


def from_query(from_label: str) -> str:
    """`from=<label>` for a link to a vendors page, or nothing."""
    return f'{FROM_PARAM}={from_label}' if from_label else ''


def list_url(from_label: str = '') -> str:
    return with_query(reverse('vendors:list'), from_query(from_label))


def detail_url(vendor_id: int, from_label: str = '') -> str:
    return with_query(reverse('vendors:detail', args=[vendor_id]), from_query(from_label))


def back_link(user, from_label: str) -> dict[str, str] | None:
    """The "back to ..." link of the vendors pages: the app named by `from` (when it is a product
    that uses vendors), else the first app that uses vendors and is not switched off, else none."""
    named = [use for use in registry.uses() if use.label == from_label]
    products = {product.label: product for product in get_products()}
    for use in [*named, *registry.visible_uses(user)]:
        product = products.get(use.label)
        if product is not None:
            return {'name': product.name, 'url': reverse(product.url_name), 'label': product.label}
    return None


def next_url(request: HttpRequest, default: str) -> str:
    """Where to go after an action: the `next` the page sent, if it is a page of this site."""
    target = request.POST.get('next') or request.GET.get('next') or ''
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return default


def current_query(request: HttpRequest) -> QueryDict:
    """The query string of the page an htmx request was made from (`HX-Current-URL`): a bulk
    action refreshes the list as it was filtered and paged, without the page carrying the filters
    in every form."""
    query = urlparse(request.headers.get('HX-Current-URL', '')).query
    data = QueryDict(mutable=True)
    for key, values in parse_qs(query).items():
        data.setlist(key, values)
    return data


def message_response(
    request: HttpRequest, lines: list[str] | str, *, retarget: str, status: int = 422
) -> HttpResponse:
    """A 422 whose body is the message slot's content (one line per message), sent to `retarget`
    (a selector) whatever the request's own target was."""
    if isinstance(lines, str):
        lines = [lines]
    response = render(
        request, 'vendors/partials/form_errors.html', {'messages_list': lines}, status=status
    )
    response['HX-Retarget'] = retarget
    response['HX-Reswap'] = 'innerHTML'
    return response


def refused(
    request: HttpRequest, lines: list[str] | str, *, retarget: str, default: str
) -> HttpResponse:
    """A refused action: the message slot for htmx (422), a flash message and a redirect to
    `default` (or the `next` page) otherwise."""
    if is_htmx(request):
        return message_response(request, lines, retarget=retarget)
    for line in [lines] if isinstance(lines, str) else lines:
        messages.error(request, line)
    return redirect(next_url(request, default))
