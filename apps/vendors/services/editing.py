"""What the user can do with the vendor list: rename, vet, merge and delete, and dropping the
unvetted vendors nothing uses any more.

**Lock order** (the one `CLAUDE.md` calls "Lock order" for vendors): the vendor rows first, with
`FOR NO KEY UPDATE` (still excludes other renames, merges and `drop_if_orphan`, but doesn't hold up an
app filing a row under the vendor, which takes `FOR KEY SHARE`), in id order; then each app's own
rows, through the `apps.vendors.registry` hooks. An app that locks one of its rows and *then* touches
a vendor (Receipts' `update_receipt` vetting the vendor a receipt moves to) takes the vendor lock
first for the same reason (`lock_vendor`). `drop_if_orphan` is the one place that is called with an
app's row lock held, so it takes the vendor with `SKIP LOCKED` and never waits.

Rename, merge and delete call the registered apps' hooks inside their transaction and do not catch
what they raise: the whole change rolls back.
"""

from collections.abc import Iterable

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import RestrictedError
from django.utils import timezone

from apps.accounts.models import User

from .. import registry
from ..models import Vendor, VendorAlias, VendorAliasSource
from .aliases import ensure_alias
from .errors import AliasTaken, VendorNameTaken
from .names import check_name, clean_name, normalize_key


def lock_vendor(vendor_id: int) -> Vendor | None:
    """Take the vendor row lock a rename or merge takes (`FOR NO KEY UPDATE`), for a caller that
    is about to update the vendor while holding one of its own rows' locks and so must take the
    vendor first. Call it inside the transaction the lock should last for.

    Returns the row as it is **now, under the lock**, or `None` when it is gone (merged away or
    deleted since the caller looked it up): the lock alone fails for nothing, so a caller that
    looked the vendor up earlier must use this answer, not its stale copy."""
    return Vendor.objects.select_for_update(no_key=True).filter(pk=vendor_id).first()


def drop_if_orphan(vendor_id: int | None) -> bool:
    """Delete the vendor if it is unvetted and no app uses it (no row of any registered app, live
    or in the Trash, references it). Returns whether it was deleted. A vendor the user vetted is
    theirs and stays.

    The vendor row is locked with `SKIP LOCKED`: callers hold an app's row lock (a receipt's),
    while a rename or a merge locks the vendor and then updates its rows, so waiting here could
    deadlock. A vendor somebody else has locked (or is filing a row under) is left alone; an orphan
    that survives is harmless: the next orphan check on it, or the user's own delete, removes it."""
    if vendor_id is None:
        return False
    try:
        with transaction.atomic():
            vendor = (
                Vendor.objects.select_for_update(skip_locked=True)
                .filter(pk=vendor_id, vetted_at__isnull=True)
                .first()
            )
            if vendor is None or registry.is_in_use(vendor.user_id, vendor.pk):
                return False
            vendor.delete()
    except RestrictedError:  # an app filed a row under it in the meantime
        return False
    return True


def _clash(user: User, name: str, key: str, exclude_pk: int) -> Vendor | None:
    """Another vendor of the user that already has `name` or its key."""
    other = Vendor.objects.filter(user=user, name__iexact=name).exclude(pk=exclude_pk).first()
    if other is not None:
        return other
    alias = (
        VendorAlias.objects.select_related('vendor')
        .filter(user=user, key=key)
        .exclude(vendor_id=exclude_pk)
        .first()
    )
    if alias is not None:
        return alias.vendor
    # A vendor with no alias row for its own name (an older row) still has that name's key.
    for pk, other_name in (
        Vendor.objects.filter(user=user).exclude(pk=exclude_pk).values_list('pk', 'name')
    ):
        if normalize_key(other_name) == key:
            return Vendor.objects.get(pk=pk)
    return None


def rename_vendor(vendor: Vendor, name: str, *, vetted: bool = True) -> Vendor:
    """Rename `vendor`: every row of an app that uses it shows the new name (the apps' `renamed`
    hooks). The old name stays one it is known by, and so does the new one, so receipts read under
    either keep matching it. `vetted`
    says whether the vendor is vetted afterwards (renaming is a confirmation, so by default it
    is).

    Raises:
        VendorNameTaken: another vendor has that name, or one with the same key (carrying that
            vendor, so the caller can offer to merge).
        ValidationError: the name is empty or too long.
    """
    cleaned = check_name(name)
    key = normalize_key(cleaned)
    with transaction.atomic():
        # `FOR NO KEY UPDATE`: still excludes other renames, merges and `drop_if_orphan`, but does
        # not hold up a receipt being filed under the vendor (that takes `FOR KEY SHARE`).
        locked = Vendor.objects.select_for_update(no_key=True).get(pk=vendor.pk)
        old_name = locked.name
        other = _clash(locked.user, cleaned, key, locked.pk)
        if other is not None:
            raise VendorNameTaken(other)

        now = timezone.now()
        locked.name = cleaned
        locked.vetted_at = (locked.vetted_at or now) if vetted else None
        try:
            with transaction.atomic():
                locked.save(update_fields=['name', 'vetted_at', 'updated_at'])
        except IntegrityError:  # another rename took the name between the check and the save
            other = _clash(locked.user, cleaned, key, locked.pk)
            if other is None:
                raise
            raise VendorNameTaken(other) from None
        if not ensure_alias(locked, key, cleaned, VendorAliasSource.USER):
            other = _clash(locked.user, cleaned, key, locked.pk)
            if other is None:
                raise IntegrityError('Could not claim the vendor name')
            raise VendorNameTaken(other)
        for use in registry.uses():
            use.renamed(locked, old_name)
    vendor.name = locked.name
    vendor.vetted_at = locked.vetted_at
    return vendor


#: The most other names (aliases besides the one for its own name) one vendor can have: what a
#: person types by hand stays far below it, and it bounds what a page or an API answer lists.
MAX_ALIASES_PER_VENDOR = 50

OWN_NAME_MESSAGE = "A vendor's own name can't be removed. Rename the vendor to change it."


def add_alias(vendor: Vendor, name: str) -> tuple[VendorAlias, bool]:
    """Make `name` a name `vendor` is known by, so anything read under it (a receipt, a W-9) is
    filed under this vendor from now on. Nothing already filed moves (only a rename or a merge
    does that). Returns the alias and whether it was added: a name the vendor is already known by
    (same key: case, punctuation and endings like `LLC` don't count) is not an error, it just is
    already there.

    Raises:
        AliasTaken: another vendor has that name or one with the same key (carrying that vendor,
            so the caller can offer to merge).
        ValidationError: the name is empty or too long, or the vendor has too many other names.
    """
    if not clean_name(name):
        raise ValidationError('Enter a name.')
    cleaned = check_name(name, 'The name')
    key = normalize_key(cleaned)
    with transaction.atomic():
        locked = lock_vendor(vendor.pk)
        if locked is None or locked.user_id != vendor.user_id:
            raise Vendor.DoesNotExist()
        existing = VendorAlias.objects.filter(user_id=locked.user_id, key=key).first()
        if existing is not None:
            if existing.vendor_id == locked.pk:
                return existing, False
            raise AliasTaken(Vendor.objects.get(pk=existing.vendor_id), cleaned)
        other = _clash(locked.user, cleaned, key, locked.pk)
        if other is not None:
            raise AliasTaken(other, cleaned)
        own_key = normalize_key(locked.name)
        others = VendorAlias.objects.filter(vendor=locked).exclude(key=own_key).count()
        if key != own_key and others >= MAX_ALIASES_PER_VENDOR:
            raise ValidationError(
                f'A vendor can have at most {MAX_ALIASES_PER_VENDOR} other names. Remove one first.'
            )
        try:
            with transaction.atomic():
                alias = VendorAlias.objects.create(
                    user_id=locked.user_id,
                    vendor=locked,
                    key=key,
                    name=cleaned,
                    source=VendorAliasSource.USER,
                )
        except IntegrityError:  # another vendor of the user took the key meanwhile
            holder = VendorAlias.objects.filter(user_id=locked.user_id, key=key).first()
            if holder is None:
                raise
            if holder.vendor_id == locked.pk:
                return holder, False
            raise AliasTaken(Vendor.objects.get(pk=holder.vendor_id), cleaned) from None
    return alias, key != own_key


def remove_alias(vendor: Vendor, alias_id: int) -> bool:
    """Stop `vendor` being known by one of its other names: what is read under it later is no
    longer matched to the vendor (what is already filed stays). Returns whether it was removed
    (an alias that is not the vendor's, or is already gone, changes nothing).

    Raises:
        ValidationError: it is the alias of the vendor's own name, which stays.
    """
    with transaction.atomic():
        locked = lock_vendor(vendor.pk)
        if locked is None or locked.user_id != vendor.user_id:
            raise Vendor.DoesNotExist()
        alias = VendorAlias.objects.filter(pk=alias_id, vendor=locked).first()
        if alias is None:
            return False
        if alias.key == normalize_key(locked.name):
            raise ValidationError(OWN_NAME_MESSAGE)
        alias.delete()
    return True


def set_vetted(user: User, ids: Iterable[int | str], vetted: bool) -> int:
    """Vet (or un-vet) the user's vendors with these ids. Returns how many changed.

    Raises:
        ValidationError: an id isn't one of the user's vendors.
    """
    try:
        wanted = {int(pk) for pk in ids}
    except TypeError, ValueError:
        raise ValidationError('Unknown vendor.') from None
    owned = Vendor.objects.filter(user=user, pk__in=wanted)
    if owned.count() != len(wanted):
        raise ValidationError('Unknown vendor.')
    now = timezone.now()
    if vetted:
        return owned.filter(vetted_at__isnull=True).update(vetted_at=now, updated_at=now)
    return owned.filter(vetted_at__isnull=False).update(vetted_at=None, updated_at=now)


def _used_by_text(uses: list[registry.VendorUse]) -> str:
    return ' and '.join(use.noun for use in uses)


def merge_vendors(keep: Vendor, others: Iterable[Vendor]) -> Vendor:
    """Merge `others` into `keep`: the rows of every app that uses them move to it (each app's
    `reassign` hook), their aliases and their names become names `keep` is known by, they are
    deleted, and `keep` is vetted. Done in one transaction under row locks (taken in id order, so two
    merges can't deadlock), the vendors first and then whatever each app locks.

    Each app's `merged` hook runs last, with what its `reassign` returned: Receipts re-checks the
    moved live receipts for duplicates, since "ACME" and "ACME Industrial Supply" are now one
    vendor. That is fine here, unlike for matching, because a merge is an explicit, retroactive
    user action.

    Raises:
        ValidationError: nothing to merge, a vendor isn't the same user's, or a row was filed
            under one of them while merging (try again).
    """
    other_ids = {other.pk for other in others} - {keep.pk}
    if not other_ids:
        raise ValidationError('Choose at least two vendors to merge.')
    with transaction.atomic():
        # `FOR NO KEY UPDATE`: excludes other merges, renames and `drop_if_orphan`, but a row
        # can still be filed under these vendors meanwhile (`FOR KEY SHARE`), which the delete
        # below then reports as "try again" instead of a bare foreign key error in that row's
        # own transaction.
        locked = {
            vendor.pk: vendor
            for vendor in Vendor.objects.select_for_update(no_key=True)
            .filter(user=keep.user, pk__in={keep.pk, *other_ids})
            .order_by('pk')
        }
        if len(locked) != len(other_ids) + 1:
            raise ValidationError('Unknown vendor.')
        target = locked[keep.pk]
        now = timezone.now()
        uses = registry.uses()
        sources = [locked[other_id] for other_id in sorted(other_ids)]
        moved = [use.reassign(target, sources) for use in uses]
        VendorAlias.objects.filter(vendor_id__in=other_ids).update(
            vendor=target, source=VendorAliasSource.MERGE
        )
        for other in sources:
            ensure_alias(target, normalize_key(other.name), other.name, VendorAliasSource.MERGE)
        try:
            with transaction.atomic():
                Vendor.objects.filter(pk__in=other_ids).delete()
        except RestrictedError:
            raise ValidationError(_just_filed(keep.user_id, other_ids)) from None
        if target.vetted_at is None:
            target.vetted_at = now
        target.save(update_fields=['vetted_at', 'updated_at'])
        for use, rows in zip(uses, moved, strict=True):
            use.merged(target, rows)
    keep.vetted_at = target.vetted_at
    return keep


def _just_filed(user_id, vendor_ids: set[int]) -> str:
    """The "try again" message of a merge that found a row filed under a merged vendor: it names the
    apps that have rows under them now, or is neutral when none does any more."""
    using = {
        use.label: use
        for found in registry.in_use(user_id, sorted(vendor_ids)).values()
        for use in found
    }
    if not using:
        return 'Something was just filed under one of these vendors. Try again.'
    singulars = ' or '.join(f'a {use.singular}' for use in using.values())
    return f'{singulars[0].upper()}{singulars[1:]} was just filed under one of these vendors. Try again.'


def delete_vendor(vendor: Vendor) -> None:
    """Delete a vendor that no app uses (no row of any registered app, live or in the Trash; its
    aliases go with it).

    Raises:
        ValidationError: it is still used; merge it into another vendor instead.
    """
    using = registry.in_use(vendor.user_id, [vendor.pk]).get(vendor.pk, [])
    if using:
        raise ValidationError(_still_used(vendor, using))
    try:
        with transaction.atomic():
            vendor.delete()
    except RestrictedError:  # an app filed a row under it between the check and the delete
        using = registry.in_use(vendor.user_id, [vendor.pk]).get(vendor.pk, [])
        if not using:
            raise ValidationError(
                f'{vendor.name} is still in use. '
                'Merge it into another vendor instead of deleting it.'
            ) from None
        raise ValidationError(_still_used(vendor, using)) from None


def _still_used(vendor: Vendor, using: list[registry.VendorUse]) -> str:
    return (
        f'{vendor.name} still has {_used_by_text(using)}. '
        'Merge it into another vendor instead of deleting it.'
    )
