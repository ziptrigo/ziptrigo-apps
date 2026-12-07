"""Moving a receipt's file to another product ("Move to W-9 Tracker", issue #360, phase 5f):
`services/move.py`, `views/move.py` and the buttons on the receipt page, against a fake target
(`apps.core.document_targets`), so Receipts is tested without W-9 Tracker. The real target is
tested end to end in `apps/w9/tests/test_move_from_receipts.py`."""

import html as htmllib

import pytest
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

from apps.billing.services import get_balance
from apps.core import document_targets
from apps.core.document_targets import DocumentTarget, DocumentTargetRefused
from apps.core.transactions import in_caller_transaction

from ..models import Receipt, ReceiptStatus
from ..services import move
from ..services.accounts import get_account
from .factories import create_receipt, create_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HX = {'HTTP_HX_REQUEST': 'true'}
PDF = b'%PDF-1.4\n% a W-9\n%%EOF'


class FakeTarget:
    """A product that takes in documents, recording what it receives."""

    def __init__(
        self,
        label='fakeapp',
        *,
        cost=2,
        name='Fake App',
        hint="If it's a W-9, move it to Fake App.",
    ):
        self.cost = cost
        self.accept = True
        self.is_available = True
        self.refuse_with: str | None = None
        self.raise_with: Exception | None = None
        self.received: list[dict] = []
        self.in_transaction_when_called: bool | None = None
        self.target = DocumentTarget(
            label=label,
            name=name,
            icon='fas fa-box',
            accepts=lambda content_type, size: self.accept,
            available=lambda user: self.is_available,
            quote=lambda user: self.cost,
            receive=self._receive,
            hint=hint,
        )

    def _receive(self, user, **kwargs):
        self.in_transaction_when_called = in_caller_transaction()
        if self.refuse_with:
            raise DocumentTargetRefused(self.refuse_with)
        if self.raise_with:
            raise self.raise_with
        self.received.append({'user': user, **kwargs})
        return '/fakeapp/item-1/'


@pytest.fixture
def fake(monkeypatch) -> FakeTarget:
    """The only registered target (the real ones register from `ready()`); the user's apps are
    the real products, so the fake's label is "no product": always offered, last."""
    fake = FakeTarget()
    monkeypatch.setattr(document_targets, '_targets', {fake.target.label: fake.target})
    return fake


@pytest.fixture
def pdf_receipt(make_receipt):
    return make_receipt(
        data=PDF,
        original_filename='w9.pdf',
        content_type='application/pdf',
        status=ReceiptStatus.FAILED,
        failure_reason='not_a_receipt',
    )


def move_url(receipt, label='fakeapp'):
    return reverse('receipts:move', args=[receipt.pk, label])


def detail(web, receipt):
    return web.get(reverse('receipts:detail', args=[receipt.pk]))


def flashed(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request)]


def post_move(web, receipt, *, cost='2', label='fakeapp', **extra):
    data = {} if cost is None else {'confirm_cost': cost}
    return web.post(move_url(receipt, label), data, **extra)


class TestOffers:
    def test_a_failed_not_a_receipt_file_offers_the_move_prominently(self, web, pdf_receipt, fake):
        response = detail(web, pdf_receipt)

        html = response.content.decode()
        assert response.context['move_offers'][0].label == 'fakeapp'
        assert 'Move to Fake App' in html
        assert (
            "This looks like it isn't a receipt. If it's a W-9, move it to Fake App."
            in htmllib.unescape(html)
        )
        assert f'data-url="{move_url(pdf_receipt)}"' in html
        assert 'data-cost="2"' in html

    def test_the_sentence_is_the_targets_own_wording(self, web, pdf_receipt, monkeypatch):
        """Receipts says nothing about W-9s itself: the target describes what it takes."""
        other = FakeTarget(hint="If it's a sketch, move it to Fake App.")
        monkeypatch.setattr(document_targets, '_targets', {'fakeapp': other.target})

        html = htmllib.unescape(detail(web, pdf_receipt).content.decode())

        assert "This looks like it isn't a receipt. If it's a sketch, move it to Fake App." in html
        assert 'W-9' not in html.split('data-move-hint')[1].split('</p>')[0]

    def test_a_target_with_no_hint_gets_a_neutral_sentence(self, web, pdf_receipt, monkeypatch):
        plain = FakeTarget(hint='')
        monkeypatch.setattr(document_targets, '_targets', {'fakeapp': plain.target})

        html = htmllib.unescape(detail(web, pdf_receipt).content.decode())

        assert "This looks like it isn't a receipt. You can move it to Fake App." in html

    def test_several_targets_each_say_their_own_part(self, web, pdf_receipt, monkeypatch):
        one = FakeTarget('fakeapp', hint='If it is a form, move it to Fake App.')
        two = FakeTarget('otherapp', hint='', name='Other App')
        monkeypatch.setattr(
            document_targets, '_targets', {'fakeapp': one.target, 'otherapp': two.target}
        )

        html = htmllib.unescape(detail(web, pdf_receipt).content.decode())

        assert (
            "This looks like it isn't a receipt. If it is a form, move it to Fake App. "
            'You can move it to Other App.' in html
        )

    def test_another_failure_offers_the_button_without_the_hint(self, web, make_receipt, fake):
        receipt = make_receipt(
            data=PDF,
            original_filename='w9.pdf',
            content_type='application/pdf',
            status=ReceiptStatus.FAILED,
            failure_reason='unreadable',
        )

        html = detail(web, receipt).content.decode()

        assert 'Move to Fake App' in html
        assert 'data-move-hint' not in html

    def test_a_settled_receipt_offers_it_among_the_other_actions(self, web, make_receipt, fake):
        receipt = make_receipt(
            data=PDF,
            original_filename='w9.pdf',
            content_type='application/pdf',
            status=ReceiptStatus.NEEDS_REVIEW,
        )

        html = detail(web, receipt).content.decode()

        assert 'Move to Fake App' in html
        assert 'data-move-hint' not in html

    def test_the_modal_says_what_happens_and_what_it_costs(self, web, pdf_receipt, fake):
        html = detail(web, pdf_receipt).content.decode()

        assert 'The file is copied into Fake App and read automatically for 2 credits' in html
        assert 'this receipt is moved to the Trash' in html
        assert 'data-label="Move to Fake App (2 credits)"' in html

    def test_a_free_move_says_so(self, web, pdf_receipt, fake):
        fake.cost = 0

        html = detail(web, pdf_receipt).content.decode()

        assert 'The file is copied into Fake App (free)' in html
        assert 'data-label="Move to Fake App"' in html
        assert 'data-cost="0"' in html

    def test_nothing_is_offered_when_no_target_takes_the_file(self, web, pdf_receipt, fake):
        fake.accept = False

        html = detail(web, pdf_receipt).content.decode()

        assert 'Move to Fake App' not in html
        assert 'data-move-hint' not in html

    def test_nothing_is_offered_when_the_target_is_unavailable(self, web, pdf_receipt, fake):
        fake.is_available = False

        assert 'Move to Fake App' not in detail(web, pdf_receipt).content.decode()

    def test_nothing_is_offered_when_there_is_no_target_at_all(self, web, pdf_receipt, monkeypatch):
        monkeypatch.setattr(document_targets, '_targets', {})

        assert detail(web, pdf_receipt).context['move_offers'] == []

    def test_an_app_the_user_switched_off_is_not_offered(
        self, web, funded_user, pdf_receipt, monkeypatch
    ):
        from apps.core import products

        fake = FakeTarget(label='w9')
        monkeypatch.setattr(document_targets, '_targets', {'w9': fake.target})
        funded_user.hidden_apps = ['w9']
        funded_user.save()
        assert 'w9' in {p.label for p in products.get_products()}

        assert 'Move to Fake App' not in detail(web, pdf_receipt).content.decode()

    @pytest.mark.parametrize('content_type', ['text/html', 'text/plain'])
    def test_an_email_body_is_never_offered(self, web, make_receipt, fake, content_type):
        receipt = make_receipt(
            data=b'<p>hello</p>',
            original_filename='',
            content_type=content_type,
            status=ReceiptStatus.NEEDS_REVIEW,
        )

        assert 'Move to Fake App' not in detail(web, receipt).content.decode()

    def test_a_receipt_being_read_is_not_offered(self, web, make_receipt, fake):
        receipt = make_receipt(
            data=PDF,
            original_filename='w9.pdf',
            content_type='application/pdf',
            status=ReceiptStatus.PROCESSING,
        )

        assert 'Move to Fake App' not in detail(web, receipt).content.decode()

    def test_a_trashed_receipt_is_not_offered(self, web, pdf_receipt, fake):
        from ..services import trash

        trash(pdf_receipt)

        assert 'Move to Fake App' not in detail(web, pdf_receipt).content.decode()

    def test_a_frozen_account_is_not_offered(self, web, pdf_receipt, fake, freeze):
        assert 'Move to Fake App' not in detail(web, pdf_receipt).content.decode()

    def test_a_target_whose_quote_raises_is_left_out(self, web, pdf_receipt, monkeypatch):
        def boom(user):
            raise RuntimeError('broken')

        broken = DocumentTarget(
            'fakeapp', 'Fake App', 'x', lambda c, s: True, lambda u: True, boom, lambda u, **k: '/'
        )
        monkeypatch.setattr(document_targets, '_targets', {'fakeapp': broken})

        assert detail(web, pdf_receipt).status_code == 200
        assert 'Move to Fake App' not in detail(web, pdf_receipt).content.decode()


class TestQueryCost:
    """Offering a move runs on every receipt page, so what a target's hooks cost is pinned."""

    def count(self, web, receipt) -> int:
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        detail(web, receipt)  # warm caches (content types, the session)
        with CaptureQueriesContext(connection) as queries:
            assert detail(web, receipt).status_code == 200
        return len(queries)

    def test_a_target_whose_hooks_read_nothing_adds_no_query(
        self, web, pdf_receipt, fake, monkeypatch
    ):
        with_target = self.count(web, pdf_receipt)
        monkeypatch.setattr(document_targets, '_targets', {})

        assert with_target == self.count(web, pdf_receipt)

    def test_the_page_stays_within_a_budget_with_a_target(self, web, pdf_receipt, fake):
        assert self.count(web, pdf_receipt) <= 14


class TestMoving:
    def test_copies_then_trashes_and_lands_on_the_new_item(
        self, web, funded_user, pdf_receipt, fake
    ):
        vendor = create_vendor(funded_user, 'Northwind')
        Receipt.objects.filter(pk=pdf_receipt.pk).update(vendor_ref=vendor)

        response = post_move(web, pdf_receipt)

        assert response.status_code == 302
        assert response['Location'] == '/fakeapp/item-1/'
        assert flashed(response) == ['Moved to Fake App.']
        [received] = fake.received
        assert received['user'] == funded_user
        assert received['data'] == PDF
        assert received['filename'] == 'w9.pdf'
        assert received['content_type'] == 'application/pdf'
        assert received['vendor_id'] == vendor.pk
        assert received['source_label'] == 'Receipts'
        pdf_receipt.refresh_from_db()
        assert pdf_receipt.deleted_at is not None

    def test_htmx_gets_an_hx_redirect(self, web, pdf_receipt, fake):
        response = post_move(web, pdf_receipt, **HX)

        assert response.status_code == 200
        assert response['HX-Redirect'] == '/fakeapp/item-1/'

    def test_a_receipt_with_no_vendor_sends_none(self, web, pdf_receipt, fake):
        post_move(web, pdf_receipt)

        assert fake.received[0]['vendor_id'] is None

    def test_receipts_does_not_charge_for_it(self, web, funded_user, pdf_receipt, fake):
        before = get_balance(funded_user)

        post_move(web, pdf_receipt)

        assert get_balance(funded_user) == before  # the target charges when it reads

    def test_nothing_is_refunded_for_the_reading_that_was_charged(
        self, web, funded_user, pdf_receipt, fake
    ):
        Receipt.objects.filter(pk=pdf_receipt.pk).update(refunded_at=None)
        before = get_balance(funded_user)

        post_move(web, pdf_receipt)

        assert get_balance(funded_user) == before

    def test_the_receipts_bytes_stay_stored_in_the_trash(
        self, web, funded_user, pdf_receipt, fake, fake_storage
    ):
        post_move(web, pdf_receipt)

        pdf_receipt.refresh_from_db()
        assert pdf_receipt.file_key in fake_storage.objects
        assert get_account(funded_user).stored_bytes == len(PDF)

    def test_the_receipt_is_claimed_before_the_target_is_called_and_outside_any_transaction(
        self, web, pdf_receipt, fake
    ):
        seen = []
        original = fake.target.receive

        def receive(user, **kwargs):
            seen.append(Receipt.objects.get(pk=pdf_receipt.pk).deleted_at)
            return original(user, **kwargs)

        object.__setattr__(fake.target, 'receive', receive)

        post_move(web, pdf_receipt)

        assert seen[0] is not None  # already in the Trash when the target was called
        assert fake.in_transaction_when_called is False  # no transaction around the copy
        pdf_receipt.refresh_from_db()
        assert pdf_receipt.deleted_at == seen[0]

    def test_a_caller_wrapping_the_move_in_a_transaction_is_refused(self, pdf_receipt, fake):
        plan = move.check_move(Receipt.objects.get(pk=pdf_receipt.pk), 'fakeapp', 2)

        with transaction.atomic():
            with pytest.raises(RuntimeError, match='must not be called inside a database'):
                move.move_receipt(pdf_receipt, plan)

        assert fake.received == []
        pdf_receipt.refresh_from_db()
        assert pdf_receipt.deleted_at is None  # not even claimed


class TestRefusedByTheTarget:
    def test_a_refusal_trashes_nothing_and_says_why(self, web, pdf_receipt, fake):
        fake.refuse_with = 'You can add up to 50 W-9s per day.'

        response = post_move(web, pdf_receipt)

        assert response.status_code == 302
        assert response['Location'] == reverse('receipts:detail', args=[pdf_receipt.pk])
        assert flashed(response) == ['You can add up to 50 W-9s per day.']
        pdf_receipt.refresh_from_db()
        assert pdf_receipt.deleted_at is None

    def test_htmx_gets_the_message_in_the_pages_slot(self, web, pdf_receipt, fake):
        fake.refuse_with = 'Paused.'

        response = post_move(web, pdf_receipt, **HX)

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#receipt-form-msg'
        assert 'Paused.' in response.content.decode()
        pdf_receipt.refresh_from_db()
        assert pdf_receipt.deleted_at is None

    def test_a_target_that_crashes_puts_the_receipt_back(self, web, pdf_receipt, fake):
        fake.raise_with = RuntimeError('boom')
        web.raise_request_exception = False

        response = post_move(web, pdf_receipt)

        assert response.status_code == 500
        pdf_receipt.refresh_from_db()
        assert pdf_receipt.deleted_at is None

    def test_a_refusal_restores_the_receipt_so_it_can_be_moved_again(self, web, pdf_receipt, fake):
        fake.refuse_with = 'Paused.'
        post_move(web, pdf_receipt)
        fake.refuse_with = None

        response = post_move(web, pdf_receipt)

        assert response['Location'] == '/fakeapp/item-1/'
        assert len(fake.received) == 1

    def test_the_undo_leaves_a_receipt_alone_that_was_restored_and_trashed_again(
        self, web, pdf_receipt, fake
    ):
        """The undo is conditional on `deleted_at` still being the claim's value."""
        from django.utils import timezone

        later = timezone.now()

        def receive(user, **kwargs):
            Receipt.objects.filter(pk=pdf_receipt.pk).update(deleted_at=later)
            raise DocumentTargetRefused('No.')

        object.__setattr__(fake.target, 'receive', receive)

        post_move(web, pdf_receipt)

        pdf_receipt.refresh_from_db()
        assert pdf_receipt.deleted_at == later

    def test_duplicate_flags_pointing_at_the_receipt_survive_a_refused_move(
        self, web, pdf_receipt, make_receipt, fake
    ):
        twin = make_receipt(
            data=PDF,
            original_filename='w9.pdf',
            content_type='application/pdf',
            status=ReceiptStatus.NEEDS_REVIEW,
            possible_duplicate_of=pdf_receipt,
        )
        fake.refuse_with = 'No.'

        post_move(web, pdf_receipt)

        twin.refresh_from_db()
        assert twin.possible_duplicate_of_id == pdf_receipt.pk

    def test_and_are_cleared_by_a_move_that_succeeds(self, web, pdf_receipt, make_receipt, fake):
        twin = make_receipt(
            data=PDF,
            original_filename='w9.pdf',
            content_type='application/pdf',
            status=ReceiptStatus.NEEDS_REVIEW,
            possible_duplicate_of=pdf_receipt,
        )

        post_move(web, pdf_receipt)

        twin.refresh_from_db()
        assert twin.possible_duplicate_of_id is None


class TestTheCostIsConfirmed:
    def test_a_different_cost_asks_again_and_changes_nothing(
        self, web, funded_user, pdf_receipt, fake
    ):
        before = get_balance(funded_user)

        response = post_move(web, pdf_receipt, cost='1')

        assert response['Location'] == reverse('receipts:detail', args=[pdf_receipt.pk])
        [message] = flashed(response)
        assert 'now costs 2 credits' in message and 'Confirm it from the Move button' in message
        assert fake.received == []
        pdf_receipt.refresh_from_db()
        assert pdf_receipt.deleted_at is None
        assert get_balance(funded_user) == before

    def test_the_page_then_shows_the_new_cost(self, web, pdf_receipt, fake):
        fake.cost = 5
        post_move(web, pdf_receipt, cost='2')

        assert 'data-cost="5"' in detail(web, pdf_receipt).content.decode()

    def test_a_cost_that_became_free_says_so(self, web, pdf_receipt, fake):
        fake.cost = 0

        response = post_move(web, pdf_receipt, cost='2')

        assert 'is now free' in flashed(response)[0]
        assert fake.received == []

    @pytest.mark.parametrize('sent', [None, '', 'abc', '-1', '2.5', '١'])
    def test_no_confirmed_cost_says_so_and_does_not_claim_the_cost_changed(
        self, web, pdf_receipt, fake, sent
    ):
        response = post_move(web, pdf_receipt, cost=sent)

        assert flashed(response) == ['Confirm the cost to move this receipt.']
        assert fake.received == []
        pdf_receipt.refresh_from_db()
        assert pdf_receipt.deleted_at is None

    def test_a_free_move_is_confirmed_with_zero(self, web, pdf_receipt, fake):
        fake.cost = 0

        response = post_move(web, pdf_receipt, cost='0')

        assert response['Location'] == '/fakeapp/item-1/'

    def test_not_enough_credits_for_the_reading_is_refused_with_a_top_up(
        self, web, funded_user, pdf_receipt, fake
    ):
        fake.cost = 500

        response = post_move(web, pdf_receipt, cost='500', **HX)

        assert response.status_code == 422
        body = response.content.decode()
        assert 'have enough credits' in body and 'Top up your credits' in body
        assert fake.received == []


class TestOtherRefusals:
    def test_an_unknown_target_is_a_404(self, web, pdf_receipt, fake):
        assert post_move(web, pdf_receipt, label='nope').status_code == 404

    def test_another_users_receipt_is_a_404(self, client, other_user, pdf_receipt, fake):
        client.force_login(other_user)

        assert post_move_client(client, pdf_receipt).status_code == 404
        assert fake.received == []

    def test_needs_login(self, client, pdf_receipt, fake):
        response = post_move_client(client, pdf_receipt)

        assert response.status_code == 302
        assert '/login' in response['Location']
        assert fake.received == []

    def test_get_is_not_allowed(self, web, pdf_receipt, fake):
        assert web.get(move_url(pdf_receipt)).status_code == 405

    def test_an_unfinished_upload_is_a_404(self, web, funded_user, fake, fake_storage):
        receipt = create_receipt(funded_user, fake_storage, data=PDF, uploaded=False)

        assert post_move(web, receipt).status_code == 404

    def test_a_target_that_stopped_taking_it_is_refused(self, web, pdf_receipt, fake):
        fake.is_available = False

        response = post_move(web, pdf_receipt)

        assert "Fake App can't take this file right now." in flashed(response)
        assert fake.received == []

    def test_a_target_whose_app_was_switched_off_is_refused(
        self, web, funded_user, pdf_receipt, monkeypatch
    ):
        fake = FakeTarget(label='w9')
        monkeypatch.setattr(document_targets, '_targets', {'w9': fake.target})
        funded_user.hidden_apps = ['w9']
        funded_user.save()

        response = post_move(web, pdf_receipt, label='w9')

        assert "Fake App can't take this file right now." in flashed(response)
        assert fake.received == []

    @pytest.mark.parametrize('content_type', ['text/html', 'text/plain'])
    def test_an_email_body_cannot_be_moved(self, web, make_receipt, fake, content_type):
        receipt = make_receipt(
            data=b'<p>hi</p>',
            original_filename='',
            content_type=content_type,
            status=ReceiptStatus.NEEDS_REVIEW,
        )

        response = post_move(web, receipt)

        assert fake.received == []
        assert response.status_code == 302
        receipt.refresh_from_db()
        assert receipt.deleted_at is None

    @pytest.mark.parametrize('status', [ReceiptStatus.RECEIVED, ReceiptStatus.PROCESSING])
    def test_a_receipt_being_read_cannot_be_moved(self, web, make_receipt, fake, status):
        receipt = make_receipt(
            data=PDF, original_filename='w9.pdf', content_type='application/pdf', status=status
        )

        response = post_move(web, receipt)

        assert 'being read' in flashed(response)[0]
        assert fake.received == []

    def test_a_trashed_receipt_cannot_be_moved(self, web, pdf_receipt, fake):
        from ..services import trash

        trash(pdf_receipt)

        response = post_move(web, pdf_receipt)

        assert 'was already moved or is in the Trash' in flashed(response)[0]
        assert fake.received == []

    def test_a_second_click_after_the_move_copies_nothing_and_says_so(self, web, pdf_receipt, fake):
        post_move(web, pdf_receipt)
        second = post_move(web, pdf_receipt)

        assert len(fake.received) == 1
        assert flashed(second)[-1] == 'This receipt was already moved or is in the Trash.'

    def test_a_claim_lost_after_the_checks_copies_nothing(self, pdf_receipt, fake):
        """Two clicks that both passed `check_move`: the second loses the claim, reads no file
        and calls no target."""
        stale = Receipt.objects.get(pk=pdf_receipt.pk)
        plan = move.check_move(stale, 'fakeapp', 2)
        move.move_receipt(pdf_receipt, plan)  # the other click won
        fake.received.clear()

        with pytest.raises(ValidationError, match='already moved or is in the Trash'):
            move.move_receipt(stale, plan)

        assert fake.received == []

    def test_a_frozen_account_is_refused_with_a_top_up(self, web, pdf_receipt, fake, freeze):
        response = post_move(web, pdf_receipt, **HX)

        assert response.status_code == 422
        assert 'Top up your credits' in response.content.decode()
        assert fake.received == []

    def test_a_file_that_cannot_be_read_is_refused_and_not_trashed(
        self, web, pdf_receipt, fake, fake_storage
    ):
        del fake_storage.objects[pdf_receipt.file_key]

        response = post_move(web, pdf_receipt)

        assert 'could not be read' in flashed(response)[0]
        assert fake.received == []
        pdf_receipt.refresh_from_db()
        assert pdf_receipt.deleted_at is None


def post_move_client(client, receipt, label='fakeapp'):
    return client.post(move_url(receipt, label), {'confirm_cost': '2'})


class TestRateLimit:
    @pytest.fixture(autouse=True)
    def limited(self, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'RECEIPTS_MOVE_USER': (1, 3600)}

    def test_over_the_limit_is_a_429_and_moves_nothing(self, web, make_receipt, fake):
        first = make_receipt(
            data=PDF,
            original_filename='a.pdf',
            content_type='application/pdf',
            status=ReceiptStatus.NEEDS_REVIEW,
        )
        second = make_receipt(
            data=PDF,
            original_filename='b.pdf',
            content_type='application/pdf',
            status=ReceiptStatus.NEEDS_REVIEW,
        )

        assert post_move(web, first, **HX).status_code == 200
        limited = post_move(web, second, **HX)

        assert limited.status_code == 429
        assert limited['HX-Retarget'] == '#receipt-form-msg'
        assert len(fake.received) == 1
        second.refresh_from_db()
        assert second.deleted_at is None

    def test_a_refused_request_spends_none_of_it(self, web, pdf_receipt, fake):
        for cost in ('1', 'abc', None, '9'):  # every one refused before the limit is charged
            post_move(web, pdf_receipt, cost=cost, **HX)
        fake.refuse_with = None

        assert post_move(web, pdf_receipt, **HX).status_code == 200
        assert len(fake.received) == 1

    def test_a_second_click_on_a_moved_receipt_is_refused_before_the_limit(
        self, web, pdf_receipt, fake
    ):
        assert post_move(web, pdf_receipt, **HX).status_code == 200

        second = post_move(web, pdf_receipt, **HX)

        assert second.status_code == 422  # the refusal, not a 429
        assert 'already moved' in second.content.decode()

    def test_a_refusal_of_the_target_spends_one(self, web, pdf_receipt, fake):
        fake.refuse_with = 'No.'
        assert post_move(web, pdf_receipt, **HX).status_code == 422

        fake.refuse_with = None
        assert post_move(web, pdf_receipt, **HX).status_code == 429

    def test_an_unknown_target_spends_none(self, web, pdf_receipt, fake):
        assert post_move(web, pdf_receipt, label='nope').status_code == 404

        assert post_move(web, pdf_receipt, **HX).status_code == 200


def test_the_rule_exists(settings):
    assert settings.RATELIMIT_RULES['RECEIPTS_MOVE_USER'] == (30, 3600)


class TestAShrunkFile:
    def test_the_kept_original_is_what_moves(self, make_receipt, fake):
        """Issue #391: a shrunk file may be black and white, and the original goes when the moved
        receipt is purged: the original is handed over while it is kept."""
        from ..services import move, shrinking
        from . import shrink_samples

        receipt = make_receipt(
            data=shrink_samples.clean_photo(),
            status=ReceiptStatus.FAILED,
            failure_reason='not_a_receipt',
            original_filename='w9.jpg',
        )
        assert shrinking.shrink_page(receipt.pk, 1) == shrinking.SHRUNK
        receipt.refresh_from_db()
        plan = move.check_move(receipt, 'fakeapp', 2)
        move.move_receipt(receipt, plan)
        [received] = fake.received
        assert received['data'] == shrink_samples.clean_photo()
        assert received['content_type'] == 'image/jpeg'
        assert received['filename'] == 'w9.jpg'
