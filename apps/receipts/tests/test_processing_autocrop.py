"""Auto-crop at intake (issue #388): a photo added with auto-crop on is cropped to the receipt
before it is read, the crop is stored and charged in one transaction, and nothing about it ever
fails, delays, retries or refunds a receipt."""

import io

import pytest
from PIL import Image, ImageDraw

from apps.billing.models import CreditTransaction, CreditTransactionType
from apps.billing.services import get_balance, spend_credits

from ..models import Receipt, ReceiptPage, ReceiptsSettings, ReceiptStatus
from ..services import ai, image_edit, merging, page_order, processing
from ..services.pages import page_file
from ..services.storage import preview_key
from . import samples
from .fakes import sample_outline
from .merge_support import distinct_jpeg, settled

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

#: A 400 x 300 photo; `sample_outline()` is the middle 60% x 80% of it.
PHOTO_SIZE = (400, 300)


def photo(size=PHOTO_SIZE) -> bytes:
    image = Image.new('RGB', size, (90, 70, 50))
    ImageDraw.Draw(image).rectangle(
        (size[0] * 0.2, size[1] * 0.1, size[0] * 0.8, size[1] * 0.9), fill=(245, 245, 245)
    )
    out = io.BytesIO()
    image.save(out, format='JPEG')
    return out.getvalue()


def run(receipt) -> Receipt:
    processing.process(str(receipt.pk))
    receipt.refresh_from_db()
    return receipt


def sent_size(fake_ai) -> tuple[int, int]:
    """The size of the (first) image the AI was sent for reading."""
    [request] = fake_ai.calls
    return Image.open(io.BytesIO(request.images[0].data)).size


def crop_charges(user):
    return CreditTransaction.objects.filter(
        user=user, type=CreditTransactionType.SPEND, description__startswith='Receipts: auto-crop'
    )


def spends(user):
    return CreditTransaction.objects.filter(user=user, type=CreditTransactionType.SPEND)


@pytest.fixture
def cropping(fake_ai):
    """The fake AI finds the receipt in the middle of every photo."""
    fake_ai.outline = sample_outline()
    return fake_ai


class TestCroppedBeforeTheReading:
    def test_the_ai_is_sent_the_cropped_image(self, make_receipt, cropping):
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert receipt.status == ReceiptStatus.PROCESSED
        width, height = sent_size(cropping)
        # 60% x 80% of 400 x 300, plus 1% of the receipt's width on each side.
        assert 240 <= width <= 252 and 240 <= height <= 252

    def test_the_edit_is_stored_automatic_and_the_page_marked_tried(self, make_receipt, cropping):
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert receipt.image_edit['auto'] is True
        assert receipt.image_edit['quarter'] == 0 and receipt.image_edit['fine'] == 0
        assert receipt.auto_crop_checked is True
        assert image_edit.is_auto(receipt.image_edit)

    def test_the_stored_file_never_changes(self, make_receipt, cropping, fake_storage):
        data = photo()
        receipt = make_receipt(data=data, auto_crop_requested=True)

        run(receipt)

        assert fake_storage.objects[receipt.file_key] == data

    def test_the_ai_that_finds_the_receipt_is_shown_the_uncropped_photo(
        self, make_receipt, cropping
    ):
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        [located] = cropping.locate_calls
        assert (located.width, located.height) == PHOTO_SIZE  # at most 1600, so as it is
        assert Image.open(io.BytesIO(located.image.data)).size == PHOTO_SIZE
        assert located.image.mime_type == 'image/jpeg'

    def test_a_big_photo_is_shown_to_the_ai_smaller(self, make_receipt, cropping):
        receipt = make_receipt(data=photo((3000, 2000)), auto_crop_requested=True)

        run(receipt)

        [located] = cropping.locate_calls
        assert max(located.width, located.height) == 1600
        assert (located.width, located.height) == (1600, 1067)

    def test_it_costs_one_credit_on_top_of_the_reading(self, make_receipt, funded_user, cropping):
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert get_balance(funded_user) == 98
        [charge] = crop_charges(funded_user)
        assert charge.amount == -1 and charge.source == 'receipts'
        assert charge.description == 'Receipts: auto-crop: receipt.jpg'
        assert spends(funded_user).count() == 2

    def test_the_description_cuts_a_long_file_name(self, make_receipt, funded_user, cropping):
        receipt = make_receipt(
            data=photo(), auto_crop_requested=True, original_filename='x' * 100 + '.jpg'
        )

        run(receipt)

        [charge] = crop_charges(funded_user)
        assert charge.description == 'Receipts: auto-crop: ' + 'x' * 60

    def test_the_price_comes_from_the_settings(
        self, make_receipt, funded_user, cropping, receipts_settings
    ):
        ReceiptsSettings.objects.filter(pk=1).update(auto_crop_price=4)
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert get_balance(funded_user) == 100 - 1 - 4

    def test_a_price_of_zero_is_free_but_still_crops(
        self, make_receipt, funded_user, cropping, receipts_settings
    ):
        ReceiptsSettings.objects.filter(pk=1).update(auto_crop_price=0)
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert receipt.image_edit['auto'] is True
        assert get_balance(funded_user) == 99
        assert crop_charges(funded_user).count() == 0

    def test_the_reading_is_charged_first(self, make_receipt, funded_user, cropping):
        """A balance that covers only the reading pays for the reading."""
        spend_credits(funded_user, 99, description='Spend down', source='test')
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert receipt.status == ReceiptStatus.PROCESSED
        assert receipt.image_edit == {} and receipt.auto_crop_checked is True
        assert get_balance(funded_user) == 0
        assert crop_charges(funded_user).count() == 0


class TestWhenItIsNotAsked:
    def test_a_receipt_added_without_it_is_never_located(self, make_receipt, cropping):
        receipt = make_receipt(data=photo(), auto_crop_requested=False)

        run(receipt)

        assert cropping.locate_calls == []
        assert receipt.image_edit == {} and receipt.auto_crop_checked is False
        assert sent_size(cropping) == PHOTO_SIZE

    def test_without_the_ai_it_is_simply_off(self, make_receipt, cropping, monkeypatch):
        monkeypatch.setattr(ai, 'autocrop_available', lambda: False)
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert cropping.locate_calls == []
        assert receipt.status == ReceiptStatus.PROCESSED
        assert receipt.auto_crop_checked is False

    def test_a_pdf_is_never_cropped_or_charged_for_it(self, make_receipt, funded_user, cropping):
        receipt = make_receipt(
            data=samples.scanned_pdf_bytes(),
            content_type='application/pdf',
            auto_crop_requested=True,
        )

        run(receipt)

        assert cropping.locate_calls == []
        assert crop_charges(funded_user).count() == 0 and receipt.auto_crop_checked is False

    def test_an_email_body_is_never_cropped(self, make_receipt, funded_user, cropping):
        receipt = make_receipt(
            data=b'<html><body>Total 4.20 paid</body></html>',
            content_type='text/html',
            original_filename='',
            auto_crop_requested=True,
        )

        run(receipt)

        assert cropping.locate_calls == []
        assert crop_charges(funded_user).count() == 0

    def test_a_page_the_person_cropped_is_not_cropped_again(
        self, make_receipt, funded_user, cropping
    ):
        edit = {'quarter': 0, 'fine': 0.0, 'crop': [0.1, 0.1, 0.5, 0.5]}
        receipt = make_receipt(data=photo(), auto_crop_requested=True, image_edit=edit)

        run(receipt)

        assert cropping.locate_calls == []
        assert receipt.image_edit == edit
        assert crop_charges(funded_user).count() == 0

    def test_a_frozen_account_waits_and_nothing_is_located(
        self, make_receipt, cropping, freeze, funded_user
    ):
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert receipt.status == ReceiptStatus.WAITING_FOR_CREDITS
        assert cropping.locate_calls == []
        assert receipt.auto_crop_checked is False
        assert get_balance(funded_user) == 100

    def test_a_receipt_that_cannot_pay_for_its_reading_waits_and_is_not_cropped(
        self, make_receipt, funded_user, cropping
    ):
        spend_credits(funded_user, 100, description='Spend all', source='test')
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert receipt.status == ReceiptStatus.WAITING_FOR_CREDITS
        assert cropping.locate_calls == []


class TestItNeverCostsTheReceiptAnything:
    @pytest.mark.parametrize(
        'answer',
        [None, Exception('timeout'), RuntimeError('boom'), ValueError('x')],
        ids=['no receipt found', 'timeout', 'bug', 'value error'],
    )
    def test_a_failure_leaves_the_photo_as_it_is_and_charges_nothing(
        self, make_receipt, funded_user, fake_ai, answer
    ):
        fake_ai.locate_queue = [answer]
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert receipt.status == ReceiptStatus.PROCESSED
        assert receipt.image_edit == {} and receipt.auto_crop_checked is True
        assert sent_size(fake_ai) == PHOTO_SIZE
        assert get_balance(funded_user) == 99  # the reading only
        assert crop_charges(funded_user).count() == 0
        assert (
            CreditTransaction.objects.filter(
                user=funded_user, type=CreditTransactionType.REFUND
            ).count()
            == 0
        )

    def test_a_receipt_filling_the_photo_is_not_cropped_or_charged(
        self, make_receipt, funded_user, fake_ai
    ):
        fake_ai.outline = sample_outline([(0, 0), (1, 0), (1, 1), (0, 1)])
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert receipt.image_edit == {} and receipt.auto_crop_checked is True
        assert crop_charges(funded_user).count() == 0

    def test_an_outline_that_contradicts_its_orientation_is_not_used(
        self, make_receipt, funded_user, fake_ai
    ):
        fake_ai.outline = sample_outline(orientation=180)  # an upright outline, said upside down
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert receipt.image_edit == {} and receipt.auto_crop_checked is True
        assert crop_charges(funded_user).count() == 0

    def test_a_failure_to_read_the_stored_preview_is_still_just_no_crop(
        self, make_receipt, funded_user, cropping, fake_storage, monkeypatch
    ):
        receipt = make_receipt(
            data=samples.heic_bytes(), preview_key='gone.jpg', auto_crop_requested=True
        )

        run(receipt)  # the HEIC's stored preview is not in the bucket

        assert receipt.status == ReceiptStatus.PROCESSED
        assert receipt.image_edit == {} and receipt.auto_crop_checked is True
        assert crop_charges(funded_user).count() == 0

    def test_a_broken_save_is_logged_and_the_receipt_is_read(
        self, make_receipt, cropping, monkeypatch, caplog
    ):
        def broken(*args, **kwargs):
            raise RuntimeError('database trouble')

        monkeypatch.setattr(image_edit, 'save_auto_edit', broken)
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        run(receipt)

        assert receipt.status == ReceiptStatus.PROCESSED
        assert str(receipt.pk) in caplog.text and 'database trouble' not in caplog.text

    def test_the_log_names_the_receipt_and_never_the_photo(self, make_receipt, fake_ai, caplog):
        fake_ai.locate_queue = [RuntimeError('SECRET-VENDOR-TEXT')]
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        with caplog.at_level('DEBUG'):
            run(receipt)

        assert 'SECRET-VENDOR-TEXT' not in caplog.text


class TestTheEditIsDecidedUnderTheLock:
    def test_a_crop_the_person_made_meanwhile_wins_and_nothing_is_charged(
        self, make_receipt, funded_user, fake_ai
    ):
        receipt = make_receipt(data=photo(), auto_crop_requested=True)
        manual = {'quarter': 1, 'fine': 0.0, 'crop': [0.0, 0.0, 0.5, 0.5]}

        def locate_while_the_person_crops(request):
            image_edit.save_edit(receipt, 1, manual)
            return sample_outline()

        fake_ai.locate = locate_while_the_person_crops
        run(receipt)

        assert receipt.image_edit == manual
        assert crop_charges(funded_user).count() == 0
        assert receipt.status == ReceiptStatus.PROCESSED

    def test_a_balance_that_ran_out_meanwhile_stores_no_crop(
        self, make_receipt, funded_user, fake_ai
    ):
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        def locate_while_spending(request):
            spend_credits(funded_user, 99, description='Other spending', source='test')
            return sample_outline()

        fake_ai.locate = locate_while_spending
        run(receipt)

        assert receipt.status == ReceiptStatus.PROCESSED
        assert receipt.image_edit == {} and receipt.auto_crop_checked is True
        assert crop_charges(funded_user).count() == 0
        assert get_balance(funded_user) == 0

    def test_an_account_paused_meanwhile_stores_no_crop(
        self, make_receipt, funded_user, fake_ai, freeze
    ):
        # `freeze` is applied before the run here, so drive the service as the pipeline does.
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        stored = image_edit.save_auto_edit(
            receipt,
            1,
            image_edit.clean_edit({'crop': [0, 0, 0.5, 1], 'auto': True}),
            receipt.file_key,
        )

        receipt.refresh_from_db()
        assert stored == {} and receipt.image_edit == {} and receipt.auto_crop_checked is True
        assert crop_charges(funded_user).count() == 0

    def test_a_page_that_moved_on_to_another_file_is_left_alone(self, make_receipt, funded_user):
        receipt = make_receipt(data=photo(), auto_crop_requested=True)

        stored = image_edit.save_auto_edit(
            receipt,
            1,
            {'quarter': 0, 'fine': 0.0, 'crop': [0, 0, 0.5, 1], 'auto': True},
            'other-key',
        )

        receipt.refresh_from_db()
        assert stored == {} and receipt.image_edit == {} and receipt.auto_crop_checked is False
        assert crop_charges(funded_user).count() == 0

    def test_a_page_already_tried_is_never_charged_again(self, make_receipt, funded_user):
        receipt = make_receipt(data=photo(), auto_crop_requested=True, auto_crop_checked=True)

        stored = image_edit.save_auto_edit(
            receipt,
            1,
            {'quarter': 0, 'fine': 0.0, 'crop': [0, 0, 0.5, 1], 'auto': True},
            receipt.file_key,
        )

        receipt.refresh_from_db()
        assert stored == {} and receipt.image_edit == {}
        assert crop_charges(funded_user).count() == 0

    def test_the_crop_and_its_charge_are_one_transaction(
        self, make_receipt, funded_user, cropping, monkeypatch
    ):
        """If writing the edit fails after the credits were taken, the credits come back."""
        receipt = make_receipt(data=photo(), auto_crop_requested=True)
        original = image_edit._save_row

        def failing(locked, row, *fields):
            if 'image_edit' in fields:
                raise RuntimeError('write failed')
            return original(locked, row, *fields)

        monkeypatch.setattr(image_edit, '_save_row', failing)

        run(receipt)

        assert receipt.status == ReceiptStatus.PROCESSED
        assert receipt.image_edit == {}
        assert crop_charges(funded_user).count() == 0
        assert get_balance(funded_user) == 99

    def test_a_trashed_receipt_is_marked_tried_but_not_cropped(self, make_receipt, funded_user):
        from django.utils import timezone

        receipt = make_receipt(data=photo(), auto_crop_requested=True, deleted_at=timezone.now())

        stored = image_edit.save_auto_edit(
            receipt,
            1,
            {'quarter': 0, 'fine': 0.0, 'crop': [0, 0, 0.5, 1], 'auto': True},
            receipt.file_key,
        )

        receipt.refresh_from_db()
        assert stored == {} and receipt.image_edit == {} and receipt.auto_crop_checked is True
        assert crop_charges(funded_user).count() == 0


class TestOnlyOnce:
    def test_a_rerun_does_not_crop_again_or_charge_for_it(
        self, make_receipt, funded_user, cropping
    ):
        receipt = make_receipt(data=photo(), auto_crop_requested=True)
        run(receipt)
        edit = receipt.image_edit

        Receipt.objects.filter(pk=receipt.pk).update(
            status=ReceiptStatus.RECEIVED, attempt_id=receipt.attempt_id.__class__(int=1)
        )
        run(receipt)

        assert len(cropping.locate_calls) == 1
        assert receipt.image_edit == edit
        assert crop_charges(funded_user).count() == 1
        # The reading again is charged as ever; the crop is read as it was.
        assert get_balance(funded_user) == 100 - 1 - 1 - 1

    def test_a_retry_after_a_transient_error_does_not_crop_again(
        self, make_receipt, funded_user, cropping
    ):
        receipt = make_receipt(data=photo(), auto_crop_requested=True)
        cropping.queue = [ai.TransientAIError('busy')]

        run(receipt)
        assert receipt.status == ReceiptStatus.RECEIVED  # waiting for its retry
        Receipt.objects.filter(pk=receipt.pk).update(next_attempt_at=None)
        run(receipt)

        assert receipt.status == ReceiptStatus.PROCESSED
        assert len(cropping.locate_calls) == 1
        assert crop_charges(funded_user).count() == 1
        # The second reading sees the stored crop.
        width, height = Image.open(io.BytesIO(cropping.calls[1].images[0].data)).size
        assert width < PHOTO_SIZE[0]

    def test_a_failed_attempt_is_not_tried_twice_either(self, make_receipt, fake_ai):
        fake_ai.locate_queue = [None, sample_outline()]
        receipt = make_receipt(data=photo(), auto_crop_requested=True)
        run(receipt)
        Receipt.objects.filter(pk=receipt.pk).update(status=ReceiptStatus.RECEIVED)

        run(receipt)

        assert len(fake_ai.locate_calls) == 1
        assert receipt.image_edit == {}


class TestHeic:
    def test_a_heic_with_no_preview_is_located_in_the_heic_and_its_preview_stored_plain(
        self, make_receipt, funded_user, cropping, fake_storage
    ):
        receipt = make_receipt(
            data=samples.heic_bytes((400, 300)),
            original_filename='IMG.heic',
            auto_crop_requested=True,
        )

        run(receipt)

        assert receipt.preview_key == preview_key(funded_user.pk, receipt.pk)
        [located] = cropping.locate_calls
        assert (located.width, located.height) == (400, 300)
        assert receipt.image_edit['auto'] is True and receipt.auto_crop_checked is True
        # The AI reads the crop, taken from the original: the stored preview is the plain one.
        assert sent_size(cropping)[0] < 400
        preview = Image.open(io.BytesIO(fake_storage.objects[receipt.preview_key]))
        assert preview.size == (400, 300)
        assert crop_charges(funded_user).count() == 1

    @pytest.fixture
    def child_runs(self, monkeypatch):
        """Every call of `documents.prepare_input` (one sandboxed child run each in production),
        as `'locate'` or the edit it was asked to apply (`{}` for none)."""
        from ..services import documents

        calls: list = []
        real = documents.prepare_input

        def spy(data, content_type, **kwargs):
            calls.append('locate' if kwargs.get('locate') else kwargs.get('image_edit') or {})
            return real(data, content_type, **kwargs)

        monkeypatch.setattr(documents, 'prepare_input', spy)
        return calls

    def test_a_heic_with_no_preview_takes_two_child_runs_like_any_photo(
        self, make_receipt, funded_user, cropping, fake_storage, child_runs
    ):
        receipt = make_receipt(
            data=samples.heic_bytes((400, 300)),
            original_filename='IMG.heic',
            auto_crop_requested=True,
        )

        run(receipt)

        # Located in the HEIC itself, then read once with the crop: never read plain first.
        assert child_runs == ['locate', receipt.image_edit]
        assert receipt.image_edit['auto'] is True
        # The preview stored from that run is the plain, whole picture.
        preview = Image.open(io.BytesIO(fake_storage.objects[receipt.preview_key]))
        assert preview.size == (400, 300)
        assert sent_size(cropping)[0] < 400

    def test_a_heic_whose_crop_cannot_be_paid_is_read_whole(
        self, make_receipt, funded_user, cropping, fake_storage, child_runs
    ):
        user = funded_user
        spend_credits(user, get_balance(user), description='spent', source='test')
        ReceiptsSettings.load()
        ReceiptsSettings.objects.update(price_per_file=0)
        receipt = make_receipt(data=samples.heic_bytes((400, 300)), auto_crop_requested=True)

        run(receipt)

        assert receipt.status == ReceiptStatus.PROCESSED
        assert receipt.image_edit == {} and receipt.auto_crop_checked is True
        assert receipt.preview_key and fake_storage.objects[receipt.preview_key]
        # The crop could not be stored, so the reading is redone of the whole photo.
        assert child_runs[-1] == {}
        assert sent_size(cropping) == (400, 300)
        assert crop_charges(user).count() == 0

    def test_a_heic_in_which_no_receipt_is_found_takes_two_runs_and_is_marked_tried(
        self, make_receipt, funded_user, fake_ai, child_runs
    ):
        receipt = make_receipt(data=samples.heic_bytes(), auto_crop_requested=True)

        run(receipt)

        assert child_runs == ['locate', {}]
        assert receipt.image_edit == {} and receipt.auto_crop_checked is True
        assert crop_charges(funded_user).count() == 0

    def test_a_heic_that_has_its_preview_is_located_from_it(
        self, make_receipt, funded_user, cropping, fake_storage
    ):
        key = preview_key(funded_user.pk, 'x')
        fake_storage.seed(key, photo())
        receipt = make_receipt(
            data=samples.heic_bytes((400, 300)),
            content_type='image/heic',
            preview_key=key,
            auto_crop_requested=True,
        )

        run(receipt)

        [located] = cropping.locate_calls
        assert (located.width, located.height) == PHOTO_SIZE
        assert receipt.image_edit['auto'] is True
        assert sent_size(cropping)[0] < 400

    def test_a_heic_that_cannot_be_located_is_read_plain_and_its_preview_kept(
        self, make_receipt, funded_user, fake_ai, fake_storage
    ):
        receipt = make_receipt(data=samples.heic_bytes(), auto_crop_requested=True)

        run(receipt)

        assert receipt.status == ReceiptStatus.PROCESSED
        assert receipt.preview_key and receipt.image_edit == {}
        assert receipt.auto_crop_checked is True


class TestPagesCarryTheFlag:
    @pytest.fixture
    def pair(self, make_receipt):
        first = settled(
            make_receipt,
            vendor='Acme',
            amount='10.00',
            data=distinct_jpeg(1),
            auto_crop_checked=True,
            image_edit={'quarter': 0, 'fine': 0.0, 'crop': [0.1, 0.1, 0.5, 0.5], 'auto': True},
        )
        second = settled(make_receipt, vendor='Acme', amount='10.00', data=distinct_jpeg(2))
        return first, second

    def test_a_merge_gives_the_page_the_flag_of_its_file(self, funded_user, pair):
        first, second = pair

        merged = merging.merge_receipts(funded_user, [second.pk, first.pk])

        [page] = ReceiptPage.objects.filter(receipt=merged)
        assert merged.auto_crop_checked is False
        assert page.auto_crop_checked is True and page.image_edit['auto'] is True

    def test_reordering_moves_the_flag_with_the_file(self, funded_user, pair):
        first, second = pair
        merged = merging.merge_receipts(funded_user, [second.pk, first.pk])

        page_order.reorder_pages(merged, [2, 1])

        merged.refresh_from_db()
        [page] = ReceiptPage.objects.filter(receipt=merged)
        assert merged.auto_crop_checked is True and merged.image_edit['auto'] is True
        assert page.auto_crop_checked is False and page.image_edit == {}

    def test_a_split_gives_the_receipt_its_file_s_flag(self, funded_user, pair):
        first, second = pair
        merged = merging.merge_receipts(funded_user, [second.pk, first.pk])

        result = merging.split_receipt(merged, [2])

        [created] = result.created
        assert created.auto_crop_checked is True and created.image_edit['auto'] is True

    def test_a_merged_receipt_read_again_never_crops_a_page_it_took_in(
        self, make_receipt, funded_user, cropping
    ):
        one = settled(
            make_receipt, vendor='Acme', amount='10.00', data=photo(), auto_crop_requested=True
        )
        other = settled(make_receipt, vendor='Acme', amount='10.00', data=distinct_jpeg(2))
        merged = merging.merge_receipts(funded_user, [one.pk, other.pk])
        # The first file was never tried (a receipt that predates the feature); the second is a page.
        Receipt.objects.filter(pk=merged.pk).update(status=ReceiptStatus.RECEIVED)

        run(merged)

        [located] = cropping.locate_calls  # page 1 only, the receipt's own file
        assert (located.width, located.height) == PHOTO_SIZE
        assert page_file(merged, 2).image_edit == {} and not page_file(merged, 2).auto_crop_checked

    def test_a_file_that_never_asked_is_not_cropped_after_a_reorder_puts_it_first(
        self, make_receipt, funded_user, cropping
    ):
        one = settled(
            make_receipt,
            vendor='Acme',
            amount='10.00',
            data=photo(),
            auto_crop_requested=True,
            auto_crop_checked=True,  # its own file was tried at intake
        )
        other = settled(make_receipt, vendor='Acme', amount='10.00', data=distinct_jpeg(2))
        merged = merging.merge_receipts(funded_user, [one.pk, other.pk])
        page_order.reorder_pages(merged, [2, 1])
        merged.refresh_from_db()
        assert merged.auto_crop_requested  # the receipt asked, the file in front never did
        assert not merged.auto_crop_checked
        Receipt.objects.filter(pk=merged.pk).update(status=ReceiptStatus.RECEIVED)
        run(merged)

        assert cropping.locate_calls == []
        assert not crop_charges(funded_user).exists()
        assert merged.image_edit == {}
