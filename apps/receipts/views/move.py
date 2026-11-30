"""`POST /receipts/<id>/move/<target>/`: move the receipt's file to another product that can take
it in, "Move to W-9 Tracker" (issue #360, phase 5f; `services.move` has the rules and the order).

A plain POST from the confirmation modal (which posts the cost the user was shown as
`confirm_cost`), like the page's other actions: success is a flash and a redirect to the new item,
a refusal a flash back on the receipt (a 422 into the page's message slot for htmx).
"""

import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.billing.services import InsufficientCreditsError
from apps.core import ratelimit
from apps.core.document_targets import DocumentTargetRefused
from apps.core.htmx import hx_redirect, is_htmx

from ..services import AccountFrozenError
from ..services.move import check_move, move_receipt
from .common import message_response, owned_receipt

logger = logging.getLogger(__name__)

#: `Moved to X.` and what the user can do when the receipt itself could not be trashed.
_NOT_TRASHED = (
    'Moved to {name}, but this receipt could not be moved to the Trash. '
    'You can move it there yourself.'
)


def _fail(request, receipt, lines, *, top_up: bool = False) -> HttpResponse:
    if is_htmx(request):
        return message_response(request, lines, retarget='#receipt-form-msg', top_up=top_up)
    for line in [lines] if isinstance(lines, str) else lines:
        messages.error(request, line)
    return redirect('receipts:detail', receipt_id=receipt.pk)


def _confirmed_cost(request) -> int | None:
    """The cost the user confirmed in the modal, or `None` when none was sent (or it isn't a
    whole number)."""
    value = request.POST.get('confirm_cost', '').strip()
    return int(value) if value.isascii() and value.isdigit() and len(value) < 10 else None


@login_required
@require_POST
def move_to_target(request: AuthenticatedHttpRequest, receipt_id: str, target: str) -> HttpResponse:
    receipt = owned_receipt(request, receipt_id)

    # Every refusal that needs no write comes first, so a refused request spends no budget.
    try:
        plan = check_move(receipt, target, _confirmed_cost(request))
    except AccountFrozenError as exc:
        return _fail(request, receipt, exc.message, top_up=True)
    except InsufficientCreditsError:
        return _fail(
            request,
            receipt,
            "You don't have enough credits to read the file in the new place.",
            top_up=True,
        )
    except ValidationError as exc:
        return _fail(request, receipt, exc.messages)

    limited = ratelimit.hit_user(request.user, 'RECEIPTS_MOVE_USER')
    if not limited.allowed:
        return ratelimit.web_response(request, limited, retarget='#receipt-form-msg')

    try:
        result = move_receipt(receipt, plan)
    except DocumentTargetRefused as exc:
        return _fail(request, receipt, exc.message)
    except ValidationError as exc:
        return _fail(request, receipt, exc.messages)

    name = plan.target.name
    if result.trashed:
        messages.success(request, f'Moved to {name}.')
    else:
        messages.warning(request, _NOT_TRASHED.format(name=name))
    return hx_redirect(request, result.url)
