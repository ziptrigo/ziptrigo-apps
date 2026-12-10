from datetime import datetime
from decimal import Decimal
from typing import ClassVar, cast

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models

from apps.accounts.models import User


class NotesAccount(models.Model):
    """A user's Notes account, created lazily on first use through
    `apps.notes.services.accounts.get_account`.

    Its row is **the lock** every write that counts notes or free slots takes first
    (`services.accounts.lock_account`), so two creations can't both take the last free slot and one
    user's writes take turns. `renewal_warned_at` is when the renewal warning last went out.

    The images of the user's notes are billed by storage (issue #407, `services.metering`), with
    the same columns as To-do's and Receipts' accounts: `stored_bytes` x the shared storage price
    once a day (`accrued` carries the fraction), and `frozen_at` set when the balance can't cover
    it (**storage paused**, which is not a note being *locked* for an unpaid renewal).
    """

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    user = cast(
        'User',
        models.OneToOneField(
            settings.AUTH_USER_MODEL,
            on_delete=models.CASCADE,
            primary_key=True,
            related_name='notes_account',
        ),
    )
    renewal_warned_at = cast(datetime | None, models.DateTimeField(null=True, blank=True))
    shrink_new_images = cast(
        bool,
        models.BooleanField(
            default=True,
            db_default=True,
            help_text='New images are shrunk after upload: the preset of the "Shrink images" box '
            'of the editor.',
        ),
    )
    stored_bytes = cast(
        int,
        models.PositiveBigIntegerField(
            default=0,
            db_default=0,
            help_text='Everything stored for this account and billed: the uploaded images of '
            'every note, trashed ones included until they are deleted for good.',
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
            'takes whole credits); see apps.notes.services.metering.',
        ),
    )
    billed_days = cast(int, models.PositiveIntegerField(default=0, db_default=0))
    frozen_at = cast(
        datetime | None,
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='Set when image storage could not be paid for; cleared on top-up.',
        ),
    )
    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))

    def __str__(self) -> str:
        return f'Notes account of {self.user}'

    @property
    def is_frozen(self) -> bool:
        return self.frozen_at is not None
