"""The read-only settings endpoint (`/api/w9/settings`): what W-9 Tracker costs and allows, and
where the caller's account stands. Nothing is created by asking (no W-9 Tracker account is made
for a user who never used it)."""

from apps.billing.services import get_balance

from ..limits import (
    MAX_CONTACTS_PER_USER,
    MAX_FORMS_PER_SHARE,
    MAX_OPEN_REQUESTS,
    MAX_RECIPIENTS_PER_SHARE,
)
from ..models import W9Account, W9Form, W9Settings
from ..schemas import W9SettingsSchema
from ..services import ai, current_tax_year
from ..services.storage import is_configured
from .router import router


@router.get('/settings', response=W9SettingsSchema)
def get_settings(request):
    """The prices, the limits and your account: read-only (the singleton is edited by staff)."""
    config = W9Settings.load()
    user = request.auth
    account = W9Account.objects.filter(user=user).only('stored_bytes', 'frozen_at').first()
    counts = W9Form.objects.filter(user=user, uploaded=True)
    return {
        'reading_enabled': ai.reading_enabled(config),
        'price_per_file': config.price_per_file,
        'export_price_per_file': config.export_price_per_file,
        'export_retention_days': config.export_retention_days,
        'export_part_bytes': config.export_part_bytes,
        'share_days': config.share_days,
        'request_days': config.request_days,
        'trash_days': config.trash_days,
        'max_file_bytes': config.max_file_bytes,
        'allowed_types': config.allowed_types_list(),
        'max_files_per_user_per_day': config.max_files_per_user_per_day,
        'max_forms_per_share': MAX_FORMS_PER_SHARE,
        'max_recipients_per_share': MAX_RECIPIENTS_PER_SHARE,
        'max_contacts': MAX_CONTACTS_PER_USER,
        'max_open_requests': MAX_OPEN_REQUESTS,
        'storage_configured': is_configured(),
        'frozen': account is not None and account.frozen_at is not None,
        'stored_bytes': 0 if account is None else account.stored_bytes,
        'form_count': counts.filter(deleted_at__isnull=True).count(),
        'trashed_count': counts.filter(deleted_at__isnull=False).count(),
        'credits_balance': get_balance(user),
        'tax_year': current_tax_year(user),
    }
