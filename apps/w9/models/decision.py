from datetime import datetime
from typing import TYPE_CHECKING, ClassVar, cast
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models

from apps.accounts.models import User
from apps.vendors.models import Vendor

if TYPE_CHECKING:
    from django.db.models import Manager

MAX_DECISION_NOTE_LENGTH = 500


class Decision(models.TextChoices):
    UNDECIDED = 'undecided', 'Not decided'
    NEEDED = 'needed', '1099 needed'
    NOT_NEEDED = 'not_needed', 'No 1099'


class W9Decision(models.Model):
    """Accounting's decision about one vendor for one tax year: does the vendor get a 1099?

    Per vendor per tax year, **not** per form: a vendor that sends a newer W-9 keeps its earlier
    decisions. A vendor with no row for a year is "not decided"; a row is kept only while it says
    something (a decision or a note), so setting a year back to "not decided" removes it.
    """

    objects: ClassVar['Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    user = cast(
        'User',
        models.ForeignKey(
            settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='w9_decisions'
        ),
    )
    user_id: UUID
    vendor = cast(
        'Vendor',
        models.ForeignKey(Vendor, on_delete=models.RESTRICT, related_name='w9_decisions'),
    )
    vendor_id: int
    tax_year = cast(int, models.PositiveSmallIntegerField())
    decision = cast(
        str,
        models.CharField(
            max_length=12,
            choices=Decision.choices,
            default=Decision.UNDECIDED,
            db_default=Decision.UNDECIDED,
        ),
    )
    note = cast(
        str,
        models.CharField(
            max_length=MAX_DECISION_NOTE_LENGTH, blank=True, default='', db_default=''
        ),
    )
    decided_at = cast('datetime | None', models.DateTimeField(null=True, blank=True))
    updated_at = cast(datetime, models.DateTimeField(auto_now=True))

    class Meta:
        verbose_name = '1099 decision'
        verbose_name_plural = '1099 decisions'
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'vendor', 'tax_year'], name='w9_decision_user_vendor_year'
            ),
        ]
        indexes = [models.Index(fields=['user', 'tax_year'])]

    def __str__(self) -> str:
        return f'{self.vendor_id} {self.tax_year}: {self.decision}'
