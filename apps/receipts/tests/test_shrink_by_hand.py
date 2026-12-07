"""Shrinking by hand (issue #391, PR 2): a page's **Shrink file** button, the line that waits for it,
**Shrink my existing files** on the Settings page and the batches it runs in, the Costs line and
the admin."""

from datetime import timedelta

import pytest
from django.contrib.messages import get_messages
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from ..admin import ShrinkFilter, shrink_state_text
from ..models import FailureReason, Receipt, ReceiptPage, ReceiptStatus
from ..services import image_edit, merging, shrinking
from ..services.costs import cost_section
from ..services.pages import page_file
from . import shrink_samples

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def url(name, receipt=None):
    return reverse(f'receipts:{name}', args=[receipt.pk] if receipt is not None else [])


def flashed(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request)]


def token(receipt, number=1):
    return image_edit.page_token(page_file(receipt, number))


@pytest.fixture
def photo(make_receipt):
    return make_receipt(
        data=shrink_samples.clean_photo(),
        status=ReceiptStatus.PROCESSED,
        original_filename='IMG_1.jpg',
    )


@pytest.fixture
def merged(funded_user, make_receipt):
    first = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
    second = make_receipt(data=shrink_samples.noisy_gray_png(), status=ReceiptStatus.PROCESSED)
    return merging.merge_receipts(funded_user, [first.pk, second.pk])


class TestTheButton:
    def test_it_shrinks_the_file(self, web, photo, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            response = web.post(url('shrink', photo), {'page': 1, 'page_token': token(photo)})
        assert response.status_code == 302
        assert response['Location'] == url('detail', photo)
        assert flashed(response) == ['Shrinking the file. This takes a moment.']
        photo.refresh_from_db()
        assert photo.shrink['state'] == shrinking.SHRUNK
        assert photo.kept_file_key

    def test_htmx_is_sent_back_to_the_page(self, web, photo):
        response = web.post(
            url('shrink', photo), {'page': 1, 'page_token': token(photo)}, HTTP_HX_REQUEST='true'
        )
        assert response['HX-Redirect'] == url('detail', photo)

    def test_it_is_pending_until_the_worker_gets_to_it(self, web, photo):
        web.post(url('shrink', photo), {'page': 1, 'page_token': token(photo)})
        photo.refresh_from_db()
        assert photo.shrink['state'] == shrinking.PENDING
        content = web.get(url('detail', photo)).content.decode()
        assert 'data-shrink-state="pending"' in content
        assert 'Shrinking this file...' in content
        assert f'{url("detail", photo)}?shrink_polls=1' in content
        assert '</i>Shrink file' not in content

    def test_a_page_after_the_first(self, web, merged, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            response = web.post(url('shrink', merged), {'page': 2, 'page_token': token(merged, 2)})
        assert response['Location'] == f'{url("detail", merged)}?page=2'
        page = ReceiptPage.objects.get(receipt=merged, number=2)
        assert page.shrink['state'] in (shrinking.SHRUNK, shrinking.KEPT)
        merged.refresh_from_db()
        assert merged.shrink == {}

    def test_another_page_token_is_refused(self, web, merged):
        response = web.post(url('shrink', merged), {'page': 2, 'page_token': token(merged, 1)})
        assert flashed(response) == [image_edit.CHANGED_MESSAGE]
        assert ReceiptPage.objects.get(receipt=merged, number=2).shrink == {}

    def test_no_token_is_refused(self, web, photo):
        response = web.post(url('shrink', photo), {'page': 1})
        assert flashed(response) == [image_edit.CHANGED_MESSAGE]

    @pytest.mark.parametrize(
        ('change', 'message'),
        [
            ({'deleted_at': timezone.now()}, shrinking.TRASHED_MESSAGE),
            ({'status': ReceiptStatus.PROCESSING}, shrinking.BEING_READ_MESSAGE),
        ],
    )
    def test_refusals(self, web, photo, change, message):
        Receipt.objects.filter(pk=photo.pk).update(**change)
        response = web.post(url('shrink', photo), {'page': 1, 'page_token': token(photo)})
        assert flashed(response) == [message]
        photo.refresh_from_db()
        assert photo.shrink == {}

    def test_an_email_body_is_refused(self, web, make_receipt):
        receipt = make_receipt(
            data=b'<p>Thanks</p>', content_type='text/html', status=ReceiptStatus.PROCESSED
        )
        response = web.post(url('shrink', receipt), {'page': 1, 'page_token': token(receipt)})
        assert flashed(response) == [shrinking.NOT_SHRINKABLE_MESSAGE]

    def test_an_already_shrunk_file_is_refused(self, web, photo):
        shrinking.shrink_page(photo.pk, 1)
        photo.refresh_from_db()
        response = web.post(url('shrink', photo), {'page': 1, 'page_token': token(photo)})
        assert flashed(response) == [shrinking.ALREADY_SHRUNK_MESSAGE]

    def test_no_such_page_is_a_404(self, web, photo):
        assert web.post(url('shrink', photo), {'page': 5, 'page_token': 'x'}).status_code == 404
        assert web.post(url('shrink', photo), {'page': 'x'}).status_code == 404

    def test_another_users_receipt_is_a_404(self, client, other_user, photo):
        client.force_login(other_user)
        response = client.post(url('shrink', photo), {'page': 1, 'page_token': token(photo)})
        assert response.status_code == 404

    def test_get_is_not_allowed(self, web, photo):
        assert web.get(url('shrink', photo)).status_code == 405

    def test_a_refusal_spends_no_budget(self, web, photo, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'RECEIPTS_SHRINK_USER': (1, 3600)}
        web.post(url('shrink', photo), {'page': 1, 'page_token': 'stale'})
        response = web.post(url('shrink', photo), {'page': 1, 'page_token': token(photo)})
        assert flashed(response)[-1] == 'Shrinking the file. This takes a moment.'

    def test_over_the_limit(self, web, make_receipt, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'RECEIPTS_SHRINK_USER': (1, 3600)}
        first = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        second = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        web.post(url('shrink', first), {'page': 1, 'page_token': token(first)})
        response = web.post(url('shrink', second), {'page': 1, 'page_token': token(second)})
        assert flashed(response)[-1].startswith('Too many requests.')
        second.refresh_from_db()
        assert second.shrink == {}


class TestTheLine:
    def test_the_button_says_how_long_the_original_is_kept(self, web, photo, account):
        content = web.get(url('detail', photo)).content.decode()
        assert 'The original is kept 30 days so you can undo it.' in content
        account.original_retention_days = 0
        account.save()
        content = web.get(url('detail', photo)).content.decode()
        assert 'The original is deleted at once: no undo.' in content

    def test_no_button_on_a_shrunk_file_whose_original_is_gone(self, web, photo):
        shrinking.shrink_page(photo.pk, 1)
        photo.refresh_from_db()
        shrinking.delete_kept(photo.pk, photo.file_key, force=True)
        photo.refresh_from_db()
        content = web.get(url('detail', photo)).content.decode()
        assert 'Shrunk from' in content
        assert '</i>Shrink file' not in content
        response = web.post(url('shrink', photo), {'page': 1, 'page_token': token(photo)})
        assert flashed(response) == [shrinking.ALREADY_SHRUNK_MESSAGE]

    def test_a_pending_file_is_refused(self, web, photo):
        web.post(url('shrink', photo), {'page': 1, 'page_token': token(photo)})
        response = web.post(url('shrink', photo), {'page': 1, 'page_token': token(photo)})
        assert flashed(response)[-1] == shrinking.PENDING_MESSAGE

    def test_no_button_while_it_is_being_read(self, web, photo):
        Receipt.objects.filter(pk=photo.pk).update(status=ReceiptStatus.PROCESSING)
        assert '</i>Shrink file' not in web.get(url('detail', photo)).content.decode()

    def test_no_button_for_a_file_that_came_out_no_smaller(self, web, make_receipt):
        receipt = make_receipt(data=shrink_samples.bilevel_png(), status=ReceiptStatus.PROCESSED)
        shrinking.shrink_page(receipt.pk, 1)
        content = web.get(url('detail', receipt)).content.decode()
        assert 'Already as small as it gets' in content
        assert '</i>Shrink file' not in content

    def test_a_failed_file_can_be_tried_again(self, web, make_receipt):
        receipt = make_receipt(data=b'%PDF-1.7 broken', status=ReceiptStatus.PROCESSED)
        shrinking.shrink_page(receipt.pk, 1)
        content = web.get(url('detail', receipt)).content.decode()
        assert "Couldn't shrink this file" in content
        assert '</i>Shrink file' in content

    def test_an_undone_file_can_be_shrunk_again(self, web, photo):
        shrinking.shrink_page(photo.pk, 1)
        shrinking.undo(photo, 1)
        assert '</i>Shrink file' in web.get(url('detail', photo)).content.decode()


class TestWaiting:
    def pending(self, web, receipt):
        web.post(url('shrink', receipt), {'page': 1, 'page_token': token(receipt)})

    def test_a_poll_while_pending_answers_the_page(self, web, photo):
        self.pending(web, photo)
        response = web.get(url('detail', photo), {'shrink_polls': 3}, HTTP_HX_REQUEST='true')
        assert response.status_code == 200
        assert 'shrink_polls=4' in response.content.decode()

    def test_a_poll_once_done_offers_a_reload_and_never_reloads(self, web, photo):
        self.pending(web, photo)
        shrinking.shrink_page(photo.pk, file_key=photo.file_key, automatic=True)
        response = web.get(url('detail', photo), {'shrink_polls': 3}, HTTP_HX_REQUEST='true')
        assert response.status_code == 200
        assert 'HX-Refresh' not in response
        content = response.content.decode()
        assert 'Shrunk from' in content
        assert 'to see the new file.' in content
        assert 'shrink_polls=4' not in content

    def test_an_ordinary_load_has_no_reload_line(self, web, photo):
        shrinking.shrink_page(photo.pk, 1)
        assert 'to see the new file.' not in web.get(url('detail', photo)).content.decode()

    def test_a_poll_on_page_two(self, web, merged):
        web.post(url('shrink', merged), {'page': 2, 'page_token': token(merged, 2)})
        content = web.get(f'{url("detail", merged)}?page=2').content.decode()
        assert f'{url("detail", merged)}?page=2&amp;shrink_polls=1' in content

    def test_polling_stops_after_a_while(self, web, photo):
        self.pending(web, photo)
        response = web.get(url('detail', photo), {'shrink_polls': 20}, HTTP_HX_REQUEST='true')
        content = response.content.decode()
        assert 'shrink_polls=21' not in content
        assert 'Reload the page in a moment to see the result.' in content

    def test_a_poll_number_that_is_not_one(self, web, photo):
        self.pending(web, photo)
        content = web.get(url('detail', photo), {'shrink_polls': 'x'}).content.decode()
        assert 'shrink_polls=1' in content


class TestShrinkAll:
    def test_count_and_shrink_every_file(
        self, funded_user, photo, merged, django_capture_on_commit_callbacks
    ):
        # The photo, and both files of the merged receipt.
        assert shrinking.count_unshrunk(funded_user) == 3
        with django_capture_on_commit_callbacks(execute=True):
            assert shrinking.shrink_all(funded_user) == 3
        assert shrinking.count_unshrunk(funded_user) == 0
        photo.refresh_from_db()
        assert photo.shrink['state'] == shrinking.SHRUNK
        assert ReceiptPage.objects.get(receipt=merged, number=2).shrink['state'] in (
            shrinking.SHRUNK,
            shrinking.KEPT,
        )
        assert shrinking.count_pending(funded_user) == 0

    def test_what_is_left_out(self, funded_user, make_receipt):
        make_receipt(
            data=shrink_samples.clean_photo(),
            status=ReceiptStatus.PROCESSED,
            deleted_at=timezone.now(),
        )
        make_receipt(data=b'<p>x</p>', content_type='text/html', status=ReceiptStatus.PROCESSED)
        make_receipt(
            data=shrink_samples.clean_photo(),
            status=ReceiptStatus.FAILED,
            failure_reason=FailureReason.TOO_LARGE,
        )
        make_receipt(
            data=shrink_samples.clean_photo(),
            status=ReceiptStatus.PROCESSED,
            first_page_origin={'failure_reason': FailureReason.UNSUPPORTED_TYPE},
        )
        shrunk = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        shrinking.shrink_page(shrunk.pk, 1)
        kept = make_receipt(data=shrink_samples.bilevel_png(), status=ReceiptStatus.PROCESSED)
        shrinking.shrink_page(kept.pk, 1)
        assert shrinking.count_unshrunk(funded_user) == 0
        assert shrinking.shrink_all(funded_user) == 0

    def test_another_users_files_are_not_touched(self, funded_user, other_user, photo):
        assert shrinking.count_unshrunk(other_user) == 0
        assert shrinking.shrink_all(other_user) == 0
        photo.refresh_from_db()
        assert photo.shrink == {}

    def test_it_runs_in_batches(self, funded_user, make_receipt, monkeypatch):
        receipts = [
            make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
            for _ in range(3)
        ]
        queued = []
        monkeypatch.setattr(
            shrinking, 'enqueue_after_commit', lambda task, *args: queued.append(args)
        )
        assert shrinking.shrink_all(funded_user) == 3
        assert queued == [(str(funded_user.pk),)]
        assert shrinking.shrink_pending(funded_user.pk, batch=2) == 2
        assert len(queued) == 2  # a full batch queues the next run
        assert shrinking.count_pending(funded_user) == 1
        assert shrinking.shrink_pending(funded_user.pk, batch=2) == 1
        assert len(queued) == 2  # the last batch was not full: no more runs
        for receipt in receipts:
            receipt.refresh_from_db()
            assert receipt.shrink['state'] == shrinking.SHRUNK

    def test_a_busy_receipt_stays_pending(self, funded_user, photo, monkeypatch):
        monkeypatch.setattr(shrinking, 'enqueue_after_commit', lambda *args: None)
        shrinking.shrink_all(funded_user)
        Receipt.objects.filter(pk=photo.pk).update(status=ReceiptStatus.PROCESSING)
        assert shrinking.shrink_pending(funded_user.pk) == 0
        photo.refresh_from_db()
        assert photo.shrink['state'] == shrinking.PENDING

    def test_a_file_that_cannot_be_shrunk_any_more_leaves_pending(
        self, funded_user, photo, monkeypatch
    ):
        monkeypatch.setattr(shrinking, 'enqueue_after_commit', lambda *args: None)
        shrinking.shrink_all(funded_user)
        Receipt.objects.filter(pk=photo.pk).update(deleted_at=timezone.now())
        assert shrinking.shrink_pending(funded_user.pk) == 1
        photo.refresh_from_db()
        assert photo.shrink == {}

    def test_a_crash_leaves_pending(self, funded_user, photo, monkeypatch):
        monkeypatch.setattr(shrinking, 'enqueue_after_commit', lambda *args: None)
        shrinking.shrink_all(funded_user)

        def boom(*args, **kwargs):
            raise RuntimeError('boom')

        monkeypatch.setattr(shrinking, 'shrink_page', boom)
        assert shrinking.shrink_pending(funded_user.pk) == 1
        photo.refresh_from_db()
        assert photo.shrink == {}


class TestSettingsPage:
    def test_it_offers_the_existing_files(self, web, photo):
        content = web.get(url('settings')).content.decode()
        assert 'Shrink 1 existing file' in content

    def test_nothing_left(self, web, photo):
        shrinking.shrink_page(photo.pk, 1)
        content = web.get(url('settings')).content.decode()
        assert 'Nothing to shrink: every photo and PDF you have was shrunk or tried.' in content
        assert 'existing file' not in content

    def test_waiting_files_are_counted(self, web, funded_user, photo, monkeypatch):
        monkeypatch.setattr(shrinking, 'enqueue_after_commit', lambda *args: None)
        shrinking.shrink_all(funded_user)
        assert '1 file waiting to be shrunk.' in web.get(url('settings')).content.decode()

    def test_no_files_at_all(self, web):
        content = web.get(url('settings')).content.decode()
        assert 'Nothing to shrink: you have no photos or PDFs yet.' in content

    def test_the_confirmation_says_when_there_is_no_undo(self, web, photo, account):
        content = web.get(url('settings')).content.decode()
        assert 'data-title="Shrink 1 file?"' in content
        assert 'The originals are kept 30 days' in content
        account.original_retention_days = 0
        account.save()
        content = web.get(url('settings')).content.decode()
        assert (
            'every original is deleted as soon as its file is shrunk: there is no undo.' in content
        )

    def test_a_race_to_nothing(self, web, photo, monkeypatch):
        monkeypatch.setattr(shrinking, 'shrink_all', lambda user: 0)
        response = web.post(url('settings-shrink-all'))
        assert flashed(response) == ['There is nothing left to shrink.']

    def test_shrink_all(self, web, photo, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            response = web.post(url('settings-shrink-all'))
        assert response['Location'] == f'{url("settings")}#shrink-all'
        assert flashed(response) == [
            'Shrinking 1 file. This runs in the background; each receipt shows the result when '
            'it is done.'
        ]
        photo.refresh_from_db()
        assert photo.shrink['state'] == shrinking.SHRUNK

    def test_nothing_to_shrink_spends_nothing(self, web, settings, ratelimit_clock, make_receipt):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {
            **settings.RATELIMIT_RULES,
            'RECEIPTS_SHRINK_ALL_USER': (1, 3600),
        }
        response = web.post(url('settings-shrink-all'))
        assert flashed(response) == ['There is nothing left to shrink.']
        make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        response = web.post(url('settings-shrink-all'))
        assert flashed(response)[-1].startswith('Shrinking 1 file.')

    def test_over_the_limit(self, web, settings, ratelimit_clock, make_receipt):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {
            **settings.RATELIMIT_RULES,
            'RECEIPTS_SHRINK_ALL_USER': (1, 3600),
        }
        make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        web.post(url('settings-shrink-all'))
        make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        response = web.post(url('settings-shrink-all'))
        assert flashed(response)[-1].startswith('Too many requests.')

    def test_htmx(self, web, photo):
        response = web.post(url('settings-shrink-all'), HTTP_HX_REQUEST='true')
        assert response['HX-Redirect'] == f'{url("settings")}#shrink-all'


class TestCostsAndAdmin:
    def test_the_costs_line(self, funded_user):
        lines = {line.action: line for line in cost_section(funded_user).lines}
        assert lines['Shrink files to save storage'].free

    def test_the_state_in_words(self):
        assert shrink_state_text({'state': 'shrunk'}) == 'Shrunk'
        assert shrink_state_text({}) == '-'
        assert shrink_state_text(None) == '-'

    def test_the_filter(self, funded_user, photo, make_receipt):
        other = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        shrinking.shrink_page(photo.pk, 1)
        queryset = Receipt.objects.filter(user=funded_user)

        request = RequestFactory().get('/')

        def run(value):
            filt = ShrinkFilter(request, {'shrink': [value]}, Receipt, None)
            return set(filt.queryset(request, queryset).values_list('pk', flat=True))

        assert run('shrunk') == {photo.pk}
        assert run('none') == {other.pk}

    def test_the_admin_pages_render(self, admin_client, photo, merged):
        shrinking.shrink_page(photo.pk, 1)
        changelist = reverse('admin:receipts_receipt_changelist')
        assert admin_client.get(changelist, {'shrink': 'shrunk'}).status_code == 200
        change = reverse('admin:receipts_receipt_change', args=[merged.pk])
        assert admin_client.get(change).status_code == 200
        accounts = reverse('admin:receipts_receiptsaccount_changelist')
        assert admin_client.get(accounts).status_code == 200


class TestNothingStaysPending:
    """A file marked `pending` always leaves it: the queued task drops it when there is nothing to
    do, and `receipts.retry_due` resumes a user whose tasks were lost."""

    def test_the_task_drops_pending_when_the_receipt_went_to_the_trash(self, web, photo):
        web.post(url('shrink', photo), {'page': 1, 'page_token': token(photo)})
        Receipt.objects.filter(pk=photo.pk).update(deleted_at=timezone.now())
        assert shrinking.shrink_page_task.call(str(photo.pk), photo.file_key) is None
        photo.refresh_from_db()
        assert photo.shrink == {}

    def test_the_task_drops_pending_when_it_raises(self, web, photo, monkeypatch):
        web.post(url('shrink', photo), {'page': 1, 'page_token': token(photo)})

        def boom(*args, **kwargs):
            raise RuntimeError('boom')

        monkeypatch.setattr(shrinking, 'shrink_page', boom)
        shrinking.shrink_page_task.call(str(photo.pk), photo.file_key)
        photo.refresh_from_db()
        assert photo.shrink == {}

    def test_receipts_being_read_are_not_marked(self, funded_user, photo):
        Receipt.objects.filter(pk=photo.pk).update(status=ReceiptStatus.WAITING_FOR_CREDITS)
        assert shrinking.count_unshrunk(funded_user) == 0
        assert shrinking.shrink_all(funded_user) == 0

    def test_trashed_files_are_not_counted_as_waiting(self, funded_user, photo, monkeypatch):
        monkeypatch.setattr(shrinking, 'enqueue_after_commit', lambda *args: None)
        shrinking.shrink_all(funded_user)
        assert shrinking.count_pending(funded_user) == 1
        Receipt.objects.filter(pk=photo.pk).update(deleted_at=timezone.now())
        assert shrinking.count_pending(funded_user) == 0

    def test_a_lost_task_is_resumed(self, funded_user, photo, monkeypatch):
        queued = []
        monkeypatch.setattr(
            shrinking, 'enqueue_after_commit', lambda task, *args: queued.append(args)
        )
        shrinking.shrink_all(funded_user)
        queued.clear()
        now = timezone.now()
        assert shrinking.resume_stale_pending(now) == 0  # just marked: its task may still run
        later = now + shrinking.STALE_PENDING + timedelta(minutes=1)
        assert shrinking.resume_stale_pending(later) == 1
        assert queued == [(str(funded_user.pk),)]

    def test_a_busy_receipt_is_not_resumed(self, funded_user, photo, monkeypatch):
        monkeypatch.setattr(shrinking, 'enqueue_after_commit', lambda *args: None)
        shrinking.shrink_all(funded_user)
        Receipt.objects.filter(pk=photo.pk).update(status=ReceiptStatus.PROCESSING)
        later = timezone.now() + shrinking.STALE_PENDING + timedelta(minutes=1)
        assert shrinking.resume_stale_pending(later) == 0

    def test_a_chain_making_progress_is_not_doubled(self, funded_user, make_receipt, monkeypatch):
        monkeypatch.setattr(shrinking, 'enqueue_after_commit', lambda *args: None)
        for _ in range(2):
            make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        shrinking.shrink_all(funded_user)
        shrinking.shrink_pending(funded_user.pk, batch=1)  # one done now, one left
        # The marking is older than STALE_PENDING by then, but the file just finished is not.
        later = timezone.now() + shrinking.STALE_PENDING - timedelta(minutes=1)
        Receipt.objects.filter(user=funded_user, shrink__state='pending').update(
            shrink={'state': 'pending', 'at': (later - timedelta(hours=1)).isoformat()}
        )
        assert shrinking.resume_stale_pending(later) == 0

    def test_the_job_runs_it(self, funded_user, photo, monkeypatch):
        from .. import jobs

        calls = []
        monkeypatch.setattr(shrinking, 'resume_stale_pending', lambda now: calls.append(now))
        jobs.retry_due()
        assert len(calls) == 1
