"""`GET /api/notes/settings`: what notes cost, how many free slots the caller has used and the
rules for images. `PATCH` changes the one setting that is the caller's own."""

from apps.core.services.retention import retention_days

from .. import services
from ..models import NotesAccount, NotesSettings
from ..schemas import NoteSettingsSchema, NoteSettingsUpdateSchema
from ..services import storage
from ..services.accounts import get_account, set_shrink_new_images, shrinks_new_images
from .common import charge
from .router import router


def _settings(user) -> dict:
    config = NotesSettings.load()
    # Read, never created: asking for the settings doesn't make a Notes account.
    account = NotesAccount.objects.filter(user=user).first()
    return {
        'free_notes': config.free_notes,
        'free_notes_used': services.free_slots_used(user),
        'creation_price': config.creation_price,
        'renewal_price': config.renewal_price,
        'renewal_days': config.renewal_days,
        'next_note_cost': services.quote_create(user),
        'trash_days': config.trash_days,
        'images_available': storage.is_configured(),
        'storage_paused': account is not None and account.is_frozen,
        'max_image_bytes': config.max_image_bytes,
        'max_images_per_note': config.max_images_per_note,
        'allowed_image_types': config.image_types(),
        'shrink_new_images': shrinks_new_images(user.pk),
        'original_retention_days': retention_days(),
    }


@router.get('/settings', response=NoteSettingsSchema)
def get_settings(request):
    """The prices and limits that apply to the caller, and what the next note would cost
    (`next_note_cost`: 0 while a free slot is open) -- the number to send as `expected_cost`."""
    return _settings(request.auth)


@router.patch('/settings', response=NoteSettingsSchema)
def update_settings(request, payload: NoteSettingsUpdateSchema):
    """Change whether new images are shrunk (`shrink_new_images`). The value you already have, or
    an empty body, changes nothing and spends none of `NOTES_EDIT_USER`."""
    wanted = payload.shrink_new_images
    if wanted is not None and wanted != shrinks_new_images(request.auth.pk):
        charge(request, 'NOTES_EDIT_USER')
        set_shrink_new_images(get_account(request.auth), wanted)
    return _settings(request.auth)
