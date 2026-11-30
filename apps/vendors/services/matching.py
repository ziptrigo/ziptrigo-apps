"""Matching a name to one of the user's vendors, and creating one when nothing matches.

See the package docstring for the order. Receipts' `assign_vendor` (the user choosing a vendor for
a receipt) builds on `find_vendor`, `create_with_alias`, `vet_vendor` and `point_alias`."""

import difflib

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import User

from ..models import MAX_VENDOR_NAME_LENGTH, Vendor, VendorAlias, VendorAliasSource
from .aliases import ensure_alias, vendor_for_key
from .names import clean_name, normalize_key

#: A near match needs two keys at least this long (a short key differs by one letter from half the
#: dictionary) and a `difflib` ratio at least this high (`acme industries` / `acme industires`
#: is 0.93). Only ever tried against vetted vendors.
MIN_NEAR_LENGTH = 6
NEAR_RATIO = 0.92


def find_vendor(user: User, name: str, key: str, source: str) -> Vendor | None:
    """The vendor `name` is: the one holding its `key` as an alias, else the one called that
    (ignoring case). When those are two vendors the vetted one is, the key's holder if both or
    neither are. A vendor found by name gets the alias, tagged `source`, if nobody holds the key
    yet (a backfill leaves that out when another group claimed it first)."""
    by_key = vendor_for_key(user, key)
    by_name = Vendor.objects.filter(user=user, name__iexact=name).first()
    if by_key is None and by_name is not None:
        ensure_alias(by_name, key, name, source)
        return by_name
    if by_key is not None and by_name is not None and by_name.pk != by_key.pk:
        if by_name.vetted_at is not None and by_key.vetted_at is None:
            return by_name
    return by_key


def create_with_alias(user: User, name: str, key: str, *, vetted: bool, source: str) -> Vendor:
    """A new vendor and its first alias, in a savepoint. Losing a race (another receipt of the same
    email creating the same vendor at the same moment, or taking the key) is not an error: the
    winner's vendor is used. No lock is taken for this, so there is no new lock ordering against
    intake and metering."""
    try:
        with transaction.atomic():
            vendor = Vendor.objects.create(
                user=user, name=name, vetted_at=timezone.now() if vetted else None
            )
            VendorAlias.objects.create(user=user, vendor=vendor, key=key, name=name, source=source)
        return vendor
    except IntegrityError:
        existing = find_vendor(user, name, key, source)
        if existing is None:
            raise
        return existing


def _near_vetted_match(user: User, key: str) -> Vendor | None:
    """The one vetted vendor with a key within `NEAR_RATIO` of `key`, or `None` (none close
    enough, or several different vendors are: a guess between them is not worth making)."""
    if len(key) < MIN_NEAR_LENGTH:
        return None
    matcher = difflib.SequenceMatcher(autojunk=False)
    matcher.set_seq2(key)
    best: dict[int, float] = {}
    rows = VendorAlias.objects.filter(user=user, vendor__vetted_at__isnull=False).values_list(
        'vendor_id', 'key'
    )
    for vendor_id, other in rows:
        if len(other) < MIN_NEAR_LENGTH or other == key:
            continue
        matcher.set_seq1(other)
        if matcher.real_quick_ratio() < NEAR_RATIO or matcher.quick_ratio() < NEAR_RATIO:
            continue
        ratio = matcher.ratio()
        if ratio >= NEAR_RATIO and ratio > best.get(vendor_id, 0.0):
            best[vendor_id] = ratio
    if len(best) != 1:
        return None
    return Vendor.objects.filter(pk=next(iter(best))).first()


def match_vendor(user: User, name: str | None) -> Vendor | None:
    """The vendor a receipt read as `name` belongs to (see the module docstring for the order),
    creating an unvetted one when nothing matches. `None` when no name was read."""
    cleaned = clean_name(name)[:MAX_VENDOR_NAME_LENGTH]
    if not cleaned:
        return None
    key = normalize_key(cleaned)
    exact = find_vendor(user, cleaned, key, VendorAliasSource.EXTRACTED)
    if exact is not None and exact.vetted_at is not None:
        return exact
    near = _near_vetted_match(user, key)
    if near is not None:
        return near
    if exact is not None:
        return exact
    return create_with_alias(user, cleaned, key, vetted=False, source=VendorAliasSource.EXTRACTED)


def vet_vendor(vendor: Vendor) -> None:
    if vendor.vetted_at is None:
        now = timezone.now()
        Vendor.objects.filter(pk=vendor.pk, vetted_at__isnull=True).update(
            vetted_at=now, updated_at=now
        )
        vendor.vetted_at = now


def lookup_vendor(user: User, name: str | None) -> Vendor | None:
    """The vendor `name` would be matched to (`match_vendor`'s order: a vetted vendor by key or
    name, then a near match on a vetted vendor, then an unvetted one by key or name), or `None`
    when nothing matches -- **without creating or changing anything**, for an app that wants to
    *suggest* a vendor to the user rather than file under one (W-9 Tracker's vendor field)."""
    cleaned = clean_name(name)[:MAX_VENDOR_NAME_LENGTH]
    if not cleaned:
        return None
    key = normalize_key(cleaned)
    by_key = vendor_for_key(user, key)
    by_name = Vendor.objects.filter(user=user, name__iexact=cleaned).first()
    exact = by_key if by_key is not None else by_name
    if by_key is not None and by_name is not None and by_name.pk != by_key.pk:
        if by_name.vetted_at is not None and by_key.vetted_at is None:
            exact = by_name
    if exact is not None and exact.vetted_at is not None:
        return exact
    near = _near_vetted_match(user, key)
    return near if near is not None else exact
