"""The 1099 decisions: accounting's call about a vendor for a tax year. Per vendor per year (not per
W-9: a newer W-9 keeps the earlier decisions), see `W9Decision`.

A year with no row is "not decided". Setting a year back to "not decided" removes its row unless it
has a note. Years that can be set: the current one and the four before it."""

from collections.abc import Iterable, Sequence

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.services.timezones import user_today
from apps.vendors.models import Vendor
from apps.vendors.services import lock_vendor

from ..models import MAX_DECISION_NOTE_LENGTH, Decision, W9Decision
from .actions import refuse_full_tin
from .errors import UnknownVendorError

#: How many tax years back (besides the current one) a decision can be set for.
YEARS_BACK = 4


def current_tax_year(user: User) -> int:
    """The tax year "now" is in, by the user's own calendar."""
    return user_today(user).year


def decision_years(year: int) -> list[int]:
    """The years a decision can be set for: `year` and the four before it, newest first."""
    return [year - back for back in range(YEARS_BACK + 1)]


def decisions_for(
    user: User, vendor_ids: Iterable[int], years: Sequence[int]
) -> dict[tuple[int, int], W9Decision]:
    """`{(vendor id, year): decision}` for the vendors and years, in one query."""
    rows = W9Decision.objects.filter(user=user, vendor_id__in=list(vendor_ids), tax_year__in=years)
    return {(row.vendor_id, row.tax_year): row for row in rows}


def set_decision(
    user: User, vendor: Vendor, tax_year: int, decision: str, note: str = ''
) -> W9Decision | None:
    """Record `decision` for `vendor` in `tax_year` (the row is created or updated). Returns it, or
    `None` when the year went back to "not decided" with no note (its row is removed).

    Raises:
        UnknownVendorError: the vendor isn't the user's, or is gone (merged away or deleted since
            it was looked up: it is read again under its lock).
        ValidationError: an unknown decision, a year that can't be set, or a note that is too long.
    """
    if vendor.user_id != user.pk:
        raise UnknownVendorError()
    if decision not in Decision.values:
        raise ValidationError({'decision': 'Choose 1099 needed, No 1099 or Not decided.'})
    if tax_year not in decision_years(current_tax_year(user)):
        raise ValidationError({'tax_year': 'Choose one of the last five years.'})
    note = ' '.join(note.split())
    if len(note) > MAX_DECISION_NOTE_LENGTH:
        raise ValidationError(
            {'note': f'Keep the note to {MAX_DECISION_NOTE_LENGTH} characters or fewer.'}
        )
    refuse_full_tin('note', note)
    with transaction.atomic():
        # Vendor first, then this app's rows: the order a merge of the vendor takes too.
        locked = lock_vendor(vendor.pk)
        if locked is None or locked.user_id != user.pk:
            raise UnknownVendorError()
        if decision == Decision.UNDECIDED and not note:
            W9Decision.objects.filter(user=user, vendor=vendor, tax_year=tax_year).delete()
            return None
        row, _ = W9Decision.objects.update_or_create(
            user=user,
            vendor=vendor,
            tax_year=tax_year,
            defaults={
                'decision': decision,
                'note': note,
                'decided_at': None if decision == Decision.UNDECIDED else timezone.now(),
            },
        )
        return row
