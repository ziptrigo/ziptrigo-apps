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

    from .inbox import W9InboundEmail

MAX_NOTES_LENGTH = 5000
MAX_NAME_LENGTH = 255
MAX_ADDRESS_LENGTH = 500


class W9Status(models.TextChoices):
    """`RECEIVED` (stored, waiting for a worker, or between retries) -> `PROCESSING` -> `READY`,
    `NEEDS_REVIEW` or `FAILED` when the W-9 is read automatically (`services.processing`).
    `WAITING_FOR_CREDITS` is where a W-9 waits when the owner can't pay for the reading (or the
    account is frozen); it is picked up again on a top-up. Without the AI configured an upload
    completes straight to `NEEDS_REVIEW` (the user types the details in), and saving the form with
    a vendor and a legal name makes it `READY`. Trash is not a status, it is `W9Form.deleted_at`."""

    RECEIVED = 'received', 'Received'
    PROCESSING = 'processing', 'Processing'
    WAITING_FOR_CREDITS = 'waiting_for_credits', 'Waiting for credits'
    READY = 'ready', 'Ready'
    NEEDS_REVIEW = 'needs_review', 'Needs review'
    FAILED = 'failed', 'Failed'


#: Statuses in which the reading still owns the W-9: the user's edits of what is read from the form
#: are refused while it does, so they cannot race the result being applied.
IN_PROGRESS_STATUSES = (
    W9Status.RECEIVED,
    W9Status.PROCESSING,
    W9Status.WAITING_FOR_CREDITS,
)


class FormSource(models.TextChoices):
    """How a W-9 came in."""

    UPLOAD = 'upload', 'Uploaded'
    EMAIL = 'email', 'Emailed'
    REQUEST = 'request', 'Requested'
    API = 'api', 'API'
    RECEIPTS = 'receipts', 'Moved from Receipts'


class FailureReason(models.TextChoices):
    NOT_A_W9 = 'not_a_w9', 'Not a W-9'
    MULTIPLE_FORMS = 'multiple_forms', 'Several forms in one file'
    UNREADABLE = 'unreadable', 'Unreadable file'
    TOO_LARGE = 'too_large', 'File too large'
    EXTRACTION_ERROR = 'extraction_error', 'Reading error'


#: Failures a re-run can't fix: the file itself is beyond what can be read.
NOT_REPROCESSABLE = (FailureReason.TOO_LARGE,)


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

    preview_key = cast(
        str,
        models.CharField(
            max_length=255,
            blank=True,
            default='',
            db_default='',
            help_text='The JPEG made from a HEIC original, which browsers cannot show.',
        ),
    )
    preview_size_bytes = cast(
        int,
        models.PositiveBigIntegerField(
            default=0, db_default=0, help_text='What the preview adds to the stored bytes.'
        ),
    )

    source = cast(
        str,
        models.CharField(
            max_length=16,
            choices=FormSource.choices,
            default=FormSource.UPLOAD,
            db_default=FormSource.UPLOAD,
        ),
    )
    inbound_email = cast(
        'W9InboundEmail | None',
        models.ForeignKey(
            'w9.W9InboundEmail',
            null=True,
            blank=True,
            on_delete=models.SET_NULL,
            related_name='forms',
            help_text='The email this W-9 arrived in (kept as a line of the Settings page).',
        ),
    )
    inbound_email_id: UUID | None
    email_from = cast(
        str,
        models.CharField(
            max_length=320,
            blank=True,
            default='',
            db_default='',
            help_text='The From address of the email it came in, as written there.',
        ),
    )
    email_from_authenticated = cast(
        bool,
        models.BooleanField(
            default=False,
            db_default=False,
            help_text='Whether SES authenticated that From address. A page must not present an '
            'unproven one as who sent the W-9.',
        ),
    )

    # -- Reading the form (`services.processing`) ----------------------------------------------
    attempt_id = cast(
        'UUID | None',
        models.UUIDField(
            default=uuid.uuid4,
            null=True,
            editable=False,
            help_text='Identifies one paid reading (a re-run takes a new one). Null only on a '
            'row written before reading existed.',
        ),
    )
    attempts = cast(
        int,
        models.PositiveSmallIntegerField(
            default=0,
            db_default=0,
            help_text='Failed tries of the current reading (transient AI errors).',
        ),
    )
    next_attempt_at = cast(
        'datetime | None',
        models.DateTimeField(
            null=True, blank=True, help_text='When to retry after a transient failure.'
        ),
    )
    queued_at = cast(
        'datetime | None',
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='When its reading was last queued and not yet claimed: `w9.retry_due` '
            'queues it again at most every 5 minutes.',
        ),
    )
    processing_started_at = cast(
        'datetime | None',
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='When a worker claimed it; `w9.retry_due` recovers one stuck here.',
        ),
    )
    charged_attempt_id = cast(
        'UUID | None',
        models.UUIDField(null=True, blank=True, help_text='The attempt_id that has been paid for.'),
    )
    credits_charged = cast(
        int,
        models.PositiveIntegerField(
            default=0,
            db_default=0,
            help_text='What the current reading cost, i.e. what a refund returns.',
        ),
    )
    refunded_at = cast('datetime | None', models.DateTimeField(null=True, blank=True))
    ai_confidence = cast('float | None', models.FloatField(null=True, blank=True))
    last_error = cast(str, models.CharField(max_length=255, blank=True, default='', db_default=''))

    status = cast(
        str,
        models.CharField(
            max_length=24,
            choices=W9Status.choices,
            default=W9Status.RECEIVED,
            db_default=W9Status.RECEIVED,
        ),
    )
    failure_reason = cast(
        str,
        models.CharField(
            max_length=24,
            choices=FailureReason.choices,
            blank=True,
            default='',
            db_default='',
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
    # Reverse accessors of `W9Share.forms` and `W9Request.form`.
    shares: ClassVar['Manager']
    requests: ClassVar['Manager']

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
            return self.safe_vendor_name
        return self.safe_filename or 'W-9'

    @property
    def safe_filename(self) -> str:
        """The file's name as a page or the API shows it: anything shaped like a whole taxpayer ID
        masked (the name was typed by the owner, an email's sender or a vendor), the extension kept."""
        from ..services.tin import redact_filename  # the services import the models

        return redact_filename(self.original_filename)

    @property
    def safe_vendor_name(self) -> str:
        """The vendor's name with anything shaped like a whole taxpayer ID masked (vendor names also
        come from emails and the AI), or `''` for a W-9 filed under none."""
        from ..services.tin import redact_full_tin  # the services import the models

        if self.vendor_id is None or self.vendor is None:
            return ''
        return redact_full_tin(self.vendor.name)

    @property
    def is_from_email(self) -> bool:
        return self.source == FormSource.EMAIL

    @property
    def is_from_request(self) -> bool:
        return self.source == FormSource.REQUEST

    @property
    def never_read(self) -> bool:
        """No reading was ever paid for: it was stored without being read (reading off, or an
        emailed W-9 from a sender nobody vouched for), so "Read it" is the word, not "Read again"."""
        return self.charged_attempt_id is None

    @property
    def in_progress(self) -> bool:
        """Still being read (or waiting to be): the form is not the user's to edit yet."""
        return self.status in IN_PROGRESS_STATUSES

    @property
    def retry_scheduled(self) -> bool:
        """The last try failed and `w9.retry_due` will try again at `next_attempt_at` (the claim
        clears that field)."""
        return self.status == W9Status.RECEIVED and self.next_attempt_at is not None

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
