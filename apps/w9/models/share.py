import secrets
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar, cast
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from apps.accounts.models import User

from .form import W9Form

if TYPE_CHECKING:
    from django.db.models import Manager

#: Characters of a code (`secrets.token_urlsafe(16)`): 22.
CODE_BYTES = 16
#: What the admin shows of a code. A code is the capability to *ask* for the files (a code emailed
#: to a recipient is still needed to open them), but it is shown nowhere in full.
CODE_PREVIEW_LENGTH = 6


def new_code() -> str:
    return secrets.token_urlsafe(CODE_BYTES)


class ZipStatus(models.TextChoices):
    """The "download all" zip of a share, built lazily on first request (like file transfer's)."""

    NONE = 'none', 'Not built'
    BUILDING = 'building', 'Building'
    READY = 'ready', 'Ready'
    FAILED = 'failed', 'Failed'


class W9Share(models.Model):
    """W-9s sent to accounting (issue #360, phase 4): a link, `<BASE_URL>/w9s/<code>`, emailed to
    some people. The email never carries the files: the link opens a page that first emails the
    reader a code (only when the address is one of the share's recipients), and only then lists
    the files (W-9s carry taxpayer IDs).

    `code` is `secrets.token_urlsafe(16)`, never reused or edited, case-sensitive. A share works
    until `expires_at` (`W9Settings.share_days` after it was made) or `revoked_at` (final: make a
    new one). `forms` are the W-9s it holds; one trashed or deleted afterwards just stops being
    listed. The "download all" zip lives under the owner's storage prefix (`zip_key`) and is not
    billed."""

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = cast(
        'User',
        models.ForeignKey(
            settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='w9_shares'
        ),
    )
    user_id: UUID
    code = cast(
        str,
        models.CharField(max_length=32, unique=True, default=new_code, editable=False),
    )
    message = cast(
        str,
        models.TextField(
            blank=True,
            default='',
            db_default='',
            help_text="The owner's message to the people it was emailed to.",
        ),
    )
    # `ty` can't infer the many-to-many manager (`.add`, `.filter`) from the field.
    forms = cast(Any, models.ManyToManyField(W9Form, related_name='shares'))
    # Reverse accessors:
    recipients: ClassVar['Manager']
    downloads: ClassVar['Manager']
    expires_at = cast(datetime, models.DateTimeField())
    revoked_at = cast('datetime | None', models.DateTimeField(null=True, blank=True))
    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))

    zip_status = cast(
        str,
        models.CharField(
            max_length=10,
            choices=ZipStatus.choices,
            default=ZipStatus.NONE,
            db_default=ZipStatus.NONE,
        ),
    )
    zip_key = cast(str, models.CharField(max_length=255, blank=True, default='', db_default=''))
    zip_size_bytes = cast(int, models.PositiveBigIntegerField(default=0, db_default=0))
    zip_build_started_at = cast('datetime | None', models.DateTimeField(null=True, blank=True))
    #: Counts every change to what the zip must hold (a W-9 trashed, restored or deleted, a
    #: revoke), whatever `zip_status` is. A build reads it before it reads the W-9s and may mark
    #: its zip `ready` only while it is unchanged (`share_zip.build_share_zip`).
    zip_generation = cast(int, models.PositiveIntegerField(default=0, db_default=0))

    class Meta:
        verbose_name = 'W-9 share'
        ordering = ['-created_at']
        permissions = [('revoke_share', 'Can revoke W-9 shares from the admin')]
        indexes = [
            models.Index(fields=['user', '-created_at']),
            models.Index(fields=['expires_at']),
        ]

    def __str__(self) -> str:
        return f'Share {self.pk}'

    @property
    def code_preview(self) -> str:
        """The first characters of the code and `...`: all an admin page ever shows."""
        return f'{self.code[:CODE_PREVIEW_LENGTH]}...'

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    @property
    def is_expired(self) -> bool:
        return self.expires_at <= timezone.now()

    @property
    def is_active(self) -> bool:
        """Not revoked and not expired (whether it *works* also depends on its owner)."""
        return not self.is_revoked and not self.is_expired

    @property
    def state(self) -> str:
        """`revoked`, `expired` or `active`."""
        if self.is_revoked:
            return 'revoked'
        return 'expired' if self.is_expired else 'active'


class W9ShareRecipient(models.Model):
    """One person a share was emailed to. Unique per share ignoring case. `last_sent_at` is the
    claim a send or resend makes (the email task sends nothing when it no longer matches what the
    request claimed) and what the resend cooldown reads. The address is also who may ask for a
    code on the public page."""

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    share = cast(
        'W9Share',
        models.ForeignKey(W9Share, on_delete=models.CASCADE, related_name='recipients'),
    )
    share_id: UUID
    email = cast(str, models.EmailField(max_length=254))
    last_sent_at = cast('datetime | None', models.DateTimeField(null=True, blank=True))
    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))

    class Meta:
        ordering = ['created_at', 'pk']
        constraints = [
            models.UniqueConstraint(Lower('email'), 'share', name='w9_share_recipient_email'),
        ]

    def __str__(self) -> str:
        return self.email


class W9ShareDownload(models.Model):
    """One download through a share: a W-9's file, or the "download all" zip (`is_zip`). `label`
    is what it was called then (the W-9 may be gone later), `email` the verified address that
    asked, `ip` the visitor's address, which staff see and the daily `w9.purge_share_ips` job
    forgets after 90 days."""

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    share = cast(
        'W9Share',
        models.ForeignKey(W9Share, on_delete=models.CASCADE, related_name='downloads'),
    )
    share_id: UUID
    form = cast(
        'W9Form | None',
        models.ForeignKey(
            W9Form, null=True, blank=True, on_delete=models.SET_NULL, related_name='+'
        ),
    )
    is_zip = cast(bool, models.BooleanField(default=False, db_default=False))
    label = cast(str, models.CharField(max_length=255, blank=True, default='', db_default=''))
    email = cast(str, models.EmailField(max_length=254))
    ip = cast('str | None', models.GenericIPAddressField(null=True, blank=True))
    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['share', '-created_at'])]

    def __str__(self) -> str:
        return f'{self.email} downloaded {self.label or "a file"}'


__all__ = [
    'CODE_PREVIEW_LENGTH',
    'W9Share',
    'W9ShareDownload',
    'W9ShareRecipient',
    'ZipStatus',
    'new_code',
]
