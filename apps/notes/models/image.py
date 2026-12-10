import hashlib
import uuid
from datetime import datetime
from typing import ClassVar, cast

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.db.models.functions import Now
from django.utils import timezone

from apps.accounts.models import User

from ..limits import IMAGE_FILENAME_MAX
from .note import Note

#: The sniffed types a browser can draw in an `<img>`. A HEIC is not one: it is converted to a
#: WebP after the upload (`services.shrinking`) and shows its alt text until then.
DISPLAYABLE_TYPES = frozenset({'image/jpeg', 'image/png', 'image/gif', 'image/webp'})
HEIC_TYPE = 'image/heic'


class NoteImage(models.Model):
    """One image of a note (issue #407), uploaded straight to S3 with a presigned PUT and shown
    where the note's Markdown puts it: `![alt](image:<id>)`. The reference names the row, so the
    file behind it can be swapped (shrunk, converted, restored) without editing the note.

    `uploaded` is false from `services.images.start_upload` until `complete_upload` has verified
    the object; only uploaded images are counted in `NotesAccount.stored_bytes`. `content_type`
    is **sniffed from the bytes** (JPEG, PNG, WebP, GIF or HEIC), never what the client claimed;
    `width` and `height` are read from the header (empty when unknown).

    The object's key is derived from the ids (`services.storage.image_key`), never the name:
    `file_key` is empty while the file is at that default key and holds another one when the
    upload's metadata was removed (`clean_key`) or after a shrink (`shrunk_key`), each a new object
    (`object_key` is the one to read).

    **Shrinking** (`services.shrinking`): the row describes the current file and the `kept_*`
    columns the original it replaced, kept until `kept_until` so it can be downloaded or the
    shrink undone; both files are counted in `stored_bytes` while the original is kept. `shrink`
    is the report (`{state, from_bytes, to_bytes, at, ...}`, `{}` = never tried),
    `shrink_pending_at` is set only while it is pending, and `shrink_requested` the choice made
    when the image was uploaded. `sha256` is of the upload as it was stored (without its
    metadata), and a shrink leaves it.

    Images are not versioned: a restored version of the note shows whichever of its images still
    exist.
    """

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID
    note_id: uuid.UUID
    user_id: uuid.UUID

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    note = cast('Note', models.ForeignKey(Note, on_delete=models.CASCADE, related_name='images'))
    user = cast(
        'User',
        models.ForeignKey(
            settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='note_images'
        ),
    )
    filename = cast(str, models.CharField(max_length=IMAGE_FILENAME_MAX, default='', db_default=''))
    size_bytes = cast(int, models.PositiveBigIntegerField(default=0, db_default=0))
    content_type = cast(
        str,
        models.CharField(
            max_length=32,
            blank=True,
            default='',
            db_default='',
            help_text='Read from the bytes when the upload was verified.',
        ),
    )
    sha256 = cast(
        str,
        models.CharField(
            max_length=44,
            blank=True,
            default='',
            db_default='',
            help_text='Base64 of the SHA-256 of the upload: as declared and verified, then of the '
            'file as stored, without its metadata.',
        ),
    )
    width = cast(int | None, models.PositiveIntegerField(null=True, blank=True))
    height = cast(int | None, models.PositiveIntegerField(null=True, blank=True))
    uploaded = cast(bool, models.BooleanField(default=False, db_default=False))
    created_at = cast(
        datetime, models.DateTimeField(default=timezone.now, db_default=Now(), editable=False)
    )

    file_key = cast(
        str,
        models.CharField(
            max_length=255,
            blank=True,
            default='',
            db_default='',
            help_text='The key of the stored file when it is not the default one made from the '
            'ids (a file with its metadata removed, or a shrunk one). Empty: the default.',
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
        str,
        models.CharField(max_length=IMAGE_FILENAME_MAX, blank=True, default='', db_default=''),
    )
    kept_content_type = cast(
        str, models.CharField(max_length=32, blank=True, default='', db_default='')
    )
    kept_size_bytes = cast(
        int, models.PositiveBigIntegerField(default=0, db_default=0, help_text='0: none kept.')
    )
    kept_width = cast(int | None, models.PositiveIntegerField(null=True, blank=True))
    kept_height = cast(int | None, models.PositiveIntegerField(null=True, blank=True))
    kept_until = cast(
        datetime | None,
        models.DateTimeField(
            null=True,
            blank=True,
            db_index=True,
            help_text='When the kept original is deleted (the site\'s "Keep originals for").',
        ),
    )

    class Meta:
        ordering = ['created_at', 'id']
        indexes = [models.Index(fields=['note', 'created_at'], name='notes_image_note_created')]

    def __str__(self) -> str:
        return self.filename

    @property
    def object_key(self) -> str:
        """The key of the stored file: `file_key`, else the default one made from the ids."""
        from ..services.storage import image_key

        return self.file_key or image_key(self.user_id, self.pk)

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
    def cache_version(self) -> str:
        """A short fingerprint of the stored file's key, for the `?v=` of the image's address: the
        key changes with every shrink and undo, so a browser that cached the redirect to the old
        object asks again."""
        return hashlib.sha1(self.object_key.encode(), usedforsecurity=False).hexdigest()[:8]

    @property
    def is_displayable(self) -> bool:
        """Whether the file can be drawn in a page: uploaded, and a type a browser shows."""
        return self.uploaded and self.content_type in DISPLAYABLE_TYPES
