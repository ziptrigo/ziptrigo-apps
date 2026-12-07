"""Shrinking a receipt's stored files (issue #391): the swap, the kept original and billing, undo,
re-cropping, the expiry of originals, the account's settings, and what the rest of Receipts does
with a shrunk page (reading, merging, splitting, reordering, purging, auto-merge)."""

import io
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone
from PIL import Image

from ..models import Receipt, ReceiptPage, ReceiptsAccount, ReceiptStatus
from ..services import (
    auto_merge,
    documents,
    image_edit,
    lifecycle,
    merging,
    page_order,
    processing,
    shrink_engine,
    shrinking,
)
from ..services.accounts import get_account
from ..services.pages import list_pages, page_file
from . import samples, shrink_samples
from .merge_support import settled

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def stored_bytes(user) -> int:
    return ReceiptsAccount.objects.get(pk=user.pk).stored_bytes


@pytest.fixture
def photo_receipt(make_receipt):
    """A read receipt whose file is a clean colour photo (that shrinks to black and white)."""
    return make_receipt(
        data=shrink_samples.clean_photo(),
        status=ReceiptStatus.PROCESSED,
        original_filename='IMG_1234.jpg',
    )


def shrink(receipt, number=1, **kwargs):
    state = shrinking.shrink_page(receipt.pk, number, **kwargs)
    receipt.refresh_from_db()
    return state


class TestShrinking:
    def test_the_file_is_switched_to_the_shrunk_one_and_the_original_kept(
        self, photo_receipt, fake_storage, funded_user
    ):
        original_key = photo_receipt.file_key
        original_size = photo_receipt.size_bytes
        before = stored_bytes(funded_user)
        assert shrink(photo_receipt) == shrinking.SHRUNK
        receipt = photo_receipt
        assert receipt.file_key != original_key
        assert receipt.kept_file_key == original_key
        assert receipt.kept_size_bytes == original_size
        assert receipt.kept_filename == 'IMG_1234.jpg'
        assert receipt.kept_content_type == 'image/jpeg'
        assert receipt.content_type == 'image/png'
        assert receipt.original_filename == 'IMG_1234.png'
        assert receipt.size_bytes == len(fake_storage.objects[receipt.file_key])
        assert receipt.size_bytes < 0.1 * original_size
        assert original_key in fake_storage.objects
        # Both are billed while the original is kept.
        assert stored_bytes(funded_user) == before + receipt.size_bytes
        assert receipt.shrink['state'] == 'shrunk'
        assert receipt.shrink['kind'] == 'bw'
        assert receipt.shrink['from_bytes'] == original_size
        assert receipt.shrink['to_bytes'] == receipt.size_bytes
        assert receipt.kept_until is not None
        assert abs(receipt.kept_until - (timezone.now() + timedelta(days=30))) < timedelta(
            minutes=1
        )

    def test_the_hash_of_the_upload_is_kept_for_duplicates(self, make_receipt):
        receipt = make_receipt(
            data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED, sha256='abc'
        )
        shrink(receipt)
        assert receipt.sha256 == 'abc'

    def test_the_crop_is_baked_in_and_kept_with_the_original(self, make_receipt, fake_storage):
        image = shrink_samples.receipt_image((1000, 2000), shade=False)
        edit = {'quarter': 0, 'fine': 0, 'crop': [0.0, 0.0, 0.5, 0.5]}
        receipt = make_receipt(
            data=shrink_samples.encode(image, 'PNG'),
            status=ReceiptStatus.PROCESSED,
            image_edit=edit,
        )
        shrink(receipt)
        assert receipt.image_edit == {}
        assert receipt.kept_image_edit == edit
        shrunk = Image.open(io.BytesIO(fake_storage.objects[receipt.file_key]))
        assert shrunk.size == (500, 1000)

    def test_a_file_that_cannot_gain_enough_is_kept_as_it_is(self, make_receipt, fake_storage):
        receipt = make_receipt(data=shrink_samples.bilevel_png(), status=ReceiptStatus.PROCESSED)
        key = receipt.file_key
        objects = set(fake_storage.objects)
        assert shrink(receipt) == shrinking.KEPT
        assert receipt.file_key == key
        assert receipt.kept_file_key == ''
        assert receipt.shrink['state'] == 'kept'
        assert set(fake_storage.objects) == objects

    def test_a_file_that_cannot_be_read_is_kept_and_remembered(self, make_receipt, fake_storage):
        receipt = make_receipt(data=b'%PDF-1.7 broken', status=ReceiptStatus.PROCESSED)
        assert shrink(receipt) == shrinking.FAILED
        assert receipt.kept_file_key == ''
        assert receipt.shrink == {'state': 'failed', 'error': 'UnreadableDocumentError'}

    def test_a_missing_object_is_failed_not_raised(self, make_receipt, fake_storage):
        receipt = make_receipt(status=ReceiptStatus.PROCESSED)
        del fake_storage.objects[receipt.file_key]
        assert shrink(receipt) == shrinking.FAILED

    def test_a_scanned_pdf_is_shrunk(self, make_receipt):
        receipt = make_receipt(
            data=shrink_samples.colour_scan_pdf(),
            status=ReceiptStatus.PROCESSED,
            original_filename='scan.pdf',
        )
        assert shrink(receipt) == shrinking.SHRUNK
        assert receipt.content_type == 'application/pdf'
        assert receipt.original_filename == 'scan.pdf'
        assert receipt.shrink['kind'] == 'pdf_reencoded'

    @pytest.mark.parametrize(
        'fields',
        [
            {'status': ReceiptStatus.PROCESSING},
            {'status': ReceiptStatus.RECEIVED},
            {'status': ReceiptStatus.PROCESSED, 'deleted_at': timezone.now()},
            {'status': ReceiptStatus.FAILED, 'failure_reason': 'too_large'},
        ],
    )
    def test_what_cannot_be_shrunk_now_is_left_alone(self, make_receipt, fields):
        receipt = make_receipt(data=shrink_samples.clean_photo(), **fields)
        assert shrink(receipt) is None
        assert receipt.kept_file_key == ''
        assert receipt.shrink == {}

    def test_an_email_body_is_never_shrunk(self, make_receipt):
        receipt = make_receipt(
            data=b'<html><body>Receipt</body></html>',
            content_type='text/html',
            status=ReceiptStatus.PROCESSED,
        )
        assert shrink(receipt) is None

    def test_the_automatic_shrink_leaves_a_page_with_any_state_alone(self, photo_receipt):
        Receipt.objects.filter(pk=photo_receipt.pk).update(shrink={'state': 'undone'})
        assert shrink(photo_receipt, automatic=True) is None
        assert shrink(photo_receipt) == shrinking.SHRUNK

    def test_a_page_already_shrunk_is_not_shrunk_twice(self, photo_receipt, fake_storage):
        shrink(photo_receipt)
        key = photo_receipt.file_key
        assert shrink(photo_receipt) is None
        assert photo_receipt.file_key == key

    def test_a_page_changed_while_it_was_shrunk_is_not_touched(
        self, photo_receipt, fake_storage, monkeypatch
    ):
        real = documents.prepare_input

        def edited_meanwhile(*args, **kwargs):
            result = real(*args, **kwargs)
            Receipt.objects.filter(pk=photo_receipt.pk).update(
                image_edit={'quarter': 1, 'fine': 0, 'crop': [0, 0, 1, 1]}
            )
            return result

        monkeypatch.setattr(documents, 'prepare_input', edited_meanwhile)
        objects = set(fake_storage.objects)
        before = stored_bytes(photo_receipt.user)
        assert shrink(photo_receipt) is None
        assert photo_receipt.kept_file_key == ''
        assert set(fake_storage.objects) == objects  # the shrunk object was deleted again
        assert stored_bytes(photo_receipt.user) == before

    def test_a_reply_that_is_not_what_it_says_is_refused(self, photo_receipt, monkeypatch):
        monkeypatch.setattr(
            documents,
            'prepare_input',
            lambda *a, **k: documents.PreparedInput(
                images=[b'not a png'], shrunk={'kind': 'bw', 'content_type': 'image/png'}
            ),
        )
        assert shrink(photo_receipt) == shrinking.FAILED
        assert photo_receipt.kept_file_key == ''

    def test_a_page_of_a_merged_receipt_is_shrunk_on_its_own(self, make_receipt, funded_user):
        first = settled(make_receipt, data=shrink_samples.clean_photo())
        second = settled(make_receipt, data=shrink_samples.noisy_gray_png())
        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])
        assert shrinking.shrink_page(merged.pk, 2) == shrinking.SHRUNK
        page = ReceiptPage.objects.get(receipt=merged, number=2)
        assert page.kept_file_key
        merged.refresh_from_db()
        assert merged.kept_file_key == ''


class TestRetention:
    def test_zero_deletes_the_original_at_once(self, photo_receipt, fake_storage, funded_user):
        ReceiptsAccount.objects.filter(pk=funded_user.pk).update(original_retention_days=0)
        original_key = photo_receipt.file_key
        shrink(photo_receipt)
        assert photo_receipt.kept_file_key == ''
        assert original_key not in fake_storage.objects
        assert stored_bytes(funded_user) == photo_receipt.size_bytes
        with pytest.raises(ValidationError):
            shrinking.undo(photo_receipt, 1)

    def test_the_job_deletes_originals_whose_time_is_up(
        self, photo_receipt, fake_storage, funded_user
    ):
        shrink(photo_receipt)
        original_key = photo_receipt.kept_file_key
        assert shrinking.purge_expired_originals() == 0
        Receipt.objects.filter(pk=photo_receipt.pk).update(
            kept_until=timezone.now() - timedelta(seconds=1)
        )
        assert shrinking.purge_expired_originals() == 1
        photo_receipt.refresh_from_db()
        assert photo_receipt.kept_file_key == ''
        assert photo_receipt.shrink['state'] == 'shrunk'
        assert original_key not in fake_storage.objects
        assert stored_bytes(funded_user) == photo_receipt.size_bytes

    def test_a_storage_error_leaves_the_original_for_the_next_run(
        self, photo_receipt, fake_storage, monkeypatch
    ):
        shrink(photo_receipt)
        Receipt.objects.filter(pk=photo_receipt.pk).update(
            kept_until=timezone.now() - timedelta(seconds=1)
        )

        def broken(key):
            raise RuntimeError('S3 is down')

        monkeypatch.setattr(fake_storage, 'delete_object', broken)
        assert shrinking.purge_expired_originals() == 0
        photo_receipt.refresh_from_db()
        assert photo_receipt.kept_file_key

    def test_changing_the_days_moves_the_kept_until(self, photo_receipt, funded_user):
        shrink(photo_receipt)
        shrinking.update_settings(funded_user, retention_days=5)
        photo_receipt.refresh_from_db()
        assert abs(photo_receipt.kept_until - (timezone.now() + timedelta(days=5))) < timedelta(
            minutes=1
        )
        assert get_account(funded_user).original_retention_days == 5

    @pytest.mark.parametrize('value', [-1, 366, 'ten', True, 1.5])
    def test_the_days_must_be_0_to_365(self, funded_user, value):
        with pytest.raises(ValidationError):
            shrinking.update_settings(funded_user, retention_days=value)

    def test_the_automatic_shrink_can_be_turned_off(self, funded_user):
        shrinking.update_settings(funded_user, shrink_new_files=False)
        assert get_account(funded_user).shrink_new_files is False


class TestUndo:
    def test_the_original_comes_back_with_its_crop(
        self, make_receipt, fake_storage, funded_user, django_capture_on_commit_callbacks
    ):
        edit = {'quarter': 0, 'fine': 0, 'crop': [0.0, 0.0, 0.5, 0.5]}
        receipt = make_receipt(
            data=shrink_samples.clean_photo(),
            status=ReceiptStatus.PROCESSED,
            image_edit=edit,
            original_filename='IMG_1.jpg',
        )
        original_key = receipt.file_key
        before = stored_bytes(funded_user)
        shrink(receipt)
        shrunk_key = receipt.file_key
        with django_capture_on_commit_callbacks(execute=True):
            shrinking.undo(receipt, 1)
        receipt.refresh_from_db()
        assert receipt.file_key == original_key
        assert receipt.image_edit == edit
        assert receipt.content_type == 'image/jpeg'
        assert receipt.original_filename == 'IMG_1.jpg'
        assert receipt.kept_file_key == ''
        assert receipt.shrink['state'] == 'undone'
        assert shrunk_key not in fake_storage.objects
        assert stored_bytes(funded_user) == before

    def test_nothing_to_undo_without_a_kept_original(self, photo_receipt):
        with pytest.raises(ValidationError, match='no longer kept'):
            shrinking.undo(photo_receipt, 1)

    def test_not_in_the_trash(self, photo_receipt):
        shrink(photo_receipt)
        Receipt.objects.filter(pk=photo_receipt.pk).update(deleted_at=timezone.now())
        with pytest.raises(ValidationError, match='Restore'):
            shrinking.undo(photo_receipt, 1)

    def test_an_undone_page_is_not_shrunk_by_itself_again(self, photo_receipt):
        shrink(photo_receipt)
        shrinking.undo(photo_receipt, 1)
        assert shrink(photo_receipt, automatic=True) is None


class TestCroppingAgain:
    def test_a_new_crop_is_made_on_the_original_and_shrunk_again(
        self, make_receipt, fake_storage, django_capture_on_commit_callbacks
    ):
        image = shrink_samples.receipt_image((1000, 2000), shade=False)
        receipt = make_receipt(
            data=shrink_samples.encode(image, 'PNG'),
            status=ReceiptStatus.PROCESSED,
            image_edit={'quarter': 0, 'fine': 0, 'crop': [0.0, 0.0, 0.5, 0.5]},
        )
        original_key = receipt.file_key
        shrink(receipt)
        page = page_file(receipt, 1)
        # The dialog edits the original: its token and starting edit are the original's.
        assert image_edit.editing_edit(page) == receipt.kept_image_edit
        token = image_edit.page_token(page)
        new_edit = {'quarter': 0, 'fine': 0, 'crop': [0.0, 0.0, 1.0, 0.5]}
        with django_capture_on_commit_callbacks(execute=True):
            image_edit.save_edit(receipt, 1, new_edit, token)
        receipt.refresh_from_db()
        assert receipt.kept_file_key == original_key
        assert receipt.kept_image_edit == new_edit
        assert receipt.image_edit == {}
        assert receipt.shrink['state'] == 'shrunk'
        shrunk = Image.open(io.BytesIO(fake_storage.objects[receipt.file_key]))
        assert shrunk.size == (1000, 1000)

    def test_the_same_crop_changes_nothing(self, photo_receipt):
        shrink(photo_receipt)
        key = photo_receipt.file_key
        page = page_file(photo_receipt, 1)
        image_edit.save_edit(photo_receipt, 1, {}, image_edit.page_token(page))
        photo_receipt.refresh_from_db()
        assert photo_receipt.file_key == key


class TestTheRestOfReceipts:
    def test_the_ai_reads_the_kept_original(self, photo_receipt, fake_storage, monkeypatch):
        shrink(photo_receipt)
        read: list[str] = []
        real = fake_storage.get_object_bytes

        def spy(key, **kwargs):
            read.append(key)
            return real(key, **kwargs)

        monkeypatch.setattr(fake_storage, 'get_object_bytes', spy)
        Receipt.objects.filter(pk=photo_receipt.pk).update(status=ReceiptStatus.RECEIVED)
        processing.process(str(photo_receipt.pk))
        assert read == [photo_receipt.kept_file_key]

    def test_reading_with_the_original_gone_reads_the_shrunk_file(self, photo_receipt):
        shrink(photo_receipt)
        page = page_file(photo_receipt, 1)
        assert page.for_reading().file_key == photo_receipt.kept_file_key
        Receipt.objects.filter(pk=photo_receipt.pk).update(kept_file_key='')
        photo_receipt.refresh_from_db()
        assert page_file(photo_receipt, 1).for_reading().file_key == photo_receipt.file_key

    def test_purging_deletes_both_files_and_frees_both(
        self, photo_receipt, fake_storage, funded_user
    ):
        shrink(photo_receipt)
        keys = [photo_receipt.file_key, photo_receipt.kept_file_key]
        Receipt.objects.filter(pk=photo_receipt.pk).update(deleted_at=timezone.now())
        assert lifecycle.purge_receipt(photo_receipt)
        for key in keys:
            assert key not in fake_storage.objects
        assert stored_bytes(funded_user) == 0

    def test_merging_splitting_and_reordering_carry_the_kept_original(
        self, make_receipt, funded_user
    ):
        first = settled(make_receipt, data=samples.jpeg_bytes((210, 300)))
        second = settled(make_receipt, data=shrink_samples.clean_photo())
        shrinking.shrink_page(second.pk, 1)
        second.refresh_from_db()
        kept = second.kept_file_key
        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])
        page = ReceiptPage.objects.get(receipt=merged, number=2)
        assert page.kept_file_key == kept
        assert page.shrink['state'] == 'shrunk'

        page_order.reorder_pages(merged, [2, 1])
        merged.refresh_from_db()
        assert merged.kept_file_key == kept
        page_order.reorder_pages(merged, [2, 1])

        result = merging.split_receipt(merged, [2])
        [split] = result.created
        assert split.kept_file_key == kept
        assert split.kept_image_edit == {}

    def test_the_purge_frees_what_list_pages_counts(self, photo_receipt):
        shrink(photo_receipt)
        [page] = list_pages(photo_receipt)
        assert page.stored_bytes == photo_receipt.size_bytes + photo_receipt.kept_size_bytes
        assert set(page.keys) == {photo_receipt.file_key, photo_receipt.kept_file_key}

    def test_a_crop_the_person_made_still_keeps_it_out_of_the_automatic_merge(self, make_receipt):
        receipt = settled(
            make_receipt,
            data=shrink_samples.clean_photo(),
            image_edit={'quarter': 0, 'fine': 0, 'crop': [0.0, 0.0, 0.5, 0.5]},
        )
        shrinking.shrink_page(receipt.pk, 1)
        receipt.refresh_from_db()
        assert receipt.image_edit == {}
        assert not auto_merge.eligible(receipt)


@pytest.mark.auto_shrink
class TestAfterReading:
    def test_a_receipt_read_is_shrunk_when_the_account_says_so(
        self, make_receipt, django_capture_on_commit_callbacks
    ):
        receipt = make_receipt(data=shrink_samples.clean_photo())
        with django_capture_on_commit_callbacks(execute=True):
            processing.process(str(receipt.pk))
        receipt.refresh_from_db()
        assert receipt.status in (ReceiptStatus.PROCESSED, ReceiptStatus.NEEDS_REVIEW)
        assert receipt.shrink['state'] == 'shrunk'

    def test_not_when_it_is_turned_off(
        self, make_receipt, funded_user, django_capture_on_commit_callbacks
    ):
        shrinking.update_settings(funded_user, shrink_new_files=False)
        receipt = make_receipt(data=shrink_samples.clean_photo())
        with django_capture_on_commit_callbacks(execute=True):
            processing.process(str(receipt.pk))
        receipt.refresh_from_db()
        assert receipt.shrink == {}

    def test_a_failed_reading_is_not_shrunk(
        self, make_receipt, fake_ai, django_capture_on_commit_callbacks
    ):
        from .fakes import sample_extraction

        fake_ai.default = sample_extraction(is_receipt=False)
        receipt = make_receipt(data=shrink_samples.clean_photo())
        with django_capture_on_commit_callbacks(execute=True):
            processing.process(str(receipt.pk))
        receipt.refresh_from_db()
        assert receipt.status == ReceiptStatus.FAILED
        assert receipt.shrink == {}


def test_the_engine_constants_are_what_the_issue_asks():
    assert shrink_engine.MAX_LONG_EDGE_PX == 2000
    assert shrink_engine.JPEG_QUALITY == 75
    assert shrink_engine.MIN_GAIN == 0.10
