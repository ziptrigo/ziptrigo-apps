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


class W9NotNeeded(models.Model):
    """The user's note that a vendor does not need a W-9 (a corporation, a utility, a store: not
    every vendor does). A row means "not needed" until it is removed; **no row is the normal
    state**. Per vendor, not per tax year (a permanent preference; the 1099 decisions are the
    per-year part, see `W9Decision`).

    Effects: the vendor leaves the "Missing W-9" list and count, its "W-9" cell on the Vendors
    page says "Not needed" instead of "Missing" (a W-9 on file still shows as on file), and its
    card on the vendor's page says so and offers to undo it.

    It is a preference, **not a use of the vendor**: the row goes with the vendor (`CASCADE`),
    so it never blocks deleting it and is not counted by the vendors registry's guards. A merge
    keeps the kept vendor's flag, else takes one of the merged vendors' (see
    `apps.w9.services.vendors.reassign_w9`)."""

    objects: ClassVar['Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # The implicit auto primary key, which `ty` types as the `AutoField` itself.
    pk: int

    user = cast(
        'User',
        models.ForeignKey(
            settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='w9_not_needed'
        ),
    )
    user_id: UUID
    vendor = cast(
        'Vendor',
        models.ForeignKey(Vendor, on_delete=models.CASCADE, related_name='w9_not_needed'),
    )
    vendor_id: int
    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))

    class Meta:
        verbose_name = 'W-9 not needed'
        verbose_name_plural = 'W-9 not needed'
        constraints = [
            models.UniqueConstraint(fields=['user', 'vendor'], name='w9_not_needed_user_vendor'),
        ]

    def __str__(self) -> str:
        return f'{self.vendor_id}: W-9 not needed'
