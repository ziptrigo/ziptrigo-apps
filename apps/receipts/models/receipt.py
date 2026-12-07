import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, ClassVar, cast
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.core.validators import MaxLengthValidator
from django.db import models
from django.db.models import Q

from apps.accounts.models import User
from apps.vendors.models import Vendor

from .category import ReceiptCategory
from .inbound import InboundEmail
from .kept import KeptOriginal

if TYPE_CHECKING:
    from django.db.models import Manager

MAX_NOTES_LENGTH = 5000


class ReceiptStatus(models.TextChoices):
    """`RECEIVED` (stored, waiting for a worker, or between retries) -> `PROCESSING` -> one of
    `PROCESSED`, `NEEDS_REVIEW` or `FAILED`. `WAITING_FOR_CREDITS` is where a receipt waits when
    the owner can't pay for processing (or the account is frozen); it is picked up again on a
    top-up. Trash is not a status: it is `Receipt.deleted_at`."""

    RECEIVED = 'received', 'Received'
    PROCESSING = 'processing', 'Processing'
    WAITING_FOR_CREDITS = 'waiting_for_credits', 'Waiting for credits'
    NEEDS_REVIEW = 'needs_review', 'Needs review'
    PROCESSED = 'processed', 'Processed'
    FAILED = 'failed', 'Failed'


#: Statuses in which the AI pipeline still owns the receipt (user edits of extracted fields are
#: refused while it does, so they cannot race the result being applied).
IN_PROGRESS_STATUSES = (
    ReceiptStatus.RECEIVED,
    ReceiptStatus.PROCESSING,
    ReceiptStatus.WAITING_FOR_CREDITS,
)

#: Statuses that are settled: nothing is going to change them without the user acting.
SETTLED_STATUSES = (ReceiptStatus.NEEDS_REVIEW, ReceiptStatus.PROCESSED, ReceiptStatus.FAILED)


class FailureReason(models.TextChoices):
    MULTIPLE_RECEIPTS = 'multiple_receipts', 'Multiple receipts in one file'
    NOT_A_RECEIPT = 'not_a_receipt', 'Not a receipt or invoice'
    UNREADABLE = 'unreadable', 'Unreadable file'
    UNSUPPORTED_TYPE = 'unsupported_type', 'Unsupported file type'
    TOO_LARGE = 'too_large', 'File too large'
    EXTRACTION_ERROR = 'extraction_error', 'Extraction error'


class ReceiptSource(models.TextChoices):
    EMAIL = 'email', 'Email'
    UPLOAD = 'upload', 'Upload'
    API = 'api', 'API'


class MergeKind(models.TextChoices):
    """How a receipt with several pages came to be: `''` (never merged), `auto` (found by
    `services.auto_merge`) or `manual` (the user merged them)."""

    NONE = '', 'Not merged'
    AUTO = 'auto', 'Merged automatically'
    MANUAL = 'manual', 'Merged by hand'


class DocumentType(models.TextChoices):
    RECEIPT = 'receipt', 'Receipt'
    INVOICE = 'invoice', 'Invoice'


#: The fields that make a receipt *Processed* when all are set; any missing -> Needs review.
REQUIRED_FIELDS = ('vendor', 'amount', 'receipt_date')

#: The fields the AI fills and the user may edit (and which `user_edited_fields` can name). `notes`
#: is deliberately not here: it is the user's alone.
EXTRACTED_FIELDS = (
    'vendor',
    'amount',
    'currency',
    'receipt_date',
    'document_type',
    'document_number',
    'payment_method',
    'category',
)


class Receipt(KeptOriginal):
    """One receipt or invoice: one stored file (an upload, an API upload, an email attachment, or
    an email body) and what was extracted from it.

    `receipt_date` is the date on the document; `created_at` is when the row was added -- they
    differ whenever a receipt is emailed days later. A receipt is *Processed* only when `vendor`,
    `amount` and `receipt_date` are all set (they are nullable/blank until then).

    Processing state: `attempt_id` identifies one paid extraction; a charge is recorded in
    `charged_attempt_id`, so an at-least-once re-run of the same attempt never charges twice, and
    a user re-run takes a fresh `attempt_id` (and is charged again). `credits_charged` is what the
    *current* attempt cost (the refund amount); `attempts` counts failed AI tries of the current
    attempt for the retry limit.
    """

    objects: ClassVar['Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]
    # The reverse accessor of `ReceiptPage.receipt`, declared for the type checker.
    pages: ClassVar['Manager']

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = cast(
        'User',
        models.ForeignKey(
            settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='receipts'
        ),
    )
    user_id: UUID
    inbound_email = cast(
        'InboundEmail | None',
        models.ForeignKey(
            InboundEmail,
            null=True,
            blank=True,
            on_delete=models.SET_NULL,
            related_name='receipts',
        ),
    )
    inbound_email_id: UUID | None
    source = cast(
        str,
        models.CharField(
            max_length=16, choices=ReceiptSource.choices, default=ReceiptSource.UPLOAD
        ),
    )

    # -- The stored file ----------------------------------------------------------------------
    original_filename = cast(str, models.CharField(max_length=255, blank=True, default=''))
    content_type = cast(
        str,
        models.CharField(
            max_length=100,
            blank=True,
            default='',
            help_text='Detected from the file contents (the claimed type is never trusted).',
        ),
    )
    file_key = cast(str, models.CharField(max_length=512, blank=True, default=''))
    preview_key = cast(
        str,
        models.CharField(
            max_length=512,
            blank=True,
            default='',
            help_text='A JPEG rendering, for a HEIC original browsers cannot show.',
        ),
    )
    size_bytes = cast(int, models.PositiveBigIntegerField(default=0))
    preview_size_bytes = cast(int, models.PositiveBigIntegerField(default=0))
    sha256 = cast(str, models.CharField(max_length=64, blank=True, default=''))
    upload_checksum_sha256 = cast(
        str,
        models.CharField(
            max_length=64,
            blank=True,
            default='',
            help_text='The base64 SHA-256 the client declared (and signed into the presigned '
            'PUT) for a direct upload.',
        ),
    )
    uploaded = cast(
        bool,
        models.BooleanField(
            default=True,
            help_text='False while a direct upload is in progress; the file is not billed or '
            'processed until it is completed.',
        ),
    )

    # -- State --------------------------------------------------------------------------------
    status = cast(
        str,
        models.CharField(
            max_length=24, choices=ReceiptStatus.choices, default=ReceiptStatus.RECEIVED
        ),
    )
    failure_reason = cast(
        str,
        models.CharField(max_length=24, choices=FailureReason.choices, blank=True, default=''),
    )

    # -- Extracted (and user-editable) fields -------------------------------------------------
    # `vendor` is the text everything reads (search, duplicates, the CSV, the API, the pages); it is
    # kept equal to `vendor_ref.name` by `services.vendors`, processing and `update_receipt`.
    vendor = cast(str, models.CharField(max_length=255, blank=True, default=''))
    vendor_ref = cast(
        'Vendor | None',
        models.ForeignKey(
            Vendor,
            null=True,
            blank=True,
            # RESTRICT, not PROTECT: a vendor that still has receipts can only go through a merge,
            # but deleting the user still cascades through both tables.
            on_delete=models.RESTRICT,
            related_name='receipts',
        ),
    )
    vendor_ref_id: int | None
    vendor_extracted = cast(
        str,
        models.CharField(
            max_length=255,
            blank=True,
            default='',
            # A database default as well, so the container still serving while this migration
            # runs (it doesn't know the column) can keep inserting receipts.
            db_default='',
            help_text='The vendor name as the AI read it, before matching it to a vendor.',
        ),
    )
    amount = cast(
        'Decimal | None',
        models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True),
    )
    currency = cast(str, models.CharField(max_length=3, blank=True, default=''))
    receipt_date = cast('date | None', models.DateField(null=True, blank=True))
    document_type = cast(
        str,
        models.CharField(max_length=16, choices=DocumentType.choices, blank=True, default=''),
    )
    document_number = cast(str, models.CharField(max_length=100, blank=True, default=''))
    payment_method = cast(
        str,
        models.CharField(
            max_length=100,
            blank=True,
            default='',
            help_text='Never more than the last 4 digits of a card or account number.',
        ),
    )
    category = cast(
        'ReceiptCategory | None',
        models.ForeignKey(
            ReceiptCategory,
            null=True,
            blank=True,
            on_delete=models.SET_NULL,
            related_name='receipts',
        ),
    )
    category_id: int | None

    # -- Set by the user only -----------------------------------------------------------------
    notes = cast(
        str,
        models.TextField(
            blank=True,
            default='',
            validators=[MaxLengthValidator(MAX_NOTES_LENGTH)],
            help_text='Free-form notes. Never filled in or touched by the AI, nor by a re-run.',
        ),
    )

    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))
    updated_at = cast(datetime, models.DateTimeField(auto_now=True))

    # -- Processing ---------------------------------------------------------------------------
    user_edited_fields = cast(
        list[str],
        models.JSONField(
            default=list,
            blank=True,
            help_text='Extracted fields the user changed by hand; a re-run never overwrites them.',
        ),
    )
    ai_result = cast(
        'dict | None',
        models.JSONField(null=True, blank=True, help_text='The last validated AI response.'),
    )
    ai_confidence = cast('float | None', models.FloatField(null=True, blank=True))
    attempt_id = cast(UUID, models.UUIDField(default=uuid.uuid4, editable=False))
    attempts = cast(int, models.PositiveSmallIntegerField(default=0))
    next_attempt_at = cast(
        'datetime | None',
        models.DateTimeField(
            null=True, blank=True, help_text='When to retry after a transient AI failure.'
        ),
    )
    processing_started_at = cast(
        'datetime | None',
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='When a worker claimed it; `retry_due` recovers a receipt stuck here.',
        ),
    )
    charged_attempt_id = cast(
        'UUID | None',
        models.UUIDField(null=True, blank=True, help_text='The attempt_id that has been paid for.'),
    )
    credits_charged = cast(
        int,
        models.PositiveIntegerField(
            default=0, help_text='What the current attempt cost, i.e. what a refund returns.'
        ),
    )
    refunded_at = cast('datetime | None', models.DateTimeField(null=True, blank=True))
    processed_at = cast('datetime | None', models.DateTimeField(null=True, blank=True))
    last_error = cast(str, models.CharField(max_length=255, blank=True, default=''))

    # -- Other --------------------------------------------------------------------------------
    possible_duplicate_of = cast(
        'Receipt | None',
        models.ForeignKey(
            'self',
            null=True,
            blank=True,
            on_delete=models.SET_NULL,
            related_name='possible_duplicates',
        ),
    )
    possible_duplicate_of_id: UUID | None
    duplicate_dismissed = cast(bool, models.BooleanField(default=False))
    deleted_at = cast(
        'datetime | None',
        models.DateTimeField(null=True, blank=True, help_text='Set while the receipt is in Trash.'),
    )

    # -- Pages (issue #383) -------------------------------------------------------------------
    # The file above is page 1; the other pages of a merged receipt are `ReceiptPage` rows.
    page_count = cast(
        int,
        models.PositiveSmallIntegerField(
            default=1,
            db_default=1,
            help_text='How many files (pages) the receipt has: 1, or more once receipts were '
            'merged. Kept in step with `ReceiptPage` by `services.merging`.',
        ),
    )
    merge_kind = cast(
        str,
        models.CharField(
            max_length=8,
            choices=MergeKind.choices,
            blank=True,
            default='',
            db_default='',
            help_text='How the pages came together (empty while it has one page).',
        ),
    )
    merged_at = cast(
        'datetime | None',
        models.DateTimeField(null=True, blank=True, help_text='When it last absorbed a receipt.'),
    )
    merge_seen_at = cast(
        'datetime | None',
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='When the owner looked at (or dismissed the notice of) an automatic merge.',
        ),
    )
    last_page_at = cast(
        'datetime | None',
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='When the newest page was added to the receipt (its source receipt was '
            'created): what the automatic merge measures "close in time" from.',
        ),
    )
    image_edit = cast(
        dict,
        models.JSONField(
            default=dict,
            db_default={},
            blank=True,
            help_text="How the receipt's own file (page 1) is cropped and rotated for display and "
            'for the AI (issue #385): `{"quarter": 0-3, "fine": -45..45, "crop": [x, y, w, h]}`, '
            'or empty for none. The stored file never changes. See `services.image_edit`.',
        ),
    )
    auto_crop_checked = cast(
        bool,
        models.BooleanField(
            default=False,
            db_default=False,
            help_text="Auto-crop (issue #388) was tried for the receipt's own file (page 1), "
            'whatever came of it: a retry, a re-run, a merge or a split never tries the same '
            'file twice. It travels with the file when the pages are put in another order.',
        ),
    )
    auto_crop_requested = cast(
        bool,
        models.BooleanField(
            default=False,
            db_default=False,
            help_text='Whether the receipt was added with auto-crop on: the choice of that upload '
            "(the upload page's checkbox, the API's `auto_crop`) or, for an email, the "
            "account's setting then. Read when the receipt is first processed.",
        ),
    )
    shrink_requested = cast(
        bool,
        models.BooleanField(
            default=False,
            db_default=False,
            help_text='Whether the receipt came in while its account had "shrink new files" on '
            '(issue #391): its files are then shrunk by themselves once it has been read. '
            'Receipts stored before keep theirs until they are shrunk by hand.',
        ),
    )
    merge_blocked = cast(
        bool,
        models.BooleanField(
            default=False,
            db_default=False,
            help_text='Set once the user split pages out of it (or out of which it was split): '
            'the automatic merge never touches it again.',
        ),
    )

    first_page_origin = cast(
        dict,
        models.JSONField(
            default=dict,
            db_default={},
            blank=True,
            help_text='What the receipt that owns page 1 looked like before it was merged '
            '(`services.merging.snapshot`), empty until the first merge. It travels with the file '
            'when the pages are put in another order (`services.page_order`), like '
            '`ReceiptPage.origin`.',
        ),
    )
    first_page_source_id = cast(
        'UUID | None',
        models.UUIDField(
            null=True,
            blank=True,
            db_default=None,
            db_index=True,
            help_text='The id of the receipt page 1 was before it was merged, when that is not '
            'this receipt (a page moved to the front by reordering). Like '
            '`ReceiptPage.source_receipt_id`: a link that still has it finds this receipt '
            '(`services.pages.folded_into`).',
        ),
    )

    class Meta:
        indexes = [
            models.Index(fields=['user', 'status']),
            models.Index(fields=['user', 'receipt_date']),
            models.Index(fields=['user', 'created_at']),
            models.Index(fields=['sha256']),
            models.Index(fields=['status', 'next_attempt_at']),
            models.Index(fields=['deleted_at']),
            # What `services.vendors.unlinked_receipts` reads (hourly): empty once every receipt
            # with a vendor text is linked, so the job costs one index probe.
            models.Index(
                fields=['user'],
                condition=Q(vendor_ref__isnull=True) & ~Q(vendor=''),
                name='receipts_unlinked_vendor',
            ),
        ]
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f'{self.vendor or self.original_filename or self.id} ({self.status})'

    @property
    def retry_scheduled(self) -> bool:
        """A try at reading it failed in a way that may work later (a timeout, a malformed AI
        reply) and `retry_due` will try again at `next_attempt_at`: the claim clears that field,
        so on a `received` receipt it is only ever set by `processing._transient_failure`."""
        return self.status == ReceiptStatus.RECEIVED and self.next_attempt_at is not None

    @property
    def missing_required_fields(self) -> list[str]:
        """Which of vendor, amount and receipt date are still unset."""
        return [
            name for name in REQUIRED_FIELDS if getattr(self, name) in (None, '')
        ]  # an amount of 0.00 is a value, not a missing one
