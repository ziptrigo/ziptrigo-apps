from typing import ClassVar, cast

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models.singleton import load_singleton

_MB = 1024**2

#: Content types the sniffer (`apps.w9.services.sniff.sniff_content_type`) can produce. HEIC and
#: HEIF share `image/heic`.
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


class W9Settings(models.Model):
    """Singleton admin-editable settings for W-9 Tracker (issue #360). Always the row with `pk=1`;
    use `W9Settings.load()`. The per-GB-per-day *storage* price is not here: it is shared by every
    product and lives in `apps.billing.models.BillingSettings`.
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
            db_default=1,
            verbose_name='Price per file (credits)',
            help_text='Credits charged each time a W-9 is read automatically (once per reading, '
            'refunded when the reading fails without an answer). 0 makes it free. Reading is '
            'off while the AI is not configured or switched off: then nothing is charged.',
        ),
    )
    ai_reading_enabled = cast(
        bool,
        models.BooleanField(
            default=True,
            db_default=True,
            verbose_name='Read W-9s with AI',
            help_text='The switch for reading uploaded W-9s automatically. Reading also needs the '
            'AI to be configured on the server (OPENAI_API_KEY and a model). When it is off, '
            'every upload goes to "Needs review" for the user to fill in, nothing is charged, '
            'and W-9s still waiting to be read are moved to "Needs review" (credits already '
            'charged for them are returned).',
        ),
    )
    max_pdf_pages_to_ai = cast(
        int,
        models.PositiveIntegerField(
            default=3,
            db_default=3,
            validators=[MinValueValidator(1)],
            help_text='How many pages of a scanned PDF are rendered and sent to the AI.',
        ),
    )
    max_ai_attempts = cast(
        int,
        models.PositiveIntegerField(
            default=3,
            db_default=3,
            validators=[MinValueValidator(1)],
            help_text='Tries of one reading (a transient AI error is retried with a backoff) '
            'before it fails and the credits are returned.',
        ),
    )
    max_file_bytes = cast(
        int,
        models.PositiveBigIntegerField(
            default=15 * _MB,
            db_default=15 * _MB,
            validators=[MinValueValidator(1)],
            verbose_name='Max file size (bytes)',
        ),
    )
    allowed_types = cast(
        str,
        models.CharField(
            max_length=255,
            default=DEFAULT_ALLOWED_TYPES,
            db_default=DEFAULT_ALLOWED_TYPES,
            help_text='Comma-separated content types accepted for uploads, as detected from the '
            'file contents (not the name or claimed type). Supported: application/pdf, '
            'image/jpeg, image/png, image/webp, image/heic.',
        ),
    )
    max_files_per_user_per_day = cast(
        int,
        models.PositiveIntegerField(
            default=50,
            db_default=50,
            validators=[MinValueValidator(1)],
            verbose_name='W-9s per user per day',
            help_text='How many W-9s one user can add in 24 hours, uploads and emails together. '
            'Deleting W-9s does not give a slot back.',
        ),
    )
    max_email_files_per_day = cast(
        int,
        models.PositiveIntegerField(
            default=20,
            db_default=20,
            validators=[MinValueValidator(1)],
            verbose_name='W-9s received by email per user per day',
            help_text='How many of the shared daily slots (W-9s per user per day) emailed W-9s '
            'may take in 24 hours. Files over it are skipped with a note, so a flood of mail '
            'cannot use up what the user can upload.',
        ),
    )
    max_request_files_per_day = cast(
        int,
        models.PositiveIntegerField(
            default=20,
            db_default=20,
            validators=[MinValueValidator(1)],
            verbose_name='W-9s received through request links per user per day',
            help_text='How many of the shared daily slots (W-9s per user per day) vendors may '
            'take in 24 hours through the links that ask them for a W-9. Past it a link says it '
            "can't accept a W-9 right now, so a link that is passed around cannot use up what "
            'the user can upload.',
        ),
    )
    max_inbound_rows_per_day = cast(
        int,
        models.PositiveIntegerField(
            default=500,
            db_default=500,
            validators=[MinValueValidator(1)],
            verbose_name='Inbound emails listed per user per day',
            help_text='Emails that create no W-9 (rejected, nothing attached) are listed on the '
            'Settings page only while the user has fewer than this many rows from the last 24 '
            'hours, so a flood of junk cannot fill the list or the database. Accepted emails '
            'are never dropped by it.',
        ),
    )
    trash_days = cast(
        int,
        models.PositiveIntegerField(
            default=30,
            db_default=30,
            help_text='Days a trashed W-9 is kept (and billed) before it is deleted forever.',
        ),
    )
    share_days = cast(
        int,
        models.PositiveIntegerField(
            default=14,
            db_default=14,
            validators=[MinValueValidator(1)],
            help_text='Days the link that sends W-9s to accounting keeps working. Changing it '
            'affects links made from now on.',
        ),
    )
    request_days = cast(
        int,
        models.PositiveIntegerField(
            default=30,
            db_default=30,
            validators=[MinValueValidator(1)],
            help_text='Days the link that asks a vendor for a W-9 keeps working. Changing it '
            'affects requests made from now on.',
        ),
    )

    export_price_per_file = cast(
        int,
        models.PositiveIntegerField(
            default=3,
            db_default=3,
            verbose_name='Export per W-9',
            help_text='Credits charged per W-9 file when a user downloads their W-9s as zip '
            'files (account page > W-9 Tracker > Download files), charged when they confirm. '
            '0 makes it free. The CSV export is always free.',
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
            help_text='About how big each zip file of an export gets. A W-9 file is never split: '
            'a zip is closed when the next file would take it over this size. At most 1 GB: a '
            'part is built within one 15-minute lease.',
        ),
    )

    class Meta:
        verbose_name = 'W-9 Tracker settings'
        verbose_name_plural = 'W-9 Tracker settings'

    def __str__(self) -> str:
        return 'W-9 Tracker settings'

    def save(self, *args, **kwargs) -> None:
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> 'W9Settings':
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
