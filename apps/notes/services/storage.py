"""Where the images of notes are stored (issue #407): the key shapes and the `NOTES_*` wiring on
top of the generic `apps.core.services.storage.S3Storage`.

One private bucket per environment, shared with the other products; everything Notes stores is
under `notes/` (the IAM user behind `NOTES_AWS_*` is scoped to that prefix, the `infra` repo):

- `notes/users/<user_id>/images/<image_id>`: where the browser uploads an image. Keyed by id only
  -- never the filename, which is user controlled; the display name lives on `NoteImage.filename`.
  When the upload carried metadata, the file without it is written to `<image_id>.c<hex>`
  (`clean_key`, recorded in `NoteImage.file_key`) and the upload deleted. A shrunk image is a
  second object next to the file, `<image_id>.s<hex>` (`shrunk_key`, a new key each time); the
  original stays at its own key while it is kept.

Putting the user id in the path is what lets deleting an account delete all of its objects with one
`delete_prefix` (`user_prefix`).

**The configuration is optional**, like W-9 Tracker's: the infra side may not exist yet, so the
site deploys without it. `is_configured()` says whether images work at all: a storage instance
that was installed directly (tests, the e2e server) counts, else the bucket and both keys must be
set. While it is false the editor says so and every image endpoint refuses; the rest of Notes
works.

The client signs with SigV4 (`signature_version='s3v4'`): the presigned direct uploads depend on
the signed `Content-Length` being enforced, and `presigned_put_url` fails closed on a client that
does not sign it.
"""

import logging
import uuid

from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings

from apps.core.services.storage import (
    GET_URL_EXPIRES_SECONDS,
    PUT_URL_EXPIRES_SECONDS,
    ObjectInfo,
    S3Storage,
    build_client,
)

from .errors import StorageNotConfiguredError

__all__ = [
    'GET_URL_EXPIRES_SECONDS',
    'PUT_URL_EXPIRES_SECONDS',
    'STORAGE_ERRORS',
    'USERS_PREFIX',
    'ObjectInfo',
    'S3Storage',
    'clean_key',
    'delete_quietly',
    'get_storage',
    'image_key',
    'is_configured',
    'reset_storage_cache',
    'shrunk_key',
    'user_prefix',
]

logger = logging.getLogger(__name__)

USERS_PREFIX = 'notes/users/'

#: What a failing S3 call raises (a per-key failure of `delete_objects` is a `RuntimeError`).
STORAGE_ERRORS = (ClientError, BotoCoreError, RuntimeError)


def user_prefix(user_id: object) -> str:
    """The key prefix covering every object of one user, with the trailing slash that stops
    `.../users/1` from also matching `.../users/10`."""
    return f'{USERS_PREFIX}{user_id}/'


def image_key(user_id: object, image_id: object) -> str:
    return f'{user_prefix(user_id)}images/{image_id}'


def clean_key(user_id: object, image_id: object) -> str:
    """A new key for an upload with its metadata removed. A new one, not the upload's: the
    presigned PUT for that one stays valid for a while and could put the metadata back."""
    return f'{image_key(user_id, image_id)}.c{uuid.uuid4().hex[:12]}'


def shrunk_key(user_id: object, image_id: object) -> str:
    """A new key for the shrunk copy of an image: its default key plus `.s<hex>`, so every shrink
    writes to a key nothing else uses and a lost race can't touch a live object."""
    return f'{image_key(user_id, image_id)}.s{uuid.uuid4().hex[:12]}'


_storage: S3Storage | None = None


def is_configured() -> bool:
    """Whether images can be stored: an installed storage, or the settings to build one."""
    return _storage is not None or bool(
        settings.NOTES_S3_BUCKET
        and settings.NOTES_AWS_ACCESS_KEY_ID
        and settings.NOTES_AWS_SECRET_ACCESS_KEY
    )


def get_storage() -> S3Storage:
    """The process-wide `S3Storage`, built lazily from settings (the bucket and client are
    captured when it is first built; tests call `reset_storage_cache()` to rebuild).

    Raises:
        StorageNotConfiguredError: `is_configured()` is false.
    """
    global _storage
    if _storage is None:
        if not is_configured():
            raise StorageNotConfiguredError()
        _storage = S3Storage(
            bucket=settings.NOTES_S3_BUCKET,
            client=build_client(
                region=settings.NOTES_S3_REGION,
                endpoint_url=settings.NOTES_S3_ENDPOINT_URL,
                access_key_id=settings.NOTES_AWS_ACCESS_KEY_ID,
                secret_access_key=settings.NOTES_AWS_SECRET_ACCESS_KEY,
                signature_version='s3v4',
            ),
        )
    return _storage


def reset_storage_cache() -> None:
    """Test-only: drop the cached instance so the next `get_storage()` rebuilds it."""
    global _storage
    _storage = None


def delete_quietly(*keys: str) -> None:
    """Delete objects nothing points at any more, logging (not raising) a failure: an object left
    behind is an orphan, never a row pointing at a file that is gone."""
    for key in keys:
        if not key:
            continue
        try:
            get_storage().delete_object(key)
        except Exception:
            logger.exception('Could not delete the object %s', key)
