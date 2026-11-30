"""Small helpers about database transactions that more than one app needs."""

from django.db import connection


def in_caller_transaction() -> bool:
    """Whether an `atomic()` block that is not the test framework's own wrapper is open: what
    "inside a transaction" means for code that must run outside one. (Django's `TestCase` wraps
    every test in an `atomic()` it marks `_from_testcase`, which is not the caller's.)"""
    return any(
        not getattr(block, '_from_testcase', False)
        for block in getattr(connection, 'atomic_blocks', [])
    )


def require_no_transaction(what: str) -> None:
    """Raise `RuntimeError` when called inside a caller's transaction.

    For code that does something a rollback cannot undo (writing an object to storage, say) and
    then owns the transaction that records it: wrapped in an outer one, a rollback after it
    returned would leave the side effect behind with nothing pointing to it.
    """
    if in_caller_transaction():
        raise RuntimeError(f'{what} must not be called inside a database transaction.')
