from typing import ClassVar, cast

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models.singleton import load_singleton

_MB = 1024**2

#: Content types the sniffer (`apps.receipts.services.documents.sniff_content_type`) can produce for
#: an attachment or an upload. HEIC and HEIF share `image/heic`.
DEFAULT_ALLOWED_TYPES = 'application/pdf,image/jpeg,image/png,image/webp,image/heic'
SUPPORTED_TYPES = frozenset(DEFAULT_ALLOWED_TYPES.split(','))
#: How each supported type is named to a person, in the order the pages list them, and the
#: extensions and browser-reported types a file of it may come with (the upload page's `accept`).
TYPE_LABELS = {
    'application/pdf': 'PDF',
    'image/jpeg': 'JPG',
    'image/png': 'PNG',
    'image/heic': 'HEIC',
    'image/webp': 'WebP',
}
TYPE_EXTENSIONS = {
    'application/pdf': ('.pdf',),
    'image/jpeg': ('.jpg', '.jpeg'),
    'image/png': ('.png',),
    'image/heic': ('.heic', '.heif'),
    'image/webp': ('.webp',),
}
TYPE_BROWSER_TYPES = {'image/heic': ('image/heic', 'image/heif')}
#: The longest the originals of shrunk files can be kept (issue #391).
MAX_RETENTION_DAYS = 365


class ReceiptsSettings(models.Model):
    """Singleton admin-editable settings for Receipts (issue #98): the per-file price, upload
    limits and the processing knobs. Always the row with `pk=1`; use `ReceiptsSettings.load()`.
    The per-GB-per-day *storage* price is not here: it is shared by every product and lives in
    `apps.billing.models.BillingSettings`.
    """

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: int

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)

    price_per_file = cast(
        int,
        models.PositiveIntegerField(
            default=1,
            verbose_name='Price per file (credits)',
            help_text='Credits charged each time a file is sent to the AI for extraction (and '
            'again when the user re-runs it). 0 makes processing free.',
        ),
    )
    max_file_bytes = cast(
        int,
        models.PositiveBigIntegerField(
            default=15 * _MB,
            validators=[MinValueValidator(1)],
            verbose_name='Max file size (bytes)',
        ),
    )
    allowed_types = cast(
        str,
        models.CharField(
            max_length=255,
            default=DEFAULT_ALLOWED_TYPES,
            help_text='Comma-separated content types accepted for uploads and email '
            'attachments, as detected from the file contents (not the name or claimed type). '
            'Supported: application/pdf, image/jpeg, image/png, image/webp, image/heic.',
        ),
    )
    min_inline_image_px = cast(
        int,
        models.PositiveIntegerField(
            default=150,
            help_text='An email image counts as inline decoration (a logo, a signature) and is '
            'skipped for free when it is referenced by `cid:` and both sides are under this '
            'many pixels.',
        ),
    )
    max_files_per_user_per_day = cast(
        int,
        models.PositiveIntegerField(
            default=100,
            help_text='Receipts a user may add in a 24-hour window (uploads, API and email '
            'together). The window starts with the first receipt and lasts 24 hours; files are '
            'counted as they are added, so deleting them does not free up the cap.',
        ),
    )
    max_inbound_rows_per_day = cast(
        int,
        models.PositiveIntegerField(
            default=500,
            validators=[MinValueValidator(1)],
            help_text='Emails recorded per user in a 24-hour window (accepted or rejected). '
            'Beyond it, rejected / ignored / forwarding-confirmation emails are only logged, '
            "not listed, so a flood of junk cannot fill someone's inbound list; accepted mail "
            'is never dropped by this (it is limited by the daily file cap).',
        ),
    )
    trash_days = cast(
        int,
        models.PositiveIntegerField(
            default=30,
            help_text='Days a trashed receipt is kept (and billed) before it is deleted forever.',
        ),
    )
    max_pdf_pages_to_ai = cast(
        int,
        models.PositiveIntegerField(
            default=5,
            validators=[MinValueValidator(1), MaxValueValidator(20)],
            help_text='A PDF with no text layer (a scan) is rendered to images; only this many '
            'pages are sent to the AI.',
        ),
    )
    max_ai_attempts = cast(
        int,
        models.PositiveIntegerField(
            default=3,
            validators=[MinValueValidator(1)],
            help_text='Transient AI failures (timeouts, rate limits, 5xx) are retried with a '
            'backoff; after this many the receipt fails and the charge is refunded.',
        ),
    )

    auto_merge_enabled = cast(
        bool,
        models.BooleanField(
            default=True,
            db_default=True,
            help_text='Merge receipts that look like one receipt sent in several emails or '
            'uploads (same sender, same store, the same amount or one without an amount, close in '
            'time) into one receipt with several pages. Users can split them again.',
        ),
    )
    auto_merge_window_minutes = cast(
        int,
        models.PositiveIntegerField(
            default=120,
            db_default=120,
            validators=[MinValueValidator(1), MaxValueValidator(24 * 60)],
            help_text='"Close in time" for the automatic merge: two receipts further apart than '
            'this many minutes (when they were added) are never merged by themselves.',
        ),
    )

    auto_crop_price = cast(
        int,
        models.PositiveIntegerField(
            default=1,
            db_default=1,
            verbose_name='Auto-crop price (credits)',
            help_text='Credits charged for each photo that is cropped to the receipt (issue #388), '
            'at upload or from the Crop & rotate dialog; on top of the reading. Only charged when '
            'a crop is made. 0 makes auto-crop free.',
        ),
    )
    original_retention_days = cast(
        int,
        models.PositiveSmallIntegerField(
            default=30,
            db_default=30,
            validators=[MaxValueValidator(MAX_RETENTION_DAYS)],
            verbose_name='Keep originals for (days)',
            help_text='How long the original of a shrunk file is kept so its owner can undo the '
            'shrink, for every user (issue #391; 0 to 365). WARNING: 0 deletes each original as '
            'soon as its file is shrunk, with no undo. A change also moves the date of every '
            'original kept now, so lowering it deletes the ones whose new date has passed at the '
            'next daily run.',
        ),
    )
    export_price_per_file = cast(
        int,
        models.PositiveIntegerField(
            default=3,
            db_default=3,
            verbose_name='Export per receipt',
            help_text='Credits charged per receipt file when a user downloads their files as zip '
            'files (Receipts > Download files), charged when they confirm. 0 makes it free.',
        ),
    )
    export_retention_days = cast(
        int,
        models.PositiveIntegerField(
            default=30,
            db_default=30,
            validators=[MinValueValidator(1)],
            help_text='Days the zip files of an export stay available to download before they '
            'are deleted.',
        ),
    )
    export_part_bytes = cast(
        int,
        models.PositiveBigIntegerField(
            default=100 * _MB,
            db_default=100 * _MB,
            validators=[MinValueValidator(10 * _MB), MaxValueValidator(1024 * _MB)],
            verbose_name='Export part size (bytes)',
            help_text='About how big each zip file of an export gets. A receipt file is never '
            'split: a zip is closed when the next file would take it over this size. At most 1 GB: '
            'a part is built within one 15-minute lease.',
        ),
    )

    class Meta:
        verbose_name = 'Receipts settings'
        verbose_name_plural = 'Receipts settings'

    def __str__(self) -> str:
        return 'Receipts settings'

    def save(self, *args, **kwargs) -> None:
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> 'ReceiptsSettings':
        """Return the singleton row, creating it with defaults on first use."""
        return load_singleton(cls)

    def clean(self) -> None:
        # Free text in the admin: a typo (`image/jpg`) would silently refuse every such file.
        types = self.allowed_types_list()
        unknown = [value for value in types if value not in SUPPORTED_TYPES]
        if unknown or not types:
            raise ValidationError(
                {
                    'allowed_types': (
                        f'Unsupported type(s): {", ".join(unknown)}. ' if unknown else ''
                    )
                    + 'Use a comma-separated list of: '
                    + ', '.join(sorted(SUPPORTED_TYPES))
                    + '.'
                }
            )

    def allowed_types_list(self) -> list[str]:
        return [value.strip().lower() for value in self.allowed_types.split(',') if value.strip()]

    def allowed_type_labels(self) -> list[str]:
        """The allowed types as a person reads them (`PDF`, `JPG`, ...), in the usual order."""
        allowed = set(self.allowed_types_list())
        return [label for content_type, label in TYPE_LABELS.items() if content_type in allowed]

    def allowed_types_text(self) -> str:
        """`PDF, JPG, PNG, HEIC or WebP`, for "Use ..." messages."""
        labels = self.allowed_type_labels()
        if len(labels) < 2:
            return ''.join(labels)
        return f'{", ".join(labels[:-1])} or {labels[-1]}'

    def allowed_extensions(self) -> list[str]:
        allowed = set(self.allowed_types_list())
        return [ext for t, exts in TYPE_EXTENSIONS.items() if t in allowed for ext in exts]

    def allowed_browser_types(self) -> list[str]:
        allowed = set(self.allowed_types_list())
        return [b for t in TYPE_LABELS if t in allowed for b in TYPE_BROWSER_TYPES.get(t, (t,))]

    def is_type_allowed(self, content_type: str) -> bool:
        return content_type.strip().lower() in self.allowed_types_list()
