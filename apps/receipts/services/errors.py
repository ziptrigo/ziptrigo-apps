"""Errors the Receipts services raise for the web views and the API to map (402, 400, ...)."""

from django.core.exceptions import ValidationError

from apps.core.services.export_errors import (
    ExportCostChangedError,
    ExportInProgressError,
    ExportPartMissingError,
)

__all__ = [
    'AccountFrozenError',
    'AutoCropCostChangedError',
    'DailyLimitExceededError',
    'ExportCostChangedError',
    'ExportInProgressError',
    'ExportPartMissingError',
    'MergeCostChangedError',
]


class AccountFrozenError(Exception):
    """The account's storage could not be paid for, so previews, downloads, new uploads and
    processing are refused until the balance is topped up. (The API answers 402.)"""

    def __init__(self, message: str = 'Your receipts are paused until you add credits.') -> None:
        super().__init__(message)
        self.message = message


class DailyLimitExceededError(ValidationError):
    """The user already added the maximum number of receipts in the last 24 hours."""


class MergeCostChangedError(ValidationError):
    """Reading a merged receipt again now costs `cost` credits, not what the user confirmed:
    nothing was merged or charged, and the dialog asks again with the new total."""

    def __init__(self, cost: int) -> None:
        if cost:
            text = f'Reading the merged receipt again now costs {cost} credit{"s" if cost != 1 else ""}.'
        else:
            text = 'Reading the merged receipt again is now free.'
        super().__init__(f'{text} Confirm it to continue.')
        self.cost = cost


class AutoCropCostChangedError(ValidationError):
    """Auto-crop now costs `price` credits, not what the button showed: nothing was found or
    charged, and the dialog updates the button's label."""

    def __init__(self, price: int) -> None:
        text = (
            f'Auto-crop now costs {price} credit{"s" if price != 1 else ""}.'
            if price
            else 'Auto-crop is now free.'
        )
        super().__init__(text)
        self.price = price
