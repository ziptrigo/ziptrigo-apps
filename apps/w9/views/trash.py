"""The Trash: trashed W-9s (still billed, restorable) until `W9Settings.trash_days` pass, when the
`purge_trash` job deletes them. "Delete forever" does it now.

Plain POST forms (a confirmation modal for the destructive one), not htmx: each ends in a redirect
with a flash message, which keeps the page's counts and empty state right.
"""

import logging
from datetime import timedelta
from math import ceil

from botocore.exceptions import BotoCoreError, ClientError
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core.htmx import hx_redirect

from ..forms import PAGE_SIZE
from ..models import W9Form, W9Settings
from ..services import StorageNotConfiguredError, purge_form, restore
from .common import owned_form, render_page

logger = logging.getLogger(__name__)


def _label(form: W9Form) -> str:
    return form.display_name


@login_required
@require_GET
@ensure_csrf_cookie
def trash_page(request: AuthenticatedHttpRequest) -> HttpResponse:
    config = W9Settings.load()
    queryset = (
        W9Form.objects.filter(user=request.user, uploaded=True, deleted_at__isnull=False)
        .select_related('vendor')
        .order_by('-deleted_at', '-pk')
    )
    page_obj = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get('page'))
    now = timezone.now()
    rows = []
    for form in page_obj.object_list:
        purge_at = form.deleted_at + timedelta(days=config.trash_days)
        days_left = max(ceil((purge_at - now).total_seconds() / 86400), 0)
        rows.append({'w9': form, 'days_left': days_left, 'label': _label(form)})
    return render_page(
        request,
        'w9/trash.html',
        {'rows': rows, 'page_obj': page_obj, 'trash_days': config.trash_days},
    )


@login_required
@require_POST
def restore_form(request: AuthenticatedHttpRequest, form_id: str) -> HttpResponse:
    form = owned_form(request, form_id, trashed=True)
    restore(form)
    messages.success(request, f'Restored {_label(form)}.')
    if request.POST.get('next') == 'detail':
        return hx_redirect(request, reverse('w9:detail', args=[form.pk]))
    return hx_redirect(request, reverse('w9:trash'))


@login_required
@require_POST
def delete_form_forever(request: AuthenticatedHttpRequest, form_id: str) -> HttpResponse:
    form = owned_form(request, form_id, trashed=True)
    label = _label(form)
    try:
        purged = purge_form(form)
    except StorageNotConfiguredError as exc:
        messages.error(request, exc.messages[0])
        return redirect('w9:trash')
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect('w9:trash')
    except ClientError, BotoCoreError:
        logger.exception('Could not delete W-9 %s forever', form.pk)
        messages.error(request, "We couldn't delete it just now. Try again in a moment.")
        return redirect('w9:trash')
    if not purged:
        # Restored meanwhile, or being read right now (the reading would write for a ghost).
        messages.error(
            request,
            f"{label} can't be deleted just now: it is being read, or is no longer in the "
            'Trash. Try again in a minute.',
        )
        return redirect('w9:trash')
    messages.success(request, f'Deleted {label} forever.')
    return redirect('w9:trash')
