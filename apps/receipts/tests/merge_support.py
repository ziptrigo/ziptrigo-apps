"""Helpers for the tests of merging receipts (issue #383)."""

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from ..models import Receipt, ReceiptSource, ReceiptStatus
from ..services.storage import file_key
from . import samples


def settled(
    make_receipt,
    *,
    vendor: str = '',
    amount: str | None = None,
    receipt_date: date | None = None,
    status: str = ReceiptStatus.PROCESSED,
    minutes_ago: float = 0,
    data: bytes | None = None,
    **fields,
) -> Receipt:
    """A receipt that has been read: `vendor`, `amount` and `receipt_date` as given, added
    `minutes_ago` minutes ago (`created_at` is `auto_now_add`, so it takes an update)."""
    receipt = make_receipt(
        status=status,
        vendor=vendor,
        amount=Decimal(amount) if amount is not None else None,
        currency=fields.pop('currency', 'USD' if amount is not None else ''),
        receipt_date=receipt_date,
        data=data,
        **fields,
    )
    if minutes_ago:
        when = timezone.now() - timedelta(minutes=minutes_ago)
        Receipt.objects.filter(pk=receipt.pk).update(created_at=when)
        receipt.refresh_from_db()
    return receipt


def distinct_jpeg(number: int) -> bytes:
    """A different (but valid) JPEG per `number`: two receipts must not share a file hash."""
    return samples.jpeg_bytes((200 + number, 300))


def stored_key(receipt: Receipt) -> str:
    return file_key(receipt.user_id, receipt.pk)


EMAIL = ReceiptSource.EMAIL
