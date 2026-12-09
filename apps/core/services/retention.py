"""How long the original of a shrunk file is kept: one site-wide setting (issues #391 and #403).

`CoreSettings.original_retention_days` (edited on the Core settings page of the admin, 0 to 365,
default 30; 0 = the original is deleted as soon as its file is shrunk, no undo) is read by every app
that shrinks files. Those apps register their kept originals in `apps.core.kept_originals`, and
changing the number goes through `set_retention`, which moves the `kept_until` of every original
kept now in every app, so it stays "when it was shrunk + the days".
"""

from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils import timezone

from apps.core import kept_originals
from apps.core.models import CoreSettings
from apps.core.models.settings import MAX_RETENTION_DAYS

RETENTION_MESSAGE = f'Keep originals for 0 to {MAX_RETENTION_DAYS} days.'


def retention_days() -> int:
    """The site's "Keep originals for" now."""
    return CoreSettings.load().original_retention_days


def locked_retention_days() -> int:
    """The site's "Keep originals for", read for computing a `kept_until` **inside the caller's
    transaction**: every app that stores a `kept_until` (Receipts now, To-do in PR 2) must use this
    and not `retention_days()`.

    On PostgreSQL the core row is read `FOR SHARE`: shrinks don't block each other, but one waits
    for a `set_retention` in progress (which holds `FOR UPDATE` and shifts only the rows it can
    see), and `set_retention` waits for shrinks that already read the old days, so a `kept_until`
    is never written from the old number after the shift ran. Elsewhere (SQLite has no row locks)
    it is a plain read.
    """
    CoreSettings.load()  # Make sure the row exists (outside the lock).
    if connection.vendor != 'postgresql':
        return retention_days()
    table = connection.ops.quote_name(CoreSettings._meta.db_table)  # ty: ignore[missing-attribute]
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT original_retention_days FROM {table} WHERE id = 1 FOR SHARE')
        return int(cursor.fetchone()[0])


def kept_original_count() -> int:
    """How many originals of shrunk files are kept now, in every app, for every user."""
    return sum(use.count_kept() for use in kept_originals.registered())


def originals_expiring(days: int, now: datetime | None = None) -> int:
    """How many originals kept now would be past their date if they were kept `days` days from
    when their file was shrunk instead of the site's current days: what lowering "Keep originals
    for" to `days` deletes at the next daily run (every kept original for 0)."""
    shift = days - retention_days()
    if shift >= 0 and days:
        return 0
    cutoff = (now or timezone.now()) - timedelta(days=shift)
    return sum(use.count_expiring(cutoff) for use in kept_originals.registered())


def set_retention(days: int) -> int | None:
    """Make `days` the site's "Keep originals for" (the admin's Core settings page). `None` when
    it was already that; else how many kept originals were moved. The originals kept now follow:
    each `kept_until` moves by the difference (each app's `shift`, one `UPDATE` per table), so it
    stays "when it was shrunk + the days"; one whose time has then passed goes at the next run of
    the app's daily job (with 0, every one of them).

    The `UPDATE`s touch every user's kept originals and hold their row locks until the caller's
    transaction commits (the admin's change view is one), so a shrink, undo or merge of one of
    those files waits for it: an admin save, rare and short.

    Raises:
        ValidationError: `days` outside 0 to `MAX_RETENTION_DAYS`.
    """
    if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= MAX_RETENTION_DAYS:
        raise ValidationError({'original_retention_days': RETENTION_MESSAGE})
    CoreSettings.load()  # Make sure the row exists before locking it.
    with transaction.atomic():
        # Locked, so two saves at once each move the kept originals by what they really change.
        config = CoreSettings.objects.select_for_update().get(pk=1)
        shift = days - config.original_retention_days
        if not shift:
            return None
        config.original_retention_days = days
        config.save(update_fields=['original_retention_days'])
        delta = timedelta(days=shift)
        moved = sum(use.shift(delta) for use in kept_originals.registered())
        for use in kept_originals.registered():
            if use.days_changed is not None:
                use.days_changed(days)
        return moved
