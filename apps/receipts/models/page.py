import uuid
from datetime import datetime
from typing import TYPE_CHECKING, ClassVar, cast
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist
from django.db import models

from .inbound import InboundEmail
from .kept import KeptOriginal
from .receipt import Receipt

if TYPE_CHECKING:
    from django.db.models import Manager

#: The most pages (files) one receipt can have.
MAX_PAGES = 20


class ReceiptPage(KeptOriginal):
    """One more file of a merged receipt (issue #383). A receipt's own file (`Receipt.file_key`
    and its siblings) is **page 1**; the pages after it are these rows, numbered 2, 3, ... with no
    gaps (`number`, unique per receipt).

    A page is what was a receipt of its own before the merge, so it keeps what that receipt looked
    like in `origin` (its fields, its status, when it was created, its id): **split** turns the page
    back into a receipt with those details. The objects (`file_key`, `preview_key`) keep their
    keys and stay under the owner's prefix, and they are already counted in the account's
    `stored_bytes`: merging and splitting move rows, never bytes.

    Every column has a default as well as a database default (the container still serving while
    the migration runs does not know the table, but a later one must not break on old rows).
    """

    objects: ClassVar['Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    receipt = cast(
        'Receipt',
        models.ForeignKey(Receipt, on_delete=models.CASCADE, related_name='pages'),
    )
    receipt_id: UUID
    number = cast(
        int,
        models.PositiveSmallIntegerField(
            help_text='The page number: 2 or more (1 is the receipt).'
        ),
    )

    original_filename = cast(
        str, models.CharField(max_length=255, blank=True, default='', db_default='')
    )
    content_type = cast(
        str, models.CharField(max_length=100, blank=True, default='', db_default='')
    )
    file_key = cast(str, models.CharField(max_length=512, blank=True, default='', db_default=''))
    preview_key = cast(
        str,
        models.CharField(
            max_length=512,
            blank=True,
            default='',
            db_default='',
            help_text='A JPEG rendering, for a HEIC original browsers cannot show.',
        ),
    )
    size_bytes = cast(int, models.PositiveBigIntegerField(default=0, db_default=0))
    preview_size_bytes = cast(int, models.PositiveBigIntegerField(default=0, db_default=0))
    sha256 = cast(
        str,
        models.CharField(max_length=64, blank=True, default='', db_default='', db_index=True),
    )
    upload_checksum_sha256 = cast(
        str, models.CharField(max_length=64, blank=True, default='', db_default='')
    )

    origin = cast(
        dict,
        models.JSONField(
            default=dict,
            db_default={},
            blank=True,
            help_text='What the receipt this page came from looked like before the merge '
            '(`services.merging.snapshot`): what split gives it back.',
        ),
    )
    image_edit = cast(
        dict,
        models.JSONField(
            default=dict,
            db_default={},
            blank=True,
            help_text='How this page is cropped and rotated for display and for the AI (issue '
            '#385), as `Receipt.image_edit`. It belongs to the file, so it moves with the page.',
        ),
    )
    auto_crop_checked = cast(
        bool,
        models.BooleanField(
            default=False,
            db_default=False,
            help_text='Auto-crop (issue #388) was tried for this file, whatever came of it. It '
            'belongs to the file, so it moves with the page.',
        ),
    )
    source_receipt_id = cast(
        'UUID | None',
        models.UUIDField(
            null=True,
            blank=True,
            db_index=True,
            help_text='The id of the receipt this file was before it was merged (a plain id: that '
            'receipt is gone). A link or a client that still has it finds the merged receipt '
            '(`services.pages.folded_into`).',
        ),
    )
    inbound_email = cast(
        'InboundEmail | None',
        models.ForeignKey(
            InboundEmail,
            null=True,
            blank=True,
            on_delete=models.SET_NULL,
            related_name='receipt_pages',
            help_text='The email the file came in, so the stripped `.eml` is kept while any page '
            'or receipt needs it.',
        ),
    )
    inbound_email_id: UUID | None
    merged_at = cast(datetime, models.DateTimeField(auto_now_add=True))

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['receipt', 'number'], name='receipts_page_number')
        ]
        ordering = ['number']

    def __str__(self) -> str:
        return f'{self.receipt_id} page {self.number}'
