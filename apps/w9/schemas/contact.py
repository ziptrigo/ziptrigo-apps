"""Schemas for the accounting contact endpoints (`/api/w9/contacts`)."""

from uuid import UUID

from ninja import Schema
from pydantic import ConfigDict, Field

from ..limits import MAX_CONTACTS_PER_USER


class W9ContactSchema(Schema):
    """Someone in accounting you send W-9s to. `email` has its domain lower-cased and is unique
    among your contacts ignoring case."""

    id: UUID
    name: str
    email: str
    position: int


class W9ContactCreateSchema(Schema):
    model_config = ConfigDict(extra='forbid')

    name: str
    email: str


class W9ContactUpdateSchema(Schema):
    """Body for `PATCH /contacts/{id}`; only the fields present are applied (a `null` leaves a
    field as it is)."""

    model_config = ConfigDict(extra='forbid')

    name: str | None = None
    email: str | None = None


class W9ContactOrderSchema(Schema):
    """Body for `POST /contacts/reorder`: the contacts named take, in the order given, the places
    the named ones already hold; ids that are not yours are ignored."""

    model_config = ConfigDict(extra='forbid')

    ids: list[UUID] = Field(max_length=MAX_CONTACTS_PER_USER)
