"""Schemas for the 1099 decision and "Missing W-9" endpoints."""

from datetime import date, datetime
from typing import Literal

from ninja import Schema
from pydantic import ConfigDict


class W9DecisionSchema(Schema):
    """Accounting's decision about one vendor for one tax year: `needed` (a 1099 is needed),
    `not_needed` or `undecided`. A year with no row is "not decided"; a row is kept only while
    it says something (a decision or a note)."""

    vendor_id: int
    vendor_name: str
    tax_year: int
    decision: Literal['undecided', 'needed', 'not_needed']
    note: str
    decided_at: datetime | None


class W9DecisionListSchema(Schema):
    count: int
    limit: int
    offset: int
    results: list[W9DecisionSchema]


class W9DecisionSetSchema(Schema):
    """Body for `PUT /decisions`. `tax_year` is this year or one of the four before it (by your
    time zone's calendar); `decision` is `needed`, `not_needed` or `undecided` (which removes the
    row unless a `note` is sent)."""

    model_config = ConfigDict(extra='forbid')

    vendor_id: int
    tax_year: int
    decision: str
    note: str = ''


class W9CurrencyTotalSchema(Schema):
    """What was spent with a vendor in one currency (`currency` is empty for receipts with none).
    Currencies are never added together; `total` is a string with two decimals."""

    currency: str
    total: str


class W9MissingVendorSchema(Schema):
    """A vendor with receipts (or other activity) in the year and no W-9 on file. `open_request_id`
    is the vendor's open request for a W-9 (`GET /requests/{id}`), if there is one."""

    vendor_id: int
    vendor_name: str
    vetted: bool
    receipt_count: int
    totals: list[W9CurrencyTotalSchema]
    last_date: date | None
    open_request_id: str | None


class W9MissingSchema(Schema):
    year: int
    vetted_only: bool
    count: int
    results: list[W9MissingVendorSchema]
