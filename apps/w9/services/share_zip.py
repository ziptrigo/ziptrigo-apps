"""The "download all" zip of a share (issue #360, phase 4): built lazily, in the background, like
file transfer's (`apps.file_transfer.services.zip`; read its docstring for the long version).

The first request for it claims the build with one conditional `UPDATE` (`none` or `failed`, or a
`building` older than `BUILD_LEASE`: a worker that died mid-build), a `build_share_zip` task
streams every W-9 still on file into one S3 object at
`w9/users/<owner>/shares/<share id>/all.zip` (under the owner's prefix, so deleting the account
deletes it) with `apps.core.services.zip_stream`, and the public page polls a status partial
until it is ready. **Not billed and not part of `stored_bytes`**: it is derived and deletable.

**The zip must hold exactly the W-9s the page lists.** A W-9 trashed or restored after the zip was
built makes it stale, so trashing and restoring call `invalidate_for_form`, which drops a *ready*
zip (the next request builds a new one). A build that is running meanwhile is checked at its end:
it flips to `ready` first and only then re-reads which W-9s are on file, so a trash that committed
before that read is seen by it, and one that committed after it finds `ready` and drops it; either
way no stale zip survives. A share that was revoked, expired, whose owner can't sign in, or whose
storage is paused meanwhile gets no zip (the object is deleted, the status goes back to `none`).
"""

import logging
import zipfile
from datetime import timedelta
from uuid import UUID

from django.db import transaction
from django.db.models import Q
from django.tasks import task
from django.utils import timezone

from apps.core.services.filenames import split_extension
from apps.core.services.zip_stream import (
    S3MultipartWriter,
    copy_stream,
    dedupe_entry_name,
    safe_entry_name,
)

from ..models import W9Form, W9Share, ZipStatus
from .accounts import is_frozen
from .shares import is_available, live_forms_of
from .storage import get_storage, is_configured, user_prefix

logger = logging.getLogger(__name__)

#: How long a build may sit `building` before another request may take it over.
BUILD_LEASE = timedelta(minutes=30)

#: The zip's name as the browser saves it.
DOWNLOAD_NAME = 'W-9 forms.zip'


def zip_key(share: W9Share) -> str:
    return f'{user_prefix(share.user_id)}shares/{share.pk}/all.zip'


def entry_name(form: W9Form) -> str:
    """The name of a W-9 inside the zip and as a download: `<vendor> - <legal name>.<ext>`, the
    extension of the file it was uploaded as. Never the file's own name (user controlled), never a
    taxpayer ID."""
    _, extension = split_extension(form.original_filename or '')
    vendor = form.vendor.name if form.vendor_id is not None and form.vendor else ''
    parts = [part for part in (vendor, form.legal_name) if part]
    if len(parts) == 2 and parts[0].lower() == parts[1].lower():
        parts = parts[:1]
    base = ' - '.join(parts) or 'W-9'
    return safe_entry_name(f'{base[:150]}{extension}')


def try_claim_build(share: W9Share) -> bool:
    """Flip `zip_status` to `building` for this request only, so that of any number of concurrent
    requests one enqueues a build. Also reclaims a `building` older than `BUILD_LEASE`."""
    now = timezone.now()
    updated = W9Share.objects.filter(
        Q(zip_status__in=[ZipStatus.NONE, ZipStatus.FAILED])
        | Q(zip_status=ZipStatus.BUILDING, zip_build_started_at__lte=now - BUILD_LEASE),
        pk=share.pk,
    ).update(zip_status=ZipStatus.BUILDING, zip_build_started_at=now)
    return updated == 1


def ensure_build_started(share: W9Share) -> None:
    """Called when "download all" is asked for: claim and queue the build unless one is already
    running or done."""
    if try_claim_build(share):
        share_id = str(share.pk)
        transaction.on_commit(lambda: build_share_zip.enqueue(share_id))


def _reset(share_id: UUID, *, expect: str | None = None, key: str = '') -> None:
    queryset = W9Share.objects.filter(pk=share_id)
    if expect is not None:
        queryset = queryset.filter(zip_status=expect)
    if key:
        queryset = queryset.filter(zip_key=key)
    queryset.update(zip_status=ZipStatus.NONE, zip_key='', zip_size_bytes=0)


def discard_zip(share: W9Share) -> None:
    """Delete the zip object of `share` and forget it (revoking, expiry). Best effort: a storage
    error is logged and the job `w9.purge_shares` tries again (it looks for shares that are over
    and still have a zip)."""
    key = zip_key(share)
    try:
        if is_configured():
            get_storage().delete_object(key)
    except Exception:
        logger.exception('Could not delete the zip of share %s', share.pk)
        return
    W9Share.objects.filter(pk=share.pk).exclude(zip_status=ZipStatus.BUILDING).update(
        zip_status=ZipStatus.NONE, zip_key='', zip_size_bytes=0
    )


def invalidate_for_form(form_id: object) -> int:
    """A W-9 was trashed or restored: drop the *ready* zips of the shares that hold it (their
    contents are no longer what the page lists). Returns how many were dropped. A zip being built
    is checked by the build itself."""
    dropped = 0
    for share in W9Share.objects.filter(forms=form_id, zip_status=ZipStatus.READY):
        key = share.zip_key
        updated = W9Share.objects.filter(
            pk=share.pk, zip_status=ZipStatus.READY, zip_key=key
        ).update(zip_status=ZipStatus.NONE, zip_key='', zip_size_bytes=0)
        if not updated:
            continue
        dropped += 1
        try:
            if key and is_configured():
                get_storage().delete_object(key)
        except Exception:
            logger.exception('Could not delete the stale zip of share %s', share.pk)
    return dropped


@task
def build_share_zip(share_id: str) -> None:
    """Build the share's zip and mark it `ready` (or `failed`: asking again re-claims it). Only
    the request that claimed the build does real work: a redelivery, or a run for a share whose
    build already finished or was reset, is a no-op."""
    share = W9Share.objects.select_related('user').filter(pk=share_id).first()
    if share is None or share.zip_status != ZipStatus.BUILDING:
        return
    if not is_available(share) or is_frozen(share.user) or not is_configured():
        _reset(share.pk, expect=ZipStatus.BUILDING)
        return
    forms = list(live_forms_of(share))
    if not forms:
        _reset(share.pk, expect=ZipStatus.BUILDING)
        return

    storage = get_storage()
    key = zip_key(share)
    included = {form.pk for form in forms}
    writer: S3MultipartWriter | None = None
    try:
        writer = S3MultipartWriter(storage, key)
        # The writer has no `tell`/`seekable` on purpose (see its docstring), so `ty` can't match it
        # against `ZipFile`'s typed overloads.
        with zipfile.ZipFile(  # ty: ignore[no-matching-overload]
            writer, mode='w', compression=zipfile.ZIP_STORED, allowZip64=True
        ) as archive:
            used: set[str] = set()
            for form in forms:
                name = dedupe_entry_name(entry_name(form), used)
                info = zipfile.ZipInfo(name, date_time=form.created_at.timetuple()[:6])
                info.compress_type = zipfile.ZIP_STORED
                with archive.open(info, mode='w', force_zip64=True) as dest:
                    copy_stream(storage.get_object_stream(form.file_key), dest)
        writer.finish()
    except Exception:
        logger.exception('Failed to build the zip of share %s', share.pk)
        if writer is not None:
            try:
                writer.abort()
            except Exception:
                logger.exception('Failed to abort the zip upload of share %s', share.pk)
        W9Share.objects.filter(pk=share.pk, zip_status=ZipStatus.BUILDING).update(
            zip_status=ZipStatus.FAILED
        )
        return

    updated = W9Share.objects.filter(pk=share.pk, zip_status=ZipStatus.BUILDING).update(
        zip_status=ZipStatus.READY, zip_key=key, zip_size_bytes=writer.size
    )
    # After the flip (see the module docstring): what is on file *now* must be what went in.
    fresh = W9Share.objects.select_related('user').get(pk=share.pk)
    now_on_file = {form.pk for form in live_forms_of(fresh)}
    if updated == 0 or not is_available(fresh) or now_on_file != included:
        storage.delete_object(key)
        _reset(share.pk, expect=ZipStatus.READY, key=key)
