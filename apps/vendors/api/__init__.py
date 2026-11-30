"""The shared vendors JWT API (`/api/vendors/`, issue #360 phase 5e): the user's vendor list that
Receipts and W-9 Tracker (and any app that registers a `VendorUse`) file things under -- list,
read, rename or vet, merge, delete, the vendor field's suggestions, a read-only lookup by name and
a vendor's activity in a year -- logged-in users only, calling the same `apps.vendors.services` the
Vendors pages do. It supersedes `/api/receipts/vendors`. See `common.py` for the status codes.
"""

from . import finding as _finding  # noqa: F401 -- imported for its side effect (registers endpoints)
from . import vendors as _vendors  # noqa: F401 -- same
from .router import router

__all__ = ['router']
