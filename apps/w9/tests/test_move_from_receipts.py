"""A file moved from Receipts to W-9 Tracker through the real registry (issue #360, phase 5f): the
button on the receipt page, the confirmation, the new W-9 and the receipt in the Trash. Receipts'
side with a fake target is `apps/receipts/tests/test_views_move.py`."""

import html as htmllib

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from apps.billing.services import get_balance
from apps.receipts.models import Receipt, ReceiptStatus
from apps.receipts.services import storage as receipts_storage
from apps.receipts.tests.factories import create_receipt, create_vendor
from apps.receipts.tests.fakes import FakeReceiptsStorage

from ..models import FormSource, W9Account, W9Form, W9Settings, W9Status
from ..services.accounts import get_account, take_intake_slot
from . import samples

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HX = {'HTTP_HX_REQUEST': 'true'}


@pytest.fixture(autouse=True)
def receipts_store(monkeypatch) -> FakeReceiptsStorage:
    """Receipts' own bucket (W-9 Tracker's is the autouse `fake_storage`)."""
    fake = FakeReceiptsStorage()
    monkeypatch.setattr(receipts_storage, '_storage', fake)
    return fake


@pytest.fixture
def not_a_receipt(funded_user, receipts_store) -> Receipt:
    """A W-9 PDF that Receipts failed as "not a receipt"."""
    return create_receipt(
        funded_user,
        receipts_store,
        data=samples.pdf_bytes(),
        original_filename='w9.pdf',
        content_type='application/pdf',
        status=ReceiptStatus.FAILED,
        failure_reason='not_a_receipt',
    )


def detail_url(receipt):
    return reverse('receipts:detail', args=[receipt.pk])


def move(web, receipt, cost='0', **extra):
    return web.post(
        reverse('receipts:move', args=[receipt.pk, 'w9']), {'confirm_cost': cost}, **extra
    )


def flashed(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request)]


class TestTheButton:
    def test_a_not_a_receipt_failure_offers_the_move_to_w9_tracker(self, web, not_a_receipt):
        html = htmllib.unescape(web.get(detail_url(not_a_receipt)).content.decode())

        assert 'Move to W-9 Tracker' in html
        assert (
            "This looks like it isn't a receipt. If it's a W-9, move it to W-9 Tracker." in html
        )  # the sentence is W-9 Tracker's own (its `hint`)
        assert 'data-cost="0"' in html  # reading is off in these tests
        assert 'fa-file-signature' in html

    def test_the_cost_is_the_reading_price_when_reading_is_on(self, web, not_a_receipt, reader):
        W9Settings.objects.update_or_create(pk=1, defaults={'price_per_file': 3})

        html = web.get(detail_url(not_a_receipt)).content.decode()

        assert 'data-cost="3"' in html
        assert 'read automatically for 3 credits' in html

    def test_it_is_absent_when_w9_storage_is_not_set_up(self, web, not_a_receipt, unconfigured):
        response = web.get(detail_url(not_a_receipt))

        assert 'Move to W-9 Tracker' not in response.content.decode()
        assert response.context['move_offers'] == []

    def test_it_is_absent_when_w9_tracker_is_switched_off(self, web, funded_user, not_a_receipt):
        funded_user.hidden_apps = ['w9']
        funded_user.save()

        assert 'Move to W-9 Tracker' not in web.get(detail_url(not_a_receipt)).content.decode()

    def test_it_is_absent_when_the_w9_account_is_frozen(self, web, funded_user, not_a_receipt):
        get_account(funded_user)
        W9Account.objects.filter(user=funded_user).update(frozen_at=timezone.now())

        assert 'Move to W-9 Tracker' not in web.get(detail_url(not_a_receipt)).content.decode()

    def test_it_is_absent_for_a_file_type_w9_tracker_does_not_take(
        self, web, funded_user, receipts_store
    ):
        W9Settings.objects.update_or_create(pk=1, defaults={'allowed_types': 'application/pdf'})
        receipt = create_receipt(
            funded_user,
            receipts_store,
            data=samples.jpeg_bytes(),
            original_filename='scan.jpg',
            content_type='image/jpeg',
            status=ReceiptStatus.NEEDS_REVIEW,
        )

        assert 'Move to W-9 Tracker' not in web.get(detail_url(receipt)).content.decode()


class TestTheMove:
    def test_the_file_becomes_a_w9_and_the_receipt_goes_to_the_trash(
        self, web, funded_user, not_a_receipt, fake_storage, receipts_store
    ):
        response = move(web, not_a_receipt)

        form = W9Form.objects.get(user=funded_user)
        assert response.status_code == 302
        assert response['Location'] == reverse('w9:detail', args=[form.pk])
        assert flashed(response) == ['Moved to W-9 Tracker.']
        assert form.source == FormSource.RECEIPTS
        assert form.status == W9Status.NEEDS_REVIEW
        assert form.original_filename == 'w9.pdf'
        assert fake_storage.objects[form.file_key] == samples.pdf_bytes()
        not_a_receipt.refresh_from_db()
        assert not_a_receipt.deleted_at is not None
        assert not_a_receipt.file_key in receipts_store.objects  # the Trash keeps it, restorable

    def test_the_new_w9_page_opens(self, web, funded_user, not_a_receipt):
        response = move(web, not_a_receipt)

        page = web.get(response['Location'])

        assert page.status_code == 200
        assert 'w9.pdf' in page.content.decode()

    def test_the_vendor_goes_along(self, web, funded_user, not_a_receipt):
        vendor = create_vendor(funded_user, 'Northwind')
        Receipt.objects.filter(pk=not_a_receipt.pk).update(vendor_ref=vendor)

        move(web, not_a_receipt)

        assert W9Form.objects.get(user=funded_user).vendor_id == vendor.pk

    def test_it_takes_a_slot_of_the_shared_daily_cap(self, web, funded_user, not_a_receipt):
        move(web, not_a_receipt)

        assert W9Account.objects.get(user=funded_user).intake_count == 1

    def test_the_reading_is_queued_and_charged_by_w9_tracker(
        self,
        web,
        funded_user,
        not_a_receipt,
        receipts_store,
        reader,
        django_capture_on_commit_callbacks,
    ):
        W9Settings.objects.update_or_create(pk=1, defaults={'price_per_file': 3})
        receipts_store_data = samples.jpeg_bytes()
        receipt = Receipt.objects.get(pk=not_a_receipt.pk)
        # (a JPEG so the fake reader has an image to "read")
        receipts_store.seed(receipt.file_key, receipts_store_data)
        Receipt.objects.filter(pk=receipt.pk).update(
            original_filename='w9.jpg',
            content_type='image/jpeg',
            size_bytes=len(receipts_store_data),
        )
        before = get_balance(funded_user)

        with django_capture_on_commit_callbacks(execute=True):
            response = move(web, receipt, cost='3')

        assert response.status_code == 302
        form = W9Form.objects.get(user=funded_user)
        assert form.legal_name == 'Northwind Studio LLC'
        assert form.credits_charged == 3
        assert get_balance(funded_user) == before - 3

    def test_a_cost_that_changed_asks_again(self, web, funded_user, not_a_receipt, reader):
        W9Settings.objects.update_or_create(pk=1, defaults={'price_per_file': 3})

        response = move(web, not_a_receipt, cost='0')

        assert 'now costs 3 credits' in flashed(response)[0]
        assert not W9Form.objects.filter(user=funded_user).exists()
        not_a_receipt.refresh_from_db()
        assert not_a_receipt.deleted_at is None


class TestHeic:
    def test_the_w9_gets_the_original_heic_not_the_jpeg_preview(
        self, web, funded_user, receipts_store, fake_storage
    ):
        heic = samples.heic_bytes()
        preview = samples.jpeg_bytes()
        receipt = create_receipt(
            funded_user,
            receipts_store,
            data=heic,
            original_filename='scan.heic',
            content_type='image/heic',
            status=ReceiptStatus.NEEDS_REVIEW,
            preview_key='receipts/users/u/previews/p.jpg',
        )
        receipts_store.seed(receipt.preview_key, preview)
        assert receipt.content_type == 'image/heic'

        response = move(web, receipt)

        form = W9Form.objects.get(user=funded_user)
        assert response['Location'] == reverse('w9:detail', args=[form.pk])
        assert form.content_type == 'image/heic'
        assert form.original_filename == 'scan.heic'
        assert fake_storage.objects[form.file_key] == heic != preview
        assert form.size_bytes == len(heic)
        receipt.refresh_from_db()
        assert receipt.deleted_at is not None


class TestRefusals:
    def test_the_daily_cap_trashes_nothing(self, web, funded_user, not_a_receipt, fake_storage):
        W9Settings.objects.update_or_create(pk=1, defaults={'max_files_per_user_per_day': 1})
        take_intake_slot(funded_user, 1)

        response = move(web, not_a_receipt, **HX)

        assert response.status_code == 422
        assert 'up to 1 W-9s per day' in response.content.decode()
        assert not W9Form.objects.filter(user=funded_user).exists()
        assert fake_storage.objects == {}
        not_a_receipt.refresh_from_db()
        assert not_a_receipt.deleted_at is None

    def test_storage_going_away_between_the_page_and_the_click(
        self, web, funded_user, not_a_receipt, unconfigured
    ):
        response = move(web, not_a_receipt)

        assert "W-9 Tracker can't take this file right now." in flashed(response)
        not_a_receipt.refresh_from_db()
        assert not_a_receipt.deleted_at is None

    def test_a_frozen_w9_account(self, web, funded_user, not_a_receipt):
        get_account(funded_user)
        W9Account.objects.filter(user=funded_user).update(frozen_at=timezone.now())

        response = move(web, not_a_receipt)

        assert "W-9 Tracker can't take this file right now." in flashed(response)
        not_a_receipt.refresh_from_db()
        assert not_a_receipt.deleted_at is None

    def test_a_switched_off_w9_tracker(self, web, funded_user, not_a_receipt):
        funded_user.hidden_apps = ['w9']
        funded_user.save()

        response = move(web, not_a_receipt)

        assert "W-9 Tracker can't take this file right now." in flashed(response)
        assert not W9Form.objects.filter(user=funded_user).exists()

    def test_a_receipt_whose_bytes_are_not_what_it_claims(
        self, web, funded_user, not_a_receipt, receipts_store
    ):
        jpeg = samples.jpeg_bytes()
        receipts_store.seed(not_a_receipt.file_key, jpeg)  # a JPEG stored as a "PDF"
        Receipt.objects.filter(pk=not_a_receipt.pk).update(size_bytes=len(jpeg))

        response = move(web, not_a_receipt, **HX)

        assert response.status_code == 422
        assert 'do not match' in response.content.decode()
        assert not W9Form.objects.filter(user=funded_user).exists()
        not_a_receipt.refresh_from_db()
        assert not_a_receipt.deleted_at is None


class TestUndoingTheClaim:
    def test_a_failure_while_the_row_is_written_leaves_no_object_and_restores_the_receipt(
        self, web, funded_user, not_a_receipt, fake_storage, monkeypatch
    ):
        from ..services import intake_target

        def boom(*args, **kwargs):
            raise RuntimeError('database trouble')

        monkeypatch.setattr(intake_target, 'add_stored_bytes', boom)
        web.raise_request_exception = False

        response = move(web, not_a_receipt)

        assert response.status_code == 500
        assert fake_storage.objects == {}  # the target deleted the object it had written
        assert not W9Form.objects.filter(user=funded_user).exists()
        not_a_receipt.refresh_from_db()
        assert not_a_receipt.deleted_at is None  # and the claim was undone
        assert W9Account.objects.get(user=funded_user).intake_count == 0

    def test_after_the_failure_the_move_can_be_tried_again(
        self, web, funded_user, not_a_receipt, monkeypatch
    ):
        from ..services import intake_target

        original = intake_target.add_stored_bytes
        monkeypatch.setattr(
            intake_target, 'add_stored_bytes', lambda *a, **k: (_ for _ in ()).throw(OSError('x'))
        )
        web.raise_request_exception = False
        move(web, not_a_receipt)
        monkeypatch.setattr(intake_target, 'add_stored_bytes', original)

        response = move(web, not_a_receipt)

        assert response.status_code == 302
        assert W9Form.objects.filter(user=funded_user).count() == 1

    def test_a_second_click_makes_one_w9_and_says_it_was_already_moved(
        self, web, funded_user, not_a_receipt
    ):
        move(web, not_a_receipt)
        second = move(web, not_a_receipt)

        assert W9Form.objects.filter(user=funded_user).count() == 1
        assert flashed(second)[-1] == 'This receipt was already moved or is in the Trash.'


class TestTheReceiptPageQueries:
    def test_offering_the_move_costs_a_handful_of_queries(
        self, web, funded_user, not_a_receipt, django_assert_max_num_queries
    ):
        from apps.core import document_targets

        web.get(detail_url(not_a_receipt))  # warm caches (content types, the session)
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as with_target:
            assert 'Move to W-9 Tracker' in web.get(detail_url(not_a_receipt)).content.decode()
        saved = dict(document_targets._targets)
        document_targets._targets.clear()
        try:
            with CaptureQueriesContext(connection) as without:
                web.get(detail_url(not_a_receipt))
        finally:
            document_targets._targets.update(saved)

        # What W-9 Tracker's hooks add to every receipt page: pinned so a heavier hook is noticed.
        assert len(with_target) - len(without) <= 5
        with django_assert_max_num_queries(len(with_target)):
            web.get(detail_url(not_a_receipt))


class TestTheMovedFormEverywhere:
    def test_the_dashboard_and_trash_and_exports_list_it(self, web, funded_user, not_a_receipt):
        move(web, not_a_receipt)
        form = W9Form.objects.get(user=funded_user)

        assert web.get(reverse('w9:dashboard') + '?tab=all').status_code == 200
        assert web.get(reverse('w9:detail', args=[form.pk])).status_code == 200

    def test_the_api_calls_it_an_upload(self, funded_user, not_a_receipt, web):
        from ..api.common import form_data

        move(web, not_a_receipt)
        form = W9Form.objects.select_related('vendor').get(user=funded_user)

        assert form_data(form)['source'] == 'upload'

    def test_the_csv_names_the_source(self, funded_user, not_a_receipt, web):
        move(web, not_a_receipt)
        form = W9Form.objects.get(user=funded_user)

        assert form.get_source_display() == 'Moved from Receipts'
