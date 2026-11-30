"""W-9 Tracker's services: the one place its rules live (the web views, and later an API, call
these). See each module's docstring: `uploads` (direct-to-S3), `actions` (fill in a W-9, file it
under a vendor, mark it sent, the Trash, read it again), `ai`, `documents` and `processing` (reading a W-9
with the AI), `decisions` (1099 decisions), `listing` (the dashboard's lists), `vendors` (the apps' vendor
hooks and the vendor pages), `metering` (storage billing and what waits for credits)."""

from .accounts import add_stored_bytes, get_account, is_frozen
from .actions import (
    check_reprocess,
    check_update_w9,
    clean_fields,
    clean_tin_last4,
    fill_in_myself,
    mark_many_sent,
    mark_sent,
    mark_unsent,
    reprocess,
    resolve_vendor,
    restore,
    trash,
    update_w9,
)
from .decisions import (
    current_tax_year,
    decision_years,
    decisions_for,
    set_decision,
)
from .errors import (
    AccountFrozenError,
    BeingReadError,
    ChangedElsewhereError,
    DailyLimitExceededError,
    ReadingCostChangedError,
    StorageNotConfiguredError,
    UnknownVendorError,
)
from .files import (
    can_preview,
    download_name,
    download_url,
    preview_content_type,
    preview_name,
    preview_url,
)
from .lifecycle import purge_form, purge_trash
from .not_needed import is_not_needed, not_needed_ids, set_not_needed
from .uploads import (
    OWNER_UPLOAD_SOURCES,
    UploadTicket,
    abandon_upload,
    check_upload,
    complete_upload,
    start_upload,
)

__all__ = [
    'OWNER_UPLOAD_SOURCES',
    'AccountFrozenError',
    'BeingReadError',
    'ChangedElsewhereError',
    'DailyLimitExceededError',
    'ReadingCostChangedError',
    'StorageNotConfiguredError',
    'UnknownVendorError',
    'UploadTicket',
    'abandon_upload',
    'add_stored_bytes',
    'can_preview',
    'check_reprocess',
    'check_update_w9',
    'check_upload',
    'clean_fields',
    'clean_tin_last4',
    'complete_upload',
    'current_tax_year',
    'decision_years',
    'decisions_for',
    'download_name',
    'download_url',
    'fill_in_myself',
    'get_account',
    'is_frozen',
    'is_not_needed',
    'mark_many_sent',
    'mark_sent',
    'mark_unsent',
    'not_needed_ids',
    'preview_content_type',
    'preview_name',
    'preview_url',
    'reprocess',
    'purge_form',
    'purge_trash',
    'resolve_vendor',
    'restore',
    'set_decision',
    'set_not_needed',
    'start_upload',
    'trash',
    'update_w9',
]
