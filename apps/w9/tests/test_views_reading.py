"""The pages around reading a W-9: the upload that queues a reading, the progress, waiting and
failed panels of a W-9's page, "Read again", the dashboard's new statuses, deleting one that is
being read."""

import uuid
from datetime import timedelta
from html import unescape

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.billing.services import get_balance, spend_credits

from ..models import FailureReason, W9Account, W9Form, W9Settings, W9Status
from ..services import get_account
from ..services.processing import process
from . import samples
from .conftest import create_w9
from .fakes import b64_sha256, sample_reading

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


def url(form, name='w9:detail'):
    return reverse(name, args=[form.pk])


def set_price(price: int) -> None:
    W9Settings.objects.update_or_create(pk=1, defaults={'price_per_file': price})


def reload(form: W9Form) -> W9Form:
    return W9Form.objects.get(pk=form.pk)


class TestCompletingAnUploadReads:
    def upload(self, web, fake_storage, data=None, name='w9.jpg', content_type='image/jpeg'):
        data = samples.jpeg_bytes() if data is None else data
        response = web.post(
            reverse('w9:upload-start'),
            {
                'name': name,
                'size': len(data),
                'content_type': content_type,
                'checksum_sha256': b64_sha256(data),
            },
            content_type='application/json',
        )
        w9_id = response.json()['w9_id']
        fake_storage.seed(W9Form.objects.get(pk=w9_id).file_key, data)
        return w9_id

    def test_with_reading_on_the_upload_is_queued_and_read(
        self, web, funded_user, fake_storage, reader, django_capture_on_commit_callbacks
    ):
        w9_id = self.upload(web, fake_storage)

        with django_capture_on_commit_callbacks(execute=True):
            response = web.post(reverse('w9:upload-complete', args=[w9_id]))

        assert response.status_code == 200
        form = W9Form.objects.get(pk=w9_id)
        assert form.status == W9Status.NEEDS_REVIEW  # read (no vendor yet), not typed in
        assert form.legal_name == 'Northwind Studio LLC'
        assert form.charged_attempt_id == form.attempt_id
        assert get_balance(funded_user) == 99
        assert len(reader.calls) == 1

    def test_it_is_received_until_the_worker_runs(
        self, web, fake_storage, reader, django_capture_on_commit_callbacks
    ):
        w9_id = self.upload(web, fake_storage)

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            web.post(reverse('w9:upload-complete', args=[w9_id]))

        assert W9Form.objects.get(pk=w9_id).status == W9Status.RECEIVED
        assert callbacks  # the reading is queued on commit
        assert not reader.calls

    def test_with_reading_off_nothing_is_queued_or_charged(
        self, web, funded_user, fake_storage, django_capture_on_commit_callbacks
    ):
        w9_id = self.upload(web, fake_storage)

        with django_capture_on_commit_callbacks(execute=True):
            web.post(reverse('w9:upload-complete', args=[w9_id]))

        form = W9Form.objects.get(pk=w9_id)
        assert form.status == W9Status.NEEDS_REVIEW
        assert form.legal_name == ''
        assert get_balance(funded_user) == 100

    def test_a_rejected_file_is_not_queued(
        self, web, fake_storage, reader, django_capture_on_commit_callbacks
    ):
        w9_id = self.upload(web, fake_storage)
        fake_storage.seed(W9Form.objects.get(pk=w9_id).file_key, b'x' * 10)

        with django_capture_on_commit_callbacks(execute=True):
            response = web.post(reverse('w9:upload-complete', args=[w9_id]))

        assert response.status_code == 422
        assert not reader.calls


class TestUploadPage:
    def test_it_names_the_price_when_reading_is_on(self, web, reader):
        set_price(3)

        content = web.get(reverse('w9:upload')).content.decode()

        assert 'Reading each W-9 costs 3 credits.' in content
        assert 'data-reading="true"' in content
        assert 'each W-9 is read for you' in content

    def test_a_price_of_one_is_singular(self, web, reader):
        assert 'costs 1 credit.' in web.get(reverse('w9:upload')).content.decode()

    def test_a_price_of_zero_says_free(self, web, reader):
        set_price(0)

        assert 'Reading each W-9 is free.' in web.get(reverse('w9:upload')).content.decode()

    def test_nothing_is_said_when_reading_is_off(self, web):
        content = web.get(reverse('w9:upload')).content.decode()

        assert 'Reading each W-9' not in content
        assert 'data-reading="false"' in content
        assert 'you fill in the details yourself' in content


class TestThePanels:
    def test_a_w9_being_read_shows_progress_and_polls_not_the_form(self, web, make_w9, reader):
        form = make_w9(status=W9Status.PROCESSING)

        content = web.get(url(form)).content.decode()

        assert 'Reading your W-9' in content
        assert f'hx-get="{url(form)}?polls=1"' in content
        assert 'hx-trigger="every 3s"' in content
        assert 'name="legal_name"' not in content
        assert 'id="w9-accounting"' not in content
        assert 'w9-reprocess' not in content

    def test_the_poll_counts_up_and_stops(self, web, make_w9, reader):
        form = make_w9(status=W9Status.RECEIVED)

        assert '?polls=6"' in web.get(url(form), {'polls': 5}).content.decode()
        stopped = web.get(url(form), {'polls': 40}).content.decode()
        assert 'hx-get="' + url(form) not in stopped
        assert 'taking longer than usual' in stopped

    def test_a_poll_that_is_not_a_number_starts_over(self, web, make_w9, reader):
        form = make_w9(status=W9Status.RECEIVED)

        assert '?polls=1"' in web.get(url(form), {'polls': 'x'}).content.decode()

    def test_a_retry_that_is_scheduled_says_so_and_does_not_poll(self, web, make_w9, reader):
        form = make_w9(
            status=W9Status.RECEIVED, next_attempt_at=timezone.now() + timedelta(minutes=5)
        )

        content = web.get(url(form)).content.decode()

        assert 'Trying again shortly' in content
        assert 'you get the credits back' in content
        assert 'hx-trigger="every 3s"' not in content

    def test_waiting_for_credits_says_so_with_a_top_up_link_and_does_not_poll(self, web, make_w9):
        form = make_w9(status=W9Status.WAITING_FOR_CREDITS)

        content = web.get(url(form)).content.decode()

        assert 'Waiting for credits' in content
        assert 'as soon as you add credits' in content
        assert '/billing/credits/?tab=history' in content
        assert 'hx-trigger="every 3s"' not in content

    def test_the_poll_also_refreshes_a_preview_that_is_not_there_yet(self, web, make_w9, reader):
        heic = make_w9(
            status=W9Status.PROCESSING, content_type='image/heic', original_filename='w9.heic'
        )
        pdf = make_w9(status=W9Status.PROCESSING)

        assert '#w9-preview' in web.get(url(heic)).content.decode()
        assert '#w9-preview' not in web.get(url(pdf)).content.decode()
        assert 'once the W-9 has been read' in web.get(url(heic)).content.decode()

    @pytest.mark.parametrize(
        ('reason', 'text', 'step'),
        [
            (FailureReason.NOT_A_W9, "doesn't look like a W-9", 'read it again'),
            (FailureReason.MULTIPLE_FORMS, 'more than one W-9', 'each W-9 as its own file'),
            (FailureReason.UNREADABLE, "couldn't read this file", 'sharper photo'),
            (FailureReason.TOO_LARGE, 'too large or too complex', 'smaller or simpler'),
            (FailureReason.EXTRACTION_ERROR, "couldn't read this W-9", 'again in a moment'),
        ],
    )
    def test_a_failed_w9_says_why_and_what_next_above_its_form(
        self, web, make_w9, reason, text, step
    ):
        form = make_w9(status=W9Status.FAILED, failure_reason=reason)

        content = unescape(web.get(url(form)).content.decode())

        assert text in content and step in content
        assert 'data-w9-failed' in content
        assert 'Move to trash' in content
        # The banner is *above* the form, never in place of it: the details can be typed in.
        assert 'name="legal_name"' in content
        assert 'id="w9-accounting"' in content
        assert content.index('data-w9-failed') < content.index('name="legal_name"')

    def test_a_failed_w9_that_was_refunded_says_so(self, web, make_w9):
        form = make_w9(
            status=W9Status.FAILED,
            failure_reason=FailureReason.UNREADABLE,
            refunded_at=timezone.now(),
        )

        assert 'credits for this attempt were returned' in web.get(url(form)).content.decode()

    def test_the_download_stays_on_the_progress_and_failed_pages(self, web, make_w9):
        for status in (W9Status.PROCESSING, W9Status.FAILED):
            form = make_w9(status=status)
            assert reverse('w9:download', args=[form.pk]) in web.get(url(form)).content.decode()

    def test_a_heic_is_previewed_through_the_jpeg_made_from_it(self, web, make_w9, fake_storage):
        form = make_w9(
            content_type='image/heic',
            original_filename='w9.heic',
            preview_key='w9/users/x/previews/y.jpg',
        )
        fake_storage.seed(form.preview_key, b'\xff\xd8\xff jpeg')

        content = web.get(url(form)).content.decode()

        assert '<img src="https://fake-s3.test/' in content
        assert fake_storage.get_urls[-1]['key'] == form.preview_key
        assert fake_storage.get_urls[-1]['content_type'] == 'image/jpeg'
        assert fake_storage.get_urls[-1]['disposition'] == 'inline'
        assert 'There is no preview for this kind of file' not in content


class TestReadAgainButton:
    def test_a_w9_that_needs_review_can_be_read_again_naming_the_cost(self, web, make_w9, reader):
        form = make_w9(status=W9Status.NEEDS_REVIEW, charged_attempt_id=uuid.uuid4())

        content = web.get(url(form)).content.decode()

        assert url(form, 'w9:reprocess') in content
        assert 'Read again (1 credit)' in content
        assert 'This costs 1 credit.' in content
        assert 'anything you typed and your notes are kept' in content

    def test_a_free_reading_says_free(self, web, make_w9, reader):
        set_price(0)

        content = web.get(url(make_w9(charged_attempt_id=uuid.uuid4()))).content.decode()

        assert 'Read again (free)' in content
        assert 'This is free.' in content

    def test_a_failed_w9_has_it_too_unless_it_is_too_large(self, web, make_w9, reader):
        again = make_w9(status=W9Status.FAILED, failure_reason=FailureReason.NOT_A_W9)
        too_large = make_w9(status=W9Status.FAILED, failure_reason=FailureReason.TOO_LARGE)

        assert 'id="w9-reprocess"' in web.get(url(again)).content.decode()
        assert 'id="w9-reprocess"' not in web.get(url(too_large)).content.decode()

    def test_not_while_reading_is_off(self, web, make_w9):
        assert 'w9-reprocess' not in web.get(url(make_w9())).content.decode()

    def test_not_on_a_trashed_w9(self, web, make_w9, reader):
        form = make_w9(deleted_at=timezone.now(), status=W9Status.FAILED)

        assert 'w9-reprocess' not in web.get(url(form)).content.decode()


class TestReprocessView:
    @pytest.fixture
    def form(self, make_w9, reader):
        return make_w9(
            status=W9Status.NEEDS_REVIEW,
            content_type='image/jpeg',
            original_filename='w9.jpg',
            data=samples.jpeg_bytes(),
            legal_name='Typed',
            user_edited_fields=['legal_name'],
        )

    def test_it_needs_a_login_and_a_post(self, web, form):
        assert Client().post(url(form, 'w9:reprocess')).status_code == 302
        assert web.get(url(form, 'w9:reprocess')).status_code == 405

    def test_another_users_w9_is_a_404_and_charges_nothing(
        self, web, funded_user, other_user, fake_storage, reader
    ):
        theirs = create_w9(other_user, fake_storage)

        assert web.post(url(theirs, 'w9:reprocess')).status_code == 404
        assert get_balance(funded_user) == 100

    def test_it_charges_queues_and_redirects_back(
        self, web, funded_user, form, reader, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = web.post(url(form, 'w9:reprocess'))

        assert response.status_code == 302
        assert response['Location'] == url(form)
        form = reload(form)
        assert form.legal_name == 'Typed'  # kept
        assert form.business_name == 'Northwind Studio'
        assert get_balance(funded_user) == 99
        messages = [m.message for m in response.wsgi_request._messages]
        assert messages[0].startswith('Reading the W-9. ')  # never read before: not "again"

    def test_a_second_reading_says_again(self, web, form, django_capture_on_commit_callbacks):
        W9Form.objects.filter(pk=form.pk).update(charged_attempt_id=uuid.uuid4())

        response = web.post(url(form, 'w9:reprocess'))

        messages = [m.message for m in response.wsgi_request._messages]
        assert 'Reading the W-9 again.' in messages[0]

    def test_htmx_redirects_with_a_header(self, web, form, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            response = web.post(url(form, 'w9:reprocess'), **HTMX)

        assert response.status_code == 200
        assert response['HX-Redirect'] == url(form)

    def test_a_frozen_account_is_refused_with_a_top_up_link_and_no_budget_spent(
        self, web, funded_user, form, settings, ratelimit_clock
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REPROCESS_USER': (1, 3600)}
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=timezone.now())

        for _ in range(3):  # more than the budget: refusals never spend it
            response = web.post(url(form, 'w9:reprocess'), **HTMX)
            assert response.status_code == 422
            assert 'paused until you add credits' in response.content.decode()
            assert '/billing/credits/' in response.content.decode()
            assert response['HX-Retarget'] == '#w9-form-msg'

    def test_not_enough_credits_is_refused_before_anything_is_charged(self, web, funded_user, form):
        set_price(500)

        response = web.post(url(form, 'w9:reprocess'), **HTMX)

        assert response.status_code == 422
        assert "don't have enough credits" in unescape(response.content.decode())
        assert '/billing/credits/' in response.content.decode()
        assert get_balance(funded_user) == 100
        assert reload(form).status == W9Status.NEEDS_REVIEW

    @pytest.mark.parametrize(
        ('fields', 'message'),
        [
            ({'status': W9Status.PROCESSING}, 'already being read'),
            ({'status': W9Status.WAITING_FOR_CREDITS}, 'already being read'),
            ({'deleted_at': timezone.now()}, 'Restore this W-9'),
            (
                {'status': W9Status.FAILED, 'failure_reason': FailureReason.TOO_LARGE},
                'cannot be read again',
            ),
        ],
    )
    def test_the_other_refusals_are_422_messages(self, web, form, fields, message):
        W9Form.objects.filter(pk=form.pk).update(**fields)

        response = web.post(url(form, 'w9:reprocess'), **HTMX)

        assert response.status_code == 422
        assert message in response.content.decode()

    def test_without_htmx_a_refusal_is_a_flash_and_a_redirect(self, web, form):
        W9Form.objects.filter(pk=form.pk).update(status=W9Status.PROCESSING)

        response = web.post(url(form, 'w9:reprocess'))

        assert response.status_code == 302
        assert response['Location'] == url(form)
        assert 'already being read' in str(list(response.wsgi_request._messages)[0])

    def test_reading_off_is_refused(self, web, make_w9):
        response = web.post(url(make_w9(), 'w9:reprocess'), **HTMX)

        assert response.status_code == 422
        assert 'switched off on this site' in unescape(response.content.decode())

    def test_the_rate_limit_is_charged_after_the_checks_and_stops_a_flood(
        self, web, form, settings, ratelimit_clock, django_capture_on_commit_callbacks
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REPROCESS_USER': (2, 3600)}
        statuses = []
        for _ in range(3):
            with django_capture_on_commit_callbacks(execute=True):
                statuses.append(web.post(url(form, 'w9:reprocess'), **HTMX).status_code)

        assert statuses == [200, 200, 429]


class TestDashboard:
    def rows(self, web, **params):
        return web.get(reverse('w9:dashboard'), {'status': 'all', **params}).content.decode()

    def test_the_all_tab_shows_the_new_statuses(self, web, make_w9, reader):
        make_w9(status=W9Status.PROCESSING, original_filename='reading.pdf')
        make_w9(status=W9Status.RECEIVED, original_filename='queued.pdf')
        make_w9(status=W9Status.WAITING_FOR_CREDITS, original_filename='waiting.pdf')
        make_w9(
            status=W9Status.FAILED,
            failure_reason=FailureReason.NOT_A_W9,
            original_filename='failed.pdf',
        )

        content = self.rows(web)

        content = unescape(content)
        assert content.count('Reading') >= 2  # the two pills
        assert 'Waiting for credits' in content
        assert 'Failed' in content
        assert "This doesn't look like a W-9." in content
        assert 'Being read' in content

    def test_none_of_them_is_on_the_to_send_tab(self, web, make_w9):
        make_w9(status=W9Status.PROCESSING, legal_name='Reading Co')
        make_w9(status=W9Status.WAITING_FOR_CREDITS, legal_name='Waiting Co')
        make_w9(status=W9Status.FAILED, legal_name='Failed Co')

        content = web.get(reverse('w9:dashboard')).content.decode()

        assert 'Reading Co' not in content and 'Waiting Co' not in content
        assert 'Failed Co' not in content

    def test_the_list_polls_while_a_w9_on_the_page_is_being_read(self, web, make_w9):
        make_w9(status=W9Status.PROCESSING)

        content = self.rows(web)

        assert 'hx-trigger="load delay:3s"' in content
        assert 'polls=1' in content

    def test_the_poll_stops_after_a_while_and_for_settled_or_waiting_lists(self, web, make_w9):
        make_w9(status=W9Status.PROCESSING)
        assert 'load delay:3s' not in self.rows(web, polls=40)
        assert 'polls=6' in self.rows(web, polls=5)

    def test_nothing_polls_when_nothing_is_being_read(self, web, make_w9):
        make_w9(status=W9Status.WAITING_FOR_CREDITS)
        make_w9(status=W9Status.NEEDS_REVIEW)
        make_w9(status=W9Status.RECEIVED, next_attempt_at=timezone.now() + timedelta(minutes=5))

        assert 'load delay:3s' not in self.rows(web)

    def test_the_polled_partial_keeps_the_page_url_without_the_counter(self, web, make_w9):
        make_w9(status=W9Status.PROCESSING)

        response = web.get(reverse('w9:list'), {'status': 'all', 'polls': 3}, **HTMX)

        assert response['HX-Push-Url'] == '/w9/?status=all'
        assert 'polls=4' in response.content.decode()


class TestDeletingAW9BeingRead:
    def test_delete_forever_is_refused_while_it_is_being_read(self, web, make_w9, fake_storage):
        form = make_w9(status=W9Status.PROCESSING, deleted_at=timezone.now())

        response = web.post(url(form, 'w9:delete'), follow=True)

        assert 'being read' in response.content.decode()
        assert W9Form.objects.filter(pk=form.pk).exists()
        assert form.file_key in fake_storage.objects

    def test_the_purge_job_leaves_it_for_the_next_run(self, make_w9):
        from ..services import lifecycle

        form = make_w9(status=W9Status.PROCESSING, deleted_at=timezone.now() - timedelta(days=90))

        assert lifecycle.purge_trash() == 0
        assert W9Form.objects.filter(pk=form.pk).exists()

        W9Form.objects.filter(pk=form.pk).update(status=W9Status.NEEDS_REVIEW)

        assert lifecycle.purge_trash() == 1

    def test_purging_deletes_the_heic_preview_and_frees_its_bytes(
        self, funded_user, make_w9, fake_storage
    ):
        from ..services import lifecycle
        from ..services.accounts import add_stored_bytes

        form = make_w9(
            content_type='image/heic',
            preview_key=f'w9/users/{funded_user.pk}/previews/p.jpg',
            preview_size_bytes=100,
            deleted_at=timezone.now(),
        )
        fake_storage.seed(form.preview_key, b'x' * 100)
        add_stored_bytes(funded_user.pk, 100)
        before = get_account(funded_user).stored_bytes

        assert lifecycle.purge_form(form)

        assert form.preview_key not in fake_storage.objects
        assert form.file_key not in fake_storage.objects
        assert get_account(funded_user).stored_bytes == before - form.size_bytes - 100


class TestEndToEnd:
    def test_an_uploaded_w9_is_read_then_confirmed_by_the_user(
        self, web, funded_user, make_w9, reader, django_capture_on_commit_callbacks
    ):
        form = make_w9(
            status=W9Status.RECEIVED,
            content_type='image/jpeg',
            original_filename='w9.jpg',
            data=samples.jpeg_bytes(),
        )

        process(str(form.pk))
        read = reload(form)
        page = web.get(url(read)).content.decode()

        assert read.status == W9Status.NEEDS_REVIEW
        assert 'value="Northwind Studio LLC"' in page
        assert 'value="4417"' in page
        assert '12 Oak Street' in page

        response = web.post(
            url(read),
            {
                'vendor': 'Northwind Studio',
                'legal_name': read.legal_name,
                'tax_classification': 'llc',
                'llc_tax_class': 's',
                'tin_type': 'ein',
                'tin_last4': '4417',
            },
        )

        assert response.status_code == 302
        assert reload(form).status == W9Status.READY

    def test_what_the_reader_got_wrong_the_user_can_still_fix(self, web, make_w9, reader):
        reader.default = sample_reading(legal_name='Wrong Name')
        form = make_w9(
            status=W9Status.RECEIVED,
            content_type='image/jpeg',
            original_filename='w9.jpg',
            data=samples.jpeg_bytes(),
        )
        process(str(form.pk))

        response = web.post(url(form), {'vendor': 'ACME', 'legal_name': 'Right Name'})

        assert response.status_code == 302
        fixed = reload(form)
        assert fixed.legal_name == 'Right Name'
        assert 'legal_name' in fixed.user_edited_fields
        assert fixed.status == W9Status.READY

    def test_saving_the_form_of_a_w9_being_read_is_refused(self, web, make_w9):
        form = make_w9(status=W9Status.PROCESSING)

        response = web.post(url(form), {'vendor': 'ACME', 'legal_name': 'Typed'}, **HTMX)

        assert response.status_code == 422
        assert 'is being read' in response.content.decode()
        assert reload(form).legal_name == ''


class TestSpendingUnderTheFreeze:
    def test_a_frozen_account_never_reads(self, funded_user, make_w9, reader):
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=timezone.now())
        form = make_w9(
            status=W9Status.RECEIVED, content_type='image/jpeg', data=samples.jpeg_bytes()
        )
        spend_credits(funded_user, 1, description='x', source='test')

        process(str(form.pk))

        assert reload(form).status == W9Status.WAITING_FOR_CREDITS
        assert not reader.calls
