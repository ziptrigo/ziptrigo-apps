"""Moving a receipt's file to another product that can take it in (issue #360, phase 5f): a W-9
that landed in Receipts, often failed here as "not a receipt", becomes a W-9 in W-9 Tracker in one
step.

Receipts may not import another product, so the products that take documents in register a
`DocumentTarget` (`apps.core.document_targets`) and this module only asks the registry. The move
is **copy, then trash**, in that order:

1. `check_move` makes every refusal that needs no write (the receipt's state, the target offered
   and still accepting, the balance, the confirmed cost against the target's own quote), so the
   view runs it *before* it charges the user's rate limit and a refused request spends none.
2. `move_receipt` reads the file from Receipts' storage, then -- under a lock on the receipt's
   row, so two clicks make one copy -- re-checks the receipt, hands the bytes to the target's
   `receive` (the receipt's vendor, if it has one, goes along) and then moves the receipt to the
   Trash (`actions.trash`, restorable for `trash_days`, still stored and billed until then).

If `receive` raises (a daily cap, paused storage, a type it does not take) **nothing is trashed**.
If trashing fails after a successful receive the copy stands: the failure is logged, `MoveResult.
trashed` is false and the view says the receipt can be trashed by hand. The receipt's reading
charge is not refunded (the AI answered).
"""

import logging
from dataclasses import dataclass
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404

from apps.billing.services import InsufficientCreditsError, get_balance
from apps.core import document_targets
from apps.core.document_targets import DocumentTarget
from apps.core.services.storage import ObjectTooLargeError

from ..models import Receipt, ReceiptStatus
from .accounts import is_frozen
from .actions import trash
from .documents import HTML, PLAIN
from .errors import AccountFrozenError
from .storage import get_storage

logger = logging.getLogger(__name__)

#: What the receipt's files are called in the target's log line.
SOURCE_LABEL = 'Receipts'

#: Statuses in which the pipeline is about to read, or reading, the file.
_BUSY = (ReceiptStatus.RECEIVED, ReceiptStatus.PROCESSING)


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


@dataclass(frozen=True, slots=True)
class MovePlan:
    target: DocumentTarget
    cost: int


@dataclass(frozen=True, slots=True)
class MoveResult:
    url: str
    """Where the new item is."""

    trashed: bool
    """Whether the receipt was moved to the Trash (false: it could not be, and is still here)."""


def refusal(receipt: Receipt) -> str | None:
    """Why `receipt`'s file can't be moved at all, or `None` when it can: it needs a stored file
    of its own (not an email body), out of the Trash and not being read right now."""
    if receipt.deleted_at is not None:
        return 'This receipt is in the Trash. Restore it first.'
    if not receipt.uploaded or not receipt.file_key or not receipt.original_filename:
        return 'There is no file to move.'
    if receipt.content_type in (HTML, PLAIN):
        return "An email's text can't be moved."
    if receipt.status in _BUSY:
        return 'This receipt is being read. Try again in a moment.'
    return None


def offers(user: Any, receipt: Receipt) -> list[MoveOffer]:
    """The "Move to ..." buttons to show for `receipt`: nothing for one that can't be moved or while
    Receipts' storage is frozen (the file can't be read), else a button per target that is
    available to the user and takes this file, in the user's app order."""
    if refusal(receipt) is not None or is_frozen(user):
        return []
    found: list[MoveOffer] = []
    for target in document_targets.targets_for(user, receipt.content_type, receipt.size_bytes):
        cost = document_targets.quote(target, user)
        if cost is not None:
            found.append(MoveOffer(target, cost))
    return found


def check_move(receipt: Receipt, label: str, expected_cost: int | None) -> MovePlan:
    """Every refusal of a move that needs no write.

    Raises:
        Http404: no target has this label.
        AccountFrozenError: Receipts' storage is frozen, so the file can't be read.
        MoveCostChangedError: the target's cost is not `expected_cost` (`None`: the caller
            confirmed none), nothing is charged.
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
    if target not in document_targets.targets_for(user, receipt.content_type, receipt.size_bytes):
        raise ValidationError(f"{target.name} can't take this file right now.")
    cost = document_targets.quote(target, user)
    if cost is None:
        raise ValidationError(f"{target.name} can't take this file right now.")
    if expected_cost is None or expected_cost != cost:
        raise MoveCostChangedError(cost)
    if cost and get_balance(user) < cost:
        raise InsufficientCreditsError('Insufficient credits')
    return MovePlan(target, cost)


def _read_file(receipt: Receipt) -> bytes:
    try:
        return get_storage().get_object_bytes(
            receipt.file_key, max_bytes=max(receipt.size_bytes, 1)
        )
    except ObjectTooLargeError, ClientError, BotoCoreError:
        logger.exception('Could not read the file of receipt %s to move it', receipt.pk)
        raise ValidationError('The file could not be read. Try again in a moment.') from None


def move_receipt(receipt: Receipt, plan: MovePlan) -> MoveResult:
    """Copy the receipt's file into the target, then move the receipt to the Trash (see the module
    docstring for the order and the failure cases). `plan` is what `check_move` returned.

    Raises:
        DocumentTargetRefused: the target would not take it (nothing was trashed).
        ValidationError: the file could not be read, or the receipt can no longer be moved (another
            click moved it meanwhile).
    """
    data = _read_file(receipt)
    with transaction.atomic():
        # One click at a time per receipt: the second waits here and then finds it trashed.
        current = Receipt.objects.select_for_update(of=('self',)).get(pk=receipt.pk)
        reason = refusal(current)
        if reason is not None:
            raise ValidationError(reason)
        url = plan.target.receive(
            current.user,
            data=data,
            filename=current.original_filename,
            content_type=current.content_type,
            vendor_id=current.vendor_ref_id,
            source_label=SOURCE_LABEL,
        )
        try:
            trash(current)
        except Exception:
            # The copy stands (its object and row are committed with this transaction); `trash`
            # has its own savepoint, so the transaction itself is intact.
            logger.exception(
                'Receipt %s was copied to %s but could not be trashed',
                receipt.pk,
                plan.target.label,
            )
            return MoveResult(url=url, trashed=False)
    return MoveResult(url=url, trashed=True)


__all__ = [
    'MoveCostChangedError',
    'MoveOffer',
    'MovePlan',
    'MoveResult',
    'check_move',
    'move_receipt',
    'offers',
    'refusal',
]
