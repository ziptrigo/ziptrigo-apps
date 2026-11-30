"""The review of PR #369 (reading a W-9 with AI, phase 3b): a whole taxpayer ID with Unicode
dashes, reading switched off, a W-9 waiting for credits or failed that can still be typed in, and
the smaller things (queue throttle, refunds on purge, a re-read that never blanks a field)."""

from datetime import timedelta
from html import unescape

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.billing.models import CreditTransaction, CreditTransactionType
from apps.billing.services import add_credits, get_balance, spend_credits
from apps.vendors.models import Vendor

from .. import jobs
from ..models import FailureReason, W9Account, W9Form, W9Settings, W9Status
from ..services import actions, ai, decisions, get_account, lifecycle, metering, processing, tin
from ..services.actions import clean_fields, fill_in_myself, update_w9
from ..services.processing import process
from . import samples
from .fakes import sample_reading

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}
EN_DASH_SSN = '123–45–6789'
FIELDS = {
    'vendor': 'Northwind Design',
    'vendor_id': '',
    'legal_name': 'Northwind Design LLC',
    'business_name': 'Northwind Studio',
    'tax_classification': 'llc',
    'llc_tax_class': 's',
    'tin_type': 'ein',
    'tin_last4': '4417',
    'signed_on': '2026-11-18',
    'form_revision': 'March 2024',
    'address': '410 Harbor St\nPortland, OR',
    'notes': 'Sent by Ana',
}


def url(form, name='w9:detail'):
    return reverse(name, args=[form.pk])


def reload(form: W9Form) -> W9Form:
    return W9Form.objects.get(pk=form.pk)


def make_vendor(user, name, *, vetted=False):
    from apps.receipts.tests.factories import create_vendor

    return create_vendor(user, name, vetted=vetted)


def set_settings(**values) -> None:
    W9Settings.objects.update_or_create(pk=1, defaults=values)


@pytest.fixture
def received(make_w9):
    """A W-9 waiting to be read (a real JPEG in the fake bucket)."""

    def _make(**fields) -> W9Form:
        fields.setdefault('status', W9Status.RECEIVED)
        fields.setdefault('content_type', 'image/jpeg')
        fields.setdefault('original_filename', 'w9.jpg')
        fields.setdefault('data', samples.jpeg_bytes())
        return make_w9(**fields)

    return _make


def charge(form: W9Form, user, credits: int = 1) -> None:
    """Make it look as if the current attempt was paid for (and spend it)."""
    spend_credits(user, credits, description='W-9 Tracker: reading: w9.jpg', source='w9')
    W9Form.objects.filter(pk=form.pk).update(
        charged_attempt_id=form.attempt_id, credits_charged=credits
    )


def refunds(user):
    return CreditTransaction.objects.filter(
        user=user, source='w9', type=CreditTransactionType.REFUND
    )


# -- A whole taxpayer ID, whatever the separators --------------------------------------------------

SEPARATED = [
    '123-45-6789',
    '123–45–6789',  # en dashes
    '123—45—6789',  # em dashes
    '123−45−6789',  # minus signs
    '123_45_6789',
    '123,45,6789',
    '123·45·6789',  # middle dots
    '123.45.6789',
    '123/45/6789',
    '123 45 6789',  # no-break spaces
    '123 45 6789',
    '123456789',
]
EINS = ['12-3456789', '12–3456789', '12_3456789', '12 3456789']


class TestOneDefinitionOfAWholeTaxpayerId:
    def test_the_ai_and_the_typed_path_share_it(self):
        assert ai.contains_full_tin is tin.contains_full_tin is actions.contains_full_tin
        assert ai.mask_digit_runs is tin.mask_digit_runs

    @pytest.mark.parametrize('text', SEPARATED)
    def test_every_spelling_of_an_ssn_is_a_whole_number(self, text):
        assert tin.contains_full_tin(f'Jo Doe {text} LLC')
        assert tin.redact_full_tin(f'Jo Doe {text} LLC') == 'Jo Doe ••6789 LLC'

    @pytest.mark.parametrize('text', EINS)
    def test_every_spelling_of_an_ein_is_a_whole_number(self, text):
        assert tin.contains_full_tin(f'Jo Doe {text} LLC')
        assert tin.redact_full_tin(f'Jo Doe {text} LLC') == 'Jo Doe ••6789 LLC'

    @pytest.mark.parametrize(
        'text',
        [
            '12345-6789',  # a ZIP+4
            'Austin, TX 78701-1234',
            '78701–1234',
            '(512) 555-1234',
            '512-555-1234',
            '512.555.1234',
            '5125551234',  # ten digits
            '1234567890',
            '+1 512 555 1234',
            'Suite 400',
            'Rev. 3-2024',
            '12 Oak Street',
            '2026-11-18',
        ],
    )
    def test_zip_phone_and_dates_are_not(self, text):
        assert not tin.contains_full_tin(text)
        assert tin.redact_full_tin(text) == text

    def test_a_separator_never_crosses_a_line(self):
        assert not tin.contains_full_tin('123\n45\n6789')


class TestTheAiMasksEveryName:
    @pytest.mark.parametrize('ssn', [*SEPARATED, '1,234,56789'])
    def test_names_other_and_codes_lose_all_but_the_last_four(self, ssn):
        reading = ai.ExtractedW9.model_validate(
            {
                'legal_name': f'Jo Doe {ssn}',
                'business_name': f'Doe & Co {ssn}',
                'tax_classification': 'other',
                'other_classification': f'Co-op {ssn}',
                'exempt_payee_code': ssn,
            }
        )

        assert reading.legal_name == 'Jo Doe ••6789'
        assert reading.business_name == 'Doe & Co ••6789'
        assert reading.other_classification == 'Co-op ••6789'
        assert reading.exempt_payee_code is None  # a code that long is no code

    def test_a_name_that_still_holds_a_number_never_reaches_a_column(self, received):
        """The second guard: `read_values` runs `clean_fields`, so even a value that skipped the
        masks (built without validation) is left empty, not stored."""
        raw = ai.ExtractedW9.model_construct(
            is_w9=True,
            form_count=1,
            legal_name=f'Jo Doe {EN_DASH_SSN}',
            business_name='Doe & Co',
            other_classification=None,
            confidence=0.9,
        )

        values = processing.read_values(raw)

        assert values['legal_name'] == ''
        assert values['business_name'] == 'Doe & Co'

    def test_an_en_dash_number_in_a_reading_is_masked_in_the_stored_name(
        self, received, reader, funded_user
    ):
        reader.default = sample_reading(legal_name=f'Jo Doe {EN_DASH_SSN}', business_name=None)
        form = received()

        process(str(form.pk))

        form = reload(form)
        assert form.legal_name == 'Jo Doe ••6789'
        values = ' '.join(str(v) for row in W9Form.objects.values() for v in row.values())
        assert '45–' not in values and '6789' not in values.replace('••6789', '')


class TestTypedTextRefusesAWholeNumberEverywhere:
    @pytest.mark.parametrize(
        'name',
        [
            'legal_name',
            'business_name',
            'other_classification',
            'exempt_payee_code',
            'fatca_code',
            'form_revision',
            'address',
            'notes',
        ],
    )
    @pytest.mark.parametrize('ssn', [EN_DASH_SSN, '123_45_6789', '123,45,6789', '123456789'])
    def test_clean_fields_refuses_it_keyed_to_the_field(self, name, ssn):
        with pytest.raises(ValidationError) as caught:
            clean_fields({name: f'x {ssn}'})

        assert set(caught.value.message_dict) == {name}
        assert caught.value.message_dict[name] == [actions.TIN_IN_TEXT]
        assert '6789' not in str(caught.value)

    def test_names_with_other_numbers_are_fine(self):
        cleaned = clean_fields({'legal_name': 'Studio 12345 LLC', 'business_name': 'Unit 4417'})
        assert cleaned['legal_name'] == 'Studio 12345 LLC'

    def test_zip_plus_four_and_a_phone_number_stay_fine_in_an_address(self):
        address = 'Austin, TX 78701–1234\n(512) 555-1234\n12345-6789'
        assert clean_fields({'address': address})['address'] == address

    def test_the_sent_note_and_a_decisions_note_too(self, make_w9, funded_user):
        form = make_w9(status=W9Status.READY, vendor=make_vendor(funded_user, 'ACME'))
        with pytest.raises(ValidationError) as caught:
            actions.mark_sent(form, f'ssn {EN_DASH_SSN}')
        assert set(caught.value.message_dict) == {'sent_note'}

        year = decisions.current_tax_year(funded_user)
        with pytest.raises(ValidationError) as caught:
            decisions.set_decision(funded_user, form.vendor, year, 'needed', f'ssn {EN_DASH_SSN}')
        assert set(caught.value.message_dict) == {'note'}
        form.refresh_from_db()
        assert form.sent_at is None

    def test_the_page_refuses_it_under_the_name_field_and_stores_nothing(self, web, make_w9):
        form = make_w9()

        response = web.post(url(form), {**FIELDS, 'legal_name': f'Jo Doe {EN_DASH_SSN}'}, **HTMX)

        assert response.status_code == 422
        content = unescape(response.content.decode())
        assert 'Legal name: Only the last 4 digits are kept. Remove the full number.' in content
        assert 'data-field-error="legal_name"' in content
        assert '6789' not in content
        form = reload(form)
        assert form.legal_name == '' and form.vendor_id is None
        assert not Vendor.objects.exists()

    def test_an_en_dash_number_never_becomes_a_vendor_alias(self, funded_user, make_w9):
        form = make_w9()
        with pytest.raises(ValidationError):
            update_w9(form, {'vendor': 'Jo', 'legal_name': f'Jo {EN_DASH_SSN}'})
        assert not Vendor.objects.exists()


# -- Reading switched off -------------------------------------------------------------------------


class TestReadingEnabled:
    def test_it_needs_the_switch_and_the_ai(self, reader, monkeypatch):
        assert ai.reading_enabled() is True
        set_settings(ai_reading_enabled=False)
        assert ai.reading_enabled() is False
        set_settings(ai_reading_enabled=True)
        monkeypatch.setattr(ai, '_client', None)
        assert ai.reading_enabled() is False  # no key, no model

    def test_the_switch_defaults_on_and_is_on_the_settings_page(self):
        assert W9Settings.load().ai_reading_enabled is True
        field = W9Settings._meta.get_field('ai_reading_enabled')  # ty: ignore[missing-attribute]
        assert field.db_default is True

    def test_an_upload_completes_to_needs_review_when_switched_off(
        self, web, fake_storage, reader, django_capture_on_commit_callbacks
    ):
        from .fakes import b64_sha256

        set_settings(ai_reading_enabled=False)
        data = samples.pdf_bytes()
        started = web.post(
            reverse('w9:upload-start'),
            data={
                'name': 'w9.pdf',
                'size': len(data),
                'content_type': 'application/pdf',
                'checksum_sha256': b64_sha256(data),
            },
            content_type='application/json',
        ).json()
        form = W9Form.objects.get(pk=started['w9_id'])
        fake_storage.seed(form.file_key, data)

        with django_capture_on_commit_callbacks(execute=True):
            web.post(reverse('w9:upload-complete', args=[form.pk]))

        assert reload(form).status == W9Status.NEEDS_REVIEW
        assert not reader.calls
        assert not CreditTransaction.objects.filter(source='w9').exists()


class TestReadingSwitchedOff:
    @pytest.fixture(autouse=True)
    def _off(self, reader):
        set_settings(ai_reading_enabled=False)

    def test_retry_due_moves_everything_waiting_to_be_read_on(self, received, funded_user):
        fresh = received()
        waiting = received(status=W9Status.WAITING_FOR_CREDITS)
        retrying = received(next_attempt_at=timezone.now() + timedelta(hours=1))
        stuck = received(status=W9Status.PROCESSING)
        W9Form.objects.filter(pk=stuck.pk).update(
            processing_started_at=timezone.now() - timedelta(hours=1)
        )
        working = received(status=W9Status.PROCESSING)
        W9Form.objects.filter(pk=working.pk).update(processing_started_at=timezone.now())
        trashed = received(deleted_at=timezone.now())
        done = received(status=W9Status.READY)

        jobs.retry_due()

        for form in (fresh, waiting, retrying, stuck):
            assert reload(form).status == W9Status.NEEDS_REVIEW
        assert reload(working).status == W9Status.PROCESSING  # a worker may still be on it
        assert reload(trashed).status == W9Status.RECEIVED
        assert reload(done).status == W9Status.READY

    def test_one_with_a_vendor_and_a_legal_name_goes_to_ready(self, received, funded_user):
        form = received(vendor=make_vendor(funded_user, 'ACME'), legal_name='ACME LLC')

        jobs.retry_due()

        assert reload(form).status == W9Status.READY

    def test_a_charged_attempt_is_refunded_once(self, received, funded_user):
        form = received(next_attempt_at=timezone.now() - timedelta(minutes=1))
        charge(form, funded_user, 3)
        balance = get_balance(funded_user)

        jobs.retry_due()
        jobs.retry_due()

        moved = reload(form)
        assert moved.status == W9Status.NEEDS_REVIEW and moved.refunded_at is not None
        assert get_balance(funded_user) == balance + 3
        assert refunds(funded_user).count() == 1
        assert moved.queued_at is None and moved.next_attempt_at is None

    def test_a_stuck_charged_reading_is_refunded_too(self, received, funded_user):
        form = received(status=W9Status.PROCESSING)
        charge(form, funded_user)
        W9Form.objects.filter(pk=form.pk).update(
            processing_started_at=timezone.now() - timedelta(hours=1)
        )

        jobs.retry_due()

        assert reload(form).status == W9Status.NEEDS_REVIEW
        assert refunds(funded_user).count() == 1

    def test_the_write_is_conditional_on_the_status_it_read(self, received, funded_user):
        form = received()
        charge(form, funded_user)
        # A worker finishing at the same moment settled it: nothing is touched or refunded.
        W9Form.objects.filter(pk=form.pk).update(status=W9Status.READY)

        assert processing.give_up_reading(form.pk) is False
        assert reload(form).status == W9Status.READY
        assert not refunds(funded_user).exists()

    def test_a_task_that_runs_while_reading_is_off_reads_nothing(
        self, received, reader, funded_user
    ):
        form = received()
        balance = get_balance(funded_user)

        process(str(form.pk))

        assert reload(form).status == W9Status.NEEDS_REVIEW
        assert not reader.calls and get_balance(funded_user) == balance

    def test_waiting_ones_are_not_queued_by_a_top_up(
        self, received, funded_user, django_capture_on_commit_callbacks
    ):
        form = received(status=W9Status.WAITING_FOR_CREDITS)

        with django_capture_on_commit_callbacks(execute=True):
            add_credits(funded_user, 5, description='top up', source='test')

        assert metering.queue_waiting(str(funded_user.pk)) == 0
        assert reload(form).status != W9Status.PROCESSING

    def test_the_owner_can_type_one_in_and_a_charge_comes_back(self, received, funded_user):
        form = received(next_attempt_at=timezone.now() + timedelta(hours=1))
        charge(form, funded_user, 2)
        balance = get_balance(funded_user)

        saved = update_w9(form, {'vendor': 'ACME', 'legal_name': 'ACME LLC'})

        assert saved.status == W9Status.READY and saved.legal_name == 'ACME LLC'
        assert saved.next_attempt_at is None and saved.queued_at is None
        assert get_balance(funded_user) == balance + 2
        assert refunds(funded_user).count() == 1

    def test_a_stuck_processing_one_can_be_typed_in_but_a_working_one_cannot(self, received):
        working = received(status=W9Status.PROCESSING, processing_started_at=timezone.now())
        stuck = received(
            status=W9Status.PROCESSING,
            processing_started_at=timezone.now() - timedelta(hours=1),
        )

        with pytest.raises(ValidationError, match='is being read'):
            update_w9(working, {'legal_name': 'ACME'})
        assert update_w9(stuck, {'legal_name': 'ACME'}).status == W9Status.NEEDS_REVIEW

    def test_the_page_shows_the_form_and_no_read_again(self, web, received):
        form = received()

        content = web.get(url(form)).content.decode()

        assert 'name="legal_name"' in content
        assert 'data-w9-reading-off' in content
        assert 'hx-trigger="every 3s"' not in content
        assert 'w9-reprocess' not in content

    def test_read_again_is_not_offered_and_is_refused(self, web, make_w9):
        form = make_w9(status=W9Status.NEEDS_REVIEW)

        assert 'w9-reprocess' not in web.get(url(form)).content.decode()
        response = web.post(url(form, 'w9:reprocess'), **HTMX)
        assert response.status_code == 422
        assert 'switched off on this site' in unescape(response.content.decode())

    def test_the_upload_page_and_the_costs_page_say_so(self, web, funded_user):
        from ..services.costs import cost_section

        content = web.get(reverse('w9:upload')).content.decode()
        assert 'data-w9-reading-off' in content and 'data-reading="false"' in content
        assert 'Reading each W-9' not in content
        note = cost_section(funded_user).lines[0].note
        assert 'switched off' in note and 'nothing is charged' in note


# -- Waiting for credits: the free way out --------------------------------------------------------


class TestFillItInYourself:
    @pytest.fixture
    def waiting(self, received, funded_user):
        spend_credits(funded_user, get_balance(funded_user), description='drain', source='test')
        return received(status=W9Status.WAITING_FOR_CREDITS)

    def test_the_page_offers_it_with_the_form_below(self, web, waiting):
        content = web.get(url(waiting)).content.decode()

        assert 'Fill it in yourself instead' in content
        assert reverse('w9:fill-in', args=[waiting.pk]) in content
        assert 'as soon as you add credits' in content
        assert 'name="legal_name"' in content  # and the form, to type into right away
        assert content.index('data-w9-progress') < content.index('name="legal_name"')
        assert 'hx-trigger="every 3s"' not in content

    def test_it_cancels_the_reading_and_charges_nothing(
        self, web, waiting, reader, funded_user, django_capture_on_commit_callbacks
    ):
        response = web.post(url(waiting, 'w9:fill-in'))

        assert response.status_code == 302 and response['Location'] == url(waiting)
        moved = reload(waiting)
        assert moved.status == W9Status.NEEDS_REVIEW
        assert get_balance(funded_user) == 0
        assert not CreditTransaction.objects.filter(
            source='w9', type=CreditTransactionType.REFUND
        ).exists()
        # ... and a top-up no longer reads it.
        with django_capture_on_commit_callbacks(execute=True):
            add_credits(funded_user, 50, description='top up', source='test')
        assert reload(waiting).status == W9Status.NEEDS_REVIEW and not reader.calls
        assert 'name="legal_name"' in web.get(url(waiting)).content.decode()

    def test_it_files_a_w9_that_already_has_a_vendor_and_a_name_as_ready(
        self, waiting, funded_user
    ):
        W9Form.objects.filter(pk=waiting.pk).update(
            vendor=make_vendor(funded_user, 'ACME'), legal_name='ACME LLC'
        )

        assert fill_in_myself(reload(waiting)) is True
        assert reload(waiting).status == W9Status.READY

    def test_a_worker_that_claimed_it_meanwhile_wins(self, waiting):
        stale = reload(waiting)
        W9Form.objects.filter(pk=waiting.pk).update(status=W9Status.PROCESSING)

        assert fill_in_myself(stale) is False
        assert reload(waiting).status == W9Status.PROCESSING

    def test_the_view_says_so_when_it_is_no_longer_waiting(self, web, make_w9):
        form = make_w9(status=W9Status.NEEDS_REVIEW)

        response = web.post(url(form, 'w9:fill-in'), follow=True)

        assert 'no longer waiting for credits' in response.content.decode()
        assert reload(form).status == W9Status.NEEDS_REVIEW

    def test_a_get_is_refused(self, web, make_w9):
        form = make_w9(status=W9Status.WAITING_FOR_CREDITS)
        assert web.get(url(form, 'w9:fill-in')).status_code == 405

    def test_saving_the_form_also_takes_it_out_of_the_queue(self, waiting, funded_user):
        saved = update_w9(waiting, {'vendor': 'ACME', 'legal_name': 'ACME LLC'})

        assert saved.status == W9Status.READY
        assert reload(waiting).status == W9Status.READY

    def test_a_charged_attempt_that_was_parked_is_refunded(self, received, funded_user):
        form = received(status=W9Status.WAITING_FOR_CREDITS)
        charge(form, funded_user, 2)
        balance = get_balance(funded_user)

        assert fill_in_myself(form) is True
        assert get_balance(funded_user) == balance + 2

    def test_it_refuses_a_trashed_w9(self, received):
        form = received(status=W9Status.WAITING_FOR_CREDITS, deleted_at=timezone.now())
        with pytest.raises(ValidationError, match='Restore the W-9'):
            fill_in_myself(form)


class TestAnotherUsersW9IsA404:
    def test_fill_in(self, client, other_user, funded_user, fake_storage):
        from .conftest import create_w9

        theirs = create_w9(other_user, fake_storage, status=W9Status.WAITING_FOR_CREDITS)
        client.force_login(funded_user)

        assert client.post(url(theirs, 'w9:fill-in')).status_code == 404
        assert reload(theirs).status == W9Status.WAITING_FOR_CREDITS


# -- A failed W-9 keeps its form ------------------------------------------------------------------


class TestFailedKeepsTheForm:
    def test_the_banner_is_above_the_form_the_accounting_box_and_the_decision(
        self, web, funded_user, make_w9, reader
    ):
        form = make_w9(
            status=W9Status.FAILED,
            failure_reason=FailureReason.NOT_A_W9,
            vendor=make_vendor(funded_user, 'ACME'),
            legal_name='ACME LLC',
            sent_at=timezone.now(),
        )

        content = web.get(url(form)).content.decode()

        assert content.index('data-w9-failed') < content.index('name="legal_name"')
        assert 'value="ACME LLC"' in content
        assert 'id="w9-accounting"' in content
        assert 'Mark as not sent' in content and 'name="decision"' in content
        assert 'w9-reprocess' in content and 'Move to trash' in content

    def test_too_large_cannot_be_read_again_but_can_be_typed_in(self, web, make_w9, reader):
        form = make_w9(status=W9Status.FAILED, failure_reason=FailureReason.TOO_LARGE)

        content = web.get(url(form)).content.decode()

        assert 'w9-reprocess' not in content and 'name="legal_name"' in content

    def test_saving_it_moves_it_on_and_clears_the_failure(self, web, make_w9):
        form = make_w9(status=W9Status.FAILED, failure_reason=FailureReason.MULTIPLE_FORMS)

        response = web.post(url(form), FIELDS, **HTMX)

        assert response.status_code == 200
        saved = reload(form)
        assert saved.status == W9Status.READY and saved.failure_reason == ''
        assert saved.vendor is not None and saved.legal_name == 'Northwind Design LLC'

    def test_saving_without_a_vendor_needs_review(self, make_w9):
        form = make_w9(status=W9Status.FAILED, failure_reason=FailureReason.UNREADABLE)

        saved = update_w9(form, {'legal_name': 'ACME LLC'})

        assert saved.status == W9Status.NEEDS_REVIEW and saved.failure_reason == ''

    def test_a_failed_reread_keeps_every_field(self, received, reader, funded_user):
        reader.default = sample_reading(is_w9=False)
        form = received(
            status=W9Status.NEEDS_REVIEW,
            legal_name='ACME LLC',
            address='1 Main St',
            vendor=make_vendor(funded_user, 'ACME'),
            tin_last4='4417',
        )
        W9Form.objects.filter(pk=form.pk).update(status=W9Status.RECEIVED)

        process(str(form.pk))

        failed = reload(form)
        assert failed.status == W9Status.FAILED
        assert failed.failure_reason == FailureReason.NOT_A_W9
        assert (failed.legal_name, failed.address, failed.tin_last4) == (
            'ACME LLC',
            '1 Main St',
            '4417',
        )
        assert failed.vendor_id == form.vendor_id

    def test_reprocess_refusals_other_than_validation_are_not_swallowed(self, rf):
        from ..views.detail import _reprocess_refusal

        with pytest.raises(RuntimeError, match='boom'):
            _reprocess_refusal(rf.post('/'), None, RuntimeError('boom'))  # ty: ignore[invalid-argument-type]


# -- Queue throttle and the waiting sweep ---------------------------------------------------------


class TestQueueThrottle:
    @pytest.fixture(autouse=True)
    def _reading_on(self, reader):
        return reader

    @pytest.fixture
    def queued(self, monkeypatch):
        calls = []
        monkeypatch.setattr(jobs, 'enqueue_processing', lambda form_id: calls.append(form_id))
        return calls

    def test_queueing_notes_when_and_the_claim_clears_it(
        self, received, django_capture_on_commit_callbacks
    ):
        form = received()
        assert form.queued_at is None

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            processing.enqueue_processing(form.pk)
        assert reload(form).queued_at is not None  # queued, no worker yet

        for callback in callbacks:  # a worker claims it
            callback()
        assert reload(form).queued_at is None
        assert reload(form).status == W9Status.NEEDS_REVIEW

    def test_a_queued_and_unclaimed_row_stays_marked(self, received, monkeypatch):
        monkeypatch.setattr(processing, 'enqueue_after_commit', lambda *a, **k: None)
        form = received()

        processing.enqueue_processing(form.pk)

        marked = reload(form).queued_at
        assert marked is not None and timezone.now() - marked < timedelta(seconds=30)

    @pytest.mark.parametrize('branch', ['due', 'forgotten'])
    def test_a_recently_queued_row_is_not_queued_again(self, received, queued, branch):
        now = timezone.now()
        fields = (
            {'next_attempt_at': now - timedelta(minutes=1)}
            if branch == 'due'
            else {'next_attempt_at': None}
        )
        recent = received(**fields, queued_at=now - timedelta(minutes=2))
        old = received(**fields, queued_at=now - timedelta(minutes=6))
        never = received(**fields)
        for form in (recent, old, never):
            W9Form.objects.filter(pk=form.pk).update(updated_at=now - timedelta(hours=1))

        jobs.retry_due()

        assert sorted(queued) == sorted([old.pk, never.pk])

    def test_waiting_rows_are_swept_and_not_queued_twice(self, received, funded_user, monkeypatch):
        calls = []
        monkeypatch.setattr(metering, 'enqueue_processing', lambda pk: calls.append(pk))
        first = received(status=W9Status.WAITING_FOR_CREDITS)
        second = received(status=W9Status.WAITING_FOR_CREDITS, queued_at=timezone.now())

        jobs.retry_due()

        assert calls == [first.pk]
        assert second.pk not in calls

    def test_the_sweep_skips_a_frozen_account_and_stops_at_what_the_balance_covers(
        self, received, funded_user, monkeypatch
    ):
        calls = []
        monkeypatch.setattr(metering, 'enqueue_processing', lambda pk: calls.append(pk))
        spend_credits(funded_user, get_balance(funded_user) - 1, description='d', source='t')
        forms = [received(status=W9Status.WAITING_FOR_CREDITS) for _ in range(3)]
        for index, form in enumerate(forms):
            W9Form.objects.filter(pk=form.pk).update(
                created_at=timezone.now() - timedelta(hours=3 - index)
            )

        jobs.retry_due()

        assert calls == [forms[0].pk]  # one credit left: one reading

        calls.clear()
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=timezone.now())
        jobs.retry_due()
        assert calls == []


# -- Refunds on purge -----------------------------------------------------------------------------


class TestRefundWhenPurged:
    def trashed(self, received, user, *, charged=True, **fields):
        fields.setdefault('deleted_at', timezone.now() - timedelta(days=60))
        form = received(**fields)
        if charged:
            charge(form, user, 2)
        return form

    @pytest.mark.parametrize(
        'fields',
        [
            {'status': W9Status.RECEIVED},
            {'status': W9Status.WAITING_FOR_CREDITS},
            {'status': W9Status.FAILED, 'failure_reason': FailureReason.EXTRACTION_ERROR},
            {'status': W9Status.FAILED, 'failure_reason': FailureReason.UNREADABLE},
        ],
    )
    def test_a_charge_for_a_reading_that_never_came_is_returned_once(
        self, received, funded_user, fields
    ):
        form = self.trashed(received, funded_user, **fields)
        balance = get_balance(funded_user)

        assert lifecycle.purge_form(form) is True

        assert get_balance(funded_user) == balance + 2
        assert refunds(funded_user).count() == 1
        assert not W9Form.objects.filter(pk=form.pk).exists()

    @pytest.mark.parametrize(
        'fields',
        [
            {'status': W9Status.NEEDS_REVIEW},
            {'status': W9Status.READY},
            {'status': W9Status.FAILED, 'failure_reason': FailureReason.NOT_A_W9},
            {'status': W9Status.FAILED, 'failure_reason': FailureReason.MULTIPLE_FORMS},
        ],
    )
    def test_a_reading_the_ai_answered_stays_charged(self, received, funded_user, fields):
        form = self.trashed(received, funded_user, **fields)
        balance = get_balance(funded_user)

        lifecycle.purge_form(form)

        assert get_balance(funded_user) == balance
        assert not refunds(funded_user).exists()

    def test_nothing_is_refunded_twice_or_when_nothing_was_charged(self, received, funded_user):
        refunded = self.trashed(received, funded_user, status=W9Status.RECEIVED)
        W9Form.objects.filter(pk=refunded.pk).update(refunded_at=timezone.now())
        free = self.trashed(received, funded_user, charged=False, status=W9Status.RECEIVED)

        lifecycle.purge_form(refunded)
        lifecycle.purge_form(free)

        assert not refunds(funded_user).exists()

    def test_the_trash_job_and_delete_forever_do_it_too(self, web, received, funded_user):
        old = self.trashed(received, funded_user, status=W9Status.RECEIVED)
        recent = self.trashed(
            received, funded_user, status=W9Status.RECEIVED, deleted_at=timezone.now()
        )

        lifecycle.purge_trash()
        assert refunds(funded_user).count() == 1 and not W9Form.objects.filter(pk=old.pk).exists()

        response = web.post(reverse('w9:delete', args=[recent.pk]))
        assert response.status_code in (200, 302)
        assert refunds(funded_user).count() == 2

    def test_a_failed_storage_delete_rolls_the_refund_back(
        self, received, funded_user, fake_storage, monkeypatch
    ):
        form = self.trashed(received, funded_user, status=W9Status.RECEIVED)
        balance = get_balance(funded_user)

        def boom(key):
            raise RuntimeError('S3 down')

        monkeypatch.setattr(fake_storage, 'delete_object', boom)
        with pytest.raises(RuntimeError):
            lifecycle.purge_form(form)

        assert get_balance(funded_user) == balance
        assert reload(form).refunded_at is None


# -- A re-read never blanks, never downgrades ------------------------------------------------------


class TestReread:
    def reread(self, form, reader, **reading):
        reader.default = sample_reading(**reading)
        W9Form.objects.filter(pk=form.pk).update(
            status=W9Status.RECEIVED, attempt_id=__import__('uuid').uuid4()
        )
        process(str(form.pk))
        return reload(form)

    def test_a_field_the_reading_misses_keeps_its_value(self, received, reader):
        form = received()
        process(str(form.pk))
        before = reload(form)

        after = self.reread(
            form,
            reader,
            address=None,
            exempt_payee_code=None,
            tin_last4=None,
            tin_type=None,
            signed_on=None,
            form_revision=None,
            business_name=None,
            tax_classification=None,
            llc_tax_class=None,
        )

        for name in processing.FILLED_FIELDS:
            assert getattr(after, name) == getattr(before, name), name

    def test_a_field_the_reading_changes_changes_and_typed_ones_are_left(self, received, reader):
        form = received()
        process(str(form.pk))
        W9Form.objects.filter(pk=form.pk).update(
            legal_name='Typed Name', user_edited_fields=['legal_name']
        )

        after = self.reread(form, reader, legal_name='Other', address='9 New Rd\nOslo')

        assert after.legal_name == 'Typed Name'
        assert after.address == '9 New Rd\nOslo'

    def test_a_new_classification_still_clears_what_does_not_belong_to_it(self, received, reader):
        form = received()
        process(str(form.pk))  # llc, taxed as s

        after = self.reread(form, reader, tax_classification='c_corp', llc_tax_class=None)

        assert after.tax_classification == 'c_corp' and after.llc_tax_class == ''

    def test_a_sent_w9_stays_ready_and_sent_on_a_doubtful_reading(
        self, received, reader, funded_user
    ):
        form = received(
            status=W9Status.READY,
            vendor=make_vendor(funded_user, 'Northwind', vetted=True),
            legal_name='Northwind Studio LLC',
            sent_at=timezone.now(),
            sent_note='emailed',
        )

        after = self.reread(form, reader, confidence=0.1)

        assert after.status == W9Status.READY
        assert after.sent_at is not None and after.sent_note == 'emailed'
        assert after.ai_confidence == pytest.approx(0.1)

    def test_a_w9_read_confidently_before_stays_ready_on_a_doubtful_rereading(
        self, received, reader, funded_user
    ):
        form = received(vendor=make_vendor(funded_user, 'Northwind', vetted=True))
        process(str(form.pk))
        assert reload(form).status == W9Status.READY

        assert self.reread(form, reader, confidence=0.2).status == W9Status.READY

    def test_one_that_was_never_in_order_is_not_promoted_by_a_doubtful_reading(
        self, received, reader, funded_user
    ):
        form = received(vendor=make_vendor(funded_user, 'Northwind'))
        reader.default = sample_reading(confidence=0.2)
        process(str(form.pk))
        assert reload(form).status == W9Status.NEEDS_REVIEW

        assert self.reread(form, reader, confidence=0.2).status == W9Status.NEEDS_REVIEW

    def test_a_reading_that_lost_the_legal_name_is_not_ready(self, received, reader):
        form = received(status=W9Status.RECEIVED)
        # Never had one, and the reading finds none either.
        after = self.reread(form, reader, legal_name=None, confidence=0.9)
        assert after.status == W9Status.NEEDS_REVIEW


class TestAMalformedIsW9IsAnInvalidReply:
    @pytest.mark.parametrize('value', ['yes', 'true', 1, 0, None, [], {}])
    def test_a_reply_that_is_not_a_boolean_is_invalid_not_a_w9(self, value):
        raw = '{"is_w9": %s, "form_count": 1, "legal_name": "ACME"}'
        import json

        with pytest.raises(ai.InvalidAIResponseError):
            ai.parse_response(raw % json.dumps(value))

    def test_a_malformed_reply_is_a_transient_failure_that_is_retried(
        self, received, reader, funded_user
    ):
        class Bad:
            def read(self, request):
                return ai.parse_response('{"is_w9": "maybe"}')

        ai.set_client(Bad())
        form = received()

        process(str(form.pk))

        retry = reload(form)
        assert retry.status == W9Status.RECEIVED and retry.next_attempt_at is not None
        assert retry.attempts == 1

    def test_a_real_boolean_is_kept(self):
        assert ai.parse_response('{"is_w9": false, "form_count": 0}').is_w9 is False
        assert ai.parse_response('{"is_w9": true, "form_count": 1}').is_w9 is True
