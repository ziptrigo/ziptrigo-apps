"""The names a vendor is known by (its aliases, stored under a normalized key), and teaching them."""

from apps.accounts.models import User

from ..models import MAX_VENDOR_NAME_LENGTH, Vendor, VendorAlias
from .names import normalize_key


def vendor_for_key(user: User, key: str) -> Vendor | None:
    alias = VendorAlias.objects.select_related('vendor').filter(user=user, key=key).first()
    return alias.vendor if alias is not None else None


def ensure_alias(vendor: Vendor, key: str, name: str, source: str) -> bool:
    """Make `key` an alias of `vendor` if nobody has it yet. Returns whether `vendor` has it."""
    if not key:
        return False
    alias, _ = VendorAlias.objects.get_or_create(
        user_id=vendor.user_id,
        key=key,
        defaults={'vendor': vendor, 'name': name[:MAX_VENDOR_NAME_LENGTH], 'source': source},
    )
    return alias.vendor_id == vendor.pk


def is_own_name_key(vendor: Vendor, key: str) -> bool:
    """Whether `key` is the key of a *vetted* `vendor`'s own name: the one key teaching never takes
    from it (the user confirmed that name, and a rename to it is refused for anyone else)."""
    return vendor.vetted_at is not None and normalize_key(vendor.name) == key


def point_alias(vendor: Vendor, key: str, name: str, source: str) -> None:
    """Make `key` an alias of `vendor`, taking it over from whichever vendor had it, except from a
    vetted vendor whose own name it is (see `is_own_name_key`): it stays where it is."""
    if not key or ensure_alias(vendor, key, name, source):
        return
    held = (
        VendorAlias.objects.select_related('vendor').filter(user_id=vendor.user_id, key=key).first()
    )
    if held is None or is_own_name_key(held.vendor, key):
        return
    VendorAlias.objects.filter(pk=held.pk).update(vendor=vendor, source=source)


def teaches_extracted_name(user: User, extracted: str) -> bool:
    """Whether moving a receipt the AI read as `extracted` to another vendor teaches the matcher
    that name (`assign_vendor` does, unless a vetted vendor is called that: it keeps the name)."""
    key = normalize_key(extracted) if extracted else ''
    if not key:
        return False
    holder = vendor_for_key(user, key)
    return holder is None or not is_own_name_key(holder, key)
