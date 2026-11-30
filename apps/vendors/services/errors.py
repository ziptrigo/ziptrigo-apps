"""Errors the vendor services raise besides Django's `ValidationError`."""

from django.core.exceptions import ValidationError

from ..models import Vendor


class VendorNameTaken(ValidationError):
    """Another vendor already has that name (or one with the same key). `other` is that vendor, so
    the caller can offer to merge into it."""

    def __init__(self, other: Vendor) -> None:
        super().__init__(f'You already have a vendor called {other.name}.')
        self.other = other


class AliasTaken(VendorNameTaken):
    """A name typed as an alias already belongs to another vendor (as its name, or as one of the
    names it is known by). `other` is that vendor, so the caller can offer to merge."""

    def __init__(self, other: Vendor, alias: str) -> None:
        ValidationError.__init__(self, f'"{alias}" already belongs to your vendor {other.name}.')
        self.other = other
        self.alias = alias
