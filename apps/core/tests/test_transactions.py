"""`apps.core.transactions`: knowing whether code runs inside a caller's transaction."""

import pytest
from django.db import transaction

from apps.core.transactions import in_caller_transaction, require_no_transaction

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def test_the_test_frameworks_own_wrapper_is_not_a_callers_transaction():
    assert not in_caller_transaction()
    require_no_transaction('anything')  # does not raise


def test_an_atomic_block_is_a_callers_transaction():
    with transaction.atomic():
        assert in_caller_transaction()
        with pytest.raises(RuntimeError, match='thing must not be called inside a database'):
            require_no_transaction('thing')

    assert not in_caller_transaction()


def test_a_nested_savepoint_is_one_too():
    with transaction.atomic():
        with transaction.atomic():
            assert in_caller_transaction()


@pytest.mark.django_db(transaction=True)
def test_with_no_wrapper_at_all_nothing_is_open_until_one_is():
    assert not in_caller_transaction()
    with transaction.atomic():
        assert in_caller_transaction()
