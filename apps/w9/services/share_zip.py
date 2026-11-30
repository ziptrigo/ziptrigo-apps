"""The "download all" zip of a share (issue #360, phase 4): built lazily, in the background, like
file transfer's (`apps.file_transfer.services.zip`; read its docstring for the long version).

The first request for it claims the build with one conditional `UPDATE` (`none` or `failed`, or a
`building` older than `BUILD_LEASE`: a worker that died mid-build) and **picks the build's own
object key** (`w9/users/<owner>/shares/<share id>/<random>.zip`, under the owner's prefix, so
deleting the account deletes it), stored in `zip_key`: a build reclaimed after its lease and the
build it replaced therefore never write, or delete, the same object, and a URL issued for one
build never serves another's. A `build_share_zip` task streams every W-9 still on file into that
object with `apps.core.services.zip_stream`, and the public page polls a status partial until it
is ready. **Not billed and not part of `stored_bytes`**: it is derived and deletable.

**The zip must hold exactly the W-9s the page lists, so staleness is a value, not a status.**
`W9Share.zip_generation` goes up on every change to what the zip must hold -- a W-9 trashed,
restored or deleted (`invalidate_rows`, in the same transaction as the change itself) and a
revoke (`discard_zip`) -- *whatever `zip_status` is*, a `building` one included. A build reads the
generation **before** it reads which W-9s are on file, and flips to `ready` only with an
`UPDATE ... WHERE zip_generation = <the one it read> AND zip_key = <its key>`: a trash that
committed meanwhile makes the flip match nothing, the build deletes what it wrote and puts the
status back to `none` (the next request builds a new zip). So no request can be handed a zip that
still holds a W-9 trashed before it was served (a trash and its bump are one commit; a flip before
that commit is a zip that was right until then). A *ready* zip is dropped by the same
transaction. A share that was revoked, expired, whose owner can't sign in (or has an unconfirmed
email) or whose storage is paused meanwhile gets no zip either.
"""

import logging
import uuid
import zipfile
from datetime import timedelta
from uuid import UUID

from django.db import transaction
from django.db.models import F, Q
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


def zip_prefix(share: W9Share) -> str:
    """Everything of one share's zips: `w9/users/<owner>/shares/<share id>/`."""
    return f'{user_prefix(share.user_id)}shares/{share.pk}/'


def new_zip_key(share: W9Share) -> str:
    """A fresh object key for one build of the zip (never reused by another build)."""
    return f'{zip_prefix(share)}{uuid.uuid4().hex}.zip'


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


def delete_objects(keys: list[str], *, why: str = 'stale zip') -> None:
    """Delete these zip objects, best effort: a storage error is logged (the daily
    `w9.purge_shares` job sweeps what is left under a finished share)."""
    if not keys or not is_configured():
        return
    for key in keys:
        try:
            get_storage().delete_object(key)
        except Exception:
            logger.exception('Could not delete the %s %s', why, key)


def try_claim_build(share: W9Share) -> bool:
    """Flip `zip_status` to `building` for this request only, so that of any number of concurrent
    requests one enqueues a build, and choose the build's own object key. Also reclaims a
    `building` older than `BUILD_LEASE`; the object the build it replaces may have written is
    deleted (best effort: that build deletes it itself when it finds it was replaced)."""
    now = timezone.now()
    key = new_zip_key(share)
    previous = W9Share.objects.filter(pk=share.pk).values_list('zip_key', flat=True).first() or ''
    updated = W9Share.objects.filter(
        Q(zip_status__in=[ZipStatus.NONE, ZipStatus.FAILED])
        | Q(zip_status=ZipStatus.BUILDING, zip_build_started_at__lte=now - BUILD_LEASE),
        pk=share.pk,
    ).update(zip_status=ZipStatus.BUILDING, zip_build_started_at=now, zip_key=key, zip_size_bytes=0)
    if updated and previous and previous != key:
        delete_objects([previous], why='replaced zip')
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
    """Revoking or expiry: the share's zips are gone. Raises the generation (a build in flight
    can then not turn `ready`), deletes **everything under the share's zip prefix** (every build's
    object, a replaced or orphaned one included) and forgets the zip. Best effort: a storage
    error is logged and the job `w9.purge_shares` tries again (it looks for shares that are over
    and still have a zip)."""
    W9Share.objects.filter(pk=share.pk).update(zip_generation=F('zip_generation') + 1)
    try:
        if is_configured():
            get_storage().delete_prefix(zip_prefix(share))
    except Exception:
        logger.exception('Could not delete the zip of share %s', share.pk)
        return
    W9Share.objects.filter(pk=share.pk).exclude(zip_status=ZipStatus.BUILDING).update(
        zip_status=ZipStatus.NONE, zip_key='', zip_size_bytes=0
    )


def invalidate_rows(form_id: object) -> list[str]:
    """A W-9 was trashed, restored or is being deleted: raise the generation of every share that
    holds it (**whatever its zip status**, a build in flight included) and drop the *ready* zips
    of those shares. Database only, so a caller runs it **in the transaction of the change
    itself** (the change and its bump commit together); returns the object keys to delete once it
    has committed (`delete_objects`)."""
    with transaction.atomic():
        ids = list(
            W9Share.objects.filter(forms=form_id).order_by().values_list('pk', flat=True).distinct()
        )
        if not ids:
            return []
        W9Share.objects.filter(pk__in=ids).update(zip_generation=F('zip_generation') + 1)
        keys: list[str] = []
        ready = W9Share.objects.filter(pk__in=ids, zip_status=ZipStatus.READY)
        for share_id, key in list(ready.values_list('pk', 'zip_key')):
            dropped = W9Share.objects.filter(
                pk=share_id, zip_status=ZipStatus.READY, zip_key=key
            ).update(zip_status=ZipStatus.NONE, zip_key='', zip_size_bytes=0)
            if dropped and key:
                keys.append(key)
        return keys


def invalidate_for_form(form_id: object) -> int:
    """`invalidate_rows` and the object deletes, for a caller with no change of its own to commit
    with it. Returns how many ready zips were dropped."""
    keys = invalidate_rows(form_id)
    delete_objects(keys)
    return len(keys)


@task
def build_share_zip(share_id: str) -> None:
    """Build the share's zip and mark it `ready` (or `failed`: asking again re-claims it). Only
    the request that claimed the build does real work: a redelivery, or a run for a share whose
    build already finished or was reset, is a no-op."""
    share = W9Share.objects.select_related('user').filter(pk=share_id).first()
    if share is None or share.zip_status != ZipStatus.BUILDING:
        return
    # The claim chose this build's key; the generation is read *before* the W-9s are (see the
    # module docstring).
    key = share.zip_key
    generation = share.zip_generation
    if not key or not is_available(share) or is_frozen(share.user) or not is_configured():
        _reset(share.pk, expect=ZipStatus.BUILDING, key=key)
        return
    forms = list(live_forms_of(share))
    if not forms:
        _reset(share.pk, expect=ZipStatus.BUILDING, key=key)
        return

    storage = get_storage()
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
        W9Share.objects.filter(pk=share.pk, zip_status=ZipStatus.BUILDING, zip_key=key).update(
            zip_status=ZipStatus.FAILED, zip_key='', zip_size_bytes=0
        )
        return

    # Still right? What is on file now must be what went in and the share must still work (this
    # also covers a change that did not go through the services, which never bumps the
    # generation) ...
    fresh = W9Share.objects.select_related('user').get(pk=share.pk)
    current = (
        is_available(fresh)
        and not is_frozen(fresh.user)
        and {form.pk for form in live_forms_of(fresh)} == included
    )
    # ... and nothing has bumped the generation since this build read it. This one statement is
    # the only way a zip becomes ready.
    flipped = (
        W9Share.objects.filter(
            pk=share.pk,
            zip_status=ZipStatus.BUILDING,
            zip_key=key,
            zip_generation=generation,
        ).update(zip_status=ZipStatus.READY, zip_size_bytes=writer.size)
        if current
        else 0
    )
    if not flipped:
        _discard_unused(share.pk, key)


def _discard_unused(share_id: UUID, key: str) -> None:
    """This build's zip is stale or was replaced: delete the object it wrote (unless a ready
    share points at it: a duplicate of this very build won) and put the share back to `none` for
    a new build, only while the row is still this build's (`building`, this key)."""
    still_wanted = W9Share.objects.filter(
        pk=share_id, zip_status=ZipStatus.READY, zip_key=key
    ).exists()
    if not still_wanted:
        delete_objects([key], why='unused zip')
    _reset(share_id, expect=ZipStatus.BUILDING, key=key)
