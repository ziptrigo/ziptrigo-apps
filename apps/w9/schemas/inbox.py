"""Schemas for the inbox and settings endpoints (`/api/w9/inbox`, `/api/w9/settings`)."""

from datetime import datetime
from uuid import UUID

from ninja import Schema
from pydantic import ConfigDict


class W9InboundEmailSchema(Schema):
    """An email the inbox address received (the latest 20). `status` is `accepted` (it made `form_ids`
    W-9s), or why it didn't (`rejected_sender`, `rejected_spam`, `rejected_virus`, `rejected_cap`,
    `rejected_too_large`, `no_attachment`); `outcome` says the same in words for a rejection, and
    `note` adds detail. `subject` and `note` are the sender's words with anything shaped like a
    whole taxpayer ID masked to `••` and its last 4 digits. `sender_authenticated` is whether SES vouched for the From address:
    **an unproven address is just text**."""

    id: UUID
    from_address: str
    sender_authenticated: bool
    subject: str
    received_at: datetime | None
    status: str
    outcome: str
    note: str
    form_ids: list[UUID]


class W9InboxSchema(Schema):
    """The address W-9s can be emailed to (`w9+<code>@...`), who may send to it (an empty
    `sender_allowlist` accepts anyone) and the latest emails it got."""

    address: str
    sender_allowlist: list[str]
    recent_emails: list[W9InboundEmailSchema]


class W9InboxUpdateSchema(Schema):
    """Body for `PATCH /inbox`: `sender_allowlist` is a list of addresses and `*@domain`
    wildcards (an empty list accepts anyone). An explicit `null` means unchanged, as leaving the
    field out does. A key that is not this field is a 422."""

    model_config = ConfigDict(extra='forbid')

    sender_allowlist: list[str] | None = None


class W9SettingsSchema(Schema):
    """What W-9 Tracker costs and allows, and where your account stands. Read-only.

    `reading_enabled` says W-9s are read automatically (the AI is configured and switched on);
    `price_per_file` is what a reading costs (0 is free, and nothing is charged while reading is
    off). `storage_configured` is false on a site whose W-9 storage is not set up: uploads,
    downloads and exports are then refused with a 503. `frozen` says your storage is paused (402)
    until you top up. `tax_year` is the current tax year by your time zone's calendar."""

    reading_enabled: bool
    price_per_file: int
    export_price_per_file: int
    export_retention_days: int
    export_part_bytes: int
    share_days: int
    request_days: int
    trash_days: int
    max_file_bytes: int
    allowed_types: list[str]
    max_files_per_user_per_day: int
    max_forms_per_share: int
    max_recipients_per_share: int
    max_contacts: int
    max_open_requests: int
    storage_configured: bool
    frozen: bool
    stored_bytes: int
    form_count: int
    trashed_count: int
    credits_balance: int
    tax_year: int
