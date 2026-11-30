"""Reading a W-9: `services.processing` (the twin of Receipts' pipeline). Charging once per attempt,
every refund path exactly once, the claim races, what is filled and what is kept, and -- the
point of the module -- that **no whole taxpayer ID reaches a column**."""

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError
from django.core.exceptions import ValidationError
from django.forms.models import model_to_dict
from django.utils import timezone

from apps.billing.models import CreditTransaction, CreditTransactionType
from apps.billing.services import add_credits, get_balance
from apps.core.services.storage import ObjectTooLargeError
from apps.vendors.models import Vendor

from .. import jobs
from ..models import FailureReason, W9Account, W9Form, W9Settings, W9Status
from ..services import ai, documents, get_account, processing
from ..services.processing import process
from . import samples
from .fakes import sample_reading

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

SSN = '123-45-6789'


@pytest.fixture
def received(make_w9):
    """A W-9 waiting to be read (a real JPEG in the fake bucket), with reading on."""

    def _make(**fields) -> W9Form:
        fields.setdefault('status', W9Status.RECEIVED)
        fields.setdefault('content_type', 'image/jpeg')
        fields.setdefault('original_filename', 'w9.jpg')
        fields.setdefault('data', samples.jpeg_bytes())
        return make_w9(**fields)

    return _make


@pytest.fixture(autouse=True)
def _reading_on(reader):
    return reader


def reload(form: W9Form) -> W9Form:
    return W9Form.objects.get(pk=form.pk)


def set_price(price: int) -> None:
    W9Settings.objects.update_or_create(pk=1, defaults={'price_per_file': price})


def reading_spends(user):
    return CreditTransaction.objects.filter(
        user=user, source='w9', type=CreditTransactionType.SPEND
    )


def refunds(user):
    return CreditTransaction.objects.filter(
        user=user, source='w9', type=CreditTransactionType.REFUND
    )


class TestChargingAndClaiming:
    def test_reading_costs_the_price_once_and_names_the_file(self, received, funded_user):
        set_price(3)
        form = received()

        process(str(form.pk))

        assert get_balance(funded_user) == 97
        [spend] = reading_spends(funded_user)
        assert spend.description == 'W-9 Tracker: reading: w9.jpg'
        form = reload(form)
        assert form.charged_attempt_id == form.attempt_id
        assert form.credits_charged == 3

    def test_a_price_of_zero_charges_nothing_but_still_reads(self, received, funded_user):
        set_price(0)
        form = received()

        process(str(form.pk))

        assert get_balance(funded_user) == 100
        assert not reading_spends(funded_user).exists()
        assert reload(form).legal_name == 'Northwind Studio LLC'

    def test_a_try_again_of_the_same_attempt_is_not_charged_twice(
        self, received, funded_user, reader
    ):
        form = received()
        reader.queue.append(ai.TransientAIError('busy'))

        process(str(form.pk))  # charged, then a transient failure
        W9Form.objects.filter(pk=form.pk).update(next_attempt_at=timezone.now())
        process(str(form.pk))  # the retry of the same attempt

        assert get_balance(funded_user) == 99
        assert reading_spends(funded_user).count() == 1
        assert reload(form).status == W9Status.NEEDS_REVIEW

    def test_duplicate_tasks_charge_and_read_once(self, received, funded_user, reader):
        form = received()

        process(str(form.pk))
        process(str(form.pk))  # a stray duplicate: the status moved on, nothing to claim

        assert reading_spends(funded_user).count() == 1
        assert len(reader.calls) == 1

    def test_only_one_of_two_claims_wins(self, received):
        form = received()

        first = processing.claim(form.pk)
        second = processing.claim(form.pk)

        assert first is not None
        assert second is None

    @pytest.mark.parametrize(
        'fields',
        [
            {'status': W9Status.PROCESSING},
            {'status': W9Status.NEEDS_REVIEW},
            {'status': W9Status.FAILED},
            {'uploaded': False},
            {'deleted_at': timezone.now()},
            {'next_attempt_at': timezone.now() + timedelta(hours=1)},
        ],
        ids=['processing', 'settled', 'failed', 'not uploaded', 'trashed', 'backing off'],
    )
    def test_what_is_not_claimable_is_left_alone(self, received, funded_user, reader, fields):
        form = received(**fields)

        process(str(form.pk))

        assert get_balance(funded_user) == 100
        assert not reader.calls
        assert reload(form).status == form.status

    def test_a_row_written_before_reading_existed_gets_an_attempt(self, received):
        form = received()
        W9Form.objects.filter(pk=form.pk).update(attempt_id=None)

        process(str(form.pk))

        form = reload(form)
        assert form.attempt_id is not None
        assert form.charged_attempt_id == form.attempt_id
        assert form.status == W9Status.NEEDS_REVIEW

    def test_not_enough_credits_parks_it_waiting_and_charges_nothing(
        self, received, funded_user, reader
    ):
        set_price(500)
        form = received()

        process(str(form.pk))

        form = reload(form)
        assert form.status == W9Status.WAITING_FOR_CREDITS
        assert form.charged_attempt_id is None
        assert get_balance(funded_user) == 100
        assert not reader.calls

    def test_a_frozen_account_parks_it_waiting_and_charges_nothing(
        self, received, funded_user, reader
    ):
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=timezone.now())
        form = received()

        process(str(form.pk))

        assert reload(form).status == W9Status.WAITING_FOR_CREDITS
        assert get_balance(funded_user) == 100
        assert not reader.calls

    def test_a_waiting_w9_is_claimed_once_it_can_be_paid_for(self, received, funded_user):
        set_price(500)
        form = received()
        process(str(form.pk))
        set_price(1)

        process(str(form.pk))

        assert reload(form).status == W9Status.NEEDS_REVIEW
        assert get_balance(funded_user) == 99


class TestApplyingTheReading:
    def test_the_fields_are_filled_and_the_confidence_kept(self, received):
        form = received()

        process(str(form.pk))

        form = reload(form)
        assert form.legal_name == 'Northwind Studio LLC'
        assert form.business_name == 'Northwind Studio'
        assert form.tax_classification == 'llc'
        assert form.llc_tax_class == 's'
        assert form.tin_type == 'ein'
        assert form.tin_last4 == '4417'
        assert form.signed_on is not None and form.signed_on.isoformat() == '2026-03-04'
        assert form.form_revision == 'March 2024'
        assert form.address == '12 Oak Street\nAustin, TX 78701-1234'
        assert form.ai_confidence == pytest.approx(0.93)
        assert form.failure_reason == ''
        assert form.processing_started_at is None
        assert form.next_attempt_at is None

    def test_the_vendor_is_never_filled_in(self, received, funded_user):
        Vendor.objects.create(user=funded_user, name='Northwind Studio LLC')
        form = received()

        process(str(form.pk))

        form = reload(form)
        assert form.vendor_id is None  # the user confirms it
        assert form.status == W9Status.NEEDS_REVIEW
        assert Vendor.objects.count() == 1

    def test_with_a_vendor_and_a_legal_name_it_is_ready(self, received, funded_user):
        vendor = Vendor.objects.create(user=funded_user, name='ACME')
        form = received(vendor=vendor)

        process(str(form.pk))

        form = reload(form)
        assert form.status == W9Status.READY
        assert form.vendor_id == vendor.pk  # an upload for a vendor keeps it

    def test_a_reading_that_is_not_confident_needs_review(self, received, funded_user, reader):
        vendor = Vendor.objects.create(user=funded_user, name='ACME')
        reader.default = sample_reading(confidence=0.3)
        form = received(vendor=vendor)

        process(str(form.pk))

        assert reload(form).status == W9Status.NEEDS_REVIEW

    def test_a_typed_legal_name_makes_a_doubtful_reading_good_enough(
        self, received, funded_user, reader
    ):
        vendor = Vendor.objects.create(user=funded_user, name='ACME')
        reader.default = sample_reading(confidence=0.3)
        form = received(vendor=vendor, legal_name='Acme Inc', user_edited_fields=['legal_name'])

        process(str(form.pk))

        form = reload(form)
        assert form.legal_name == 'Acme Inc'
        assert form.status == W9Status.READY

    def test_no_legal_name_read_means_it_needs_review(self, received, funded_user, reader):
        vendor = Vendor.objects.create(user=funded_user, name='ACME')
        reader.default = sample_reading(legal_name=None)
        form = received(vendor=vendor)

        process(str(form.pk))

        assert reload(form).status == W9Status.NEEDS_REVIEW

    def test_what_the_user_typed_and_the_notes_are_kept(self, received):
        form = received(
            legal_name='Typed Name',
            address='1 Mine Rd',
            notes='call them',
            user_edited_fields=['legal_name', 'address'],
        )

        process(str(form.pk))

        form = reload(form)
        assert form.legal_name == 'Typed Name'
        assert form.address == '1 Mine Rd'
        assert form.notes == 'call them'
        assert form.business_name == 'Northwind Studio'  # not edited: read
        assert form.user_edited_fields == ['legal_name', 'address']

    def test_a_classification_the_user_chose_decides_what_goes_with_it(self, received):
        form = received(tax_classification='individual', user_edited_fields=['tax_classification'])

        process(str(form.pk))

        form = reload(form)
        assert form.tax_classification == 'individual'
        assert form.llc_tax_class == ''  # the reading said "S", which only an LLC has

    def test_a_read_classification_clears_what_does_not_belong_to_it(self, received, reader):
        reader.default = sample_reading(
            tax_classification='partnership', llc_tax_class='s', other_classification='x'
        )
        form = received()

        process(str(form.pk))

        form = reload(form)
        assert form.tax_classification == 'partnership'
        assert form.llc_tax_class == ''
        assert form.other_classification == ''

    def test_a_reread_replaces_what_an_earlier_reading_filled(self, received, reader):
        form = received()
        process(str(form.pk))
        reader.default = sample_reading(legal_name='Northwind Studio Inc', business_name=None)
        W9Form.objects.filter(pk=form.pk).update(
            status=W9Status.RECEIVED, attempt_id=uuid.uuid4(), user_edited_fields=[]
        )

        process(str(form.pk))

        form = reload(form)
        assert form.legal_name == 'Northwind Studio Inc'
        # ... but a field this reading missed keeps what the earlier one found.
        assert form.business_name == 'Northwind Studio'

    def test_the_result_of_a_superseded_attempt_is_dropped(self, received, reader):
        form = received()
        claimed = processing.claim(form.pk)
        assert claimed is not None
        W9Form.objects.filter(pk=form.pk).update(attempt_id=uuid.uuid4())  # a re-run took over

        processing._apply_result(form.pk, claimed.attempt_id, sample_reading())

        form = reload(form)
        assert form.legal_name == ''
        assert form.status == W9Status.PROCESSING

    def test_a_form_purged_meanwhile_is_not_a_problem(self, received):
        form = received()
        claimed = processing.claim(form.pk)
        assert claimed is not None
        W9Form.objects.filter(pk=form.pk).delete()

        processing._apply_result(form.pk, claimed.attempt_id, sample_reading())  # no error

    def test_not_a_w9_fails_without_a_refund_or_any_field(self, received, funded_user, reader):
        reader.default = sample_reading(is_w9=False, legal_name='An invoice')
        form = received()

        process(str(form.pk))

        form = reload(form)
        assert form.status == W9Status.FAILED
        assert form.failure_reason == FailureReason.NOT_A_W9
        assert form.legal_name == ''
        assert form.refunded_at is None
        assert get_balance(funded_user) == 99  # the AI answered: the work was done
        assert not refunds(funded_user).exists()

    def test_several_forms_in_one_file_fail_without_a_refund(self, received, funded_user, reader):
        reader.default = sample_reading(form_count=2)
        form = received()

        process(str(form.pk))

        form = reload(form)
        assert form.status == W9Status.FAILED
        assert form.failure_reason == FailureReason.MULTIPLE_FORMS
        assert form.legal_name == ''
        assert get_balance(funded_user) == 99

    def test_zero_forms_is_not_a_w9(self, received, reader):
        reader.default = sample_reading(form_count=0)
        form = received()

        process(str(form.pk))

        assert reload(form).failure_reason == FailureReason.NOT_A_W9

    def test_a_trashed_w9_that_was_being_read_still_gets_its_result(self, received):
        form = received()
        claimed = processing.claim(form.pk)
        assert claimed is not None
        W9Form.objects.filter(pk=form.pk).update(deleted_at=timezone.now())

        processing._apply_result(form.pk, claimed.attempt_id, sample_reading())

        assert reload(form).legal_name == 'Northwind Studio LLC'


class TestNoWholeTaxpayerIdIsKept:
    """Whatever the model says, no column of the W-9 holds a whole taxpayer ID."""

    @staticmethod
    def values(form: W9Form) -> str:
        return ' | '.join(
            str(value)
            for key, value in model_to_dict(reload(form)).items()
            if key not in ('file_key', 'sha256', 'upload_checksum_sha256')
        )

    @pytest.mark.parametrize('tin', [SSN, '12-3456789', '123456789', '123 45 6789', '123.45.6789'])
    def test_a_taxpayer_id_in_any_text_field_is_masked(self, received, reader, tin):
        reader.default = sample_reading(
            legal_name=f'Jo Doe {tin}',
            business_name=f'{tin} Co',
            other_classification=f'tin {tin}',
            exempt_payee_code=f'x{tin}',
            fatca_code=tin,
            address=f'12 Oak St\n{tin}\nAustin, TX 78701',
            form_revision=f'Rev {tin}',
            tin_last4=tin,
        )
        form = received()

        process(str(form.pk))

        text = self.values(form)
        digits = tin.replace('-', '').replace(' ', '').replace('.', '')
        assert digits not in text
        assert tin not in text
        assert reload(form).tin_last4 == '6789'

    def test_the_raw_reply_is_not_stored_anywhere(self, received, reader):
        reader.default = sample_reading(legal_name=f'Jo Doe {SSN}')
        form = received()

        process(str(form.pk))

        assert not [f.name for f in W9Form._meta.get_fields() if 'ai_result' in f.name]  # ty: ignore[missing-attribute]
        assert SSN not in self.values(form)

    def test_a_value_the_typed_rules_refuse_is_left_empty_not_a_failure(self, received):
        # `model_construct` skips the model's own masking: what `read_values` guards against is a
        # value that got past it and that `clean_fields` (the rules a typed value follows) refuses.
        bad = sample_reading().model_copy(update={'address': f'TIN {SSN}'})

        values = processing.read_values(bad)

        assert values['address'] == ''
        assert values['legal_name'] == 'Northwind Studio LLC'

    def test_a_refused_field_does_not_fail_the_reading(self, received, monkeypatch):
        bad = sample_reading().model_copy(update={'tin_last4': '1234567'})
        monkeypatch.setattr(ai, '_client', None)
        from .fakes import FakeW9Reader

        ai.set_client(FakeW9Reader(default=bad))
        form = received()

        process(str(form.pk))

        form = reload(form)
        assert form.tin_last4 == ''
        assert form.legal_name == 'Northwind Studio LLC'
        assert form.status == W9Status.NEEDS_REVIEW

    def test_nothing_of_the_reply_is_logged(self, received, reader, caplog):
        import logging

        reader.default = sample_reading(legal_name=f'Jo Doe {SSN}', tin_last4=SSN)
        form = received()

        with caplog.at_level(logging.DEBUG):
            process(str(form.pk))

        assert SSN not in caplog.text and 'Jo Doe' not in caplog.text


class TestPreview:
    @pytest.fixture
    def heic(self, received):
        return received(
            content_type='image/heic', original_filename='w9.heic', data=samples.heic_bytes()
        )

    def test_a_heic_gets_a_jpeg_preview_that_counts_as_stored(
        self, heic, funded_user, fake_storage
    ):
        before = get_account(funded_user).stored_bytes

        process(str(heic.pk))

        form = reload(heic)
        assert form.preview_key == f'w9/users/{funded_user.pk}/previews/{form.pk}.jpg'
        assert fake_storage.objects[form.preview_key].startswith(b'\xff\xd8\xff')
        assert form.preview_size_bytes == len(fake_storage.objects[form.preview_key])
        assert get_account(funded_user).stored_bytes == before + form.preview_size_bytes
        assert fake_storage.content_types[form.preview_key] == 'image/jpeg'

    def test_a_second_reading_does_not_store_or_count_it_again(self, heic, funded_user):
        process(str(heic.pk))
        stored = get_account(funded_user).stored_bytes
        W9Form.objects.filter(pk=heic.pk).update(status=W9Status.RECEIVED, attempt_id=uuid.uuid4())

        process(str(heic.pk))

        assert get_account(funded_user).stored_bytes == stored

    def test_a_jpeg_has_no_preview(self, received):
        form = received()

        process(str(form.pk))

        assert reload(form).preview_key == ''

    def test_the_object_is_deleted_again_when_the_w9_was_purged_meanwhile(
        self, heic, fake_storage, monkeypatch
    ):
        real = documents.prepare_input

        def prepare_then_purge(*args, **kwargs):
            prepared = real(*args, **kwargs)
            W9Form.objects.filter(pk=heic.pk).delete()  # purged while the child worked
            return prepared

        monkeypatch.setattr(documents, 'prepare_input', prepare_then_purge)

        process(str(heic.pk))

        assert not [key for key in fake_storage.objects if '/previews/' in key]

    def test_what_is_sent_to_the_ai_is_the_prepared_images_and_text(self, received, reader):
        form = received()

        process(str(form.pk))

        [request] = reader.calls
        assert len(request.images) == 1
        assert request.images[0].mime_type == 'image/jpeg'

    def test_only_the_configured_number_of_pdf_pages_is_prepared(
        self, received, reader, monkeypatch
    ):
        W9Settings.objects.update_or_create(pk=1, defaults={'max_pdf_pages_to_ai': 2})
        seen = {}

        def prepare(data, content_type, *, max_pdf_pages):
            seen['pages'] = max_pdf_pages
            return documents.PreparedInput(text='W-9')

        monkeypatch.setattr(documents, 'prepare_input', prepare)
        form = received(content_type='application/pdf', data=samples.pdf_bytes())

        process(str(form.pk))

        assert seen['pages'] == 2


class TestFailures:
    @pytest.mark.parametrize(
        ('error', 'reason'),
        [
            (documents.DocumentTooComplexError('big'), FailureReason.TOO_LARGE),
            (documents.UnreadableDocumentError('bad'), FailureReason.UNREADABLE),
            (documents.UnsupportedDocumentError('odd'), FailureReason.UNREADABLE),
        ],
        ids=['too complex', 'unreadable', 'unsupported'],
    )
    def test_a_file_that_cannot_be_read_fails_and_is_refunded_once(
        self, received, funded_user, reader, monkeypatch, error, reason
    ):
        def boom(*args, **kwargs):
            raise error

        monkeypatch.setattr(documents, 'prepare_input', boom)
        form = received()

        process(str(form.pk))
        process(str(form.pk))  # a duplicate run: nothing to claim, no second refund

        form = reload(form)
        assert form.status == W9Status.FAILED
        assert form.failure_reason == reason
        assert form.refunded_at is not None
        assert get_balance(funded_user) == 100
        assert refunds(funded_user).count() == 1
        assert not reader.calls  # no AI call was made

    def test_the_refund_is_guarded_by_a_compare_and_swap(self, received, funded_user):
        form = received()
        claimed = processing.claim(form.pk)
        assert claimed is not None

        processing._fail(form.pk, claimed.attempt_id, FailureReason.UNREADABLE, 'x')
        # Put it back to `processing` for the same attempt: still only one refund.
        W9Form.objects.filter(pk=form.pk).update(status=W9Status.PROCESSING)
        processing._fail(form.pk, claimed.attempt_id, FailureReason.UNREADABLE, 'x')

        assert refunds(funded_user).count() == 1
        assert get_balance(funded_user) == 100

    def test_a_free_reading_that_fails_refunds_nothing(self, received, funded_user, monkeypatch):
        set_price(0)

        def boom(*args, **kwargs):
            raise documents.UnreadableDocumentError('bad')

        monkeypatch.setattr(documents, 'prepare_input', boom)
        form = received()

        process(str(form.pk))

        assert reload(form).status == W9Status.FAILED
        assert not refunds(funded_user).exists()
        assert get_balance(funded_user) == 100

    def test_a_permanent_ai_error_fails_and_refunds(self, received, funded_user, reader):
        reader.queue.append(ai.PermanentAIError('bad credentials'))
        form = received()

        process(str(form.pk))

        form = reload(form)
        assert form.failure_reason == FailureReason.EXTRACTION_ERROR
        assert get_balance(funded_user) == 100

    @pytest.mark.parametrize('source', ['ai', 'child', 'storage', 'unexpected'])
    def test_a_transient_failure_backs_off_and_keeps_the_charge(
        self, received, funded_user, reader, monkeypatch, source
    ):
        if source == 'ai':
            reader.queue.append(ai.TransientAIError('busy'))
        elif source == 'child':
            monkeypatch.setattr(
                documents,
                'prepare_input',
                lambda *a, **k: (_ for _ in ()).throw(documents.DocumentChildError('broke')),
            )
        elif source == 'storage':
            monkeypatch.setattr(
                'apps.w9.tests.fakes.FakeW9Storage.get_object_bytes',
                lambda *a, **k: (_ for _ in ()).throw(
                    ClientError({'Error': {'Code': 'InternalError'}}, 'GetObject')
                ),
            )
        else:
            reader.queue.append(RuntimeError('a bug'))
        form = received()

        process(str(form.pk))

        form = reload(form)
        assert form.status == W9Status.RECEIVED
        assert form.retry_scheduled
        assert form.attempts == 1
        assert form.next_attempt_at > timezone.now() + timedelta(minutes=4)
        assert form.last_error
        assert get_balance(funded_user) == 99
        assert not refunds(funded_user).exists()

    def test_a_missing_object_fails_as_unreadable_and_is_refunded(
        self, received, funded_user, fake_storage
    ):
        form = received()
        fake_storage.objects.pop(form.file_key)

        process(str(form.pk))

        form = reload(form)
        assert form.failure_reason == FailureReason.UNREADABLE
        assert get_balance(funded_user) == 100

    def test_an_object_over_the_size_limit_fails_as_too_large(
        self, received, funded_user, monkeypatch
    ):
        monkeypatch.setattr(
            'apps.w9.tests.fakes.FakeW9Storage.get_object_bytes',
            lambda *a, **k: (_ for _ in ()).throw(ObjectTooLargeError('big')),
        )
        form = received()

        process(str(form.pk))

        assert reload(form).failure_reason == FailureReason.TOO_LARGE
        assert get_balance(funded_user) == 100

    def test_the_retries_run_out_after_the_configured_attempts_and_refund_once(
        self, received, funded_user, reader
    ):
        W9Settings.objects.update_or_create(pk=1, defaults={'max_ai_attempts': 2})
        reader.default = None  # type: ignore[assignment]
        reader.queue.extend([ai.TransientAIError('busy')] * 5)
        form = received()

        process(str(form.pk))
        assert reload(form).status == W9Status.RECEIVED
        W9Form.objects.filter(pk=form.pk).update(next_attempt_at=timezone.now())
        process(str(form.pk))

        form = reload(form)
        assert form.status == W9Status.FAILED
        assert form.failure_reason == FailureReason.EXTRACTION_ERROR
        assert form.attempts == 2
        assert get_balance(funded_user) == 100
        assert refunds(funded_user).count() == 1

    def test_the_backoff_steps(self):
        assert processing.retry_delay(1) == timedelta(minutes=5)
        assert processing.retry_delay(2) == timedelta(minutes=30)
        assert processing.retry_delay(3) == timedelta(hours=2)
        assert processing.retry_delay(9) == timedelta(hours=2)
        assert processing.retry_delay(0) == timedelta(minutes=5)

    def test_a_retry_is_not_taken_before_its_time(self, received, reader):
        reader.queue.append(ai.TransientAIError('busy'))
        form = received()
        process(str(form.pk))

        process(str(form.pk))  # the backoff has not passed

        assert len(reader.calls) == 1


class TestStuckAndRetryDue:
    def test_a_w9_stuck_processing_counts_as_a_failed_try(self, received):
        form = received(status=W9Status.PROCESSING)
        W9Form.objects.filter(pk=form.pk).update(
            processing_started_at=timezone.now() - timedelta(hours=1)
        )

        assert processing.requeue_stuck(form.pk, processing.STUCK_AFTER) is True

        form = reload(form)
        assert form.status == W9Status.RECEIVED
        assert form.attempts == 1

    def test_a_recent_one_is_not_stuck(self, received):
        form = received(status=W9Status.PROCESSING)
        W9Form.objects.filter(pk=form.pk).update(processing_started_at=timezone.now())

        assert processing.requeue_stuck(form.pk, processing.STUCK_AFTER) is False

    def test_a_stuck_one_that_keeps_dying_ends_failed_and_refunded(self, received, funded_user):
        W9Settings.objects.update_or_create(pk=1, defaults={'max_ai_attempts': 1})
        form = received()
        claimed = processing.claim(form.pk)
        assert claimed is not None
        W9Form.objects.filter(pk=form.pk).update(
            processing_started_at=timezone.now() - timedelta(hours=1)
        )

        processing.requeue_stuck(form.pk, processing.STUCK_AFTER)

        assert reload(form).failure_reason == FailureReason.EXTRACTION_ERROR
        assert get_balance(funded_user) == 100

    @pytest.fixture
    def queued(self, monkeypatch):
        calls = []
        monkeypatch.setattr(jobs, 'enqueue_processing', lambda form_id: calls.append(form_id))
        return calls

    def test_due_retries_and_forgotten_ones_are_queued_and_the_rest_are_not(self, received, queued):
        now = timezone.now()
        due = received(next_attempt_at=now - timedelta(minutes=1))
        not_yet = received(next_attempt_at=now + timedelta(hours=1))
        forgotten = received()
        W9Form.objects.filter(pk=forgotten.pk).update(updated_at=now - timedelta(hours=1))
        fresh = received()
        trashed = received(next_attempt_at=now - timedelta(minutes=1), deleted_at=now)
        settled = received(status=W9Status.NEEDS_REVIEW)

        jobs.retry_due()

        assert set(queued) == {due.pk, forgotten.pk}
        assert not {not_yet.pk, fresh.pk, trashed.pk, settled.pk} & set(queued)

    def test_stuck_ones_are_recovered(self, received, queued):
        form = received(status=W9Status.PROCESSING)
        W9Form.objects.filter(pk=form.pk).update(
            processing_started_at=timezone.now() - timedelta(hours=1)
        )

        jobs.retry_due()

        assert reload(form).status == W9Status.RECEIVED

    def test_a_failure_on_one_row_does_not_stop_the_others(self, received, monkeypatch, caplog):
        first = received(next_attempt_at=timezone.now() - timedelta(minutes=2))
        second = received(next_attempt_at=timezone.now() - timedelta(minutes=1))
        seen = []

        def enqueue(form_id):
            if form_id == first.pk:
                raise RuntimeError('queue down')
            seen.append(form_id)

        monkeypatch.setattr(jobs, 'enqueue_processing', enqueue)

        jobs.retry_due()

        assert seen == [second.pk]
        assert 'Failed to queue W-9' in caplog.text

    def test_it_queues_nothing_while_reading_is_off(self, received, queued, monkeypatch):
        form = received(next_attempt_at=timezone.now() - timedelta(minutes=1))
        monkeypatch.setattr(ai, '_client', None)

        jobs.retry_due()

        assert queued == []
        # ... it moves the W-9 on for its owner to fill in (see `TestReadingSwitchedOff`).
        assert reload(form).status == W9Status.NEEDS_REVIEW


class TestCreditsArriving:
    @pytest.fixture
    def waiting(self, received, funded_user):
        """Three W-9s waiting for credits, oldest first, and a balance of zero."""
        from apps.billing.services import spend_credits

        spend_credits(funded_user, get_balance(funded_user), description='drain', source='test')
        forms = []
        for index in range(3):
            form = received(status=W9Status.WAITING_FOR_CREDITS)
            W9Form.objects.filter(pk=form.pk).update(
                created_at=timezone.now() - timedelta(hours=3 - index)
            )
            forms.append(form)
        return forms

    def test_topping_up_reads_them_oldest_first_and_stops_at_the_first_unaffordable(
        self, waiting, funded_user, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            add_credits(funded_user, 2, description='top up', source='test')

        statuses = [reload(form).status for form in waiting]
        assert statuses == [
            W9Status.NEEDS_REVIEW,
            W9Status.NEEDS_REVIEW,
            W9Status.WAITING_FOR_CREDITS,
        ]
        assert get_balance(funded_user) == 0

    def test_enough_credits_read_them_all(
        self, waiting, funded_user, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            add_credits(funded_user, 50, description='top up', source='test')

        assert {reload(form).status for form in waiting} == {W9Status.NEEDS_REVIEW}

    def test_a_frozen_account_unfreezes_first_and_its_waiting_w9s_follow(
        self, waiting, funded_user, django_capture_on_commit_callbacks
    ):
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=timezone.now())

        with django_capture_on_commit_callbacks(execute=True):
            add_credits(funded_user, 50, description='top up', source='test')

        assert get_account(funded_user).frozen_at is None
        assert {reload(form).status for form in waiting} == {W9Status.NEEDS_REVIEW}

    def test_a_still_frozen_account_queues_nothing(self, waiting, funded_user, monkeypatch):
        from ..services import metering

        W9Account.objects.filter(pk=get_account(funded_user).pk).update(
            frozen_at=timezone.now(), stored_bytes=10**12
        )
        add_credits(funded_user, 1, description='top up', source='test')

        assert metering.queue_waiting(str(funded_user.pk)) == 0

    def test_a_trashed_or_unfinished_w9_is_not_queued(
        self, received, funded_user, django_capture_on_commit_callbacks
    ):
        trashed = received(status=W9Status.WAITING_FOR_CREDITS, deleted_at=timezone.now())

        with django_capture_on_commit_callbacks(execute=True):
            add_credits(funded_user, 50, description='top up', source='test')

        assert reload(trashed).status == W9Status.WAITING_FOR_CREDITS

    def test_one_already_paid_for_costs_nothing_to_queue(self, received, funded_user):
        from apps.billing.services import spend_credits

        from ..services import metering

        spend_credits(funded_user, get_balance(funded_user), description='drain', source='test')
        form = received(status=W9Status.WAITING_FOR_CREDITS)
        W9Form.objects.filter(pk=form.pk).update(charged_attempt_id=form.attempt_id)

        assert metering.queue_waiting(str(funded_user.pk)) == 1

    def test_nothing_is_queued_while_reading_is_off(self, received, funded_user, monkeypatch):
        from ..services import metering

        form = received(status=W9Status.WAITING_FOR_CREDITS)
        monkeypatch.setattr(ai, '_client', None)

        assert metering.queue_waiting(str(funded_user.pk)) == 0
        assert reload(form).status == W9Status.WAITING_FOR_CREDITS

    def test_a_user_without_waiting_w9s_is_not_even_woken(self, funded_user, monkeypatch):
        from ..services import metering

        calls = []
        monkeypatch.setattr(
            metering, 'resume_account', SimpleNamespace(enqueue=lambda *a: calls.append(a))
        )

        add_credits(funded_user, 5, description='top up', source='test')

        assert calls == []


class TestReprocess:
    @pytest.fixture
    def settled(self, received, funded_user):
        form = received(
            status=W9Status.NEEDS_REVIEW,
            legal_name='Typed',
            user_edited_fields=['legal_name'],
            notes='mine',
        )
        return form

    def test_it_takes_a_new_attempt_and_is_queued_and_charged_again(
        self, settled, funded_user, django_capture_on_commit_callbacks
    ):
        from ..services import reprocess

        old_attempt = settled.attempt_id
        with django_capture_on_commit_callbacks(execute=True):
            reprocess(settled)

        form = reload(settled)
        assert form.attempt_id != old_attempt
        assert form.status == W9Status.NEEDS_REVIEW  # read again (inline queue)
        assert form.legal_name == 'Typed'  # kept
        assert form.business_name == 'Northwind Studio'
        assert form.notes == 'mine'
        assert get_balance(funded_user) == 99

    def test_the_refusals(self, received, funded_user, make_w9):
        from django.utils import timezone

        from apps.billing.services import InsufficientCreditsError

        from ..services import AccountFrozenError, check_reprocess, reprocess

        with pytest.raises(ValidationError, match='already being read'):
            check_reprocess(received(status=W9Status.PROCESSING))
        with pytest.raises(ValidationError, match='already being read'):
            check_reprocess(received(status=W9Status.WAITING_FOR_CREDITS))
        with pytest.raises(ValidationError, match='Restore this W-9'):
            check_reprocess(received(status=W9Status.NEEDS_REVIEW, deleted_at=timezone.now()))
        with pytest.raises(ValidationError, match='cannot be read again'):
            check_reprocess(
                received(status=W9Status.FAILED, failure_reason=FailureReason.TOO_LARGE)
            )
        with pytest.raises(ValidationError, match='cannot be read again'):
            check_reprocess(received(status=W9Status.NEEDS_REVIEW, uploaded=False))

        ok = received(status=W9Status.FAILED, failure_reason=FailureReason.NOT_A_W9)
        assert check_reprocess(ok) == 1
        set_price(500)
        with pytest.raises(InsufficientCreditsError):
            check_reprocess(ok)
        with pytest.raises(InsufficientCreditsError):
            reprocess(ok)
        set_price(1)
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=timezone.now())
        with pytest.raises(AccountFrozenError):
            check_reprocess(ok)

    def test_it_is_refused_while_reading_is_off(self, received, monkeypatch):
        from ..services import check_reprocess

        form = received(status=W9Status.NEEDS_REVIEW)
        monkeypatch.setattr(ai, '_client', None)

        with pytest.raises(ValidationError, match='switched off on this site'):
            check_reprocess(form)

    def test_a_failed_w9_that_is_read_again_loses_its_failure(
        self, received, reader, django_capture_on_commit_callbacks
    ):
        from ..services import reprocess

        reader.queue.append(sample_reading(is_w9=False))
        form = received()
        process(str(form.pk))
        form = reload(form)
        assert form.failure_reason == FailureReason.NOT_A_W9

        with django_capture_on_commit_callbacks(execute=True):
            reprocess(form)

        form = reload(form)
        assert form.failure_reason == ''
        assert form.refunded_at is None
        assert form.status == W9Status.NEEDS_REVIEW

    def test_a_refund_of_an_earlier_attempt_does_not_block_the_next_one(
        self, received, funded_user, monkeypatch, django_capture_on_commit_callbacks
    ):
        from ..services import reprocess

        def boom(*args, **kwargs):
            raise documents.UnreadableDocumentError('bad')

        real = documents.prepare_input
        monkeypatch.setattr(documents, 'prepare_input', boom)
        form = received()
        process(str(form.pk))
        assert get_balance(funded_user) == 100
        monkeypatch.setattr(documents, 'prepare_input', real)

        with django_capture_on_commit_callbacks(execute=True):
            reprocess(reload(form))
        form = reload(form)

        assert form.refunded_at is None
        assert form.status == W9Status.NEEDS_REVIEW
        assert get_balance(funded_user) == 99

    def test_restoring_a_trashed_unread_w9_reads_it(
        self, received, funded_user, django_capture_on_commit_callbacks
    ):
        from ..services import restore

        form = received(deleted_at=timezone.now())

        with django_capture_on_commit_callbacks(execute=True):
            restore(reload(form))

        assert reload(form).status == W9Status.NEEDS_REVIEW  # read by the inline queue
