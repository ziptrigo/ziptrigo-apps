"""The vendor list: filtering, search, the counts on the tabs, suggestions and alias names.

The numbers an app shows about its own use of a vendor (Receipts' receipt count and last date) are
that app's: `list_vendors` and `suggest_vendors` take an `annotate` function that adds them to the
queryset (and `popularity`, the annotation `suggest_vendors` breaks ties by), so this module never
names a product's model."""

from collections.abc import Callable, Iterable
from typing import Any

from django.core.exceptions import ValidationError
from django.db.models import Case, Count, Exists, IntegerField, OuterRef, Q, QuerySet, When
from django.db.models.functions import Lower

from apps.accounts.models import User

from ..models import Vendor, VendorAlias
from .names import normalize_key

#: How many vendors the vendor field's list offers.
SUGGESTION_LIMIT = 8

VENDOR_STATUSES = ('all', 'to_vet', 'vetted')

Annotate = Callable[[QuerySet], QuerySet]


def filter_by_name(queryset: QuerySet, term: str) -> QuerySet:
    """Vendors whose name, or the name of one of their aliases, contains `term`."""
    if not term:
        return queryset
    aliases = VendorAlias.objects.filter(vendor=OuterRef('pk'), name__icontains=term)
    return queryset.filter(Q(name__icontains=term) | Exists(aliases))


def list_vendors(
    user: User, *, status: str = 'all', q: str = '', annotate: Annotate | None = None
) -> QuerySet:
    """The user's vendors, by name, passed through `annotate` (an app's counts). `status` is `all`,
    `to_vet` or `vetted`; `q` matches names and the names of aliases. Ordered explicitly:
    `Meta.ordering` is dropped from a query that aggregates.

    Raises:
        ValidationError: unknown `status`.
    """
    if status not in VENDOR_STATUSES:
        raise ValidationError(f'Unknown status: {status}.')
    queryset = Vendor.objects.filter(user=user)
    if status == 'to_vet':
        queryset = queryset.filter(vetted_at__isnull=True)
    elif status == 'vetted':
        queryset = queryset.filter(vetted_at__isnull=False)
    queryset = filter_by_name(queryset, q.strip())
    if annotate is not None:
        queryset = annotate(queryset)
    return queryset.order_by(Lower('name'), 'pk')


def vendor_counts(user: User) -> dict[str, int]:
    """The numbers on the Vendors page's tabs: `all`, `to_vet` and `vetted`."""
    return Vendor.objects.filter(user=user).aggregate(
        all=Count('pk'),
        to_vet=Count('pk', filter=Q(vetted_at__isnull=True)),
        vetted=Count('pk', filter=Q(vetted_at__isnull=False)),
    )


def suggest_vendors(
    user: User,
    q: str = '',
    limit: int = SUGGESTION_LIMIT,
    *,
    annotate: Annotate | None = None,
    popularity: str | None = None,
) -> list[Vendor]:
    """Up to `limit` of the user's vendors whose name or an alias contains `q` (all of them when
    `q` is empty) for the vendor field's list: vetted ones first, then the one with the highest
    `popularity` annotation `annotate` added (Receipts: the most receipts), then by name."""
    vetted_first = Case(
        When(vetted_at__isnull=False, then=0), default=1, output_field=IntegerField()
    )
    queryset = filter_by_name(Vendor.objects.filter(user=user), q.strip())
    if annotate is not None:
        queryset = annotate(queryset)
    order: list[Any] = [vetted_first]
    if popularity is not None:
        order.append(f'-{popularity}')
    return list(queryset.order_by(*order, Lower('name'), 'pk')[:limit])


def with_alias_names(vendors: Iterable[Vendor]) -> None:
    """Set `also_read_as` on each vendor: the names it is known by other than its own, oldest
    first, for the Vendors page ("Also read as ..."). One query for all of them."""
    by_id = {vendor.pk: vendor for vendor in vendors}
    for vendor in by_id.values():
        vendor.also_read_as = []  # ty: ignore[missing-attribute]
    own_keys = {vendor.pk: normalize_key(vendor.name) for vendor in by_id.values()}
    for alias in VendorAlias.objects.filter(vendor_id__in=by_id).order_by('created_at', 'pk'):
        if alias.key != own_keys[alias.vendor_id]:
            by_id[alias.vendor_id].also_read_as.append(alias.name)  # ty: ignore[missing-attribute]
