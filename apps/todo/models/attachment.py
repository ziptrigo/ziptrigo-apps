import hashlib
import uuid
from datetime import datetime
from typing import ClassVar, cast

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models

from apps.accounts.models import User

from .comment import Comment
from .task import Task

# The sniffed types a thumbnail is shown for: the images a browser can draw in an `<img>` (a PDF is
# inline-safe too, but has no thumbnail). Never decided by the declared type or the file name.
THUMBNAIL_TYPES = frozenset({'image/jpeg', 'image/png', 'image/gif', 'image/webp'})
# The browser scales the full original for an 80 px box, so a bigger image gets no thumbnail.
THUMBNAIL_MAX_BYTES = 10 * 1024 * 1024


class Attachment(models.Model):
    """A file attached to a task (issue #184), uploaded straight to S3 with a presigned PUT.

    The object's key is derived from the ids (`services.storage.attachment_key`), never the name:
    `file_key` is empty while the file is at that default key and holds the key of the shrunk
    file after a shrink (issue #403, `services.shrinking`), which is a new object next to the
    original (`object_key` is the one to read).
    `uploaded` is false from `services.attachments.start_upload` until `complete_upload` has
    verified the object; only uploaded attachments are counted in `TodoAccount.stored_bytes`.
    `inline_type` is the type *sniffed from the bytes* when it is one a browser may show inline
    (images, PDF), else empty; `declared_type` is only what the browser claimed and is never used
    to decide how the file is served.

    A file attached to a *comment* is the same row with `for_comment` true: uploaded first, as a
    draft (`comment` still null; the comment form holds its id), then linked to the comment it is
    saved with (`services.attachments.link_to_comment`). The task's own "Attachments" list shows only
    the rows with `for_comment` false. A draft that is never linked is removed after a day
    (`services.attachments.abandon_comment_files`). Everything else (billing, the per-task file cap,
    downloads, deleting with the task) is shared.

    **Shrinking** (issue #403): a sniffed image can be replaced by a smaller WebP
    (`services.shrinking`). The row then describes the new file (`file_key`, `filename` with its
    extension changed, `size_bytes`, `declared_type` and `inline_type`) and the `kept_*` columns
    describe the original, kept until `kept_until` so it can be downloaded or the shrink undone;
    both files are counted in `TodoAccount.stored_bytes` while the original is kept. `shrink` is
    the report (`{state, from_bytes, to_bytes, at, ...}`, `{}` = never tried; while `pending` it
    also counts `attempts`), `shrink_pending_at` is set only while it is pending, and
    `shrink_requested` the choice made when the file was uploaded. `sha256` stays the upload's.
    """

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID
    task_id: uuid.UUID
    user_id: uuid.UUID
    comment_id: uuid.UUID | None

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    task = cast(
        'Task',
        models.ForeignKey(Task, on_delete=models.CASCADE, related_name='attachments'),
    )
    user = cast(
        'User',
        models.ForeignKey(
            settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='todo_attachments'
        ),
    )
    comment = cast(
        'Comment | None',
        models.ForeignKey(
            Comment,
            on_delete=models.CASCADE,
            related_name='attachments',
            null=True,
            blank=True,
        ),
    )
    for_comment = cast(
        bool,
        models.BooleanField(
            default=False,
            db_default=False,
            help_text="Uploaded for a comment: shown with the comment, not in the task's own list. "
            'A draft (no comment yet) is removed after a day if it is never saved with one.',
        ),
    )
    filename = cast(str, models.CharField(max_length=255))
    size_bytes = cast(int, models.PositiveBigIntegerField())
    declared_type = cast(str, models.CharField(max_length=100, blank=True))
    inline_type = cast(str, models.CharField(max_length=32, blank=True))
    sha256 = cast(
        str,
        models.CharField(
            max_length=44,
            help_text='Base64 of the SHA-256, declared by the client and verified by S3 through '
            'the checksum signed into the upload URL.',
        ),
    )
    uploaded = cast(bool, models.BooleanField(default=False))
    file_key = cast(
        str,
        models.CharField(
            max_length=255,
            blank=True,
            default='',
            db_default='',
            help_text='The key of the stored file when it is not the default one made from the '
            'ids (a shrunk file has a new key). Empty: the default.',
        ),
    )
    shrink_requested = cast(
        bool,
        models.BooleanField(
            default=False,
            db_default=False,
            help_text='The upload asked for the image to be shrunk (the "Shrink images" box).',
        ),
    )
    shrink = cast(
        dict,
        models.JSONField(
            default=dict,
            db_default={},
            blank=True,
            help_text='What shrinking the image came to: state (pending, shrunk, kept, failed, '
            'undone, refused), sizes and when. Empty: never tried.',
        ),
    )
    shrink_pending_at = cast(
        datetime | None,
        models.DateTimeField(
            null=True,
            blank=True,
            db_index=True,
            help_text='When the shrink was queued or last started while it is pending (what the '
            'job that resumes lost shrinks looks at); empty otherwise.',
        ),
    )
    kept_file_key = cast(
        str,
        models.CharField(
            max_length=255, blank=True, default='', db_default='', help_text='The kept original.'
        ),
    )
    kept_filename = cast(
        str, models.CharField(max_length=255, blank=True, default='', db_default='')
    )
    kept_declared_type = cast(
        str, models.CharField(max_length=100, blank=True, default='', db_default='')
    )
    kept_inline_type = cast(
        str, models.CharField(max_length=32, blank=True, default='', db_default='')
    )
    kept_size_bytes = cast(
        int, models.PositiveBigIntegerField(default=0, db_default=0, help_text='0: none kept.')
    )
    kept_until = cast(
        datetime | None,
        models.DateTimeField(
            null=True,
            blank=True,
            db_index=True,
            help_text='When the kept original is deleted (the site\'s "Keep originals for").',
        ),
    )
    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))

    class Meta:
        indexes = [models.Index(fields=['task', 'created_at'], name='todo_attach_task_created')]
        ordering = ['created_at', 'id']

    def __str__(self) -> str:
        return self.filename

    @property
    def object_key(self) -> str:
        """The key of the stored file: `file_key`, else the default one made from the ids."""
        from ..services.storage import attachment_key

        return self.file_key or attachment_key(self.user_id, self.pk)

    @property
    def cache_version(self) -> str:
        """A short fingerprint of the stored file's key, for the `?v=` of its thumbnail's address:
        the key changes with every shrink and undo, so a browser that cached the redirect to the
        old object asks again."""
        return hashlib.sha1(self.object_key.encode(), usedforsecurity=False).hexdigest()[:8]

    @property
    def object_keys(self) -> list[str]:
        """Every object this row owns: the file, and the kept original while there is one."""
        return [self.object_key, *([self.kept_file_key] if self.kept_file_key else [])]

    @property
    def stored_size(self) -> int:
        """What this row adds to the account's `stored_bytes` once uploaded: the file and, while
        it is kept, the original."""
        return self.size_bytes + self.kept_size_bytes

    @property
    def is_inline(self) -> bool:
        """Whether "Open" (shown in the browser) is offered: a sniffed inline-safe type."""
        return bool(self.inline_type)

    @property
    def is_image(self) -> bool:
        """Whether the bytes were sniffed as a browser-drawable image and the upload completed."""
        return self.uploaded and self.inline_type in THUMBNAIL_TYPES

    @property
    def has_thumbnail(self) -> bool:
        """Whether a thumbnail is offered (the template) and served (the endpoint): an uploaded,
        sniffed image of at most `THUMBNAIL_MAX_BYTES`."""
        return self.is_image and self.size_bytes <= THUMBNAIL_MAX_BYTES
