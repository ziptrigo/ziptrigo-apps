from django.core.exceptions import ValidationError


class AccountFrozenError(Exception):
    """The account's storage could not be paid for, so uploads and downloads are refused until the
    balance is topped up."""

    def __init__(self, message: str = 'Your W-9s are paused until you add credits.') -> None:
        super().__init__(message)
        self.message = message


class StorageNotConfiguredError(ValidationError):
    """W-9 file storage is not set up on this site (`storage.is_configured()` is false): uploads
    and downloads are refused, the rest of W-9 Tracker works."""

    MESSAGE = "W-9 uploads aren't set up on this site yet."

    def __init__(self) -> None:
        super().__init__(self.MESSAGE)


class ExportStorageNotConfiguredError(StorageNotConfiguredError):
    """The same, said for "Download files": the one wording the dialog and the confirm share
    (`EXPORT_STORAGE_MESSAGE`)."""

    MESSAGE = (
        "W-9 files aren't set up on this site yet, so there is nothing to download. "
        'You can still use Export CSV.'
    )


#: What the "Download files" dialog and its confirm say when storage isn't set up.
EXPORT_STORAGE_MESSAGE = ExportStorageNotConfiguredError.MESSAGE


class UnknownVendorError(ValidationError):
    """The vendor is not the user's, or is gone (merged away or deleted in another tab since it was
    looked up). The decision view answers a 404; a form save shows it under the vendor field."""

    MESSAGE = 'Unknown vendor.'

    def __init__(self, message: str = MESSAGE) -> None:
        super().__init__(message)


class DailyLimitExceededError(ValidationError):
    """The user already added the maximum number of W-9s (uploaded or emailed) in the last 24
    hours."""


class ChangedElsewhereError(ValidationError):
    """The W-9 changed (its vendor was merged away) between the read and the lock: the caller
    reloads and tries again. The web shows the message; the API answers 409."""

    MESSAGE = 'This W-9 was changed in another tab. Reload the page and try again.'

    def __init__(self) -> None:
        super().__init__(self.MESSAGE)


class BeingReadError(ValidationError):
    """The W-9 is being read automatically, so an edit of what is read from the form (or reading
    it again) is refused until the reading settles. The web shows the message; the API answers
    409."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class ReadingCostChangedError(ValidationError):
    """Reading a W-9 again costs `cost` credits, not what the caller confirmed (`expected_cost`):
    nothing was charged or changed. The API answers 409 naming the real cost."""

    def __init__(self, cost: int) -> None:
        super().__init__(f'Reading this W-9 now costs {cost} credits.')
        self.cost = cost
