"""Schemas for the endpoints that ask a vendor for a W-9 (`/api/w9/requests`)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from ninja import Schema
from pydantic import ConfigDict


class W9RequestVendorSchema(Schema):
    id: int
    name: str


class W9RequestCreateSchema(Schema):
    """Body for `POST /requests`: ask a vendor for a W-9. A request is a link the vendor opens to
    upload their W-9 straight into your W-9 Tracker, with no account.

    The vendor is `vendor_id` (one of yours) or `vendor` (a name: the one it matches exactly, else
    a new vendor, which is vetted because you asked), not both. A name that is only *near* one of
    your vendors is a 409 until you send `vendor_id`, or `confirm_new: true` to say it is a new
    vendor. With an `email` the link is emailed to the vendor (the message with it); without,
    copy `url` and send it yourself.
    """

    model_config = ConfigDict(extra='forbid')

    vendor: str | None = None
    vendor_id: int | None = None
    email: str = ''
    message: str = ''
    confirm_new: bool = False


class W9RequestUpdateSchema(Schema):
    """Body for `PATCH /requests/{id}`: change the address and/or the message of an open request
    (nothing is emailed: `POST /requests/{id}/resend` does that). Only the fields present are
    applied; `null` clears one."""

    model_config = ConfigDict(extra='forbid')

    email: str | None = None
    message: str | None = None


class W9RequestSchema(Schema):
    """A W-9 asked of a vendor. `state` is `open`, `fulfilled` (the vendor uploaded: `form_id` is
    the W-9), `expired` or `revoked`. `url` is the link the vendor opens (`BASE_URL` +
    `/w9r/<code>`). `vendor` is null once an ended request's vendor was deleted; `vendor_name` is
    what you called it."""

    id: UUID
    state: Literal['open', 'fulfilled', 'expired', 'revoked']
    vendor: W9RequestVendorSchema | None
    vendor_name: str
    email: str
    message: str
    url: str
    expires_at: datetime
    revoked_at: datetime | None
    fulfilled_at: datetime | None
    form_id: UUID | None
    last_sent_at: datetime | None
    created_at: datetime


class W9RequestListSchema(Schema):
    count: int
    limit: int
    offset: int
    results: list[W9RequestSchema]


class W9RequestConflictSchema(Schema):
    """The body of the 409s of `POST /requests`: another request is still open for that vendor
    (`existing_request_id`), or the name only looks like one of your vendors
    (`similar_vendor_id`, `similar_vendor_name`: send `vendor_id`, or `confirm_new`)."""

    detail: str
    existing_request_id: UUID | None = None
    similar_vendor_id: int | None = None
    similar_vendor_name: str | None = None
