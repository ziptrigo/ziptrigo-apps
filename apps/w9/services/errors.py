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
