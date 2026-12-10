"""Schemas for `GET` and `PATCH /api/notes/settings`."""

from ninja import Schema
from pydantic import ConfigDict, Field


class NoteSettingsSchema(Schema):
    """What notes cost and how many are free, for the caller.

    `free_notes_used` of `free_notes` free slots are taken (a note in the Trash frees its slot).
    `next_note_cost` is what the next note, duplicate or shared copy would cost right now: 0 while a
    free slot is open, else `creation_price`; send it as `expected_cost`. A paid note is renewed
    every `renewal_days` days for `renewal_price` credits; one that cannot be paid for is locked.
    Notes stay in the Trash for `trash_days` days.

    Images: `images_available` is whether the site has image storage at all, `storage_paused`
    whether yours is paused because the balance couldn't pay for it. An image may be at most
    `max_image_bytes` (before shrinking) of one of `allowed_image_types`, and a note holds at most
    `max_images_per_note`. `shrink_new_images` is your choice (change it with `PATCH`); the
    original of a shrunk image is kept for `original_retention_days` days (the site's setting; 0
    means it is deleted at once).
    """

    free_notes: int
    free_notes_used: int
    creation_price: int
    renewal_price: int
    renewal_days: int
    next_note_cost: int = Field(description='0 while a free slot is open.')
    trash_days: int
    images_available: bool
    storage_paused: bool
    max_image_bytes: int
    max_images_per_note: int
    allowed_image_types: list[str]
    shrink_new_images: bool
    original_retention_days: int


class NoteSettingsUpdateSchema(Schema):
    """Body for `PATCH /settings`: only `shrink_new_images` can be changed (the rest is the
    site's). Leaving it out changes nothing."""

    model_config = ConfigDict(extra='forbid')

    shrink_new_images: bool | None = None
