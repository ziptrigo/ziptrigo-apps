"""Auto-crop from the Crop & rotate dialog and around it (issue #388): the endpoint behind the
**Auto-crop** button (a suggestion, charged once found, nothing saved), the dialog's button, the
upload page's checkbox, `auto_crop` on both upload endpoints, the Settings page, the Costs page and
the automatic merge."""

import json
import re

import pytest
from django.urls import reverse

from apps.billing.models import CreditTransaction, CreditTransactionType
from apps.billing.services import get_balance, spend_credits

from ..models import Receipt, ReceiptsSettings, ReceiptStatus
from ..services import ai, autocrop, documents, image_edit, trash
from ..services.accounts import get_account
from ..services.pages import page_file
from . import samples
from .api_support import auth, post  # noqa: F401 -- `auth` is used by name
from .fakes import b64_sha256, sample_outline
from .merge_support import settled
from .test_processing_autocrop import photo

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.unit,
    pytest.mark.usefixtures('ratelimit_clock'),
]

HX = {'HTTP_HX_REQUEST': 'true'}


def endpoint(receipt) -> str:
    return reverse('receipts:image-autocrop', args=[receipt.pk])


def body(receipt, *, page=1, cost=1, **extra) -> dict:
    data = {
        'page': page,
        'page_token': image_edit.page_token(page_file(receipt, page)),
        'confirm_cost': cost,
    }
    return {**data, **extra}


def crop_charges(user):
    return CreditTransaction.objects.filter(
        user=user, type=CreditTransactionType.SPEND, description__startswith='Receipts: auto-crop'
    )


@pytest.fixture
def receipt(make_receipt):
    return make_receipt(data=photo(), status=ReceiptStatus.PROCESSED)


@pytest.fixture
def finds(fake_ai):
    fake_ai.outline = sample_outline()
    return fake_ai


class TestASuggestion:
    def test_it_answers_the_crop_and_rotation_and_says_what_it_cost(
        self, web, receipt, finds, funded_user
    ):
        response = web.post(endpoint(receipt), body(receipt))

        assert response.status_code == 200
        data = response.json()
        assert data['found'] is True and data['charged'] == 1
        assert (data['quarter'], data['fine']) == (0, 0.0)
        x, y, w, h = data['crop']
        # The receipt is 60% x 80% of the photo, and 1% of the photo's longer side (4 px) is added each side.
        assert (x, y) == pytest.approx((0.19, 0.0867), abs=0.002)
        assert (w, h) == pytest.approx((0.62, 0.827), abs=0.004)
        assert get_balance(funded_user) == 99
        [charge] = crop_charges(funded_user)
        assert (
            charge.description == 'Receipts: auto-crop: receipt.jpg' and charge.source == 'receipts'
        )

    def test_nothing_is_saved(self, web, receipt, finds):
        before = Receipt.objects.filter(pk=receipt.pk).values().get()

        web.post(endpoint(receipt), body(receipt))

        assert Receipt.objects.filter(pk=receipt.pk).values().get() == before

    def test_the_ai_is_shown_the_photo_as_it_is_even_if_the_page_is_already_cropped(
        self, web, make_receipt, finds
    ):
        edited = make_receipt(
            data=photo(), image_edit={'quarter': 1, 'fine': 0.0, 'crop': [0, 0, 0.5, 0.5]}
        )

        web.post(endpoint(edited), body(edited))

        [located] = finds.locate_calls
        assert (located.width, located.height) == (400, 300)

    def test_it_may_be_asked_again_and_is_charged_each_time(self, web, receipt, finds, funded_user):
        web.post(endpoint(receipt), body(receipt))
        web.post(endpoint(receipt), body(receipt))

        assert get_balance(funded_user) == 98 and len(finds.locate_calls) == 2

    def test_a_page_after_the_first_is_located_in_its_own_file(
        self, web, make_receipt, funded_user, finds
    ):
        from ..services import merging
        from .test_processing_autocrop import photo as make_photo

        top = settled(make_receipt, vendor='Acme', data=make_photo((400, 300)), minutes_ago=5)
        bottom = settled(make_receipt, amount='9.00', data=make_photo((300, 400)), minutes_ago=1)
        merged = merging.merge_receipts(funded_user, [top.pk, bottom.pk])

        data = web.post(endpoint(merged), body(merged, page=2)).json()

        assert data['found'] is True
        [located] = finds.locate_calls
        assert (located.width, located.height) == (300, 400)

    def test_a_price_of_zero_is_free(self, web, receipt, finds, funded_user, receipts_settings):
        ReceiptsSettings.objects.filter(pk=1).update(auto_crop_price=0)

        data = web.post(endpoint(receipt), body(receipt, cost=0)).json()

        assert data['found'] is True and data['charged'] == 0
        assert get_balance(funded_user) == 100 and crop_charges(funded_user).count() == 0


class TestNothingFound:
    def test_no_receipt_is_a_message_and_costs_nothing(self, web, receipt, fake_ai, funded_user):
        response = web.post(endpoint(receipt), body(receipt))

        assert response.status_code == 200
        assert response.json() == {
            'found': False,
            'message': "Couldn't find the edges of the receipt. Adjust the crop by hand.",
        }
        assert get_balance(funded_user) == 100

    def test_a_failing_ai_is_the_same(self, web, receipt, fake_ai, funded_user):
        fake_ai.locate_queue = [RuntimeError('down')]

        data = web.post(endpoint(receipt), body(receipt)).json()

        assert data['found'] is False and get_balance(funded_user) == 100

    def test_a_photo_already_cropped_to_the_receipt_says_so(
        self, web, receipt, fake_ai, funded_user
    ):
        fake_ai.outline = sample_outline([(0, 0), (1, 0), (1, 1), (0, 1)])

        data = web.post(endpoint(receipt), body(receipt)).json()

        assert data == {'found': False, 'message': 'The photo is already cropped to the receipt.'}
        assert get_balance(funded_user) == 100

    def test_a_balance_that_ran_out_while_it_looked_gets_no_suggestion(
        self, web, receipt, fake_ai, funded_user
    ):
        def locate(request):
            spend_credits(funded_user, 100, description='Elsewhere', source='test')
            return sample_outline()

        fake_ai.locate = locate

        response = web.post(endpoint(receipt), body(receipt))

        assert response.status_code == 422
        assert response.json()['top_up_url'] and 'found' not in response.json()
        assert crop_charges(funded_user).count() == 0


class TestRefusalsCostNothing:
    """Each refusal comes before the AI is called and before any budget is charged."""

    def refused(self, web, receipt, finds, funded_user, data=None, expect=422):
        response = web.post(endpoint(receipt), data if data is not None else body(receipt))
        assert response.status_code == expect
        assert finds.locate_calls == []
        assert get_balance(funded_user) == 100
        return response

    def test_a_receipt_in_the_trash(self, web, receipt, finds, funded_user):
        data = body(receipt)
        trash(receipt)

        response = self.refused(web, receipt, finds, funded_user, data)

        assert response.json() == {'error': 'Restore the receipt before changing it.'}

    def test_a_pdf(self, web, make_receipt, finds, funded_user):
        pdf = make_receipt(data=samples.scanned_pdf_bytes(), content_type='application/pdf')

        response = self.refused(web, pdf, finds, funded_user)

        assert response.json() == {'error': 'Only an image can be cropped and rotated.'}

    def test_a_page_that_is_no_longer_the_file_the_dialog_showed(
        self, web, receipt, finds, funded_user
    ):
        data = body(receipt, page_token='0' * 32)

        response = self.refused(web, receipt, finds, funded_user, data)

        assert 'changed since you opened it' in response.json()['error']

    def test_a_page_the_receipt_does_not_have_is_a_404(self, web, receipt, finds, funded_user):
        response = web.post(endpoint(receipt), body(receipt) | {'page': 3})

        assert response.status_code == 404 and finds.locate_calls == []

    def test_a_page_that_is_not_a_number_is_a_404(self, web, receipt, finds):
        assert web.post(endpoint(receipt), body(receipt) | {'page': 'x'}).status_code == 404

    def test_a_frozen_account(self, web, receipt, finds, funded_user, freeze):
        response = self.refused(web, receipt, finds, funded_user)

        assert response.json()['frozen'] is True and response.json()['top_up_url']

    def test_too_few_credits(self, web, receipt, finds, funded_user):
        spend_credits(funded_user, 100, description='Spend all', source='test')

        response = web.post(endpoint(receipt), body(receipt))

        assert response.status_code == 422 and finds.locate_calls == []
        data = response.json()
        assert 'enough credits' in data['error'] and data['top_up_url']

    def test_a_price_that_is_not_what_the_button_showed(
        self, web, receipt, finds, funded_user, receipts_settings
    ):
        ReceiptsSettings.objects.filter(pk=1).update(auto_crop_price=3)

        response = self.refused(web, receipt, finds, funded_user, body(receipt, cost=1))

        assert response.json() == {'error': 'Auto-crop now costs 3 credits.', 'price': 3}

    def test_a_price_that_became_free(self, web, receipt, finds, funded_user, receipts_settings):
        ReceiptsSettings.objects.filter(pk=1).update(auto_crop_price=0)

        response = self.refused(web, receipt, finds, funded_user)

        assert response.json() == {'error': 'Auto-crop is now free.', 'price': 0}

    def test_no_confirmed_price_at_all(self, web, receipt, finds, funded_user):
        data = body(receipt)
        del data['confirm_cost']

        response = self.refused(web, receipt, finds, funded_user, data)

        assert response.json()['price'] == 1

    def test_without_the_ai(self, web, receipt, finds, funded_user, monkeypatch):
        monkeypatch.setattr(ai, 'autocrop_available', lambda: False)

        response = self.refused(web, receipt, finds, funded_user)

        assert response.json() == {'error': "Auto-crop isn't available right now."}

    def test_another_users_receipt_is_a_404(self, web, other_user, fake_storage, finds):
        from .factories import create_receipt

        theirs = create_receipt(other_user, fake_storage, data=photo())

        response = web.post(endpoint(theirs), body(theirs))

        assert response.status_code == 404 and finds.locate_calls == []

    def test_an_upload_still_in_progress_is_a_404(self, web, make_receipt, finds):
        unfinished = make_receipt(data=photo(), uploaded=False)

        assert web.post(endpoint(unfinished), body(unfinished)).status_code == 404

    def test_it_needs_login_and_post(self, web, receipt):
        from django.test import Client

        assert Client().post(endpoint(receipt)).status_code == 302
        assert web.get(endpoint(receipt)).status_code == 405


class TestTheRateLimit:
    def test_it_is_charged_after_the_checks_and_only_once_the_ai_is_called(
        self, web, receipt, finds, settings
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'RECEIPTS_AUTOCROP_USER': (2, 3600)}
        for _ in range(5):  # refusals spend none of it
            assert web.post(endpoint(receipt), body(receipt, cost=7)).status_code == 422

        assert web.post(endpoint(receipt), body(receipt)).status_code == 200
        assert web.post(endpoint(receipt), body(receipt)).status_code == 200
        limited = web.post(endpoint(receipt), body(receipt))

        assert limited.status_code == 429
        assert limited['Retry-After'] and limited.json()['error']
        assert len(finds.locate_calls) == 2

    def test_the_rule_exists(self, settings):
        assert settings.RATELIMIT_RULES['RECEIPTS_AUTOCROP_USER'] == (30, 3600)


class TestTheWebBudget:
    """The button runs inside a request on a sync gunicorn worker: one call at a time per process,
    taken before anything is spent, and tight timeouts for the child and the AI."""

    def test_a_busy_process_answers_at_once_and_spends_nothing(
        self, web, receipt, finds, funded_user, settings
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'RECEIPTS_AUTOCROP_USER': (1, 3600)}

        with autocrop.web_slot():  # another request is working in this process
            response = web.post(endpoint(receipt), body(receipt))

        assert response.status_code == 422
        assert response.json() == {'error': 'Auto-crop is busy. Try again in a moment.'}
        assert finds.locate_calls == [] and get_balance(funded_user) == 100
        # The rate limit was not spent either: its one hit is still there.
        assert web.post(endpoint(receipt), body(receipt)).status_code == 200

    def test_the_slot_is_released_after_every_request(self, web, receipt, finds):
        web.post(endpoint(receipt), body(receipt, cost=9))  # refused before the slot
        web.post(endpoint(receipt), body(receipt))  # found
        web.post(endpoint(receipt), body(receipt))  # found again

        with autocrop.web_slot():
            pass

    def test_the_slot_is_released_when_the_ai_blows_up(self, web, receipt, fake_ai):
        fake_ai.locate_queue = [RuntimeError('boom')]

        web.post(endpoint(receipt), body(receipt))

        with autocrop.web_slot():
            pass

    def test_the_button_gives_the_child_and_the_ai_the_tight_budgets(
        self, web, receipt, finds, settings, monkeypatch
    ):
        settings.RECEIPTS_CROP_WEB_CHILD_TIMEOUT_SECONDS = 3
        settings.RECEIPTS_CROP_WEB_AI_TIMEOUT_SECONDS = 4
        seen = []
        real = documents.prepare_input

        def spy(*args, **kwargs):
            seen.append(kwargs.get('timeout'))
            return real(*args, **kwargs)

        monkeypatch.setattr(documents, 'prepare_input', spy)

        assert web.post(endpoint(receipt), body(receipt)).json()['found'] is True

        assert seen == [3]
        [located] = finds.locate_calls
        assert located.timeout == 4

    def test_intake_keeps_the_normal_budgets(self, finds, monkeypatch):
        seen = []
        real = documents.prepare_input

        def spy(*args, **kwargs):
            seen.append(kwargs.get('timeout'))
            return real(*args, **kwargs)

        monkeypatch.setattr(documents, 'prepare_input', spy)

        assert autocrop.locate_edit(photo(), 'image/jpeg')

        assert seen == [None]
        assert finds.locate_calls[0].timeout is None

    def test_a_timeout_replaces_the_childs_wall_clock_only(self, settings, monkeypatch):
        settings.RECEIPTS_DOCUMENT_SANDBOX = True
        settings.RECEIPTS_DOCUMENT_TIMEOUT_SECONDS = 60
        seen = []

        def fake_child(data, content_type, **kwargs):
            seen.append(kwargs)
            return documents.PreparedInput(images=[b'x'])

        monkeypatch.setattr(documents, '_prepare_in_child', fake_child)

        documents.prepare_input(photo(), 'image/jpeg')
        documents.prepare_input(photo(), 'image/jpeg', timeout=8)

        assert [kwargs['timeout'] for kwargs in seen] == [60, 8]
        assert seen[0]['memory_mb'] == seen[1]['memory_mb']
        assert seen[0]['cpu_seconds'] == seen[1]['cpu_seconds']


class TestTheDialog:
    def page(self, web, receipt, query='') -> str:
        return web.get(reverse('receipts:detail', args=[receipt.pk]) + query).content.decode()

    def test_the_button_shows_the_price_and_a_hint(self, web, receipt):
        content = self.page(web, receipt)

        button = re.search(r'<button[^>]*id="image-edit-auto"[^>]*>.*?</button>', content, re.S)
        assert button is not None
        assert 'Auto-crop (1 credit)' in button.group(0)
        assert 'aria-describedby="image-edit-auto-hint"' in button.group(0)
        assert f'data-url="{endpoint(receipt)}"' in button.group(0)
        assert 'data-price="1"' in button.group(0)
        assert (
            'Uses 1 credit when a crop is found, even if you then cancel. You can adjust the result before saving.'
            in content
        )
        assert 'name="auto" value=""' in content

    def test_the_label_follows_the_price(self, web, receipt, receipts_settings):
        ReceiptsSettings.objects.filter(pk=1).update(auto_crop_price=3)
        assert 'Auto-crop (3 credits)' in self.page(web, receipt)
        assert 'Uses 3 credits when a crop is found' in self.page(web, receipt)

        ReceiptsSettings.objects.filter(pk=1).update(auto_crop_price=0)
        content = self.page(web, receipt)
        assert 'Auto-crop (free)' in content and 'Free. You can adjust the result' in content

    def test_without_the_ai_there_is_no_button(self, web, receipt, monkeypatch):
        monkeypatch.setattr(ai, 'autocrop_available', lambda: False)

        content = self.page(web, receipt)

        assert 'image-edit-auto' not in content and 'id="image-edit-dialog"' in content

    def test_a_pdf_has_no_dialog_and_so_no_button(self, web, make_receipt):
        pdf = make_receipt(data=samples.scanned_pdf_bytes(), content_type='application/pdf')

        assert 'image-edit-auto' not in self.page(web, pdf)

    def test_an_automatic_edit_says_so_under_the_preview(self, web, make_receipt):
        auto = make_receipt(
            data=photo(),
            image_edit={'quarter': 0, 'fine': 0.0, 'crop': [0.1, 0.1, 0.5, 0.5], 'auto': True},
        )

        content = self.page(web, auto)

        assert 'Cropped automatically. The original file is unchanged.' in content
        assert 'Shown cropped and rotated' not in content
        saved = re.search(r'<div id="image-edit-dialog"[^>]*data-edit="([^"]*)"', content)
        assert (
            saved is not None and json.loads(saved.group(1).replace('&quot;', '"'))['auto'] is True
        )

    def test_a_crop_the_person_made_keeps_the_old_words(self, web, make_receipt):
        manual = make_receipt(
            data=photo(), image_edit={'quarter': 0, 'fine': 0.0, 'crop': [0.1, 0.1, 0.5, 0.5]}
        )

        content = self.page(web, manual)

        assert 'Shown cropped and rotated. The original file is unchanged.' in content
        assert 'Cropped automatically' not in content

    def test_the_rerun_question_counts_an_automatic_crop(self, web, make_receipt):
        auto = make_receipt(
            data=photo(),
            status=ReceiptStatus.PROCESSED,
            image_edit={'quarter': 0, 'fine': 0.0, 'crop': [0.1, 0.1, 0.5, 0.5], 'auto': True},
        )

        assert 'The image is read cropped and rotated.' in self.page(web, auto)


class TestSavingFromTheDialog:
    def save(self, web, receipt, **extra):
        data = {
            'page': 1,
            'page_token': image_edit.page_token(page_file(receipt, 1)),
            'quarter': 0,
            'fine': 0,
            'crop_x': 0.2,
            'crop_y': 0.1,
            'crop_w': 0.6,
            'crop_h': 0.8,
        }
        return web.post(reverse('receipts:image-edit', args=[receipt.pk]), data | extra, **HX)

    def test_the_suggestion_saved_as_it_was_stays_automatic(self, web, receipt):
        self.save(web, receipt, auto='1')

        receipt.refresh_from_db()
        assert receipt.image_edit['auto'] is True

    def test_a_save_without_the_flag_is_the_persons_own(self, web, receipt):
        self.save(web, receipt, auto='')

        receipt.refresh_from_db()
        assert receipt.image_edit and 'auto' not in receipt.image_edit

    def test_the_flag_alone_makes_no_edit(self, web, receipt):
        self.save(web, receipt, auto='1', crop_x=0, crop_y=0, crop_w=1, crop_h=1)

        receipt.refresh_from_db()
        assert receipt.image_edit == {}

    def test_the_flag_is_dropped_after_a_change_and_reset_removes_the_crop(self, web, receipt):
        self.save(web, receipt, auto='1')
        self.save(web, receipt, auto='', crop_x=0.1)
        receipt.refresh_from_db()
        assert 'auto' not in receipt.image_edit

        self.save(web, receipt, crop_x=0, crop_y=0, crop_w=1, crop_h=1)
        receipt.refresh_from_db()
        assert receipt.image_edit == {}


class TestTheUploadPage:
    def page(self, web) -> str:
        return web.get(reverse('receipts:upload')).content.decode()

    def test_the_checkbox_is_ticked_from_the_accounts_setting(self, web, funded_user):
        content = self.page(web)

        box = re.search(r'<input[^>]*id="auto-crop-input"[^>]*>', content)
        assert box is not None and ' checked' in box.group(0)
        assert 'Crop photos to the receipt (1 credit each)' in content

    def test_it_is_not_ticked_when_the_setting_is_off(self, web, funded_user):
        account = get_account(funded_user)
        account.auto_crop_on_upload = False
        account.save()

        box = re.search(r'<input[^>]*id="auto-crop-input"[^>]*>', self.page(web))

        assert box is not None and ' checked' not in box.group(0)

    def test_it_follows_the_price(self, web, receipts_settings):
        ReceiptsSettings.objects.filter(pk=1).update(auto_crop_price=0)

        assert 'Crop photos to the receipt (free)' in self.page(web)

    def test_it_is_not_offered_without_the_ai(self, web, monkeypatch):
        monkeypatch.setattr(ai, 'autocrop_available', lambda: False)

        assert 'auto-crop-input' not in self.page(web)

    def test_the_script_sends_the_choice_with_each_file(self):
        from pathlib import Path

        script = Path(__file__).parents[1] / 'static' / 'receipts' / 'js' / 'upload.js'

        text = script.read_text()
        assert "getElementById('auto-crop-input')" in text and 'body.auto_crop = ' in text


def post_json(client, url, payload):
    return client.post(url, data=json.dumps(payload), content_type='application/json')


class TestTheUploadsRecordTheChoice:
    def start(self, web, **extra):
        data = samples.jpeg_bytes()
        payload = {
            'name': 'a.jpg',
            'size': len(data),
            'content_type': 'image/jpeg',
            'checksum_sha256': b64_sha256(data),
        }
        return post_json(web, reverse('receipts:upload-start'), payload | extra)

    def requested(self, response) -> bool:
        assert response.status_code == 201
        return Receipt.objects.get(pk=response.json()['receipt_id']).auto_crop_requested

    def test_the_accounts_setting_applies_when_the_upload_says_nothing(self, web, funded_user):
        assert self.requested(self.start(web)) is True

        account = get_account(funded_user)
        account.auto_crop_on_upload = False
        account.save()
        assert self.requested(self.start(web)) is False

    def test_an_upload_can_turn_it_off_for_itself(self, web, funded_user):
        assert self.requested(self.start(web, auto_crop=False)) is False
        assert get_account(funded_user).auto_crop_on_upload is True  # the setting is not changed

    def test_an_upload_can_turn_it_on_for_itself(self, web, funded_user):
        account = get_account(funded_user)
        account.auto_crop_on_upload = False
        account.save()

        assert self.requested(self.start(web, auto_crop=True)) is True
        assert get_account(funded_user).auto_crop_on_upload is False

    @pytest.mark.parametrize('value', ['yes', 1, 'false', [True]])
    def test_a_value_that_is_not_true_or_false_is_a_422(self, web, value):
        response = self.start(web, auto_crop=value)

        assert response.status_code == 422 and 'true or false' in response.json()['error']

    def test_null_means_the_accounts_setting(self, web):
        assert self.requested(self.start(web, auto_crop=None)) is True

    def test_the_whole_flow_crops_a_photo_when_asked(
        self, web, funded_user, fake_storage, fake_ai, django_capture_on_commit_callbacks
    ):
        fake_ai.outline = sample_outline()
        data = photo()
        payload = {
            'name': 'a.jpg',
            'size': len(data),
            'content_type': 'image/jpeg',
            'checksum_sha256': b64_sha256(data),
        }
        started = post_json(web, reverse('receipts:upload-start'), payload).json()
        fake_storage.seed(Receipt.objects.get(pk=started['receipt_id']).file_key, data)

        with django_capture_on_commit_callbacks(execute=True):
            web.post(reverse('receipts:upload-complete', args=[started['receipt_id']]))

        receipt = Receipt.objects.get(pk=started['receipt_id'])
        assert receipt.status == ReceiptStatus.PROCESSED
        assert receipt.image_edit['auto'] is True and receipt.auto_crop_checked is True
        assert get_balance(funded_user) == 98

    def test_the_whole_flow_leaves_a_photo_alone_when_the_upload_said_no(
        self, web, funded_user, fake_storage, fake_ai, django_capture_on_commit_callbacks
    ):
        fake_ai.outline = sample_outline()
        data = photo()
        payload = {
            'name': 'a.jpg',
            'size': len(data),
            'content_type': 'image/jpeg',
            'checksum_sha256': b64_sha256(data),
            'auto_crop': False,
        }
        started = post_json(web, reverse('receipts:upload-start'), payload).json()
        fake_storage.seed(Receipt.objects.get(pk=started['receipt_id']).file_key, data)

        with django_capture_on_commit_callbacks(execute=True):
            web.post(reverse('receipts:upload-complete', args=[started['receipt_id']]))

        receipt = Receipt.objects.get(pk=started['receipt_id'])
        assert receipt.image_edit == {} and fake_ai.locate_calls == []
        assert get_balance(funded_user) == 99


class TestTheApiUpload:
    def start(self, client, auth, **extra):
        data = samples.jpeg_bytes()
        payload = {
            'filename': 'a.jpg',
            'size': len(data),
            'content_type': 'image/jpeg',
            'checksum_sha256': b64_sha256(data),
        }
        return post(client, '/uploads', auth, payload | extra)

    def requested(self, response) -> bool:
        assert response.status_code == 201
        return Receipt.objects.get(pk=response.json()['receipt_id']).auto_crop_requested

    def test_left_out_it_is_the_accounts_setting(self, client, auth, funded_user):
        assert self.requested(self.start(client, auth)) is True

        account = get_account(funded_user)
        account.auto_crop_on_upload = False
        account.save()
        assert self.requested(self.start(client, auth)) is False

    def test_it_can_be_chosen_per_upload(self, client, auth, funded_user):
        assert self.requested(self.start(client, auth, auto_crop=False)) is False
        assert self.requested(self.start(client, auth, auto_crop=True)) is True
        assert self.requested(self.start(client, auth, auto_crop=None)) is True

    def test_a_value_that_is_not_a_boolean_is_ninjas_422(self, client, auth):
        assert self.start(client, auth, auto_crop='maybe').status_code == 422


class TestTheSettingsPage:
    def test_the_checkbox_and_its_explanation(self, web):
        content = web.get(reverse('receipts:settings')).content.decode()

        assert 'Crop photos to the receipt automatically (1 credit per photo)' in content
        assert 'Your original is kept as it is' in content and 'Reset in Crop' in content
        box = re.search(r'<input[^>]*id="id_auto_crop_on_upload"[^>]*>', content)
        assert box is not None and ' checked' in box.group(0)

    def test_it_is_not_offered_without_the_ai(self, web, monkeypatch):
        monkeypatch.setattr(ai, 'autocrop_available', lambda: False)

        assert 'auto_crop_on_upload' not in web.get(reverse('receipts:settings')).content.decode()

    def post(self, web, **fields):
        return web.post(reverse('receipts:settings-auto-crop'), fields, **HX)

    def test_unticking_and_ticking_it_again(self, web, funded_user):
        response = self.post(web, auto_crop_posted='1')

        assert response.status_code == 200 and 'Saved' in response.content.decode()
        assert get_account(funded_user).auto_crop_on_upload is False

        response = self.post(web, auto_crop_posted='1', auto_crop_on_upload='1')

        assert 'checked' in response.content.decode()
        assert get_account(funded_user).auto_crop_on_upload is True

    def test_a_post_that_is_not_from_the_form_saves_nothing(self, web, funded_user):
        response = self.post(web)

        assert response.status_code == 422 and 'Nothing to save' in response.content.decode()
        assert response['HX-Retarget'] == '#auto-crop-settings-msg'
        assert get_account(funded_user).auto_crop_on_upload is True

    def test_without_htmx_it_redirects_with_a_message(self, web, funded_user):
        response = web.post(reverse('receipts:settings-auto-crop'), {'auto_crop_posted': '1'})

        assert response.status_code == 302 and response['Location'] == reverse('receipts:settings')
        assert get_account(funded_user).auto_crop_on_upload is False

    def test_it_needs_login_and_post(self, web):
        from django.test import Client

        assert Client().post(reverse('receipts:settings-auto-crop')).status_code == 302
        assert web.get(reverse('receipts:settings-auto-crop')).status_code == 405

    def test_it_is_not_rate_limited(self, web, settings):
        settings.RATELIMIT_ENABLE = True
        for _ in range(40):
            assert self.post(web, auto_crop_posted='1').status_code == 200
