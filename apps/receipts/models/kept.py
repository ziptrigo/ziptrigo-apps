"""The columns of a shrunk file's kept original (issue #391), shared by `Receipt` (page 1) and
`ReceiptPage` (the pages after it) through an abstract model: like the rest of a file's columns
they belong to the file and travel with it (merge, split, reordering the pages).

When a page is shrunk (`services.shrinking`) the file columns (`file_key`, `original_filename`,
`content_type`, `size_bytes`, `preview_key`, `preview_size_bytes`, `image_edit`) describe the
**shrunk** file, and the `kept_*` columns hold what they were before, until `kept_until`, so the
shrink can be undone (`services.shrinking.undo`). `kept_file_key` empty means no original is kept.
`sha256` is left alone: it is the file as uploaded (what duplicate detection compares).

`shrink` is what was done, the per-file report the issue asks for: `{"state": "shrunk" | "kept" |
"failed" | "undone", "kind", "from_bytes", "to_bytes", "at", "error"}` (`{}` for never shrunk).
Every column has a database default (the container still serving while the migration runs does
not know them)."""

from datetime import datetime
from typing import cast

from django.db import models

#: The columns below, which travel with a file wherever its other columns go.
KEPT_FIELDS = (
    'kept_file_key',
    'kept_filename',
    'kept_content_type',
    'kept_size_bytes',
    'kept_preview_key',
    'kept_preview_size_bytes',
    'kept_image_edit',
    'kept_until',
    'shrink',
)


class KeptOriginal(models.Model):
    kept_file_key = cast(
        str,
        models.CharField(
            max_length=512,
            blank=True,
            default='',
            db_default='',
            help_text='The original file a shrunk page was made from, kept so the shrink can be '
            'undone (issue #391). Empty when none is kept.',
        ),
    )
    kept_filename = cast(
        str, models.CharField(max_length=255, blank=True, default='', db_default='')
    )
    kept_content_type = cast(
        str, models.CharField(max_length=100, blank=True, default='', db_default='')
    )
    kept_size_bytes = cast(int, models.PositiveBigIntegerField(default=0, db_default=0))
    kept_preview_key = cast(
        str, models.CharField(max_length=512, blank=True, default='', db_default='')
    )
    kept_preview_size_bytes = cast(int, models.PositiveBigIntegerField(default=0, db_default=0))
    kept_image_edit = cast(
        dict,
        models.JSONField(
            default=dict,
            db_default={},
            blank=True,
            help_text='The crop and rotation the original had: baked into the shrunk file, given '
            'back by undoing the shrink.',
        ),
    )
    kept_until = cast(
        'datetime | None',
        models.DateTimeField(
            null=True,
            blank=True,
            db_index=True,
            help_text='When the kept original is deleted: when the page was shrunk plus the '
            'site\'s "keep originals for" days (ReceiptsSettings).',
        ),
    )
    shrink = cast(
        dict,
        models.JSONField(
            default=dict,
            db_default={},
            blank=True,
            help_text='What shrinking the file came to (issue #391): state (shrunk, kept, '
            'failed, undone), kind, sizes before and after, when, and an error type.',
        ),
    )

    class Meta:
        abstract = True

    @property
    def has_kept_original(self) -> bool:
        return bool(self.kept_file_key)
