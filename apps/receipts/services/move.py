"""Moving a receipt's file to another product that can take it in (issue #360, phase 5f): a W-9
that landed in Receipts, often failed here as "not a receipt", becomes a W-9 in W-9 Tracker in one
step.

Receipts may not import another product, so the products that take documents in register a
`DocumentTarget` (`apps.core.document_targets`) and this module only asks the registry. The move
is **claim, copy, and undo the claim if the copy fails**, with **no S3 call inside a transaction**
and no way for a rollback to orphan an object:

1. `check_move` makes every refusal that needs no write (the receipt's state, the target offered
   and still accepting, the balance, the confirmed cost against the target's own quote), so the
   view runs it *before* it charges the user's rate limit and a refused request spends none.
2. `move_receipt` **claims** the receipt first: one conditional `UPDATE` in its own short
   transaction that moves it to the Trash (`deleted_at IS NULL`, and not `received`/`processing`).
   Two clicks make one claim; the loser is refused ("This receipt was already moved or is in the
   Trash.") before it reads the file or calls the target.
3. It then reads the file from Receipts' storage and calls the target's `receive` **outside any
   transaction** (`receive` writes its object and then owns the one transaction that records it,
   deleting the object again if that fails; `require_no_transaction` makes a caller that wraps it
   fail loudly). The receipt's vendor, if it has one, goes along.
4. If reading the file or `receive` raises (a daily cap, paused storage, a type it does not take,
   a bug), **the claim is undone**: a conditional `UPDATE` that restores the receipt only if it
   is still trashed by this claim (`deleted_at` equals the value the claim wrote), and the error
   is re-raised for the view to report.

If the process dies between the claim and the copy, the receipt simply sits in the Trash
(restorable for `trash_days`) and nothing was copied. The receipt's bytes stay stored (and billed)
there; its reading charge is not refunded (the AI answered).
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from apps.billing.services import InsufficientCreditsError, get_balance
from apps.core import document_targets
from apps.core.document_targets import DocumentTarget
from apps.core.services.storage import ObjectTooLargeError
from apps.core.transactions import require_no_transaction

from ..models import Receipt, ReceiptStatus
from .accounts import is_frozen
from .documents import HTML, PLAIN
from .duplicates import refresh_duplicate
from .errors import AccountFrozenError
from .pages import PageFile, own_file
from .storage import get_storage

logger = logging.getLogger(__name__)

#: What the receipt's files are called in the target's log line.
SOURCE_LABEL = 'Receipts'

#: Statuses in which the pipeline is about to read, or reading, the file.
_BUSY = (ReceiptStatus.RECEIVED, ReceiptStatus.PROCESSING)

#: What a second click, or the click after a move, is told.
ALREADY_MOVED_MESSAGE = 'This receipt was already moved or is in the Trash.'

#: A move posted with no confirmed cost at all (not a changed one).
COST_NOT_CONFIRMED_MESSAGE = 'Confirm the cost to move this receipt.'


class MoveCostChangedError(ValidationError):
    """Moving now costs `cost` credits, not what the user confirmed: nothing was done or charged,
    and the page asks again with the new total."""

    def __init__(self, cost: int) -> None:
        if cost:
            text = f'Moving this file now costs {cost} credit{"s" if cost != 1 else ""}.'
        else:
            text = 'Moving this file is now free.'
        super().__init__(f'{text} Confirm it from the Move button to continue.')
        self.cost = cost


class MoveCostNotConfirmedError(ValidationError):
    """The move was posted with no confirmed cost: nothing was done or charged."""

    def __init__(self) -> None:
        super().__init__(COST_NOT_CONFIRMED_MESSAGE)


@dataclass(frozen=True, slots=True)
class MoveOffer:
    """One "Move to <target>" button: the target and what it costs now."""

    target: DocumentTarget
    cost: int

    @property
    def label(self) -> str:
        return self.target.label

    @property
    def name(self) -> str:
        return self.target.name

    @property
    def icon(self) -> str:
        return self.target.icon

    @property
    def hint(self) -> str:
        return self.target.hint


@dataclass(frozen=True, slots=True)
class MovePlan:
    target: DocumentTarget
    cost: int


@dataclass(frozen=True, slots=True)
class MoveResult:
    url: str
    """Where the new item is."""


def _moved_file(receipt: Receipt) -> PageFile:
    """The file a move hands over: a shrunk file's kept original while there is one (issue #391:
    the shrunk copy may be black and white, and the original goes when the moved receipt is
    purged), else the stored file."""
    return own_file(receipt).for_reading()


def refusal(receipt: Receipt) -> str | None:
    """Why `receipt`'s file can't be moved at all, or `None` when it can: it needs a stored file
    of its own (not an email body), out of the Trash and not being read right now."""
    if receipt.deleted_at is not None:
        return ALREADY_MOVED_MESSAGE
    if not receipt.uploaded or not receipt.file_key or not receipt.original_filename:
        return 'There is no file to move.'
    if receipt.content_type in (HTML, PLAIN):
        return "An email's text can't be moved."
    if receipt.status in _BUSY:
        return 'This receipt is being read. Try again in a moment.'
    if receipt.page_count > 1:
        # One file moves, not a receipt of several pages: split it first.
        return 'This receipt has several pages. Split them apart to move one.'
    return None


def offers(user: Any, receipt: Receipt) -> list[MoveOffer]:
    """The "Move to ..." buttons to show for `receipt`: nothing for one that can't be moved or while
    Receipts' storage is frozen (the file can't be read), else a button per target that is
    available to the user and takes this file, in the user's app order."""
    if refusal(receipt) is not None or is_frozen(user):
        return []
    found: list[MoveOffer] = []
    moved = _moved_file(receipt)
    for target in document_targets.targets_for(user, moved.content_type, moved.size_bytes):
        cost = document_targets.quote(target, user)
        if cost is not None:
            found.append(MoveOffer(target, cost))
    return found


def check_move(receipt: Receipt, label: str, expected_cost: int | None) -> MovePlan:
    """Every refusal of a move that needs no write.

    Raises:
        Http404: no target has this label.
        AccountFrozenError: Receipts' storage is frozen, so the file can't be read.
        MoveCostNotConfirmedError: `expected_cost` is `None` (the caller confirmed none).
        MoveCostChangedError: the target's cost is not `expected_cost`, nothing is charged.
        InsufficientCreditsError: the balance can't pay the target's cost.
        ValidationError: the receipt can't be moved, or the target does not take it now.
    """
    target = document_targets.get(label)
    if target is None:
        raise Http404('No such place to move it to.')
    user = receipt.user
    reason = refusal(receipt)
    if reason is not None:
        raise ValidationError(reason)
    if is_frozen(user):
        raise AccountFrozenError()
    moved = _moved_file(receipt)
    if target not in document_targets.targets_for(user, moved.content_type, moved.size_bytes):
        raise ValidationError(f"{target.name} can't take this file right now.")
    cost = document_targets.quote(target, user)
    if cost is None:
        raise ValidationError(f"{target.name} can't take this file right now.")
    if expected_cost is None:
        raise MoveCostNotConfirmedError()
    if expected_cost != cost:
        raise MoveCostChangedError(cost)
    if cost and get_balance(user) < cost:
        raise InsufficientCreditsError('Insufficient credits')
    return MovePlan(target, cost)


def _read_file(moved: PageFile, receipt: Receipt) -> bytes:
    try:
        return get_storage().get_object_bytes(moved.file_key, max_bytes=max(moved.size_bytes, 1))
    except ObjectTooLargeError, ClientError, BotoCoreError:
        logger.exception('Could not read the file of receipt %s to move it', receipt.pk)
        raise ValidationError('The file could not be read. Try again in a moment.') from None


def _claim(receipt: Receipt) -> datetime | None:
    """Move the receipt to the Trash with one conditional `UPDATE` in a short transaction of its
    own (what `actions.trash` does, plus the state `refusal` checks, decided by the row as it is
    now). The flags of receipts that were marked as duplicates *of* this one are left until the
    copy succeeded (`move_receipt`), so an undone claim loses none. Returns the `deleted_at`
    written, or `None` when another click (or anything else) got there first."""
    now = timezone.now()
    with transaction.atomic():
        won = (
            Receipt.objects.filter(pk=receipt.pk, deleted_at__isnull=True, uploaded=True)
            .exclude(status__in=_BUSY)
            .update(deleted_at=now, updated_at=now)
        )
    return now if won else None


def _undo_claim(receipt: Receipt, claimed_at: datetime) -> None:
    """Take the receipt back out of the Trash, but only if it is still trashed by this claim
    (`deleted_at` is the value the claim wrote: not restored and trashed again meanwhile). Never
    raises: it runs while another error is on its way to the user, and a receipt that stays in
    the Trash is recoverable."""
    try:
        with transaction.atomic():
            won = Receipt.objects.filter(pk=receipt.pk, deleted_at=claimed_at).update(
                deleted_at=None, updated_at=timezone.now()
            )
            if won:
                current = Receipt.objects.get(pk=receipt.pk)
                if refresh_duplicate(current):
                    current.save(update_fields=['possible_duplicate_of', 'updated_at'])
    except Exception:
        logger.exception(
            'Receipt %s was claimed for a move that failed, and could not be restored', receipt.pk
        )


def move_receipt(receipt: Receipt, plan: MovePlan) -> MoveResult:
    """Claim the receipt, copy its file into the target and undo the claim if that fails (see the
    module docstring for the order). `plan` is what `check_move` returned. **Must be called
    outside any transaction** (`RuntimeError` otherwise): the target writes to storage.

    Raises:
        DocumentTargetRefused: the target would not take it (the receipt is back where it was).
        ValidationError: the receipt was already moved or trashed by another click, or its file
            could not be read (in which case it is back where it was).
    """
    require_no_transaction('move_receipt')
    claimed_at = _claim(receipt)
    if claimed_at is None:
        raise ValidationError(ALREADY_MOVED_MESSAGE)
    try:
        # What the receipt says now (the page it was clicked on may be older); the claim does not
        # touch these.
        current = Receipt.objects.get(pk=receipt.pk)
        moved = _moved_file(current)
        data = _read_file(moved, current)
        url = plan.target.receive(
            current.user,
            data=data,
            filename=moved.original_filename,
            content_type=moved.content_type,
            vendor_id=current.vendor_ref_id,
            source_label=SOURCE_LABEL,
        )
    except BaseException:
        _undo_claim(receipt, claimed_at)
        raise
    # Like `actions.trash`: receipts flagged as duplicates of this one lose the flag.
    Receipt.objects.filter(possible_duplicate_of_id=receipt.pk).update(possible_duplicate_of=None)
    return MoveResult(url=url)


__all__ = [
    'ALREADY_MOVED_MESSAGE',
    'COST_NOT_CONFIRMED_MESSAGE',
    'MoveCostChangedError',
    'MoveCostNotConfirmedError',
    'MoveOffer',
    'MovePlan',
    'MoveResult',
    'check_move',
    'move_receipt',
    'offers',
    'refusal',
]
