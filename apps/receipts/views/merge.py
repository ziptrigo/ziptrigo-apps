"""Merging receipts and splitting them (issue #383): the dialogs and their actions.

- `merge_new` (`/receipts/merge/`): GET the dialog for the receipts in `ids` (a fragment fetched
  into `#merge-modal`, opened directly it goes to the dashboard), POST confirm it. The dialog lists
  the pages in order (the user reorders them), says whose details win and what the merged receipt
  will read, and offers to read it again with the AI (the normal re-run price, stated and posted
  back as `confirm_cost`: a changed price shows the new one and merges nothing).
- `merge_preview`: the "will read" block, refreshed as the choices change.
- `merge_pick` (`/receipts/<id>/merge/`): from a receipt's page, the list of receipts to merge it
  with (likely ones first, searchable).
- `split` (`/receipts/<id>/split/`): GET the dialog, POST take the ticked pages out.
- `reorder_pages` (`POST /receipts/<id>/pages/reorder/`): the thumbnails strip's drag and drop;
  `order` holds the current page numbers in the new sequence, `current` the page the preview shows
  (the answer is an `HX-Redirect` to the page, still showing that file at its new number). No
  dialog.
- `merge_seen`: dismiss the dashboard's notice of an automatic merge.

Rules live in `services.merging`; a refusal is a 422 whose message goes to the dialog's slot, like
every htmx form here. Another user's receipt is a 404. Merging and splitting spend
`RECEIPTS_MERGE_USER` (and a re-read also the re-run's `RECEIPTS_REPROCESS_USER`), charged after
every refusal that needs no write, so a refused request spends none of it. The two read-only
fragments (`merge_preview`, `merge_pick`) spend the loose `RECEIPTS_MERGE_VIEW_USER`, charged once
the ids are read.
"""

import logging
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.billing.services import InsufficientCreditsError
from apps.core import ratelimit
from apps.core.field_errors import message_lines
from apps.core.htmx import hx_redirect, is_htmx

from ..models import MAX_PAGES, Receipt, ReceiptsSettings
from ..services import AccountFrozenError
from ..services.errors import MergeCostChangedError
from ..services.merging import (
    MAX_MERGE_RECEIPTS,
    acknowledge_merge,
    check_merge,
    check_split,
    merge_candidates,
    merge_receipts,
    preview,
    split_receipt,
)
from ..services.page_order import check_reorder, is_noop, reorder_pages
from ..services.pages import list_pages
from .common import message_response, owned_receipt

logger = logging.getLogger(__name__)

#: How many receipts the picker lists at most.
PICK_LIMIT = 30


def _label(receipt: Receipt) -> str:
    return receipt.vendor or receipt.original_filename or 'Receipt'


def _canonical(value: object) -> str:
    try:
        return str(UUID(str(value)))
    except ValueError:
        raise Http404('Receipt not found') from None


def _ordered(
    request: AuthenticatedHttpRequest, ids: list[str], *, oldest_first: bool = False
) -> list[Receipt]:
    """The requester's receipts `ids`, in that order (a repeat counts once), or oldest first (the
    order they came in: the dialog's first guess at the page order). A malformed or foreign id is
    a 404; no ids is an empty list. More than can be merged are read up to `2 x MAX_MERGE_RECEIPTS`
    (so a hand-made request reads a bounded number of rows) and `check_merge` refuses them with
    its own message, which the dialog shows."""
    ordered = list(dict.fromkeys(_canonical(value) for value in ids))[: 2 * MAX_MERGE_RECEIPTS]
    if not ordered:
        return []
    found = {
        str(receipt.pk): receipt
        for receipt in Receipt.objects.select_related('category').filter(
            pk__in=ordered, user=request.user, uploaded=True
        )
    }
    if len(found) != len(ordered):
        raise Http404('Receipt not found')
    receipts = [found[pk] for pk in ordered]
    if oldest_first:
        receipts.sort(key=lambda receipt: (receipt.created_at, str(receipt.pk)))
    return receipts


def _preview_context(receipts: list[Receipt], keep_id: str | None) -> dict:
    try:
        return {'preview': preview(receipts, keep_id)}
    except ValidationError as exc:
        return {'preview': None, 'preview_error': exc.messages[0]}


def _merge_context(
    request: AuthenticatedHttpRequest,
    receipts: list[Receipt],
    keep_id: str | None,
    *,
    reread: bool = False,
    errors: list[str] | None = None,
    top_up: bool = False,
) -> dict:
    """The dialog's context. `errors` are what stops this merge (shown, and the button disabled);
    `reread` keeps the box ticked when the dialog is drawn again after a refusal."""
    config = ReceiptsSettings.load()
    problems = list(errors or [])
    if not problems:
        try:
            check_merge(request.user, [r.pk for r in receipts], keep_id=keep_id)
        except ValidationError as exc:
            problems = list(exc.messages)
    keep = keep_id or str(receipts[0].pk)
    context = {
        'rows': [
            {
                'receipt': receipt,
                'label': _label(receipt),
                'pages': receipt.page_count,
                'files': ', '.join(
                    page.original_filename or 'email body' for page in list_pages(receipt)[:3]
                ),
            }
            for receipt in receipts
        ],
        'keep': keep,
        'price': config.price_per_file,
        'reread': reread,
        'errors': problems,
        'top_up': top_up,
        'can_submit': not problems,
        'max_pages': MAX_PAGES,
    }
    context.update(_preview_context(receipts, keep))
    return context


@login_required
@require_http_methods(['GET', 'POST'])
def merge_new(request: AuthenticatedHttpRequest) -> HttpResponse:
    """GET: the dialog (a fragment). POST: confirm it."""
    if request.method == 'POST':
        return _confirm(request)
    if not is_htmx(request):
        return redirect('receipts:dashboard')
    receipts = _ordered(request, request.GET.getlist('ids'), oldest_first=True)
    if not receipts:
        return redirect('receipts:dashboard')
    return render(
        request,
        'receipts/partials/merge_modal.html',
        _merge_context(request, receipts, request.GET.get('keep')),
    )


@login_required
@require_GET
def merge_preview(request: AuthenticatedHttpRequest) -> HttpResponse:
    """The dialog's "The merged receipt will read" block for the current order and `keep`."""
    receipts = _ordered(request, request.GET.getlist('ids'))
    if not receipts:
        raise Http404('Receipt not found')
    limited = ratelimit.hit_user(request.user, 'RECEIPTS_MERGE_VIEW_USER')
    if not limited.allowed:
        return ratelimit.web_response(request, limited)
    context = {'rows': [], 'keep': request.GET.get('keep') or str(receipts[0].pk)}
    context.update(_preview_context(receipts, context['keep']))
    return render(request, 'receipts/partials/merge_preview.html', context)


def _refusal(
    request: AuthenticatedHttpRequest, errors: list[str], *, top_up: bool = False
) -> HttpResponse:
    """A refused confirm: the message in the dialog's slot, the form kept as it was."""
    return message_response(request, errors, retarget='#merge-msg', top_up=top_up)


def _confirm(request: AuthenticatedHttpRequest) -> HttpResponse:
    ids = request.POST.getlist('ids')
    keep_id = request.POST.get('keep') or None
    reread = request.POST.get('reread') == '1'
    receipts = _ordered(request, ids)
    if not receipts:
        return redirect('receipts:dashboard')
    expected: int | None = None
    if reread:
        try:
            expected = int(request.POST.get('confirm_cost', ''))
        except ValueError:
            return _refusal(request, ['Confirm the cost to read it again.'])
    try:
        plan = check_merge(
            request.user,
            [r.pk for r in receipts],
            keep_id=keep_id,
            reread=reread,
            expected_cost=expected,
        )
    except AccountFrozenError as exc:
        return _refusal(request, [exc.message], top_up=True)
    except InsufficientCreditsError:
        return _refusal(
            request,
            ["You don't have enough credits to read the merged receipt again."],
            top_up=True,
        )
    except MergeCostChangedError as exc:
        # The dialog comes back with the new price (nothing was merged or charged).
        context = _merge_context(
            request, receipts, keep_id, reread=reread, errors=None, top_up=False
        )
        context['cost_changed'] = exc.messages[0]
        response = render(request, 'receipts/partials/merge_form.html', context, status=422)
        response['HX-Retarget'] = '#merge-form'
        response['HX-Reswap'] = 'outerHTML'
        return response
    except ValidationError as exc:
        return _refusal(request, message_lines(exc))

    rules = ['RECEIPTS_MERGE_USER', *(['RECEIPTS_REPROCESS_USER'] if reread else [])]
    for rule in rules:
        peeked = ratelimit.peek_user(request.user, rule)
        if not peeked.allowed:
            return ratelimit.web_response(request, peeked, retarget='#merge-msg')
    for rule in rules:
        limited = ratelimit.hit_user(request.user, rule)
        if not limited.allowed:
            return ratelimit.web_response(request, limited, retarget='#merge-msg')
    try:
        merged = merge_receipts(request.user, ids, keep_id=keep_id, reread=reread, plan=plan)
    except AccountFrozenError as exc:
        return _refusal(request, [exc.message], top_up=True)
    except InsufficientCreditsError:
        return _refusal(
            request,
            ["You don't have enough credits to read the merged receipt again."],
            top_up=True,
        )
    except ValidationError as exc:
        return _refusal(request, message_lines(exc))
    count = len(receipts)
    messages.success(
        request,
        f'Merged {count} receipts into one with {merged.page_count} pages.'
        + (' Reading it again with all the pages.' if reread else ''),
    )
    return hx_redirect(request, reverse('receipts:detail', args=[merged.pk]))


# -- From a receipt's page: pick what to merge it with -------------------------------------------


@login_required
@require_GET
def merge_pick(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """The picker: receipts to merge this one with. The whole dialog for a first request, just the
    list (`#merge-pick-list`) when it is the search box asking again."""
    receipt = owned_receipt(request, receipt_id, trashed=False)
    if not is_htmx(request):
        return redirect('receipts:detail', receipt_id=receipt.pk)
    limited = ratelimit.hit_user(request.user, 'RECEIPTS_MERGE_VIEW_USER')
    if not limited.allowed:
        return ratelimit.web_response(request, limited)
    query = request.GET.get('q', '').strip()[:200]
    context = {
        'receipt': receipt,
        'label': _label(receipt),
        'candidates': merge_candidates(receipt, query, limit=PICK_LIMIT),
        'q': query,
        'max_merge': MAX_MERGE_RECEIPTS,
    }
    template = (
        'receipts/partials/merge_pick_list.html'
        if request.headers.get('HX-Target') == 'merge-pick-list'
        else 'receipts/partials/merge_pick_modal.html'
    )
    return render(request, template, context)


# -- Split -----------------------------------------------------------------------------------------


def _split_rows(receipt: Receipt) -> list[dict]:
    rows = []
    pages = {page.number: page for page in receipt.pages.all()}
    for page in list_pages(receipt):
        origin = pages[page.number].origin if page.number in pages else {}
        rows.append({'page': page, 'origin': origin or {}})
    return rows


@login_required
@require_http_methods(['GET', 'POST'])
def split(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    receipt = owned_receipt(request, receipt_id, trashed=False)
    if request.method == 'POST':
        return _split_confirm(request, receipt)
    if not is_htmx(request):
        return redirect(f'{reverse("receipts:detail", args=[receipt.pk])}')
    if receipt.page_count <= 1:
        raise Http404('Receipt not found')
    return render(
        request,
        'receipts/partials/split_modal.html',
        {'receipt': receipt, 'label': _label(receipt), 'rows': _split_rows(receipt)},
    )


def _split_confirm(request: AuthenticatedHttpRequest, receipt: Receipt) -> HttpResponse:
    numbers = request.POST.getlist('pages')
    try:
        check_split(receipt, numbers)
    except ValidationError as exc:
        return message_response(request, message_lines(exc), retarget='#split-msg')
    limited = ratelimit.hit_user(request.user, 'RECEIPTS_MERGE_USER')
    if not limited.allowed:
        return ratelimit.web_response(request, limited, retarget='#split-msg')
    try:
        result = split_receipt(receipt, numbers)
    except ValidationError as exc:
        return message_response(request, message_lines(exc), retarget='#split-msg')
    count = len(result.created)
    messages.success(
        request,
        'Split 1 page into a receipt of its own.'
        if count == 1
        else f'Split {count} pages into receipts of their own.',
    )
    return hx_redirect(request, reverse('receipts:detail', args=[receipt.pk]))


@login_required
@require_POST
def reorder(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """Put the pages in the order `order` (the current page numbers in the new sequence). A
    refusal is a 422 into `#page-order-msg`, a change the page again with the file that was shown
    still shown. Spends `RECEIPTS_REORDER_USER` after every refusal that needs no write."""
    receipt = owned_receipt(request, receipt_id, trashed=False)
    order = request.POST.getlist('order')
    try:
        numbers = check_reorder(receipt, order)
    except ValidationError as exc:
        if not is_htmx(request):
            messages.error(request, exc.messages[0])
            return redirect('receipts:detail', receipt_id=receipt.pk)
        return message_response(request, message_lines(exc), retarget='#page-order-msg')
    if not is_noop(numbers):
        limited = ratelimit.hit_user(request.user, 'RECEIPTS_REORDER_USER')
        if not limited.allowed:
            return ratelimit.web_response(request, limited, retarget='#page-order-msg')
        try:
            reorder_pages(receipt, order)
        except ValidationError as exc:
            if not is_htmx(request):
                messages.error(request, exc.messages[0])
                return redirect('receipts:detail', receipt_id=receipt.pk)
            return message_response(request, message_lines(exc), retarget='#page-order-msg')
    try:
        shown = int(request.POST.get('current', '1'))
    except ValueError:
        shown = 1
    page = numbers.index(shown) + 1 if shown in numbers else 1
    url = reverse('receipts:detail', args=[receipt.pk])
    return hx_redirect(request, f'{url}?page={page}' if page > 1 else url)


@login_required
@require_POST
def merge_seen(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """Dismiss the dashboard's notice of an automatic merge."""
    receipt = owned_receipt(request, receipt_id)
    acknowledge_merge(receipt)
    if is_htmx(request):
        return HttpResponse('')
    return redirect('receipts:dashboard')
