import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, ClassVar, cast
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models

from apps.accounts.models import User
from apps.vendors.models import Vendor

if TYPE_CHECKING:
    from django.db.models import Manager

MAX_NOTES_LENGTH = 5000
MAX_NAME_LENGTH = 255
MAX_ADDRESS_LENGTH = 500


class W9Status(models.TextChoices):
    """In this release an upload completes to `NEEDS_REVIEW` (the user types the fields in) and
    saving the form with a vendor and a legal name makes it `READY`. `RECEIVED`, `PROCESSING` and
    `FAILED` are for reading the form automatically, which comes later; Trash is not a status, it
    is `W9Form.deleted_at`."""

    RECEIVED = 'received', 'Received'
    PROCESSING = 'processing', 'Processing'
    READY = 'ready', 'Ready'
    NEEDS_REVIEW = 'needs_review', 'Needs review'
    FAILED = 'failed', 'Failed'


class TaxClassification(models.TextChoices):
    """Box 3a of the form."""

    INDIVIDUAL = 'individual', 'Individual / sole proprietor or single-member LLC'
    C_CORP = 'c_corp', 'C corporation'
    S_CORP = 's_corp', 'S corporation'
    PARTNERSHIP = 'partnership', 'Partnership'
    TRUST = 'trust', 'Trust / estate'
    LLC = 'llc', 'Limited liability company'
    OTHER = 'other', 'Other'


class LlcTaxClass(models.TextChoices):
    """The tax classification written next to an LLC (C, S or P)."""

    C = 'c', 'C corporation'
    S = 's', 'S corporation'
    P = 'p', 'Partnership'


class TinType(models.TextChoices):
    SSN = 'ssn', 'SSN'
    EIN = 'ein', 'EIN'


#: Short names for the lists ("LLC (S corp)").
CLASSIFICATION_SHORT = {
    TaxClassification.INDIVIDUAL: 'Individual',
    TaxClassification.C_CORP: 'C corporation',
    TaxClassification.S_CORP: 'S corporation',
    TaxClassification.PARTNERSHIP: 'Partnership',
    TaxClassification.TRUST: 'Trust / estate',
    TaxClassification.LLC: 'LLC',
    TaxClassification.OTHER: 'Other',
}
LLC_SHORT = {LlcTaxClass.C: 'C corp', LlcTaxClass.S: 'S corp', LlcTaxClass.P: 'partnership'}


class W9Form(models.Model):
    """One W-9: a stored file (the form the vendor sent) and what is on it that matters.

    **The full taxpayer ID is never stored**, anywhere: `tin_last4` is the last four digits (the
    form refuses a longer number) and the rest stays only inside the file.

    A form with `uploaded=False` is an upload still in flight (invisible everywhere). Trash is
    `deleted_at`. `sent_at` says accounting has it, however it got there ("Mark as sent").
    `user_edited_fields` is for reading the form automatically (a later release): the fields the
    user typed, which a re-read never overwrites.
    """

    objects: ClassVar['Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = cast(
        'User',
        models.ForeignKey(
            settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='w9_forms'
        ),
    )
    user_id: UUID
    vendor = cast(
        'Vendor | None',
        models.ForeignKey(
            Vendor,
            null=True,
            blank=True,
            on_delete=models.RESTRICT,
            related_name='w9_forms',
        ),
    )
    vendor_id: int | None

    # -- The stored file ----------------------------------------------------------------------
    file_key = cast(str, models.CharField(max_length=255, blank=True, default='', db_default=''))
    original_filename = cast(
        str, models.CharField(max_length=255, blank=True, default='', db_default='')
    )
    size_bytes = cast(int, models.PositiveBigIntegerField(default=0, db_default=0))
    content_type = cast(
        str,
        models.CharField(
            max_length=100,
            blank=True,
            default='',
            db_default='',
            help_text='What the file really is, from its contents (the claimed type until the '
            'upload completes).',
        ),
    )
    sha256 = cast(str, models.CharField(max_length=64, blank=True, default='', db_default=''))
    upload_checksum_sha256 = cast(
        str,
        models.CharField(
            max_length=64,
            blank=True,
            default='',
            db_default='',
            help_text='The base64 SHA-256 the client declared, which S3 verified (and which '
            '`complete_upload` checks again).',
        ),
    )
    uploaded = cast(
        bool,
        models.BooleanField(
            default=False,
            db_default=False,
            help_text='False while the upload is in flight (or abandoned).',
        ),
    )

    status = cast(
        str,
        models.CharField(
            max_length=16,
            choices=W9Status.choices,
            default=W9Status.RECEIVED,
            db_default=W9Status.RECEIVED,
        ),
    )

    # -- What is on the form ------------------------------------------------------------------
    legal_name = cast(
        str,
        models.CharField(
            max_length=MAX_NAME_LENGTH,
            blank=True,
            default='',
            db_default='',
            help_text='Line 1: the name as shown on the income tax return.',
        ),
    )
    business_name = cast(
        str,
        models.CharField(
            max_length=MAX_NAME_LENGTH,
            blank=True,
            default='',
            db_default='',
            help_text='Line 2: business name or disregarded entity name.',
        ),
    )
    tax_classification = cast(
        str,
        models.CharField(
            max_length=16,
            choices=TaxClassification.choices,
            blank=True,
            default='',
            db_default='',
        ),
    )
    llc_tax_class = cast(
        str,
        models.CharField(
            max_length=1, choices=LlcTaxClass.choices, blank=True, default='', db_default=''
        ),
    )
    other_classification = cast(
        str, models.CharField(max_length=100, blank=True, default='', db_default='')
    )
    exempt_payee_code = cast(
        str, models.CharField(max_length=10, blank=True, default='', db_default='')
    )
    fatca_code = cast(str, models.CharField(max_length=10, blank=True, default='', db_default=''))
    address = cast(
        str,
        models.TextField(
            blank=True,
            default='',
            db_default='',
            max_length=MAX_ADDRESS_LENGTH,
            help_text='Street, city, state and ZIP, as written (lines 5 and 6).',
        ),
    )
    tin_type = cast(
        str,
        models.CharField(
            max_length=3, choices=TinType.choices, blank=True, default='', db_default=''
        ),
    )
    tin_last4 = cast(
        str,
        models.CharField(
            max_length=4,
            blank=True,
            default='',
            db_default='',
            help_text='The last four digits of the taxpayer ID. Never the whole number.',
        ),
    )
    signed_on = cast('date | None', models.DateField(null=True, blank=True))
    form_revision = cast(
        str,
        models.CharField(
            max_length=50,
            blank=True,
            default='',
            db_default='',
            help_text='The revision printed on the form, e.g. "March 2024".',
        ),
    )

    notes = cast(
        str,
        models.TextField(
            blank=True,
            default='',
            db_default='',
            help_text="The user's own notes. Only they write here.",
        ),
    )
    user_edited_fields = cast(list[str], models.JSONField(default=list, db_default=[], blank=True))

    sent_at = cast(
        'datetime | None',
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='When this W-9 was sent to accounting (or marked as sent).',
        ),
    )
    sent_note = cast(str, models.CharField(max_length=255, blank=True, default='', db_default=''))
    deleted_at = cast(
        'datetime | None',
        models.DateTimeField(null=True, blank=True, help_text='When it was moved to the Trash.'),
    )

    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))
    updated_at = cast(datetime, models.DateTimeField(auto_now=True))

    class Meta:
        verbose_name = 'W-9'
        verbose_name_plural = 'W-9s'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'deleted_at', 'uploaded', '-created_at']),
            models.Index(fields=['user', 'vendor']),
            models.Index(fields=['user', 'status', 'sent_at']),
        ]

    def __str__(self) -> str:
        return self.display_name

    @property
    def display_name(self) -> str:
        """What the lists call it: the legal name, else the business name, else the vendor's, else
        the file's name."""
        if self.legal_name:
            return self.legal_name
        if self.business_name:
            return self.business_name
        if self.vendor_id is not None and self.vendor is not None:
            return self.vendor.name
        return self.original_filename or 'W-9'

    @property
    def is_ready(self) -> bool:
        return self.status == W9Status.READY

    @property
    def is_sent(self) -> bool:
        return self.sent_at is not None

    @property
    def is_trashed(self) -> bool:
        return self.deleted_at is not None

    @property
    def classification_text(self) -> str:
        """`LLC (S corp)`, `C corporation`, `Other: Cooperative`, or empty."""
        value = self.tax_classification
        if not value:
            return ''
        short = CLASSIFICATION_SHORT.get(TaxClassification(value), value)
        if value == TaxClassification.LLC and self.llc_tax_class:
            return f'{short} ({LLC_SHORT.get(LlcTaxClass(self.llc_tax_class), self.llc_tax_class)})'
        if value == TaxClassification.OTHER and self.other_classification:
            return f'{short}: {self.other_classification}'
        return str(short)

    @property
    def tin_text(self) -> str:
        """`EIN ••4417`, `SSN ••0921` or `••4417` (no type), or empty."""
        if not self.tin_last4:
            return ''
        label = TinType(self.tin_type).label if self.tin_type else ''
        return f'{label} ••{self.tin_last4}'.strip()

    @property
    def missing_required_fields(self) -> list[str]:
        """The fields a W-9 needs before it can be sent: the vendor and the legal name."""
        missing = []
        if self.vendor_id is None:
            missing.append('vendor')
        if not self.legal_name.strip():
            missing.append('legal_name')
        return missing
