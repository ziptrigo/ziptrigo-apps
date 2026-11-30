"""Schemas for the shared vendor endpoints (`/api/vendors/`). Every class is prefixed `Vendors`:
the OpenAPI document keys a component by class name alone, and `Vendor...` names are Receipts'
(`/api/receipts/vendors`, which this API supersedes)."""

from datetime import date, datetime
from typing import Literal

from ninja import Schema
from pydantic import ConfigDict, Field

from ..models import VendorAliasSource

#: The most vendors one `POST /merge` takes besides `keep` (more is a 422). A merge is one
#: transaction locking every vendor in it, so a client can't make it arbitrarily large.
MAX_MERGE_IDS = 100

#: The values of `VendorAlias.source`, generated from the model's choices so a new source can't
#: drift from the spec (`test_api_wiring.py` checks every choice is in it).
AliasSource = Literal[tuple(choice.value for choice in VendorAliasSource)]  # ty: ignore[invalid-type-form]


class VendorsAliasSchema(Schema):
    """A name a vendor is known by besides its own: `source` says where it came from (`extracted`:
    read by the AI on a receipt, `user`: a name or a rename you set, `merge`: the name of a vendor
    merged into this one, `w9`: read on a W-9). `id` is what `DELETE /{vendor_id}/aliases/{id}`
    takes."""

    id: int
    name: str
    source: AliasSource


class VendorsUsageSchema(Schema):
    """What one app has filed under a vendor. `app` is the app's label (`receipts`, `w9`), `noun`
    what its rows are called (plural: `receipts`, `W-9 records`) and `count` how many: the number
    the app shows its users, which can be lower than what blocks deleting the vendor. Each app
    counts in its own way: Receipts' number includes the receipts in its Trash and leaves out an
    unfinished upload; W-9 Tracker's leaves out W-9s in its Trash. What blocks a delete counts
    every row, whatever its state (see `deletable` on `GET /{id}`)."""

    app: str
    noun: str
    count: int


class VendorsVendorSchema(Schema):
    """One of the caller's vendors, as every vendor endpoint returns it. The same vendor list is
    shared by every app that files things under a vendor.

    `vetted` says you confirmed it (`vetted_at` is when); an unvetted vendor is only what an app
    read. `aliases` are the other names it is known by, oldest first: anything read under one of
    them is filed under this vendor. `usage` lists each app that uses the vendor (an app that
    doesn't is left out) and `usage_text` says the same in a sentence (`3 receipts and 1 W-9
    record`, empty for an unused vendor). A vendor can only be deleted while no app uses it.
    """

    id: int
    name: str
    vetted: bool
    vetted_at: datetime | None
    aliases: list[VendorsAliasSchema]
    usage: list[VendorsUsageSchema]
    usage_text: str
    created_at: datetime


class VendorsVendorDetailSchema(VendorsVendorSchema):
    """One vendor, as `GET /{id}`, `PATCH /{id}` and `POST /merge` return it: the list's shape plus
    `deletable`.

    `deletable` says whether `DELETE /{id}` would be allowed right now: no app has any row under the
    vendor, **whatever its state** (a receipt or W-9 in the Trash, an unfinished upload, a 1099
    decision, an open W-9 request all count, which `usage` may leave out). It is `false` when an
    app's check could not be made (it fails closed). Only the detail has it: the list would need a
    check per vendor.
    """

    deletable: bool


class VendorsListSchema(Schema):
    count: int
    limit: int
    offset: int
    results: list[VendorsVendorSchema]


class VendorsUpdateSchema(Schema):
    """Body for `PATCH /{id}`; only the fields present are applied.

    `name` renames the vendor: everything filed under it shows the new name, and the old name
    stays one it is known by. Renaming is a confirmation, so the vendor ends up vetted unless the
    same request says `"vetted": false`. `vetted` alone vets (or un-vets) the vendor.

    An explicit `null` means **unchanged**, like leaving the field out. A key that is not one of
    these fields is refused with a 422 rather than ignored.
    """

    model_config = ConfigDict(extra='forbid')

    name: str | None = None
    vetted: bool | None = None


class VendorsAliasCreateSchema(Schema):
    """Body for `POST /{id}/aliases`: a name the vendor is also known by. Anything read under it
    (a receipt's vendor, a W-9's business name) is filed under this vendor from then on; what is
    already filed doesn't move. Case, punctuation and endings like `LLC` or `Inc.` don't count: a
    name the vendor already has under that key is already there."""

    model_config = ConfigDict(extra='forbid')

    name: str


class VendorsMergeSchema(Schema):
    """Body for `POST /merge`: the vendor to keep and the vendors to merge into it (at most
    `MAX_MERGE_IDS`, 100; a longer list is a 422)."""

    model_config = ConfigDict(extra='forbid')

    keep: int
    merge: list[int] = Field(max_length=MAX_MERGE_IDS)


class VendorsConflictSchema(Schema):
    """The 409 body of a rename that another vendor's name (or an equivalent one: same key, so
    `Acme LLC` clashes with `ACME`) already takes: say which, so the client can offer to merge."""

    detail: str
    conflicting_vendor_id: int
    conflicting_vendor_name: str


class VendorsRefSchema(Schema):
    """A vendor in brief: what a suggestion list or a lookup shows."""

    id: int
    name: str
    vetted: bool


class VendorsLookupSchema(Schema):
    """What `GET /lookup` found. `match` says how: `exact` (a vendor called that, ignoring case),
    `alias` (same name once case, punctuation and endings like `LLC` are ignored, or a name it is
    known by), `near` (a close spelling of a vetted vendor's name) or `none` (`vendor` is `null`)."""

    vendor: VendorsRefSchema | None
    match: Literal['exact', 'alias', 'near', 'none']


class VendorsCurrencyTotalSchema(Schema):
    """One currency's total: `amount` is a string with two decimals; `currency` is `""` for items
    with no currency. Currencies are never added together."""

    currency: str
    amount: str


class VendorsActivitySchema(Schema):
    """What the apps did with a vendor in a calendar year, added up over the apps that report it
    (Receipts: its processed receipts, by receipt date). `count` is the number of such items,
    `totals` their amounts per currency (never added together; an item with no currency is the
    last entry, with `currency` `""`) and `last_date` the latest date. All zeros and an empty
    `totals` for a vendor with no activity."""

    vendor_id: int
    year: int
    count: int
    totals: list[VendorsCurrencyTotalSchema]
    last_date: date | None
