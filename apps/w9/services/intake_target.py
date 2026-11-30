"""W-9 Tracker as a place other products can move a document to (`apps.core.document_targets`,
issue #360, phase 5f): a W-9 that landed in Receipts -- often failed there as "not a receipt" --
becomes a W-9 here in one step, with no upload of the file by the user.

`TARGET` is what `W9Config.ready()` registers. The hooks are the ones the registry documents:

- `accepts`: a type W-9 Tracker takes (`W9Settings.allowed_types`) and a size within
  `max_file_bytes`.
- `available`: storage is set up and the account is not frozen (neither creates anything).
- `quote`: the reading price (`price_per_file`) when W-9s are read automatically, else 0.
- `receive`: stores the bytes as a new `W9Form` with `source='receipts'`, and returns the URL of
  its page.

`receive` is what `services.inbound` does for one emailed file, for bytes that are already in hand:
the object is written first, then one short transaction takes a slot of
the account's **shared daily cap** (the web upload's: the same budget, no sub-cap -- the user is
moving their own file), creates the row and counts the bytes, and queues the reading on commit
(charged by `processing.claim` exactly as an upload's is). If that transaction fails the object is
deleted again. **`receive` must be called outside any transaction** (`RuntimeError` otherwise,
`apps.core.transactions.require_no_transaction`, checked before anything is written): its
transaction is the outermost one, so a commit is final and the object is never left behind by a
rollback of the caller's. The caller does its own bookkeeping around it (Receipts claims the
receipt first and undoes the claim if this raises). The sniffed type must match the one
claimed, the way `uploads.verify_upload` checks an upload, so the caller can't smuggle a type
the page could not show.
"""

import hashlib
import logging
import uuid
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from django.db import transaction
from django.urls import reverse

from apps.core.document_targets import DocumentTarget, DocumentTargetRefused
from apps.core.transactions import require_no_transaction

from ..models import FormSource, Vendor, W9Form, W9Settings, W9Status
from . import ai, sniff
from .accounts import (
    add_stored_bytes,
    get_account,
    intake_slots_remaining,
    is_frozen,
    take_intake_slot,
)
from .errors import AccountFrozenError, DailyLimitExceededError, StorageNotConfiguredError
from .processing import enqueue_processing
from .storage import file_key, get_storage, is_configured
from .uploads import clean_filename, declared_content_type

logger = logging.getLogger(__name__)

#: The registry key: this app's label.
LABEL = 'w9'


def accepts(content_type: str, size: int) -> bool:
    """Whether a file of this type and size is one W-9 Tracker takes."""
    config = W9Settings.load()
    return 1 <= size <= config.max_file_bytes and config.is_type_allowed(
        (content_type or '').split(';')[0]
    )


def available(user: Any) -> bool:
    """Whether W-9 Tracker can take a document from `user` right now: its storage is set up and the
    account's storage is not frozen. (Makes no account: `is_frozen` only looks.)"""
    return is_configured() and not is_frozen(user)


def quote(user: Any) -> int:
    """The credits receiving a document costs: reading it, when W-9s are read automatically."""
    config = W9Settings.load()
    return config.price_per_file if ai.reading_enabled(config) else 0


def _usable_vendor(user: Any, vendor_id: Any) -> Vendor | None:
    """The vendor to file under: only one of the user's own (anything else is simply not preset)."""
    if vendor_id is None:
        return None
    return Vendor.objects.filter(pk=vendor_id, user=user).first()


def _delete_object(key: str) -> None:
    try:
        get_storage().delete_object(key)
    except ClientError, BotoCoreError:
        logger.exception('Could not delete the object %s of a W-9 that was not received', key)


def receive(
    user: Any,
    *,
    data: bytes,
    filename: str,
    content_type: str,
    vendor_id: Any = None,
    source_label: str = '',
) -> str:
    """Store `data` as a new W-9 of `user` and return the URL of its page.

    `source_label` is where it came from, for the log (the W-9's own `source` says `receipts`).

    Must be called outside any transaction.

    Raises:
        RuntimeError: called inside a database transaction (nothing was written).
        DocumentTargetRefused: nothing was stored -- storage is not set up, the account is frozen,
            the daily cap is used up, the file is empty, too large, of a type W-9 Tracker does not
            take or whose contents are not the type claimed.
    """
    require_no_transaction('receive')
    if not is_configured():
        raise DocumentTargetRefused(StorageNotConfiguredError.MESSAGE)
    config = W9Settings.load()
    if get_account(user).is_frozen:
        raise DocumentTargetRefused(AccountFrozenError().message)
    if intake_slots_remaining(user, config.max_files_per_user_per_day) < 1:
        raise DocumentTargetRefused(
            f'You can add up to {config.max_files_per_user_per_day} W-9s per day.'
        )

    size = len(data)
    if size < 1:
        raise DocumentTargetRefused('The file is empty.')
    if size > config.max_file_bytes:
        raise DocumentTargetRefused(
            f'The file is too large (the limit is {config.max_file_bytes} bytes).'
        )
    filename = clean_filename(filename)
    declared = declared_content_type(filename, content_type)
    if not config.is_type_allowed(declared):
        raise DocumentTargetRefused(
            f'This file type is not supported. Use {config.allowed_types_text()}.'
        )
    sniffed = sniff.sniff_content_type(data)
    if sniffed is None or not config.is_type_allowed(sniffed):
        raise DocumentTargetRefused(
            f'This file is not a supported type. Use {config.allowed_types_text()}.'
        )
    if sniffed != declared:
        raise DocumentTargetRefused("The file's contents do not match its type.")

    vendor = _usable_vendor(user, vendor_id)
    reading = ai.reading_enabled(config)
    form_id = uuid.uuid4()
    key = file_key(user.pk, form_id)
    storage = get_storage()
    storage.put_object(key, data, content_type=sniffed)
    try:
        with transaction.atomic():
            try:
                take_intake_slot(user, config.max_files_per_user_per_day)
            except DailyLimitExceededError as exc:  # another upload took the last slot meanwhile
                raise DocumentTargetRefused(exc.messages[0]) from None
            form = W9Form.objects.create(
                id=form_id,
                user=user,
                vendor=vendor,
                source=FormSource.RECEIPTS,
                original_filename=filename,
                content_type=sniffed,
                file_key=key,
                size_bytes=size,
                sha256=hashlib.sha256(data).hexdigest(),
                uploaded=True,
                # What `uploads.mark_uploaded` sets: this attempt is the one `processing.claim`
                # charges for.
                attempt_id=uuid.uuid4(),
                status=W9Status.RECEIVED if reading else W9Status.NEEDS_REVIEW,
            )
            add_stored_bytes(user.pk, size)
            if reading:
                enqueue_processing(form.pk)
    except BaseException:
        _delete_object(key)
        raise
    logger.info('Received W-9 %s from %s', form.pk, source_label or 'another app')
    return reverse('w9:detail', args=[form.pk])


TARGET = DocumentTarget(
    label=LABEL,
    name='W-9 Tracker',
    icon='fas fa-file-signature',
    accepts=accepts,
    available=available,
    quote=quote,
    receive=receive,
    hint="If it's a W-9, move it to W-9 Tracker.",
)
