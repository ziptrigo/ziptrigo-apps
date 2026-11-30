from .contacts import contact_delete, contact_edit, contact_reorder, settings_page
from .dashboard import bulk_mark_sent, dashboard, w9_list
from .decisions import decision_set
from .detail import (
    detail,
    download,
    fill_in_form,
    reprocess_form,
    send_mark,
    send_unmark,
    trash_form,
)
from .exports import (
    export_csv,
    export_delete,
    export_detail,
    export_new,
    export_panel,
    export_part_download,
    exports_page,
)
from .inbox import inbox_regenerate, inbox_update
from .not_needed import not_needed_set
from .requests import (
    request_detail,
    request_edit,
    request_new,
    request_resend,
    request_revoke,
    requests_page,
)
from .shares import (
    share_detail,
    share_new,
    share_recipient_remove,
    share_resend,
    share_revoke,
    shares_page,
)
from .trash import delete_form_forever, restore_form, trash_page
from .uploads import upload_complete, upload_page, upload_start

__all__ = [
    'request_detail',
    'request_edit',
    'request_new',
    'request_resend',
    'request_revoke',
    'requests_page',
    'contact_delete',
    'contact_edit',
    'contact_reorder',
    'settings_page',
    'share_detail',
    'share_new',
    'share_recipient_remove',
    'share_resend',
    'share_revoke',
    'shares_page',
    'bulk_mark_sent',
    'dashboard',
    'inbox_regenerate',
    'inbox_update',
    'not_needed_set',
    'decision_set',
    'delete_form_forever',
    'export_csv',
    'export_delete',
    'export_detail',
    'export_new',
    'export_panel',
    'export_part_download',
    'exports_page',
    'detail',
    'download',
    'fill_in_form',
    'reprocess_form',
    'restore_form',
    'send_mark',
    'send_unmark',
    'trash_form',
    'trash_page',
    'upload_complete',
    'upload_page',
    'upload_start',
    'w9_list',
]
