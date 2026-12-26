from typing import ClassVar, cast

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import models

from apps.core.models.singleton import load_singleton

_GB = 1024**3


class FileTransferSettings(models.Model):
    """Singleton admin-editable settings for the app (spec section 9): logged-in and anonymous
    limits, the anonymous on/off switch, allowed anonymous expiry values, metering price and the
    suspension grace period. Always the row with `pk=1`; use `FileTransferSettings.load()`.

    Anonymous sending is out of scope for phase 1 (see `CLAUDE.md` known gaps), but its fields are
    included now (per the issue) to avoid a second migration later.
    """

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: int

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)

    # Logged-in limits.
    logged_in_max_file_size_bytes = cast(
        int, models.PositiveBigIntegerField(default=5 * _GB, verbose_name='Max file size (bytes)')
    )
    logged_in_max_files = cast(int, models.PositiveIntegerField(default=100))
    logged_in_max_total_size_bytes = cast(
        int,
        models.PositiveBigIntegerField(default=20 * _GB, verbose_name='Max total size (bytes)'),
    )
    logged_in_max_recipients = cast(int, models.PositiveIntegerField(default=20))

    # Anonymous limits (phase 2).
    anonymous_enabled = cast(bool, models.BooleanField(default=False))
    anonymous_max_file_size_bytes = cast(int, models.PositiveBigIntegerField(default=2 * _GB))
    anonymous_max_files = cast(int, models.PositiveIntegerField(default=20))
    anonymous_max_total_size_bytes = cast(int, models.PositiveBigIntegerField(default=5 * _GB))
    anonymous_max_recipients = cast(int, models.PositiveIntegerField(default=10))
    anonymous_max_transfers_per_ip_per_day = cast(int, models.PositiveIntegerField(default=5))
    anonymous_max_bytes_per_ip_per_day = cast(int, models.PositiveBigIntegerField(default=5 * _GB))
    anonymous_allowed_expiry_days = cast(
        str,
        models.CharField(
            max_length=64,
            default='1,5,15,30',
            help_text='Comma-separated allowed expiry values (in days) offered to anonymous '
            'senders.',
        ),
    )

    # Photo albums (issue #491).
    albums_enabled = cast(
        bool,
        models.BooleanField(
            default=False,
            db_default=False,
            help_text="Photo albums aren't finished: keep this off. Recipients can look at "
            'the photos but not download them from the page, and "low res only" is not enforced. '
            'When on, signed-in senders can send a transfer as a photo album.',
        ),
    )

    # Metering (spec section 7). The per-GB storage price is shared by every product and lives in
    # `apps.billing.models.BillingSettings.storage_price_per_gb_per_day` (issue #98).
    suspension_grace_days = cast(
        int,
        models.PositiveIntegerField(
            default=7,
            help_text='Days a suspended (out-of-credits) transfer is kept before its files are '
            'deleted, if not topped up.',
        ),
    )

    # Abuse (issue #59).
    auto_hold_report_threshold = cast(
        int,
        models.PositiveIntegerField(
            default=0,
            help_text='Put a transfer on hold (see Transfer.held_for_review_at) once it has this '
            'many pending abuse reports from distinct IPs. 0 (the default) turns this off -- '
            'every transfer still needs an admin to look at its reports either way.',
        ),
    )

    class Meta:
        verbose_name = 'File transfer settings'
        verbose_name_plural = 'File transfer settings'

    def __str__(self) -> str:
        return 'File transfer settings'

    def save(self, *args, **kwargs) -> None:
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> 'FileTransferSettings':
        """Return the singleton row, creating it with defaults on first use."""
        return load_singleton(cls)

    def clean(self) -> None:
        # Free text in the admin, parsed with `int()` by `anonymous_allowed_expiry_days_list`
        # on every anonymous send: an unparseable value would turn that flow into a 500.
        values = [v.strip() for v in self.anonymous_allowed_expiry_days.split(',') if v.strip()]
        if not values or not all(v.isascii() and v.isdigit() and int(v) >= 1 for v in values):
            raise ValidationError(
                {
                    'anonymous_allowed_expiry_days': 'Enter whole numbers of days of at least 1, '
                    'separated by commas (e.g. 1,5,15,30).'
                }
            )

    def anonymous_allowed_expiry_days_list(self) -> list[int]:
        return [
            int(value.strip())
            for value in self.anonymous_allowed_expiry_days.split(',')
            if value.strip()
        ]
