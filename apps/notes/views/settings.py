"""The Notes Settings page (issue #407): "Shrink new images" and what the images use."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.billing.services import get_storage_price_per_gb_per_day
from apps.core.costs import daily_rate_text, daily_storage_rate
from apps.core.htmx import is_htmx
from apps.core.services.retention import retention_days

from ..forms import ShrinkSettingsForm
from ..models import NotesAccount
from ..services import get_account, storage
from ..services.accounts import set_shrink_new_images
from .common import form_error_lines, limited, refuse, render_page

SLOT = '#shrink-settings-msg'


def shrink_context(account: NotesAccount, *, saved: bool = False) -> dict:
    return {
        'shrink_new_images': account.shrink_new_images,
        'original_retention_days': retention_days(),
        'shrink_saved': saved,
    }


@login_required
@require_GET
@ensure_csrf_cookie
def settings_page(request: AuthenticatedHttpRequest) -> HttpResponse:
    account = get_account(request.user)
    rate = daily_storage_rate(account.stored_bytes, get_storage_price_per_gb_per_day())
    context = {
        **shrink_context(account),
        'images_available': storage.is_configured(),
        'stored_bytes': account.stored_bytes,
        'storage_daily_text': daily_rate_text(rate),
    }
    return render_page(request, 'notes/settings.html', context, nav='settings')


@login_required
@require_POST
def settings_images(request: AuthenticatedHttpRequest) -> HttpResponse:
    """Save "Shrink new images", on change. Validated first, then `NOTES_EDIT_USER`."""
    fallback = reverse('notes:settings')
    form = ShrinkSettingsForm(request.POST)
    if not form.is_valid():
        return refuse(request, form_error_lines(form), retarget=SLOT, fallback=fallback)
    if (response := limited(request, 'NOTES_EDIT_USER', retarget=SLOT)) is not None:
        return response
    account = set_shrink_new_images(
        get_account(request.user), form.cleaned_data['shrink_new_images']
    )
    if not is_htmx(request):
        messages.success(request, 'Saved.')
        return redirect(fallback)
    return render(
        request, 'notes/partials/settings_images.html', shrink_context(account, saved=True)
    )
