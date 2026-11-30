import uuid
from datetime import datetime
from typing import TYPE_CHECKING, ClassVar, cast
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models

from apps.accounts.models import User

from ..limits import MAX_REPORT_DETAILS_LENGTH
from .request import W9Request

if TYPE_CHECKING:
    from django.db.models import Manager  # noqa: F401


class W9ReportReason(models.TextChoices):
    """Reasons on the public "report this request" form."""

    PHISHING = 'phishing', 'Phishing or scam'
    SPAM = 'spam', 'Spam'
    OTHER = 'other', 'Other'


class W9ReportStatus(models.TextChoices):
    """A report's review state: `PENDING` until staff act on it, then `ACTIONED` (its request was
    revoked) or `DISMISSED` (staff decided no action was needed)."""

    PENDING = 'pending', 'Pending'
    ACTIONED = 'actioned', 'Actioned'
    DISMISSED = 'dismissed', 'Dismissed'


class W9RequestReport(models.Model):
    """One "report this request" submission from the public page of a W-9 request (no login).
    `reporter_email` is optional; `reporter_ip` is the best-effort client address
    (`apps.core.services.client_ip`), kept 90 days for abuse handling. **The owner is never told a
    report exists, or who made it.** A copy of QR code sharing's reports."""

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = cast(
        'W9Request',
        models.ForeignKey(W9Request, on_delete=models.CASCADE, related_name='reports'),
    )
    request_id: UUID
    reason = cast(str, models.CharField(max_length=32, choices=W9ReportReason))
    details = cast(
        str,
        models.TextField(blank=True, default='', max_length=MAX_REPORT_DETAILS_LENGTH),
    )
    reporter_email = cast(str, models.EmailField(blank=True, default=''))
    reporter_ip = cast('str | None', models.GenericIPAddressField(null=True, blank=True))
    status = cast(
        str,
        models.CharField(max_length=16, choices=W9ReportStatus, default=W9ReportStatus.PENDING),
    )
    reviewed_by = cast(
        'User | None',
        models.ForeignKey(
            settings.AUTH_USER_MODEL,
            null=True,
            blank=True,
            on_delete=models.SET_NULL,
            related_name='+',
            help_text='The staff user who dismissed this report or revoked its request.',
        ),
    )
    reviewed_at = cast('datetime | None', models.DateTimeField(null=True, blank=True))
    resolution_note = cast(str, models.TextField(blank=True, default=''))
    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['request', 'status'], name='w9_req_report_request_idx'),
            models.Index(fields=['status', 'created_at'], name='w9_req_report_status_idx'),
        ]
        verbose_name = 'W-9 request report'
        verbose_name_plural = 'W-9 request reports'

    def __str__(self) -> str:
        return f'Report on {self.request_id} ({self.status})'


__all__ = ['W9ReportReason', 'W9ReportStatus', 'W9RequestReport']
