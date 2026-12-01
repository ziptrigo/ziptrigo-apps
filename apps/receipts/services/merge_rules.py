"""When two receipts look like parts of one (issue #383): the pure rules, shared by the automatic
merge (`services.auto_merge`, which applies them strictly) and the "Merge with another receipt"
picker (`services.merging.merge_candidates`, which uses the loose `look_related` to order its
list). No database, no queries: the functions read the receipts they are given.

**The strict rule** (`matches`), for two receipts that both finished reading (`processed` or
`needs_review`), is conservative on purpose; every point must hold:

1. *Same channel.* Both came in by email **from the same sender**: the same `InboundEmail`, or two
   emails with the same From / envelope-sender address **that SES authenticated** (the `From` of
   an email is whatever the sender wrote, so across two emails it only counts when
   `InboundEmail.sender_authenticated` is true for both; two emails from different senders are
   never merged), or both were uploaded (website or API) by the same user. An email and an
   upload are never merged.
2. *Close in time.* When they were added (`created_at`, or `last_page_at` for a receipt that
   already took pages in) is at most `ReceiptsSettings.auto_merge_window_minutes` (2 hours by
   default) apart.
3. *Not the same file.* Two receipts with the same file contents (`sha256`) are a duplicate, not
   two halves: they stay separate (and flagged as a possible duplicate).
4. *The same store.* Both have a vendor and it is the same (the same `Vendor`, or the same
   normalized name), **or exactly one has no vendor at all** (the top of a long receipt has the
   store's name, the bottom only the total). Two receipts with no vendor are never merged, and
   neither are two different vendors.
5. *Compatible amounts.* The same amount; or one of them has none (the half that was cut off before
   the total). Both with different amounts: never. When one half has no vendor, at least one of
   them must have an amount (a vendor-less, amount-less half says nothing to match it by). Amounts
   in two different currencies are different amounts.
6. *Nothing contradicts.* If both have a receipt date, it is the same date; if both have a
   document number, it is the same number.

Receipts in the same email (siblings: files the sender attached together) are held to the same
rule: they are merged only when they meet it, so an email with the receipts of three different
stores stays three receipts, and one with the two halves of one store's receipt becomes one.
"""

from datetime import datetime, timedelta

from ..models import Receipt, ReceiptSource
from .vendors import normalize_key

#: How many days apart the picker still counts two receipts as "added near each other".
NEAR_DAYS = 2


def effective_time(receipt: Receipt) -> datetime:
    """When the receipt's newest page arrived: what "close in time" is measured from."""
    return receipt.last_page_at or receipt.created_at


def _senders(receipt: Receipt) -> set[str]:
    email = receipt.inbound_email
    if email is None:
        return set()
    return {
        address.strip().lower()
        for address in (email.from_address, email.envelope_sender)
        if address
    }


def same_channel(a: Receipt, b: Receipt) -> bool:
    """Both came in the same way from the same sender: the same email, or two emails with the
    same sender address that SES authenticated, or both uploaded (by the web or the API: they are
    the same person's, since the user is the same)."""
    if a.source == ReceiptSource.EMAIL or b.source == ReceiptSource.EMAIL:
        if a.source != b.source:
            return False
        if a.inbound_email_id is not None and a.inbound_email_id == b.inbound_email_id:
            return True
        first, second = a.inbound_email, b.inbound_email
        if first is None or second is None:
            return False
        if not (first.sender_authenticated and second.sender_authenticated):
            return False
        return bool(_senders(a) & _senders(b))
    return True


def has_vendor(receipt: Receipt) -> bool:
    return receipt.vendor_ref_id is not None or bool(receipt.vendor.strip())


def same_vendor(a: Receipt, b: Receipt) -> bool:
    """Both have a vendor and it is the same one."""
    if not (has_vendor(a) and has_vendor(b)):
        return False
    if a.vendor_ref_id is not None and a.vendor_ref_id == b.vendor_ref_id:
        return True
    key = normalize_key(a.vendor)
    return bool(key) and key == normalize_key(b.vendor)


def amounts_agree(a: Receipt, b: Receipt) -> bool:
    """The same amount, or at least one has none (a currency only matters between two amounts)."""
    if a.amount is None or b.amount is None:
        return True
    if a.amount != b.amount:
        return False
    return not (a.currency and b.currency and a.currency != b.currency)


def _contradict(a: Receipt, b: Receipt) -> bool:
    if a.receipt_date and b.receipt_date and a.receipt_date != b.receipt_date:
        return True
    first, second = a.document_number.strip().casefold(), b.document_number.strip().casefold()
    return bool(first and second and first != second)


def matches(a: Receipt, b: Receipt, window: timedelta) -> bool:
    """The strict rule (see the module docstring): `a` and `b` look like two parts of one receipt."""
    if a.pk == b.pk:
        return False
    if a.sha256 and a.sha256 == b.sha256:
        return False
    if not same_channel(a, b):
        return False
    if abs(effective_time(a) - effective_time(b)) > window:
        return False
    if not amounts_agree(a, b) or _contradict(a, b):
        return False
    if same_vendor(a, b):
        return True
    # Exactly one of them has no vendor: the same sender and time have to carry it, and there has
    # to be an amount on one side to say it is a receipt's total and not an unreadable scrap.
    if has_vendor(a) != has_vendor(b):
        return a.amount is not None or b.amount is not None
    return False


def look_related(a: Receipt, b: Receipt) -> bool:
    """A loose version for ordering the picker's list: the vendors are the same or one is missing,
    and the amounts agree. (Channel and time are not asked: the picker lists receipts the user
    might want to merge by hand.)"""
    if has_vendor(a) and has_vendor(b) and not same_vendor(a, b):
        return False
    return amounts_agree(a, b)
