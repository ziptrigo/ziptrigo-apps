from datetime import datetime
from decimal import Decimal
from typing import ClassVar, cast
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models

from apps.accounts.models import User


class W9Account(models.Model):
    """A user's W-9 Tracker account: the lock row every write that counts something takes first,
    and the storage-billing state. Created lazily on first use, through
    `apps.w9.services.accounts.get_account`.

    Storage is billed per account (`services.metering`), exactly like Receipts': `stored_bytes` x
    the shared storage price, once a day. `frozen_at` is set when the balance can't cover it;
    nothing is deleted while frozen, but uploads and downloads are refused, and the frozen days are
    never billed afterwards (unfreezing restarts the clock).
    """

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    user = cast(
        'User',
        models.OneToOneField(
            settings.AUTH_USER_MODEL,
            on_delete=models.CASCADE,
            primary_key=True,
            related_name='w9_account',
        ),
    )
    user_id: UUID

    sender_allowlist = cast(
        list[str],
        models.JSONField(
            default=list,
            db_default=[],
            blank=True,
            help_text='Accepted senders for W-9s sent by email: exact addresses and `*@domain` '
            'wildcards, lowercase. Empty accepts anyone.',
        ),
    )
    intake_window_started_at = cast(
        datetime | None,
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='Start of the current 24-hour window of the daily file cap; see '
            '`apps.w9.services.accounts.take_intake_slot`.',
        ),
    )
    intake_count = cast(
        int,
        models.PositiveIntegerField(
            default=0,
            db_default=0,
            help_text='W-9s started (uploaded or received by email) in the current 24-hour '
            'window. A counter on the account, not a count of W-9 rows, so deleting W-9s does '
            'not free up the cap.',
        ),
    )
    email_intake_count = cast(
        int,
        models.PositiveIntegerField(
            default=0,
            db_default=0,
            help_text='Of `intake_count`, the W-9s received by email in the current window. '
            'Email may take at most `W9Settings.max_email_files_per_day` of the shared slots, so '
            "a flood of mail cannot use up the uploads' allowance. Reset with the window.",
        ),
    )

    request_intake_count = cast(
        int,
        models.PositiveIntegerField(
            default=0,
            db_default=0,
            help_text='Of `intake_count`, the W-9s vendors started through request links in the '
            'current window. Request links may take at most '
            '`W9Settings.max_request_files_per_day` of the shared slots, so a link that is '
            "passed around cannot use up the uploads' allowance. Reset with the window.",
        ),
    )

    stored_bytes = cast(
        int,
        models.PositiveBigIntegerField(
            default=0,
            db_default=0,
            help_text='Every W-9 file stored for this account and billed, trashed ones included '
            'until they are purged.',
        ),
    )
    last_billed_at = cast(datetime | None, models.DateTimeField(null=True, blank=True))
    accrued = cast(
        Decimal,
        models.DecimalField(
            max_digits=14,
            decimal_places=6,
            default=Decimal('0'),
            db_default=Decimal('0'),
            help_text='Fractional credits owed but not yet spent (billing.spend_credits only '
            'takes whole credits); see apps.w9.services.metering.',
        ),
    )
    billed_days = cast(int, models.PositiveIntegerField(default=0, db_default=0))
    frozen_at = cast(
        datetime | None,
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='Set when storage could not be paid for; cleared on top-up.',
        ),
    )
    created_at = cast(datetime | None, models.DateTimeField(auto_now_add=True))

    class Meta:
        verbose_name = 'W-9 Tracker account'

    def __str__(self) -> str:
        return f'W-9 Tracker account of {self.user_id}'

    @property
    def is_frozen(self) -> bool:
        return self.frozen_at is not None
