"""The vendor endpoints (`/api/vendors/`): list, read, rename or vet, merge and delete the caller's
vendors, each calling the service the Vendors pages use (`apps.vendors.services`), so the same
rules apply. The vendors are shared: what an app has filed under one (receipts, W-9 records, ...)
comes from that app's registration (`apps.vendors.registry`) and is reported as `usage`.

Moving a *single receipt* or W-9 to another vendor is that app's endpoint (`PATCH
/api/receipts/receipts/{id}`, `PATCH /api/w9/forms/{id}`); the endpoints here act on the vendor and
so on everything filed under it. A vendor that isn't the caller's is a 404, also inside a merge. A
rename that clashes with another vendor is a 409 carrying that vendor's id. These endpoints have no
rate limit rule of their own (see `common.py`; only `suggest` and `lookup` have one).
"""

from ninja.errors import HttpError

from .. import registry, services
from ..models import Vendor, VendorAlias
from ..schemas import (
    VendorsAliasCreateSchema,
    VendorsConflictSchema,
    VendorsListSchema,
    VendorsMergeSchema,
    VendorsUpdateSchema,
    VendorsVendorDetailSchema,
)
from .common import (
    DEFAULT_LIMIT,
    clamp_page,
    detail,
    mapped_errors,
    owned_vendor,
    vendor_data,
)
from .router import router


# The list is served with and without the trailing slash (a client shouldn't depend on the 301
# `APPEND_SLASH` would send); only the one with the slash is in the spec.
@router.get('', response=VendorsListSchema, include_in_schema=False)
@router.get('/', response=VendorsListSchema)
def list_vendors(
    request,
    status: str = 'all',
    q: str = '',
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
):
    """List the caller's vendors by name.

    - `status`: `all` (default), `to_vet` (not vetted yet) or `vetted` (anything else is a 400).
    - `q`: matches a vendor's name or any of its aliases.
    - `limit` (1-100, default 20) and `offset` page the result; `count` is the total.

    Each vendor carries its `usage`: what every app that uses vendors has filed under it. The
    number of queries does not depend on the number of vendors: one subquery per app that gives
    its counts with the vendors (Receipts, W-9 Tracker) and one query per app that doesn't. (The
    list has no `deletable`; read the vendor for that.)
    """
    limit, offset = clamp_page(limit, offset)
    with mapped_errors():
        base = services.list_vendors(request.auth, status=status, q=q)
        queryset = services.list_vendors(
            request.auth, status=status, q=q, annotate=registry.annotate_usage
        )
    page = list(queryset[offset : offset + limit])
    return {
        'count': base.count(),
        'limit': limit,
        'offset': offset,
        'results': vendor_data(request.auth, page),
    }


# Registered before the `{vendor_id}` routes: a different method and an `int` path converter, so
# `merge` is never read as an id either way, but it reads better next to the others.
@router.post('/merge', response=VendorsVendorDetailSchema)
def merge_vendors(request, payload: VendorsMergeSchema):
    """Merge the vendors in `merge` into `keep`: everything the apps filed under them moves to it
    (and shows its name), the names they were known by become names `keep` is known by, they are
    deleted, and `keep` is vetted. Returns `keep`. A 404 if any of the ids isn't yours; a 400 if
    there is nothing to merge (no id besides `keep`). This can't be undone."""
    wanted = list(dict.fromkeys([payload.keep, *payload.merge]))
    found = {v.pk: v for v in Vendor.objects.filter(user=request.auth, pk__in=wanted)}
    if len(found) != len(wanted):
        raise HttpError(404, 'Not Found')
    with mapped_errors():
        services.merge_vendors(
            found[payload.keep], [v for pk, v in found.items() if pk != payload.keep]
        )
    return detail(request.auth, payload.keep)


@router.get('/{int:vendor_id}', response=VendorsVendorDetailSchema)
def get_vendor(request, vendor_id: int):
    """One vendor with the other names it is known by and what each app has filed under it, and
    `deletable`: whether `DELETE` would be allowed (no app has any row under it, the Trash,
    unfinished uploads and decisions included)."""
    return detail(request.auth, vendor_id)


@router.patch(
    '/{int:vendor_id}',
    response={200: VendorsVendorDetailSchema, 409: VendorsConflictSchema},
)
def update_vendor(request, vendor_id: int, payload: VendorsUpdateSchema):
    """Rename and/or vet a vendor. A `name` that another of your vendors already has (or an
    equivalent one: case, punctuation and `LLC`/`Inc.`-style endings don't count) is a 409 with
    `conflicting_vendor_id`, and nothing is changed: merge the two with `POST /merge`."""
    vendor = owned_vendor(request.auth, vendor_id)
    changes = payload.dict(exclude_unset=True)
    name: str | None = changes.get('name')
    vetted: bool | None = changes.get('vetted')
    with mapped_errors():
        try:
            if name is not None:
                # Renaming is a confirmation: vetted afterwards unless the request says otherwise.
                services.rename_vendor(vendor, name, vetted=True if vetted is None else vetted)
            elif vetted is not None:
                services.set_vetted(request.auth, [vendor.pk], vetted)
        except services.VendorNameTaken as clash:
            return 409, {
                'detail': clash.messages[0],
                'conflicting_vendor_id': clash.other.pk,
                'conflicting_vendor_name': clash.other.name,
            }
    return 200, detail(request.auth, vendor_id)


@router.delete('/{int:vendor_id}', response={204: None})
def delete_vendor(request, vendor_id: int):
    """Delete a vendor that no app uses (a 400 otherwise, naming what still uses it: merge it into
    another vendor instead)."""
    vendor = owned_vendor(request.auth, vendor_id)
    with mapped_errors():
        services.delete_vendor(vendor)
    return 204, None


@router.post(
    '/{int:vendor_id}/aliases',
    response={200: VendorsVendorDetailSchema, 409: VendorsConflictSchema},
)
def add_vendor_alias(request, vendor_id: int, payload: VendorsAliasCreateSchema):
    """Make `name` a name the vendor is also known by (an alias), so anything read under it is
    filed under this vendor from now on (what is already filed doesn't move: rename or merge for
    that). Returns the vendor. Idempotent: a name the vendor already has (same key: case,
    punctuation and `LLC`/`Inc.`-style endings don't count) changes nothing and is a 200 too.

    A name that another of your vendors already has, as its name or as one of its aliases, is a
    409 with `conflicting_vendor_id` and nothing is changed: merge the two with `POST /merge`.
    A 400 for an empty or too long name, or when the vendor already has 50 other names. Free, with
    no rate limit of its own (like the website)."""
    vendor = owned_vendor(request.auth, vendor_id)
    with mapped_errors():
        try:
            services.add_alias(vendor, payload.name)
        except services.VendorNameTaken as clash:
            return 409, {
                'detail': clash.messages[0],
                'conflicting_vendor_id': clash.other.pk,
                'conflicting_vendor_name': clash.other.name,
            }
    return 200, detail(request.auth, vendor_id)


@router.delete('/{int:vendor_id}/aliases/{int:alias_id}', response={204: None})
def delete_vendor_alias(request, vendor_id: int, alias_id: int):
    """Stop the vendor being known by one of its other names (`aliases[].id`): what is read under
    it later is no longer filed under the vendor (what is already filed stays). Idempotent: a name
    that is already gone is a 204. A 404 if the alias is another of your vendors', a 400 for the
    name of the vendor itself, which stays (rename the vendor instead)."""
    vendor = owned_vendor(request.auth, vendor_id)
    # A name that isn't yours reads as gone, so an id can't be used to tell.
    alias = VendorAlias.objects.filter(pk=alias_id, user=request.auth).first()
    if alias is not None and alias.vendor_id != vendor.pk:
        raise HttpError(404, 'Not Found')
    if alias is not None:
        with mapped_errors():
            services.remove_alias(vendor, alias_id)
    return 204, None
