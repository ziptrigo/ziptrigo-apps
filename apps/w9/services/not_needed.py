"""Marking a vendor "W-9 not needed" (issue #381): not every vendor sends one (a corporation, a
utility, a store). A permanent preference per vendor, kept as a `W9NotNeeded` row, **not** per tax
year (the 1099 decisions are the per-year part).

What it does: the vendor leaves the "Missing W-9" list and its count, and its cell on the Vendors
page says "Not needed" while it has no W-9 on file. A W-9 on file still shows as on file. It is a
preference, not a use of the vendor: it never blocks deleting the vendor (see `W9NotNeeded`).

**Lock order**: the vendor row first (`lock_vendor`, the order a merge takes), then the row."""

from collections.abc import Iterable

from django.db import transaction
from django.db.models import Exists, OuterRef, QuerySet

from apps.accounts.models import User
from apps.vendors.models import Vendor
from apps.vendors.services import lock_vendor

from ..models import W9NotNeeded
from .errors import UnknownVendorError


def not_needed_ids(user: User, vendor_ids: Iterable[int]) -> set[int]:
    """Which of `vendor_ids` are marked "W-9 not needed", in one query."""
    return set(
        W9NotNeeded.objects.filter(user=user, vendor_id__in=list(vendor_ids)).values_list(
            'vendor_id', flat=True
        )
    )


def is_not_needed(user: User, vendor_id: int) -> bool:
    return W9NotNeeded.objects.filter(user=user, vendor_id=vendor_id).exists()


def with_not_needed(vendors: QuerySet) -> QuerySet:
    """`vendors` that are marked "W-9 not needed"."""
    marked = W9NotNeeded.objects.filter(vendor=OuterRef('pk'))
    return vendors.filter(Exists(marked))


def without_not_needed(vendors: QuerySet) -> QuerySet:
    """`vendors` that are not marked "W-9 not needed"."""
    marked = W9NotNeeded.objects.filter(vendor=OuterRef('pk'))
    return vendors.exclude(Exists(marked))


def set_not_needed(user: User, vendor: Vendor, not_needed: bool) -> bool:
    """Mark `vendor` "W-9 not needed" (or undo it). Idempotent. Returns whether anything changed.

    Raises:
        UnknownVendorError: the vendor isn't the user's, or is gone (merged away or deleted since
            it was looked up: it is read again under its lock).
    """
    if vendor.user_id != user.pk:
        raise UnknownVendorError()
    with transaction.atomic():
        locked = lock_vendor(vendor.pk)
        if locked is None or locked.user_id != user.pk:
            raise UnknownVendorError()
        if not_needed:
            _, created = W9NotNeeded.objects.get_or_create(user=user, vendor=locked)
            return created
        deleted, _ = W9NotNeeded.objects.filter(user=user, vendor=locked).delete()
        return deleted > 0
