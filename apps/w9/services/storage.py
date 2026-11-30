"""W-9 Tracker storage: the key shapes and the `W9_*` wiring on top of the generic
`apps.core.services.storage.S3Storage`.

One private bucket per environment, shared with the other products; everything W-9 Tracker stores is
under `w9/` (the IAM user behind `W9_AWS_*` is scoped to that prefix, the `infra` repo):

- `w9/users/<user_id>/files/<form_id>`: the W-9 file. Keyed by id only -- never the filename, which
  is user controlled -- for the same reasons as Receipts' keys (see `apps.receipts.services.storage`);
  the display name lives on `W9Form.original_filename` and goes into `Content-Disposition`.

- `w9/users/<user_id>/previews/<form_id>.jpg`: the JPEG made from a HEIC original (a browser can't
  show HEIC), written when the W-9 is read.

- `w9/users/<user_id>/exports/<export_id>/part-NN.zip`: the zip files of an export (issue #360,
  phase 5c), kept for the export's retention days. Under the user's prefix, so deleting the account
  deletes them, and inside the IAM scope; not part of `stored_bytes` (the export's price covers
  them).

- `w9/inbound/<message id>`: the raw messages SES drops for the email intake (issue #360, phase 5a),
  read by the poller (`services.inbound`); a message that fails to ingest is parked under
  `w9/failed/` so a pile of failures cannot crowd new mail out of the listing. SES writes under
  `w9/inbound/`; the bucket's lifecycle rule expires that prefix (the `infra` repo).

Putting the user id in the path is what lets deleting an account delete all of its objects with one
`delete_prefix` (`user_prefix`).

**The configuration is optional** (unlike the other products'): the infra side may not exist yet, so
the site deploys without it. `is_configured()` says whether uploads can work at all: a storage
instance that was installed directly (tests, the e2e server) counts, else the bucket and both keys
must be set. While it is false the pages say so and every upload endpoint refuses; nothing else
here needs the bucket.

The client signs with SigV4 (`signature_version='s3v4'`): the presigned direct uploads
(`S3Storage.presigned_put_url`) depend on the signed `Content-Length` being enforced, and
`presigned_put_url` fails closed on a client that does not sign it.
"""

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
    'FAILED_PREFIX',
    'INBOUND_PREFIX',
    'USERS_PREFIX',
    'ObjectInfo',
    'S3Storage',
    'export_key',
    'export_prefix',
    'failed_key_for',
    'file_key',
    'preview_key',
    'get_storage',
    'is_configured',
    'reset_storage_cache',
    'user_prefix',
]

USERS_PREFIX = 'w9/users/'

#: Where SES drops the raw messages sent to `w9+<code>@...`.
INBOUND_PREFIX = 'w9/inbound/'

#: Where messages that failed to ingest are parked.
FAILED_PREFIX = 'w9/failed/'


def failed_key_for(inbound_key: str) -> str:
    """Where the object at `inbound_key` is parked when its message fails: the same name under
    `FAILED_PREFIX`."""
    name = inbound_key[len(INBOUND_PREFIX) :] if inbound_key.startswith(INBOUND_PREFIX) else None
    return f'{FAILED_PREFIX}{name if name else inbound_key.replace("/", "_")}'


def user_prefix(user_id: object) -> str:
    """The key prefix covering every object of one user, with the trailing slash that stops
    `.../users/1` from also matching `.../users/10`."""
    return f'{USERS_PREFIX}{user_id}/'


def file_key(user_id: object, form_id: object) -> str:
    return f'{user_prefix(user_id)}files/{form_id}'


def preview_key(user_id: object, form_id: object) -> str:
    return f'{user_prefix(user_id)}previews/{form_id}.jpg'


def export_prefix(user_id: object, export_id: object) -> str:
    """Every object of one export (with the trailing slash that keeps ids apart)."""
    return f'{user_prefix(user_id)}exports/{export_id}/'


def export_key(user_id: object, export_id: object, number: int) -> str:
    return f'{export_prefix(user_id, export_id)}part-{number:02d}.zip'


_storage: S3Storage | None = None


def is_configured() -> bool:
    """Whether W-9 files can be stored: an installed storage, or the settings to build one."""
    return _storage is not None or bool(
        settings.W9_S3_BUCKET
        and settings.W9_AWS_ACCESS_KEY_ID
        and settings.W9_AWS_SECRET_ACCESS_KEY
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
            bucket=settings.W9_S3_BUCKET,
            client=build_client(
                region=settings.W9_S3_REGION,
                endpoint_url=settings.W9_S3_ENDPOINT_URL,
                access_key_id=settings.W9_AWS_ACCESS_KEY_ID,
                secret_access_key=settings.W9_AWS_SECRET_ACCESS_KEY,
                signature_version='s3v4',
            ),
        )
    return _storage


def reset_storage_cache() -> None:
    """Test-only: drop the cached instance so the next `get_storage()` rebuilds it."""
    global _storage
    _storage = None
