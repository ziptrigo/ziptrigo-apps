"""Schemas for the endpoints that send W-9s to accounting (`/api/w9/shares`)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from ninja import Schema
from pydantic import ConfigDict, Field

from ..limits import MAX_FORMS_PER_SHARE, MAX_RECIPIENTS_PER_SHARE


class W9ShareCreateSchema(Schema):
    """Body for `POST /shares`: send these W-9s to people in accounting.

    `form_ids` are your W-9s (at most 200: finished, out of the Trash and `ready`, i.e. with a
    vendor and a legal name); `contact_ids` are your accounting contacts and `emails` more
    addresses; between them 1 to 20 different people. They are emailed **a link, never the files**:
    the page behind it emails each reader a code before it lists anything. The W-9s are marked as
    sent. `message` (at most 2,000 characters, no taxpayer ID) is repeated on every resend.
    """

    model_config = ConfigDict(extra='forbid')

    form_ids: list[str] = Field(max_length=MAX_FORMS_PER_SHARE + 1)
    contact_ids: list[str] = Field(default_factory=list, max_length=MAX_RECIPIENTS_PER_SHARE + 1)
    emails: list[str] = Field(default_factory=list, max_length=MAX_RECIPIENTS_PER_SHARE + 1)
    message: str = ''


class W9ShareRecipientSchema(Schema):
    """One person a share was emailed to. `last_sent_at` is the last send or resend."""

    id: UUID
    email: str
    last_sent_at: datetime | None


class W9ShareFormSchema(Schema):
    """A W-9 of a share (one trashed or deleted since is no longer listed). `label` is `Vendor
    (Legal name)`, never a taxpayer ID."""

    id: UUID
    label: str
    vendor_id: int | None


class W9ShareDownloadSchema(Schema):
    """One download through the link: `label` is what was called then, `email` the verified
    address that asked. The visitor's IP address is never returned."""

    id: UUID
    email: str
    label: str
    is_zip: bool
    created_at: datetime


class W9ShareSchema(Schema):
    """A share of W-9s with accounting, as the list returns it. `url` is the link that was emailed
    (`BASE_URL` + `/w9s/<code>`); `state` is `active`, `expired` or `revoked`. `recipients` are the
    addresses it was emailed to."""

    id: UUID
    url: str
    state: Literal['active', 'expired', 'revoked']
    message: str
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime
    recipients: list[str]
    recipient_count: int
    form_count: int
    download_count: int


class W9ShareListSchema(Schema):
    count: int
    limit: int
    offset: int
    results: list[W9ShareSchema]


class W9ShareDetailSchema(Schema):
    """One share with its people, its W-9s and the download log (the latest 100)."""

    id: UUID
    url: str
    state: Literal['active', 'expired', 'revoked']
    message: str
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime
    recipients: list[W9ShareRecipientSchema]
    forms: list[W9ShareFormSchema]
    downloads: list[W9ShareDownloadSchema]
