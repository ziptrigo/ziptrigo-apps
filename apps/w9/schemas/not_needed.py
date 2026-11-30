"""Schemas for the "W-9 not needed" endpoints (`/api/w9/not-needed`)."""

from datetime import datetime

from ninja import Schema
from pydantic import ConfigDict


class W9NotNeededSchema(Schema):
    """Whether a vendor is marked "W-9 not needed": it then never appears in the "Missing W-9"
    list (`GET /missing`) and its W-9 cell on the website says "Not needed" while it has no W-9 on
    file. Not per tax year: the mark stays until it is removed."""

    vendor_id: int
    vendor_name: str
    not_needed: bool


class W9NotNeededItemSchema(Schema):
    """A vendor marked "W-9 not needed", and when."""

    vendor_id: int
    vendor_name: str
    marked_at: datetime


class W9NotNeededListSchema(Schema):
    count: int
    limit: int
    offset: int
    results: list[W9NotNeededItemSchema]


class W9NotNeededSetSchema(Schema):
    """Body for `PUT /not-needed`: `not_needed` true marks the vendor, false removes the mark."""

    model_config = ConfigDict(extra='forbid')

    vendor_id: int
    not_needed: bool
