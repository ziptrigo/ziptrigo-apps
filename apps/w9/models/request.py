import uuid
from datetime import datetime
from typing import TYPE_CHECKING, ClassVar, cast
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.utils import timezone

from apps.accounts.models import User
from apps.vendors.models import Vendor

from ..limits import REQUEST_MESSAGE_MAX, REQUEST_VENDOR_NAME_MAX
from .form import W9Form
from .share import CODE_PREVIEW_LENGTH, new_code

if TYPE_CHECKING:
    from django.db.models import Manager  # noqa: F401


class W9Request(models.Model):
    """A W-9 asked of a vendor (issue #360, phase 5b): a link, `<BASE_URL>/w9r/<code>`, that the
    vendor opens to upload their W-9 straight into the owner's W-9 Tracker, with no account.

    `code` is `secrets.token_urlsafe(16)`, never reused or edited, case-sensitive. A request is
    **open** until it is fulfilled (`fulfilled_at`: the vendor's upload completed), revoked
    (`revoked_at`, final) or past `expires_at` (`W9Settings.request_days` after it was made).
    `vendor_name` is a copy of what the owner called the vendor, the name the page shows (the
    vendor row can be renamed or merged away; the request follows the vendor through a merge but
    keeps the wording). `email` is whom the link was emailed to, if anyone: the owner may just copy
    the link. `form` is the upload in flight and, once fulfilled, the W-9 it became (`SET_NULL`:
    the W-9 can be deleted for good, the request then still says it was fulfilled)."""

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = cast(
        'User',
        models.ForeignKey(
            settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='w9_requests'
        ),
    )
    user_id: UUID
    vendor = cast(
        'Vendor | None',
        models.ForeignKey(
            Vendor,
            null=True,
            blank=True,
            on_delete=models.SET_NULL,
            related_name='w9_requests',
            help_text='`SET_NULL`: only an open request is a use of the vendor (it blocks '
            'deleting it); an ended one keeps `vendor_name` and lets the vendor go.',
        ),
    )
    vendor_id: int | None
    vendor_name = cast(str, models.CharField(max_length=REQUEST_VENDOR_NAME_MAX))
    code = cast(
        str,
        models.CharField(max_length=32, unique=True, default=new_code, editable=False),
    )
    email = cast(
        str,
        models.EmailField(
            max_length=254,
            blank=True,
            default='',
            db_default='',
            help_text='Whom the link was emailed to (empty: the owner copied the link).',
        ),
    )
    message = cast(
        str,
        models.TextField(
            blank=True,
            default='',
            db_default='',
            max_length=REQUEST_MESSAGE_MAX,
            help_text="The owner's message to the vendor.",
        ),
    )
    expires_at = cast(datetime, models.DateTimeField())
    revoked_at = cast('datetime | None', models.DateTimeField(null=True, blank=True))
    fulfilled_at = cast(
        'datetime | None',
        models.DateTimeField(
            null=True, blank=True, help_text="When the vendor's upload completed."
        ),
    )
    form = cast(
        'W9Form | None',
        models.ForeignKey(
            W9Form,
            null=True,
            blank=True,
            on_delete=models.SET_NULL,
            related_name='requests',
            help_text="The vendor's upload: unfinished until `fulfilled_at`, then the W-9.",
        ),
    )
    form_id: UUID | None
    last_sent_at = cast(
        'datetime | None',
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='The claim a send or resend makes: the email task sends nothing when it '
            'no longer matches what the request claimed. Also what the resend cooldown reads.',
        ),
    )
    upload_starts = cast(
        int,
        models.PositiveIntegerField(
            default=0,
            db_default=0,
            help_text='Uploads the vendor started through this link, in all (a start that '
            'replaces an unfinished upload counts). Bounded by `limits.MAX_STARTS_PER_REQUEST`.',
        ),
    )
    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))

    class Meta:
        verbose_name = 'W-9 request'
        ordering = ['-created_at']
        permissions = [('revoke_request', 'Can revoke W-9 requests from the admin')]
        indexes = [
            models.Index(fields=['user', '-created_at']),
            models.Index(fields=['user', 'vendor']),
            models.Index(fields=['expires_at']),
        ]

    def __str__(self) -> str:
        return f'W-9 request {self.pk}'

    @property
    def code_preview(self) -> str:
        """The first characters of the code and `...`: all an admin page ever shows."""
        return f'{self.code[:CODE_PREVIEW_LENGTH]}...'

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    @property
    def is_fulfilled(self) -> bool:
        return self.fulfilled_at is not None

    @property
    def is_expired(self) -> bool:
        return self.expires_at <= timezone.now()

    @property
    def is_open(self) -> bool:
        """Not revoked, not fulfilled and not expired (whether the link *works* also depends on
        its owner and on storage)."""
        return not (self.is_revoked or self.is_fulfilled or self.is_expired)

    @property
    def state(self) -> str:
        """`revoked`, `fulfilled`, `expired` or `open`."""
        if self.is_revoked:
            return 'revoked'
        if self.is_fulfilled:
            return 'fulfilled'
        return 'expired' if self.is_expired else 'open'


class W9VendorEmail(models.Model):
    """The address a vendor's W-9 was last requested at, remembered per user and vendor so the
    next request is prefilled. A convenience row, **not a use of the vendor**: it is not counted
    by the vendors registry's guards, goes with the vendor when it is deleted, and a merge keeps
    the kept vendor's (else takes one of the merged ones')."""

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: uuid.UUID

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = cast(
        'User',
        models.ForeignKey(
            settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='w9_vendor_emails'
        ),
    )
    user_id: UUID
    vendor = cast(
        'Vendor',
        models.ForeignKey(Vendor, on_delete=models.CASCADE, related_name='w9_emails'),
    )
    vendor_id: int
    email = cast(str, models.EmailField(max_length=254))
    updated_at = cast(datetime, models.DateTimeField(auto_now=True))

    class Meta:
        verbose_name = "vendor's W-9 email"
        verbose_name_plural = "vendors' W-9 emails"
        constraints = [
            models.UniqueConstraint(fields=['user', 'vendor'], name='w9_vendor_email_user_vendor'),
        ]

    def __str__(self) -> str:
        return f'{self.email} ({self.vendor_id})'


__all__ = ['W9Request', 'W9VendorEmail']
