"""Schemas of shrinking stored files (issue #391): what came of a page's shrink, the account's
settings and the bulk shrink (`/api/receipts/shrink`)."""

from datetime import datetime
from typing import Literal

from ninja import Schema
from pydantic import ConfigDict


class ReceiptPageShrinkSchema(Schema):
    """What shrinking a page's file came to; `null` on a page never shrunk.

    `state`: `pending` (queued: it is done in a moment on the server), `shrunk` (the stored file is
    the smaller one), `kept` (it would have come out no smaller, so it was kept as it is), `failed`
    (it could not be shrunk; it can be tried again) or `undone` (the original was put back).
    `kind` (with `shrunk`): `bw` (black and white), `gray`, `color`, `pdf_reencoded` (scanned pages
    re-encoded) or `pdf_lossless` (a PDF rewritten without loss); `kept` for a `kept` page, empty
    for `pending` and `failed`. `from_bytes` / `to_bytes` are the sizes before and after, and `at`
    when that happened (for `pending`, when it was asked for). An `undone` page keeps the `kind`,
    sizes and `at` of the shrink that was undone. While the original is still kept, `original_kept_until` says until when
    and `original_size_bytes` its size: download it with `GET /receipts/{id}/file?page=N&original=
    true`, or put it back with `POST /receipts/{id}/pages/{N}/shrink/undo`. Both are `null` once it
    is gone."""

    state: Literal['pending', 'shrunk', 'kept', 'failed', 'undone']
    kind: str
    from_bytes: int | None
    to_bytes: int | None
    at: datetime | None
    original_kept_until: datetime | None
    original_size_bytes: int | None


class ReceiptShrinkSchema(Schema):
    """The account's shrink settings and where its files stand.

    `shrink_new_files`: a new photo or PDF is shrunk once it has been read.
    `original_retention_days` (0 to 365, read-only): how long the original of a shrunk file is kept
    (and billed as storage) so it can be put back; 0 deletes it at once, with no undo. It is the
    site's setting (the Core settings page), the same for every account and every app, changed
    only by staff. `unshrunk_count`: the files `POST /shrink/all`
    would shrink (never shrunk; not in the Trash, being read, an email body or a file that could
    not be read); `pending_count`: the files waiting to be shrunk."""

    shrink_new_files: bool
    original_retention_days: int
    unshrunk_count: int
    pending_count: int


class ReceiptShrinkUpdateSchema(Schema):
    """Body for `PATCH /shrink`; an explicit `null` means unchanged. How long originals are kept
    is the site's setting and can't be changed here (an unknown key is a 422)."""

    model_config = ConfigDict(extra='forbid')

    shrink_new_files: bool | None = None


class ReceiptShrinkAllSchema(Schema):
    """Answer of `POST /shrink/all`: how many files were queued (0 when nothing was left)."""

    count: int
