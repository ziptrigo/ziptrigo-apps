"""Errors the vendor services raise besides Django's `ValidationError`."""

from django.core.exceptions import ValidationError

from ..models import Vendor


class VendorNameTaken(ValidationError):
    """Another vendor already has that name (or one with the same key). `other` is that vendor, so
    the caller can offer to merge into it."""

    def __init__(self, other: Vendor) -> None:
        super().__init__(f'You already have a vendor called {other.name}.')
        self.other = other
