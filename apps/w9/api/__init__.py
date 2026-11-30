"""The W-9 Tracker JWT API (`/api/w9/`, issue #360 phase 5d): the W-9s (list, read, edit, trash,
mark as sent, read again, the file), direct-to-S3 uploads, 1099 decisions and the "Missing W-9"
list, accounting contacts, sending W-9s to accounting, asking a vendor for a W-9, the file exports
and the CSV, the inbox address and the settings -- logged-in users only, calling the same
`apps.w9.services` the web pages do. See `router.py` for why the endpoint modules share one
`Router` instance, and `common.py` for the status codes.

The shared vendors (`/api/vendors/`) are a separate API.
"""

from . import contacts as _contacts  # noqa: F401 -- imported for its side effect (registers endpoints)
from . import decisions as _decisions  # noqa: F401 -- same
from . import exports as _exports  # noqa: F401 -- same
from . import forms as _forms  # noqa: F401 -- same
from . import inbox as _inbox  # noqa: F401 -- same
from . import not_needed as _not_needed  # noqa: F401 -- same
from . import requests as _requests  # noqa: F401 -- same
from . import settings as _settings  # noqa: F401 -- same
from . import shares as _shares  # noqa: F401 -- same
from . import uploads as _uploads  # noqa: F401 -- same
from .router import router

__all__ = ['router']
