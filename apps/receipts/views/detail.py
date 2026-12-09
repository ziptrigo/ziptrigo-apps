"""A receipt's page: preview plus the editable fields, and the actions on it.

`GET /receipts/<id>/` renders the page; `POST` to the same URL is the form (an HTMX form view: a
422 puts the messages in the page's message slot, success redirects back with a flash message).
The other actions -- re-run the extraction, move to the trash, "not a duplicate", download -- are
small POST/GET endpoints that call the same `services.actions` the API will.

The preview is never proxied through Django except for an email body (`body_view`): files are
shown through short-lived presigned S3 URLs, and an HTML body is served here with a locked-down
CSP into a sandboxed `<iframe>` so it can run no script and load nothing remote.
"""

import html
import json
import logging

from botocore.exceptions import BotoCoreError, ClientError
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.billing.services import InsufficientCreditsError
from apps.core import ratelimit
from apps.core.field_errors import message_lines
from apps.core.htmx import hx_redirect, is_htmx
from apps.core.json_numbers import whole_number
from apps.core.services import retention
from apps.core.services.storage import ObjectTooLargeError

from ..forms import ReceiptForm
from ..models import (
    IN_PROGRESS_STATUSES,
    MergeKind,
    Receipt,
    ReceiptCategory,
    ReceiptsSettings,
    ReceiptStatus,
)
from ..services import (
    AccountFrozenError,
    autocrop,
    dismiss_duplicate,
    download_url,
    get_account,
    get_body_bytes,
    image_edit,
    preview_url,
    rename_file,
    reprocess,
    shrinking,
    trash,
    update_receipt,
)
from ..services.actions import NOT_REPROCESSABLE
from ..services.currencies import ISO_4217_CODES
from ..services.documents import HEIC, HTML, JPEG, PDF, PLAIN, PNG, WEBP
from ..services.errors import AutoCropCostChangedError
from ..services.files import (
    default_name_for,
    original_download_url,
    original_preview_url,
    thumbnail_url,
)
from ..services.merging import acknowledge_merge
from ..services.move import offers as move_offers
from ..services.pages import PageFile, folded_into, list_pages, page_file, unreadable_page
from ..services.vendors import clean_name
from .common import credits_url, form_error_lines, message_response, owned_receipt, render_page
from .vendors import vendor_field_context

logger = logging.getLogger(__name__)

#: The CSP of the email body document. The first three directives are the contract (no script, no
#: remote loads: only inline styles and `data:` images); the rest close what `default-src` does not
#: cover (`<base>`, forms) and allow only our own pages to frame it. `sandbox` (bare, like the
#: iframe's attribute) makes the document itself an opaque-origin one wherever it is loaded, so the
#: sender's HTML is not a same-origin page of the site even if the body URL is opened top-level.
BODY_CSP = (
    "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox"
)

#: Polls of the in-progress page for its result, every 3 s, before it stops asking.
_MAX_AUTO_POLLS = 40

_BODY_TYPES = (HTML, PLAIN)
_IMAGE_TYPES = (JPEG, PNG, WEBP, HEIC)


def merge_banner(receipt: Receipt) -> dict | None:
    """What the merged-receipt banner says (nothing for a receipt of one page)."""
    if receipt.page_count <= 1:
        return None
    return {'kind': receipt.merge_kind, 'pages': receipt.page_count, 'at': receipt.merged_at}


# -- The page -----------------------------------------------------------------------------------


def _shrink_polls(request: AuthenticatedHttpRequest) -> int:
    try:
        return max(int(request.GET.get('shrink_polls', '0')), 0)
    except ValueError:
        return 0


def _page_number(request: AuthenticatedHttpRequest) -> int:
    """`?page=N`: which page of a merged receipt the preview shows (1 when absent or not a
    number)."""
    try:
        return max(int(request.GET.get('page', '1')), 1)
    except ValueError:
        return 1


def _preview(receipt: Receipt, frozen: bool, page: PageFile) -> dict:
    """What the preview well shows (for `page`, 1 for a receipt of one page): `kind` is `image`,
    `pdf`, `body` (the sandboxed iframe), `frozen` or `none`, with the `url` to load or a `message`
    saying why there is nothing."""
    if frozen:
        return {'kind': 'frozen'}
    if page.content_type in _BODY_TYPES and page.file_key:
        url = reverse('receipts:body', args=[receipt.pk])
        return {'kind': 'body', 'url': f'{url}?page={page.number}' if page.number > 1 else url}
    if page.content_type == PDF or page.content_type in _IMAGE_TYPES:
        try:
            url = preview_url(receipt, page.number)
        except AccountFrozenError:
            return {'kind': 'frozen'}
        except ValidationError as exc:
            return {'kind': 'none', 'message': exc.messages[0]}
        if page.content_type == PDF:
            return {'kind': 'pdf', 'url': url}
        # The page's crop and rotation (issue #385), as JSON for the script that draws it (empty
        # for none): the browser shows the image as edited, the file itself is untouched.
        return {
            'kind': 'image',
            'url': url,
            'edit': edit_json(page),
            'edit_auto': image_edit.is_auto(page.image_edit),
        }
    return {'kind': 'none', 'message': 'There is no preview for this file.'}


def edit_json(page: PageFile) -> str:
    """The page's crop and rotation as JSON for a `data-edit` attribute, `''` for none."""
    edit = image_edit.stored(page.image_edit)
    return json.dumps(edit, separators=(',', ':')) if edit else ''


#: How the page names what shrinking a file did (`shrink_engine` kinds).
SHRINK_KINDS = {
    'bw': 'black and white',
    'gray': 'grayscale',
    'color': 'color',
    'pdf_reencoded': 'scanned pages re-encoded',
    'pdf_lossless': 'PDF optimized',
}


#: Polls of a page whose file is being shrunk, every 3 s, before the line asks for a reload.
_MAX_SHRINK_POLLS = 20


def _shrink_context(
    receipt: Receipt,
    page: PageFile,
    *,
    frozen: bool,
    busy: bool,
    retention_days: int,
    polls: int = 0,
) -> dict | None:
    """What the page says about shrinking its file (issue #391), `None` for nothing to say: the
    sizes and kind of a shrunk file and until when its original is kept (with Undo and Download
    original), that it is being shrunk (polling), that it could not be made smaller, and the
    **Shrink file** button for a file that can be shrunk."""
    state = (page.shrink or {}).get('state')
    number = f'?page={page.number}' if page.number > 1 else ''
    kept = bool(page.kept_file_key)
    # Not again for a shrunk file (its original may be gone: it would re-encode the shrunk copy)
    # or one that came out no smaller (it would come out the same); a failed one can be tried
    # again, and so can one whose shrink was undone.
    can_shrink = state not in (
        shrinking.PENDING,
        shrinking.KEPT,
        shrinking.SHRUNK,
    ) and shrinking.shrinkable(receipt, page)
    if state not in (shrinking.SHRUNK, shrinking.KEPT, shrinking.FAILED, shrinking.PENDING) and (
        not can_shrink
    ):
        return None
    detail = reverse('receipts:detail', args=[receipt.pk])
    return {
        'state': state or '',
        'kind': SHRINK_KINDS.get(page.shrink.get('kind', ''), '') if page.shrink else '',
        'from_bytes': (page.shrink or {}).get('from_bytes'),
        'to_bytes': (page.shrink or {}).get('to_bytes'),
        'kept_until': page.kept_until if kept else None,
        'can_undo': kept and not busy and receipt.deleted_at is None,
        'undo_url': reverse('receipts:shrink-undo', args=[receipt.pk]),
        'original_url': (
            reverse('receipts:download', args=[receipt.pk])
            + (f'{number}&original=1' if number else '?original=1')
            if kept and not frozen
            else ''
        ),
        'can_shrink': can_shrink,
        'shrink_url': reverse('receipts:shrink', args=[receipt.pk]),
        'token': image_edit.page_token(page),
        'retention_days': retention_days,
        'poll_url': (
            f'{detail}?{"page=" + str(page.number) + "&" if page.number > 1 else ""}'
            f'shrink_polls={polls + 1}'
            if state == shrinking.PENDING and polls < _MAX_SHRINK_POLLS
            else ''
        ),
    }


def _page_strip(receipt: Receipt, pages: list[PageFile], frozen: bool) -> list[dict]:
    """The page buttons of a merged receipt: the number, the file name, a small picture when the
    page is an image (a presigned URL: no request is made to sign it) and where it is shown."""
    base = reverse('receipts:detail', args=[receipt.pk])
    strip = []
    for page in pages:
        strip.append(
            {
                'number': page.number,
                'name': page.original_filename or default_name_for(page.content_type),
                'content_type': page.content_type,
                'thumbnail': None if frozen else thumbnail_url(page),
                'edit': edit_json(page),
                'is_pdf': page.content_type == PDF,
                'href': f'{base}?page={page.number}' if page.number > 1 else base,
                'download': reverse('receipts:download', args=[receipt.pk])
                + (f'?page={page.number}' if page.number > 1 else ''),
            }
        )
    return strip


def _currency_choices(*extra: str) -> list[str]:
    return sorted(ISO_4217_CODES | {code for code in extra if code})


def _detail_context(request: AuthenticatedHttpRequest, receipt: Receipt) -> dict:
    account = get_account(request.user)
    frozen = account.is_frozen
    in_progress = receipt.status in IN_PROGRESS_STATUSES
    trashed = receipt.deleted_at is not None

    try:
        polls = max(int(request.GET.get('polls', '0')), 0)
    except ValueError:
        polls = 0
    poll_url = ''
    if (
        receipt.status in (ReceiptStatus.RECEIVED, ReceiptStatus.PROCESSING)
        and not receipt.retry_scheduled
        and polls < _MAX_AUTO_POLLS
    ):
        poll_url = f'{reverse("receipts:detail", args=[receipt.pk])}?polls={polls + 1}'

    duplicate_of = None
    if receipt.possible_duplicate_of_id and not receipt.duplicate_dismissed:
        duplicate_of = receipt.possible_duplicate_of

    config = ReceiptsSettings.load()
    price = config.price_per_file
    pages = list_pages(receipt)
    current = next((page for page in pages if page.number == _page_number(request)), None)
    if current is None:
        raise Http404('There is no such page.')
    preview = _preview(receipt, frozen, current)
    autocrop_price = config.auto_crop_price
    # A shrunk page's crop is baked into its file; the one it was made with (on the kept original,
    # which is what the AI reads and the dialog edits) is the one that counts here (issue #391).
    edited_pages = [page.number for page in pages if image_edit.editing_edit(page)]
    original_image = (
        original_preview_url(receipt, current)
        if current.kept_file_key and preview['kind'] == 'image'
        else None
    )
    editing = image_edit.editing_edit(current)
    return {
        **vendor_field_context(receipt),
        'receipt': receipt,
        'preview': preview,
        'image_edit': {
            # Only an image that is shown can be cropped and rotated, and not in the Trash.
            'can_edit': preview['kind'] == 'image'
            and not trashed
            and (not current.kept_file_key or bool(original_image)),
            'edited': current.number in edited_pages,
            'json': json.dumps(editing, separators=(',', ':')) if editing else '{}',
            # A shrunk page is edited on its kept original (issue #391).
            'original_url': original_image or '',
            'url': reverse('receipts:image-edit', args=[receipt.pk]),
            'page_token': image_edit.page_token(current),
            'page_label': f'Page {current.number}' if len(pages) > 1 else 'The image',
            # An edit the AI made (issue #388) reads "Cropped automatically" until it is changed.
            'auto': image_edit.is_auto(current.image_edit),
            # The dialog's Auto-crop button: shown only while the AI is configured.
            'auto_crop': {
                'available': autocrop.available(),
                'price': autocrop_price,
                'url': reverse('receipts:image-autocrop', args=[receipt.pk]),
            },
        },
        'edited_note': image_edit.edited_note(edited_pages, len(pages)),
        'pages': _page_strip(receipt, pages, frozen) if len(pages) > 1 else [],
        'page': current,
        'page_total': len(pages),
        'merge_banner': merge_banner(receipt),
        'shrink': _shrink_context(
            receipt,
            current,
            frozen=frozen,
            busy=in_progress,
            retention_days=retention.retention_days(),
            polls=_shrink_polls(request),
        ),
        'can_merge': not trashed and not in_progress,
        'can_reorder': not trashed and not in_progress and len(pages) > 1,
        'open_split': request.GET.get('split') == '1',
        'frozen': frozen,
        'trashed': trashed,
        'in_progress': in_progress,
        'failed': receipt.status == ReceiptStatus.FAILED,
        'poll_url': poll_url,
        'duplicate_of': duplicate_of,
        'can_download': bool(current.file_key and receipt.uploaded) and not frozen,
        'can_reprocess': (
            not trashed
            and not in_progress
            and bool(receipt.file_key)
            and receipt.failure_reason not in NOT_REPROCESSABLE
            and unreadable_page(receipt) is None
        ),
        'price_per_file': price,
        # "Move to W-9 Tracker" and the like: one per place that takes this file (none for an email
        # body, a trashed or busy receipt, a frozen account or an app the user switched off).
        'move_offers': move_offers(request.user, receipt),
        'trash_days': config.trash_days,
        'categories': ReceiptCategory.objects.filter(user=request.user),
        'currencies': _currency_choices(receipt.currency, account.default_currency),
        'default_currency': account.default_currency,
        'inbound_email': receipt.inbound_email,
        'refunded': receipt.refunded_at is not None,
        'dashboard_url': reverse('receipts:dashboard'),
    }


@login_required
@require_http_methods(['GET', 'POST'])
@ensure_csrf_cookie
def detail(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    try:
        receipt = owned_receipt(request, receipt_id)
    except Http404:
        # A receipt that was merged into another is found at the one that took it in (a link, a
        # notification or a bookmark from before the merge).
        survivor_id = folded_into(request.user, receipt_id)
        if request.method == 'GET' and survivor_id is not None:
            return redirect('receipts:detail', receipt_id=survivor_id)
        raise
    if request.method == 'POST':
        return _save(request, receipt)

    if receipt.merge_kind == MergeKind.AUTO and receipt.merge_seen_at is None:
        acknowledge_merge(receipt)  # they opened it: the dashboard stops announcing it
    context = _detail_context(request, receipt)
    if context['shrink'] and 'shrink_polls' in request.GET:
        # The line was waiting on this file: once it is no longer pending the line says what came
        # of it and offers a reload (the preview, name and buttons changed too), never reloading by
        # itself, which would throw away anything typed into the page meanwhile.
        context['shrink']['just_done'] = context['shrink']['state'] != shrinking.PENDING
    response = render_page(request, 'receipts/detail.html', context)
    if context['preview']['kind'] == 'body':
        # The sandboxed iframe may only ever show our own body view, even if the email tries to
        # navigate it (a `<meta http-equiv="refresh">` to a tracking URL, say).
        response['Content-Security-Policy'] = "frame-src 'self'"
    return response


def _fail(
    request: AuthenticatedHttpRequest,
    receipt: Receipt,
    lines: list[str] | str,
    *,
    top_up: bool = False,
    slot: str = '#receipt-form-msg',
) -> HttpResponse:
    """A refused action: the message slot for htmx (422), a flash message and a redirect back
    otherwise."""
    if is_htmx(request):
        return message_response(request, lines, retarget=slot, top_up=top_up)
    for line in [lines] if isinstance(lines, str) else lines:
        messages.error(request, line)
    return redirect('receipts:detail', receipt_id=receipt.pk)


def _save(request: AuthenticatedHttpRequest, receipt: Receipt) -> HttpResponse:
    form = ReceiptForm(request.POST, user=request.user)
    if not form.is_valid():
        return _fail(request, receipt, form_error_lines(form))
    try:
        saved = update_receipt(receipt, form.cleaned_data)
    except ValidationError as exc:
        return _fail(request, receipt, message_lines(exc))
    messages.success(request, 'Saved.')
    typed = clean_name(form.cleaned_data.get('vendor'))
    if typed and saved.vendor_ref_id is not None and typed != saved.vendor:
        # A name that is one of the user's vendors spelled differently (`Staples Inc` for
        # `Staples`) files the receipt under that vendor, which keeps its own name.
        messages.info(
            request,
            f"Filed under your vendor {saved.vendor}. To change a vendor's name for all of its "
            'receipts, use Rename vendor.',
        )
    return hx_redirect(request, reverse('receipts:detail', args=[receipt.pk]))


# -- Actions ------------------------------------------------------------------------------------


@login_required
@require_POST
def reprocess_receipt(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    receipt = owned_receipt(request, receipt_id)
    limited = ratelimit.hit_user(request.user, 'RECEIPTS_REPROCESS_USER')
    if not limited.allowed:
        return ratelimit.web_response(request, limited, retarget='#receipt-form-msg')
    try:
        reprocess(receipt)
    except AccountFrozenError as exc:
        return _fail(request, receipt, exc.message, top_up=True)
    except InsufficientCreditsError:
        return _fail(
            request,
            receipt,
            "You don't have enough credits to run the extraction again.",
            top_up=True,
        )
    except ValidationError as exc:
        return _fail(request, receipt, exc.messages)
    messages.success(request, 'Reading the receipt again. This usually takes a few seconds.')
    return hx_redirect(request, reverse('receipts:detail', args=[receipt.pk]))


@login_required
@require_POST
def rename_receipt_file(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """Rename the receipt's file (`filename`: the new name without the extension, which is kept).
    Success redirects back with a flash message; a refusal goes to the slot under the name.

    No rate limit, on purpose, like the form's save: one owner-only `UPDATE` of one row."""
    receipt = owned_receipt(request, receipt_id)
    try:
        receipt = rename_file(receipt, request.POST.get('filename', ''))
    except ValidationError as exc:
        return _fail(request, receipt, exc.messages, slot='#receipt-file-msg')
    messages.success(request, f'Renamed to {receipt.original_filename}.')
    return hx_redirect(request, reverse('receipts:detail', args=[receipt.pk]))


def _edit_data(post) -> dict:
    """The posted crop and rotation as `services.image_edit.clean_edit` reads them. A field that
    is not sent is left out (no turn, no straightening, the whole image)."""
    data: dict = {}
    for name in ('quarter', 'fine'):
        if name in post:
            data[name] = post[name]
    crop = [post.get(name) for name in ('crop_x', 'crop_y', 'crop_w', 'crop_h')]
    if any(value is not None for value in crop):
        data['crop'] = crop
    return data


@login_required
@require_POST
def edit_image(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """Crop and rotate the image of page `page` (default 1) of the receipt (issue #385), from the
    dialog on its page: `quarter`, `fine` and `crop_x`, `crop_y`, `crop_w`, `crop_h`, with
    `page_token` naming the file the person was looking at (refused when a merge or a split has
    put another file at that page since). The stored file never changes; the edit is how the page
    shows the image and what the AI reads (`services.image_edit`). An edit that changes nothing
    removes the earlier one. Success redirects back to the page with a flash message; a refusal
    goes to the dialog's slot.

    No rate limit, like the form's save: one owner-only write of one row."""
    receipt = owned_receipt(request, receipt_id)
    try:
        number = int(request.POST.get('page', '1'))
    except ValueError:
        raise Http404('There is no such page.') from None
    page_file(receipt, number)  # a page the receipt has not (0 and below too) is a 404
    back = reverse('receipts:detail', args=[receipt.pk]) + (f'?page={number}' if number > 1 else '')
    try:
        edit = image_edit.save_edit(
            receipt,
            number,
            _edit_data(request.POST),
            request.POST.get('page_token', ''),
            # The dialog says so only while the values are still the ones auto-crop suggested.
            auto=request.POST.get('auto') == '1',
        )
    except ValidationError as exc:
        if is_htmx(request):
            return message_response(
                request, message_lines(exc), retarget='#image-edit-msg', top_up=False
            )
        for line in exc.messages:
            messages.error(request, line)
        return redirect(back)
    messages.success(request, 'Crop and rotation saved.' if edit else 'Crop and rotation removed.')
    return hx_redirect(request, back)


@login_required
@require_POST
def shrink_file(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """A page's **Shrink file** button (issue #391): `page` (default 1) and `page_token` (the file
    the person was looking at). The shrink is queued on the receipts worker and the page shows it
    as being shrunk until it is done. `RECEIPTS_SHRINK_USER`, charged after every refusal that
    needs no write."""
    receipt = owned_receipt(request, receipt_id)
    try:
        number = int(request.POST.get('page', '1'))
    except ValueError:
        raise Http404('There is no such page.') from None
    back = reverse('receipts:detail', args=[receipt.pk]) + (f'?page={number}' if number > 1 else '')
    try:
        page = shrinking.check_request(receipt, number, request.POST.get('page_token', ''))
    except ValidationError as exc:
        for line in exc.messages:
            messages.error(request, line)
        return hx_redirect(request, back)
    limited = ratelimit.hit_user(request.user, 'RECEIPTS_SHRINK_USER')
    if not limited.allowed:
        messages.error(request, ratelimit.retry_message(limited.retry_after))
        return hx_redirect(request, back)
    try:
        shrinking.request_shrink(receipt, page)
    except ValidationError as exc:
        for line in exc.messages:
            messages.error(request, line)
        return hx_redirect(request, back)
    messages.success(request, 'Shrinking the file. This takes a moment.')
    return hx_redirect(request, back)


@login_required
@require_POST
def undo_shrink(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """Put the kept original of page `page` (default 1) back, with its crop (issue #391). No rate
    limit: one owner-only write of one row."""
    receipt = owned_receipt(request, receipt_id)
    try:
        number = int(request.POST.get('page', '1'))
    except ValueError:
        raise Http404('There is no such page.') from None
    page_file(receipt, number)
    back = reverse('receipts:detail', args=[receipt.pk]) + (f'?page={number}' if number > 1 else '')
    try:
        shrinking.undo(receipt, number)
    except ValidationError as exc:
        for line in exc.messages:
            messages.error(request, line)
        return hx_redirect(request, back)
    messages.success(request, 'The original file is back.')
    return hx_redirect(request, back)


def _autocrop_error(exc: Exception) -> JsonResponse:
    """The JSON answer for a refusal of the Auto-crop button (a 422; the dialog shows the message
    in its slot, updates the button's label for a changed price and adds a Top up link)."""
    if isinstance(exc, AutoCropCostChangedError):
        return JsonResponse({'error': exc.messages[0], 'price': exc.price}, status=422)
    if isinstance(exc, AccountFrozenError):
        return JsonResponse(
            {'error': exc.message, 'frozen': True, 'top_up_url': credits_url()}, status=422
        )
    if isinstance(exc, InsufficientCreditsError):
        price = autocrop.price()
        credits = f'{price} credit{"s" if price != 1 else ""}'
        return JsonResponse(
            {
                'error': f"You don't have enough credits for auto-crop ({credits}).",
                'top_up_url': credits_url(),
            },
            status=422,
        )
    assert isinstance(exc, ValidationError)
    return JsonResponse({'error': exc.messages[0]}, status=422)


@login_required
@require_POST
def auto_crop_image(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """The Crop & rotate dialog's **Auto-crop** button (issue #388): the AI finds the receipt in
    the image of page `page` and the answer is the crop and rotation to suggest. **Nothing is
    saved**: the dialog fills its controls with it and the person saves it (or not) as any edit.

    JSON in the shape of the upload views: `{found: true, quarter, fine, crop, charged}` (credits
    are charged once a suggestion is returned, even if the person then cancels), or `{found:
    false, message}` with nothing charged. Refusals are 422s `{error, ...}` and cost neither
    credits nor the rate-limit budget (`autocrop.check_autocrop`: the Trash, not an image, a page
    token that no longer matches, a frozen account, too few credits, a `confirm_cost` that is not
    the current price, which also answers it as `price`); over `RECEIPTS_AUTOCROP_USER` it is a 429."""
    receipt = owned_receipt(request, receipt_id)
    try:
        number = int(request.POST.get('page', '1'))
    except ValueError:
        raise Http404('There is no such page.') from None
    page_file(receipt, number)  # a page the receipt has not (0 and below too) is a 404
    token = request.POST.get('page_token', '')
    try:
        autocrop.check_autocrop(
            receipt, number, token, whole_number(request.POST.get('confirm_cost'))
        )
    except (
        AutoCropCostChangedError,
        AccountFrozenError,
        InsufficientCreditsError,
        ValidationError,
    ) as exc:
        return _autocrop_error(exc)
    try:
        # One at a time per process, taken **before** the budget is spent: a busy answer is free.
        with autocrop.web_slot():
            limited = ratelimit.hit_user(request.user, 'RECEIPTS_AUTOCROP_USER')
            if not limited.allowed:
                return ratelimit.json_response(limited)
            edit = autocrop.suggest(receipt, number)
    except autocrop.AutoCropBusyError as exc:
        return _autocrop_error(exc)
    if not edit:
        message = autocrop.NOT_FOUND_MESSAGE if edit is None else autocrop.ALREADY_CROPPED_MESSAGE
        return JsonResponse({'found': False, 'message': message})
    try:
        charged = image_edit.charge_suggestion(receipt, number, token)
    except (AccountFrozenError, InsufficientCreditsError, ValidationError) as exc:
        return _autocrop_error(exc)
    return JsonResponse(
        {
            'found': True,
            'quarter': edit['quarter'],
            'fine': edit['fine'],
            'crop': edit['crop'],
            'charged': charged,
        }
    )


@login_required
@require_POST
def trash_receipt(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    receipt = owned_receipt(request, receipt_id)
    trash(receipt)
    days = ReceiptsSettings.load().trash_days
    messages.success(request, f'Moved to the trash. You can restore it from there for {days} days.')
    return hx_redirect(request, reverse('receipts:dashboard'))


@login_required
@require_POST
def dismiss_duplicate_flag(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """ "Not a duplicate": clear the flag for good. htmx gets the (now empty) banner slot."""
    receipt = owned_receipt(request, receipt_id)
    receipt = dismiss_duplicate(receipt)
    if not is_htmx(request):
        return redirect('receipts:detail', receipt_id=receipt.pk)
    return render(request, 'receipts/partials/duplicate_banner.html', {'duplicate_of': None})


@login_required
@require_GET
def download(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """Redirect to a short-lived "Save As" URL of the stored file, or with `?original=1` of a
    shrunk file's kept original (issue #391)."""
    receipt = owned_receipt(request, receipt_id)
    try:
        if request.GET.get('original') == '1':
            url = original_download_url(receipt, _page_number(request))
        else:
            url = download_url(receipt, _page_number(request))
    except AccountFrozenError as exc:
        messages.error(request, exc.message)
        return redirect('receipts:detail', receipt_id=receipt.pk)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect('receipts:detail', receipt_id=receipt.pk)
    response = redirect(url)
    response['Cache-Control'] = 'private, no-store'
    return response


# -- The email body -----------------------------------------------------------------------------


def _body_response(content: str | bytes, content_type: str, status: int = 200) -> HttpResponse:
    response = HttpResponse(content, content_type=content_type, status=status)
    response['Content-Security-Policy'] = BODY_CSP
    response['X-Content-Type-Options'] = 'nosniff'
    response['Referrer-Policy'] = 'no-referrer'
    response['Cache-Control'] = 'private, no-store'
    return response


def _body_notice(text: str, status: int) -> HttpResponse:
    page = (
        '<!doctype html><meta charset="utf-8"><body style="font:14px system-ui,sans-serif;'
        f'color:#6b7280;margin:1rem">{html.escape(text)}</body>'
    )
    return _body_response(page, 'text/html; charset=utf-8', status)


@login_required
@require_GET
@xframe_options_sameorigin
def body_view(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """The stored body of an email-receipt, for the detail page's `<iframe sandbox>`.

    The HTML is the sender's, so it is served as an isolated document: the CSP above allows no
    script and no remote loads, `nosniff` pins the type, and the frame itself is sandboxed without
    `allow-scripts`. Plain-text bodies are escaped into a `<pre>`. Refused while the account is
    frozen, like every other way of reading the stored file.

    Only our own pages may frame it (`X-Frame-Options: SAMEORIGIN` and the CSP's
    `frame-ancestors 'self'`).
    """
    receipt = owned_receipt(request, receipt_id)
    page = page_file(receipt, _page_number(request))
    if page.content_type not in _BODY_TYPES:
        raise Http404('Receipt not found')
    try:
        data = get_body_bytes(receipt, page.number)
    except AccountFrozenError as exc:
        return _body_notice(exc.message, 402)
    except ObjectTooLargeError:
        return _body_notice('This email is too large to preview.', 413)
    except ValidationError, ClientError, BotoCoreError:
        logger.exception('Could not read the body of receipt %s', receipt.pk)
        return _body_notice('The email could not be loaded.', 404)

    if page.content_type == PLAIN:
        text = data.decode('utf-8', errors='replace')
        page = (
            '<!doctype html><meta charset="utf-8"><body style="margin:1rem"><pre style="'
            'white-space:pre-wrap;word-wrap:break-word;font:14px/1.5 ui-monospace,monospace;'
            f'margin:0">{html.escape(text)}</pre></body>'
        )
        return _body_response(page, 'text/html; charset=utf-8')
    return _body_response(data, 'text/html; charset=utf-8')
