"""Schemas for the W-9 endpoints (`/api/w9/forms`, `/api/w9/uploads`).

Every class name starts with `W9`: the OpenAPI document keys a component by class name alone, so a
name another app also uses (`FileUrlSchema`, `UploadTicketSchema` ...) would silently replace it.
"""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from ninja import Schema
from pydantic import ConfigDict


class W9VendorRefSchema(Schema):
    """The vendor a W-9 is filed under (`vetted`: the user confirmed it)."""

    id: int
    name: str
    vetted: bool


class W9ReadingSchema(Schema):
    """What reading the W-9 automatically cost: `credits_charged` is what the current reading
    cost (0 when it was free or nothing was read), `refunded` says that charge was returned (the
    reading failed without an answer), `never_read` that no reading was ever paid for (reading
    off, or an emailed W-9 from a sender you have not listed: `POST /forms/{id}/reprocess` reads
    it)."""

    credits_charged: int
    refunded: bool
    never_read: bool


class W9FormSchema(Schema):
    """One W-9, as every read and write endpoint returns it.

    **Only the last 4 digits of the taxpayer ID exist here** (`tin_last4`, with `tin_type`):
    nothing else is stored, and nothing else is ever returned. It never exposes the storage key,
    a checksum, the attempt id or anything the AI replied.

    `status`: `received`, `processing` and `waiting_for_credits` mean it is being (or waiting to be)
    read, and its fields can't be edited yet; `ready` has a vendor and a legal name (the kind that
    can be sent to accounting); `needs_review` is waiting for you to fill it in; `failed` could not
    be read (`failure_reason` says why). `missing_fields` lists what a W-9 still needs before it
    is `ready` (`vendor`, `legal_name`). `user_edited_fields` are the fields you typed, which a
    later reading never overwrites.

    `source`: `upload` (the website), `api`, `email` or `request` (a vendor sent it through a
    request link). A W-9 moved here from Receipts reports `upload`: it was added through the
    website, and the `receipts` source the website shows ("Moved from Receipts") is reported as
    `upload` until the next major version of the API. For one that came by email, `email_from` is the From address as written there
    and `email_from_authenticated` whether SES vouched for it: **an unproven address is just text**.
    `sent_at` is when accounting got it (sent through a link, or marked as sent). `deleted_at` is
    set for a W-9 in the Trash.
    """

    id: UUID
    status: Literal[
        'received', 'processing', 'waiting_for_credits', 'ready', 'needs_review', 'failed'
    ]
    failure_reason: str
    source: Literal['upload', 'api', 'email', 'request']
    original_filename: str
    content_type: str
    size_bytes: int
    vendor: W9VendorRefSchema | None
    legal_name: str
    business_name: str
    tax_classification: str
    llc_tax_class: str
    other_classification: str
    exempt_payee_code: str
    fatca_code: str
    address: str
    tin_type: str
    tin_last4: str
    signed_on: date | None
    form_revision: str
    notes: str
    user_edited_fields: list[str]
    missing_fields: list[str]
    email_from: str
    email_from_authenticated: bool
    sent_at: datetime | None
    sent_note: str
    reading: W9ReadingSchema
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class W9FormListSchema(Schema):
    count: int
    limit: int
    offset: int
    results: list[W9FormSchema]


class W9FormUpdateSchema(Schema):
    """Body for `PATCH /forms/{id}`; only the fields present are applied, and an explicit `null`
    clears a field.

    **The vendor** is `vendor` (a name: an existing vendor of yours with that name, or an
    equivalent spelling, gets the W-9; a name no vendor has makes a new one) or `vendor_id`, not
    both (400). Either confirms the vendor (it becomes vetted), and the legal and business names
    become names the vendor is known by. `null` for either takes the vendor off.

    `tin_type` is `ssn` or `ein`; `tin_last4` is exactly four digits (`4417`, or a mask such as
    `••4417`): **a longer number is refused with a 400 and never kept**, and so is any free-text
    field holding something shaped like a whole taxpayer ID. `tax_classification` is one of
    `individual`, `c_corp`, `s_corp`, `partnership`, `trust`, `llc`, `other`; `llc_tax_class` is
    `c`, `s` or `p` (with `llc`); `signed_on` is `YYYY-MM-DD`. A key that is not one of these
    fields is a 422.
    """

    model_config = ConfigDict(extra='forbid')

    vendor: str | None = None
    vendor_id: int | None = None
    legal_name: str | None = None
    business_name: str | None = None
    tax_classification: str | None = None
    llc_tax_class: str | None = None
    other_classification: str | None = None
    exempt_payee_code: str | None = None
    fatca_code: str | None = None
    address: str | None = None
    tin_type: str | None = None
    tin_last4: str | None = None
    signed_on: date | None = None
    form_revision: str | None = None
    notes: str | None = None


class W9SentSchema(Schema):
    """Body for `POST /forms/{id}/sent`: an optional note (at most 255 characters, e.g. `Sent by
    post`); send `{}` for none."""

    model_config = ConfigDict(extra='forbid')

    note: str = ''


class W9CostConflictSchema(Schema):
    """The body of the 409 of `POST /forms/{id}/reprocess` when `expected_cost` is no longer what
    reading costs: `cost` is the real price in credits (send it as `expected_cost` to confirm), and
    nothing was charged. A 409 for another reason (the W-9 is being read, or changed in another
    tab) has only `detail`."""

    detail: str
    cost: int | None = None


class W9FileUrlSchema(Schema):
    """A short-lived presigned URL for the W-9's file: `GET` it (no `Authorization` header)
    within `expires_in` seconds; it downloads as `filename`. Never cache it; ask again.

    `filename` and `content_type` describe what the URL serves: the original, or, for an `inline`
    URL of a HEIC, the JPEG made from it (`<name>.jpg`, `image/jpeg`). Anything shaped like a whole
    taxpayer ID in the file's name is masked to `••` and its last 4 digits."""

    url: str
    filename: str
    content_type: str
    disposition: Literal['attachment', 'inline']
    expires_in: int


class W9UploadStartSchema(Schema):
    """Body for `POST /uploads`. `checksum_sha256` is the base64 of the file's SHA-256 digest; it
    is bound into the presigned URL's signature, so storage refuses a body that differs.
    `vendor_id` files the new W-9 under one of your vendors from the start (nothing confirms the
    vendor until the W-9 is saved)."""

    model_config = ConfigDict(extra='forbid')

    filename: str
    size: int
    content_type: str = ''
    checksum_sha256: str
    vendor_id: int | None = None


class W9UploadTicketSchema(Schema):
    """What a client needs to upload one file: `PUT` the bytes to `url` with exactly these
    `headers` (and a `Content-Length` of the declared size) within `expires_in` seconds, then call
    `POST /uploads/{form_id}/complete`."""

    form_id: UUID
    url: str
    headers: dict[str, str]
    expires_in: int
