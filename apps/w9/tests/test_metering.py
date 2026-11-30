"""Storage billing: the twin of Receipts' (`apps/receipts/tests/test_metering.py`)."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.utils import timezone

from apps.billing.models import BillingSettings, CreditTransaction, CreditTransactionType
from apps.billing.services import add_credits, get_balance, spend_credits
from apps.core.models import Notification

from .. import jobs
from ..models import W9Account
from ..services import get_account, metering
from ..services.accounts import add_stored_bytes

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

GB = 1024**3


@pytest.fixture
def stored(funded_user):
    """The account holds 10 GB and is due for billing. At the default 0.1 credits/GB/day that is
    exactly one credit a day."""
    account = get_account(funded_user)

    def _set(gigabytes: int = 10, *, hours_ago: int = 25) -> W9Account:
        W9Account.objects.filter(pk=account.pk).update(
            stored_bytes=gigabytes * GB, last_billed_at=timezone.now() - timedelta(hours=hours_ago)
        )
        account.refresh_from_db()
        return account

    return _set


def drain(user):
    balance = get_balance(user)
    if balance:
        spend_credits(user, balance, description='drain', source='test')


def storage_spends(user):
    return CreditTransaction.objects.filter(
        user=user, source='w9', type=CreditTransactionType.SPEND
    )


class TestDailyCost:
    def test_the_rounded_up_cost_with_a_floor_of_one(self):
        price = Decimal('0.1')

        assert metering.daily_storage_cost(0, price) == 1
        assert metering.daily_storage_cost(GB, price) == 1
        assert metering.daily_storage_cost(25 * GB, price) == 3


class TestMeterAccount:
    def test_charges_a_day_of_storage_at_the_shared_price(self, stored, funded_user):
        account = stored(10)
        due_since = account.last_billed_at

        metering.meter_account(account.pk)

        account.refresh_from_db()
        assert get_balance(funded_user) == 99
        assert account.billed_days == 1
        assert account.accrued == Decimal('0')
        assert account.last_billed_at == due_since + timedelta(hours=24)  # one period, not "now"
        tx = storage_spends(funded_user).get()
        assert (tx.amount, tx.description) == (-1, 'W-9 Tracker storage, day 1')

    def test_the_price_is_the_billing_setting(self, stored, funded_user):
        BillingSettings.load()
        BillingSettings.objects.filter(pk=1).update(storage_price_per_gb_per_day=Decimal('0.5'))
        account = stored(10)

        metering.meter_account(account.pk)

        assert get_balance(funded_user) == 95

    def test_fractions_are_carried_until_a_whole_credit(self, stored, funded_user):
        account = stored(1)  # 0.1 credit a day

        for _ in range(9):
            W9Account.objects.filter(pk=account.pk).update(
                last_billed_at=timezone.now() - timedelta(hours=25)
            )
            metering.meter_account(account.pk)
        assert get_balance(funded_user) == 100
        W9Account.objects.filter(pk=account.pk).update(
            last_billed_at=timezone.now() - timedelta(hours=25)
        )
        metering.meter_account(account.pk)

        assert get_balance(funded_user) == 99

    def test_not_due_yet_is_a_no_op(self, stored, funded_user):
        account = stored(10, hours_ago=3)

        metering.meter_account(account.pk)

        assert get_balance(funded_user) == 100
        account.refresh_from_db()
        assert account.billed_days == 0

    def test_a_frozen_account_is_not_billed(self, stored, funded_user):
        account = stored(10)
        W9Account.objects.filter(pk=account.pk).update(frozen_at=timezone.now())

        metering.meter_account(account.pk)

        assert get_balance(funded_user) == 100

    def test_an_empty_account_costs_nothing(self, funded_user):
        account = get_account(funded_user)
        W9Account.objects.filter(pk=account.pk).update(
            last_billed_at=timezone.now() - timedelta(hours=25)
        )

        metering.meter_account(account.pk)

        assert get_balance(funded_user) == 100

    def test_the_first_bytes_restart_the_clock(self, funded_user):
        account = get_account(funded_user)
        W9Account.objects.filter(pk=account.pk).update(
            last_billed_at=timezone.now() - timedelta(days=30)
        )

        add_stored_bytes(funded_user.pk, 1000)

        account.refresh_from_db()
        assert timezone.now() - account.last_billed_at < timedelta(minutes=1)

    def test_bytes_never_go_below_zero(self, funded_user):
        get_account(funded_user)
        add_stored_bytes(funded_user.pk, 10)

        add_stored_bytes(funded_user.pk, -100)

        assert W9Account.objects.get(pk=funded_user.pk).stored_bytes == 0


class TestFreeze:
    def test_what_cannot_be_paid_freezes_the_account_and_tells_the_owner(
        self, stored, funded_user, django_capture_on_commit_callbacks, monkeypatch
    ):
        sent = []
        monkeypatch.setattr(
            'apps.w9.services.emails.send_email', lambda **kwargs: sent.append(kwargs) or (1, 0)
        )
        account = stored(10)
        drain(funded_user)

        with django_capture_on_commit_callbacks(execute=True):
            metering.meter_account(account.pk)

        account.refresh_from_db()
        assert account.frozen_at is not None
        assert account.billed_days == 0  # nothing was billed
        assert [mail['subject'] for mail in sent] == ['Your W-9 Tracker storage is paused']
        notice = Notification.objects.get(user=funded_user)
        assert (notice.source, notice.key) == ('w9', 'w9_account:frozen')
        assert notice.url == '/w9/'
        assert notice.title == 'W-9 Tracker storage is paused'

    def test_freezing_twice_notifies_once(self, stored, funded_user):
        account = stored(10)
        drain(funded_user)

        metering.freeze_account(account)
        metering.freeze_account(account)

        assert Notification.objects.filter(user=funded_user).count() == 1

    def test_a_notice_that_cannot_be_written_does_not_undo_the_freeze(
        self, stored, funded_user, monkeypatch
    ):
        account = stored(10)
        drain(funded_user)

        def boom(*args, **kwargs):
            raise RuntimeError('boom')

        monkeypatch.setattr('apps.w9.services.metering.notifications.notify', boom)

        metering.meter_account(account.pk)

        account.refresh_from_db()
        assert account.frozen_at is not None


class TestResume:
    def frozen(self, stored, user):
        account = stored(10)
        drain(user)
        metering.meter_account(account.pk)
        account.refresh_from_db()
        assert account.frozen_at is not None
        return account

    def test_a_top_up_that_covers_a_day_unfreezes_without_billing_the_frozen_days(
        self, stored, funded_user
    ):
        account = self.frozen(stored, funded_user)
        W9Account.objects.filter(pk=account.pk).update(
            last_billed_at=timezone.now() - timedelta(days=9)
        )
        add_credits(funded_user, 5, description='top up', source='test')

        assert metering.resume(str(funded_user.pk)) is True

        account.refresh_from_db()
        assert account.frozen_at is None
        assert timezone.now() - account.last_billed_at < timedelta(minutes=1)
        assert not Notification.objects.filter(user=funded_user, key='w9_account:frozen').exists()

    def test_the_credits_added_receiver_does_it(
        self, stored, funded_user, django_capture_on_commit_callbacks
    ):
        account = self.frozen(stored, funded_user)

        with django_capture_on_commit_callbacks(execute=True):
            add_credits(funded_user, 5, description='top up', source='test')

        account.refresh_from_db()
        assert account.frozen_at is None

    def test_too_little_leaves_it_frozen(self, stored, funded_user):
        account = stored(100)  # 10 credits a day
        drain(funded_user)
        metering.meter_account(account.pk)

        add_credits(funded_user, 5, description='top up', source='test')

        account.refresh_from_db()
        assert account.frozen_at is not None
        assert metering.resume(str(funded_user.pk)) is False

    def test_a_user_who_is_not_frozen_or_unknown_is_a_no_op(self, funded_user):
        assert metering.resume(str(funded_user.pk)) is False
        get_account(funded_user)
        assert metering.resume(str(funded_user.pk)) is False
        assert metering.resume('00000000-0000-0000-0000-000000000000') is False
        assert metering.resume('not-a-uuid') is False

    def test_a_top_up_for_a_user_who_is_not_frozen_queues_nothing(
        self, user, monkeypatch, django_capture_on_commit_callbacks
    ):
        calls = []
        monkeypatch.setattr(
            metering, 'resume_account', SimpleNamespace(enqueue=lambda *args: calls.append(args))
        )

        with django_capture_on_commit_callbacks(execute=True):
            add_credits(user, 5, description='top up', source='test')
        get_account(user)
        with django_capture_on_commit_callbacks(execute=True):
            add_credits(user, 5, description='top up', source='test')

        assert calls == []


class TestJob:
    def test_meters_every_account_with_bytes(self, stored, funded_user, other_user):
        stored(10)
        from apps.billing.services import add_credits as fund

        fund(other_user, 50, description='x', source='test')
        theirs = get_account(other_user)
        W9Account.objects.filter(pk=theirs.pk).update(
            stored_bytes=10 * GB, last_billed_at=timezone.now() - timedelta(hours=25)
        )
        empty = get_account(funded_user.__class__.objects.create_user(email='e@example.com'))

        jobs.meter_storage()

        assert get_balance(funded_user) == 99
        assert get_balance(other_user) == 49
        assert empty.pk

    def test_an_account_frozen_by_this_run_is_not_resumed_by_it(self, stored, funded_user):
        account = stored(10)
        drain(funded_user)

        jobs.meter_storage()

        account.refresh_from_db()
        assert account.frozen_at is not None

    def test_an_account_frozen_before_the_run_is_resumed_when_it_can_pay(self, stored, funded_user):
        account = stored(10)
        W9Account.objects.filter(pk=account.pk).update(frozen_at=timezone.now())

        jobs.meter_storage()

        account.refresh_from_db()
        assert account.frozen_at is None

    def test_one_failing_account_does_not_stop_the_rest(self, stored, funded_user, monkeypatch):
        stored(10)
        calls = []

        def flaky(account_pk, price):
            calls.append(account_pk)
            raise RuntimeError('boom')

        monkeypatch.setattr(jobs, 'meter_account', flaky)

        jobs.meter_storage()

        assert len(calls) == 1
