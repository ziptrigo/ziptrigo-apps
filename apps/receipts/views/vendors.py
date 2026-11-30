"""The vendor field of a receipt's page. The Vendors pages themselves (the list, a vendor's page,
rename, merge, delete, the field's suggestions) are `apps.vendors`'; what stays here is what only
makes sense for one receipt: the context of the field and its "Mark as vetted" button."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core.htmx import is_htmx

from ..models import Receipt, ReceiptStatus
from ..services import count_receipts, set_vetted, teaches_extracted_name
from .common import message_response, owned_receipt


def vendor_field_context(receipt: Receipt) -> dict:
    """What `partials/vendor_field.html` needs for `receipt`: its vendor (with how many receipts
    it has), the name the AI read when it differs from the vendor's, the hint state, and whether
    moving the receipt to another vendor teaches that name (`teaches`: a vetted vendor called that
    keeps it, and the hint must not say otherwise)."""
    vendor = receipt.vendor_ref
    extracted = receipt.vendor_extracted
    differs = bool(extracted) and ' '.join(extracted.casefold().split()) != ' '.join(
        receipt.vendor.casefold().split()
    )
    settled = receipt.status in (ReceiptStatus.NEEDS_REVIEW, ReceiptStatus.PROCESSED)
    return {
        'receipt': receipt,
        'vendor': vendor,
        'vendor_receipt_count': count_receipts(vendor) if vendor is not None else 0,
        'read_as': extracted if differs else '',
        'teaches': teaches_extracted_name(receipt.user, extracted),
        'missing': set(receipt.missing_required_fields) if settled else set(),
        'trashed': receipt.deleted_at is not None,
        'detail_url': reverse('receipts:detail', args=[receipt.pk]),
    }


def _refused(
    request: AuthenticatedHttpRequest, receipt: Receipt, lines: list[str] | str
) -> HttpResponse:
    """A refused "Mark as vetted": the message slot of the receipt's form for htmx; a flash message
    and a redirect back to the receipt without it."""
    if is_htmx(request):
        return message_response(request, lines, retarget='#receipt-form-msg')
    for line in [lines] if isinstance(lines, str) else lines:
        messages.error(request, line)
    return redirect('receipts:detail', receipt_id=receipt.pk)


@login_required
@require_POST
def vet_vendor(request: AuthenticatedHttpRequest, receipt_id: str) -> HttpResponse:
    """The receipt page's "Mark as vetted": vet this receipt's vendor and answer the vendor field
    again (a redirect to the receipt without htmx). A receipt in the Trash is a 404, as the page
    has no button for it."""
    # (Looked up first, so that a 404 means nothing was vetted.)
    receipt = owned_receipt(request, receipt_id, trashed=False)
    if receipt.vendor_ref_id is None:
        return _refused(request, receipt, 'This receipt has no vendor.')
    try:
        set_vetted(request.user, [receipt.vendor_ref_id], True)
    except ValidationError as exc:
        return _refused(request, receipt, exc.messages)
    receipt = owned_receipt(request, receipt_id)  # (again: its vendor was just vetted)
    if not is_htmx(request):
        return redirect('receipts:detail', receipt_id=receipt.pk)
    return render(request, 'receipts/partials/vendor_field.html', vendor_field_context(receipt))
