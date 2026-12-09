"""The web side of shrinking image attachments (issue #403): the "Shrink images" boxes and what
the upload sends, the lines on a file's row (task files and comment files), the Shrink, Undo,
Download original and polling-row endpoints, the settings section, the Costs line and the
admin."""

import base64
import hashlib
import json
from datetime import timedelta

import pytest
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.billing.models import BillingSettings
from apps.core.models import CoreSettings

from ..models import Attachment, TodoAccount
from ..services import add_comment, get_account, shrinking
from .factories import PNG_BYTES, make_attachment, make_task, make_user
from .shrink_support import big_attachment, small_png

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.unit,
    pytest.mark.usefixtures('ratelimit_clock'),
]

HTMX = {'HTTP_HX_REQUEST': 'true'}


@pytest.fixture
def task(funded_user):
    return make_task(funded_user)


@pytest.fixture(autouse=True)
def commit_at_once(monkeypatch):
    monkeypatch.setattr(
        'django.db.transaction.on_commit', lambda func, using=None, robust=False: func()
    )


def task_page(web, task) -> str:
    return web.get(reverse('todo:task', args=[task.number])).content.decode()


def shrunk(task, fake_storage, **fields) -> Attachment:
    attachment = big_attachment(task, fake_storage, **fields)
    Attachment.objects.filter(pk=attachment.pk).update(**shrinking.pending_fields())
    assert shrinking.shrink_attachment(attachment.pk, attachment.object_key) == 'shrunk'
    attachment.refresh_from_db()
    return attachment


def url(name: str, attachment: Attachment) -> str:
    return reverse(f'todo:{name}', args=[attachment.pk])


def start_body(data: bytes = PNG_BYTES, **overrides):
    body = {
        'name': 'photo.png',
        'size': len(data),
        'content_type': 'image/png',
        'checksum_sha256': base64.b64encode(hashlib.sha256(data).digest()).decode(),
    }
    body.update(overrides)
    return body


def start(web, task, **overrides):
    return web.post(
        reverse('todo:attachment-start', args=[task.number]),
        data=json.dumps(start_body(**overrides)),
        content_type='application/json',
    )


class TestTheBoxes:
    def test_the_drop_zone_has_the_box_ticked_from_the_account_setting(self, web, task):
        html = task_page(web, task)

        assert 'id="attachment-shrink"' in html
        box = html.split('id="attachment-shrink"')[1].split('>')[0]
        assert 'checked' in box

    def test_it_is_unticked_when_the_account_setting_is_off(self, web, task, funded_user):
        TodoAccount.objects.filter(pk=funded_user.pk).update(shrink_new_images=False)

        html = task_page(web, task)

        box = html.split('id="attachment-shrink"')[1].split('>')[0]
        assert 'checked' not in box

    def test_the_comment_form_has_the_box_too(self, web, task, funded_user):
        html = task_page(web, task)
        assert html.count('data-files-shrink') >= 1
        assert 'data-files-shrink checked' in html.replace('\n', ' ').replace('  ', ' ')

        TodoAccount.objects.filter(pk=funded_user.pk).update(shrink_new_images=False)
        assert 'data-files-shrink checked' not in task_page(web, task)

    def test_start_stores_the_choice_the_upload_sent(self, web, task):
        assert start(web, task, shrink=True).status_code == 201
        assert start(web, task, shrink=False).status_code == 201

        choices = list(
            Attachment.objects.order_by('created_at').values_list('shrink_requested', flat=True)
        )
        assert choices == [True, False]

    def test_without_a_choice_start_follows_the_account(self, web, task, funded_user):
        assert start(web, task).status_code == 201
        TodoAccount.objects.filter(pk=funded_user.pk).update(shrink_new_images=False)
        assert start(web, task, shrink='yes').status_code == 201  # not a boolean: ignored

        choices = list(
            Attachment.objects.order_by('created_at').values_list('shrink_requested', flat=True)
        )
        assert choices == [True, False]

    def test_the_uploader_script_sends_the_boxs_state(self):
        from pathlib import Path

        import apps.todo as todo

        static = Path(todo.__file__).parent / 'static' / 'todo' / 'js'
        uploader = (static / 'uploader.js').read_text()
        assert 'getShrink' in uploader and 'body.shrink' in uploader
        assert 'attachment-shrink' in (static / 'attachments.js').read_text()
        assert 'data-files-shrink' in (static / 'comment_files.js').read_text()


class TestTheRow:
    def list_html(self, web, task) -> str:
        return web.get(reverse('todo:attachment-list', args=[task.number]), **HTMX).content.decode()

    def test_a_shrunk_image_says_so_and_offers_the_original_and_undo(self, web, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        html = self.list_html(web, task)

        assert 'Shrunk from' in html
        assert 'The original is kept until' in html
        assert f'{url("attachment-download", attachment)}?original=1' in html
        assert url('attachment-shrink-undo', attachment) in html
        assert 'photo.webp' in html
        # No Shrink button for a file that is shrunk already.
        assert f'action="{url("attachment-shrink", attachment)}"' not in html
        assert f'?v={attachment.cache_version}' in html  # the thumbnail's address changed

    def test_with_the_original_gone_only_the_sizes_remain(self, web, task, fake_storage):
        attachment = shrunk(task, fake_storage)
        shrinking.delete_kept(attachment.pk, force=True)

        html = self.list_html(web, task)

        assert 'Shrunk from' in html
        assert '?original=1' not in html
        assert url('attachment-shrink-undo', attachment) not in html

    def test_while_storage_is_paused_there_is_no_download_original(
        self, web, task, fake_storage, funded_user
    ):
        attachment = shrunk(task, fake_storage)
        TodoAccount.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        html = self.list_html(web, task)

        assert '?original=1' not in html
        assert url('attachment-shrink-undo', attachment) in html  # undo only lowers storage

    def test_an_image_never_tried_has_a_shrink_button(self, web, task, fake_storage):
        attachment = make_attachment(task, fake_storage, data=small_png())

        html = self.list_html(web, task)

        assert url('attachment-shrink', attachment) in html
        assert 'Free. A smaller WebP picture' in html

    def test_a_pdf_has_none(self, web, task, fake_storage):
        pdf = make_attachment(
            task, fake_storage, data=b'%PDF-1.7', inline_type='application/pdf', filename='a.pdf'
        )

        assert f'action="{url("attachment-shrink", pdf)}"' not in self.list_html(web, task)

    @pytest.mark.parametrize(
        ('state', 'text', 'button'),
        [
            ({'state': 'kept'}, 'Already as small as it gets', False),
            ({'state': 'refused', 'reason': 'animated'}, 'Not shrunk: it is animated', False),
            ({'state': 'failed'}, "Couldn't shrink this image", True),
            ({'state': 'undone'}, None, True),
        ],
    )
    def test_the_other_states(self, state, text, button, web, task, fake_storage):
        attachment = make_attachment(task, fake_storage, data=small_png(), shrink=state)

        html = self.list_html(web, task)

        if text:
            assert text in html
        assert (f'action="{url("attachment-shrink", attachment)}"' in html) is button

    def test_a_pending_row_asks_again_every_three_seconds(self, web, task, fake_storage):
        attachment = make_attachment(
            task, fake_storage, data=small_png(), shrink=shrinking.pending_state()
        )

        html = self.list_html(web, task)

        assert 'Shrinking this image...' in html
        poll = f'{url("attachment-row", attachment)}?polls=1'
        assert f'hx-get="{poll}"' in html and 'hx-trigger="load delay:3s"' in html
        assert 'hx-swap="outerHTML"' in html

    def test_the_polling_is_capped(self, web, task, fake_storage):
        attachment = make_attachment(
            task, fake_storage, data=small_png(), shrink=shrinking.pending_state()
        )

        response = web.get(
            f'{url("attachment-row", attachment)}?polls={shrinking.MAX_POLLS}', **HTMX
        )

        html = response.content.decode()
        assert 'hx-get' not in html
        assert 'Reload the page in a moment' in html

    def test_a_comment_files_row_has_plain_forms_that_come_back_to_the_comment(
        self, web, task, fake_storage, funded_user
    ):
        draft = shrunk(task, fake_storage, for_comment=True)
        small = make_attachment(
            task, fake_storage, data=small_png(), for_comment=True, filename='s.png'
        )
        add_comment(task, funded_user, 'pictures', [str(draft.pk), str(small.pk)])

        html = task_page(web, task)

        assert 'Shrunk from' in html
        assert f'action="{url("attachment-shrink-undo", draft)}"' in html
        assert f'action="{url("attachment-shrink", small)}"' in html
        # Not the htmx forms of the task's own list.
        assert f'hx-post="{url("attachment-shrink", small)}"' not in html
        assert 'name="ctx" value="comment"' in html


class TestShrinkEndpoint:
    def post(self, web, attachment, ctx='list', **extra):
        return web.post(url('attachment-shrink', attachment), {'ctx': ctx}, **extra)

    def test_it_shrinks_and_answers_the_list(self, web, task, fake_storage):
        attachment = big_attachment(task, fake_storage)

        response = self.post(web, attachment, **HTMX)

        assert response.status_code == 200
        attachment.refresh_from_db()
        assert attachment.shrink['state'] == 'shrunk'
        assert 'photo.webp' in response.content.decode()
        assert 'id="attachment-msg"' in response.content.decode()  # cleared out of band

    def test_without_htmx_it_flashes_and_goes_back_to_the_task(self, web, task, fake_storage):
        attachment = big_attachment(task, fake_storage)

        response = self.post(web, attachment, ctx='comment')

        assert response.status_code == 302
        assert response['Location'] == reverse('todo:task', args=[task.number])
        assert 'Shrinking the file' in [str(m) for m in get_messages(response.wsgi_request)][0]

    def test_a_comment_files_goes_back_to_its_comment(self, web, task, fake_storage, funded_user):
        draft = big_attachment(task, fake_storage, for_comment=True)
        comment = add_comment(task, funded_user, 'pic', [str(draft.pk)])

        response = self.post(web, draft, ctx='comment')

        assert response['Location'].endswith(f'#comment-{comment.pk}')

    @pytest.mark.parametrize(
        ('state', 'message'),
        [
            ({'state': 'shrunk'}, 'already shrunk'),
            ({'state': 'pending'}, 'already being shrunk'),
            ({'state': 'kept'}, 'as small as it gets'),
            ({'state': 'refused'}, 'cannot be shrunk'),
        ],
    )
    def test_a_refusal_is_a_422_into_the_message_slot(
        self, state, message, web, task, fake_storage
    ):
        attachment = make_attachment(task, fake_storage, data=small_png(), shrink=state)

        response = self.post(web, attachment, **HTMX)

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#attachment-msg'
        assert message in response.content.decode()

    def test_a_refused_request_spends_none_of_the_budget(self, web, task, fake_storage, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'TODO_SHRINK_USER': (1, 3600)}
        kept = make_attachment(
            task, fake_storage, data=small_png(), shrink={'state': 'kept'}, filename='k.png'
        )
        fresh = big_attachment(task, fake_storage, filename='f.png')
        other = big_attachment(task, fake_storage, filename='g.png')

        assert self.post(web, kept, **HTMX).status_code == 422
        assert self.post(web, kept, **HTMX).status_code == 422
        assert self.post(web, fresh, **HTMX).status_code == 200
        response = self.post(web, other, **HTMX)

        assert response.status_code == 429
        other.refresh_from_db()
        assert other.shrink == {}

    def test_another_users_file_and_a_pending_upload_are_a_404(
        self, web, task, fake_storage, other_user
    ):
        theirs = big_attachment(make_task(other_user), fake_storage)
        pending = make_attachment(task, fake_storage, data=PNG_BYTES, uploaded=False)

        for attachment in (theirs, pending):
            assert self.post(web, attachment, **HTMX).status_code == 404
            assert web.post(url('attachment-shrink-undo', attachment)).status_code == 404

    def test_it_needs_login_and_post(self, web, task, fake_storage):
        attachment = big_attachment(task, fake_storage)

        assert web.get(url('attachment-shrink', attachment)).status_code == 405
        assert Client().post(url('attachment-shrink', attachment)).status_code == 302

    def test_a_trashed_task_is_refused(self, web, task, fake_storage):
        from ..services import trash_task

        attachment = big_attachment(task, fake_storage)
        trash_task(task)

        response = self.post(web, attachment, **HTMX)

        assert response.status_code == 422
        assert 'Restore the task' in response.content.decode()


class TestUndoEndpoint:
    def test_it_puts_the_original_back(self, web, task, fake_storage):
        attachment = shrunk(task, fake_storage, filename='board.png')

        response = web.post(url('attachment-shrink-undo', attachment), {'ctx': 'list'}, **HTMX)

        assert response.status_code == 200
        attachment.refresh_from_db()
        assert attachment.shrink['state'] == 'undone' and attachment.filename == 'board.png'
        assert 'board.png' in response.content.decode()

    def test_without_htmx_it_flashes(self, web, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        response = web.post(url('attachment-shrink-undo', attachment), {'ctx': 'comment'})

        assert response.status_code == 302
        assert 'The original file is back' in str(list(get_messages(response.wsgi_request))[0])

    def test_with_no_original_it_is_a_422(self, web, task, fake_storage):
        attachment = make_attachment(task, fake_storage, data=small_png())

        response = web.post(url('attachment-shrink-undo', attachment), {'ctx': 'list'}, **HTMX)

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#attachment-msg'
        assert 'no longer kept' in response.content.decode()

    def test_it_is_not_rate_limited(self, web, task, fake_storage, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'TODO_SHRINK_USER': (1, 3600)}
        attachment = shrunk(task, fake_storage)

        for _ in range(3):
            response = web.post(url('attachment-shrink-undo', attachment), HTTP_HX_REQUEST='true')
            assert response.status_code in (200, 422)


class TestDownloadOriginal:
    def test_it_redirects_to_the_kept_object(self, web, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        response = web.get(url('attachment-download', attachment), {'original': '1'})

        assert response.status_code == 302
        assert response['Cache-Control'] == 'no-store, private'
        link = fake_storage.get_urls[-1]
        assert link['key'] == attachment.kept_file_key and link['disposition'] == 'attachment'

    def test_the_shrunk_file_is_still_the_plain_download(self, web, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        web.get(url('attachment-download', attachment))

        assert fake_storage.get_urls[-1]['key'] == attachment.file_key

    def test_with_no_original_it_goes_back_to_the_task_with_a_message(
        self, web, task, fake_storage
    ):
        attachment = make_attachment(task, fake_storage, data=small_png())

        response = web.get(url('attachment-download', attachment), {'original': '1'})

        assert response.status_code == 302
        assert response['Location'] == reverse('todo:task', args=[task.number])
        assert 'no longer kept' in str(list(get_messages(response.wsgi_request))[0])

    def test_while_paused_it_is_refused_like_any_download(
        self, web, task, fake_storage, funded_user
    ):
        attachment = shrunk(task, fake_storage)
        TodoAccount.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        response = web.get(url('attachment-download', attachment), {'original': '1'})

        assert response.status_code == 302
        assert response['Location'] == reverse('todo:task', args=[task.number])

    def test_another_users_original_is_a_404(self, web, fake_storage, other_user):
        theirs = shrunk(make_task(other_user), fake_storage)

        assert web.get(url('attachment-download', theirs), {'original': '1'}).status_code == 404


class TestRowEndpoint:
    def test_it_answers_the_row_for_htmx_only(self, web, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        response = web.get(url('attachment-row', attachment), **HTMX)

        assert response.status_code == 200
        html = response.content.decode()
        assert html.lstrip().startswith('<li') and 'photo.webp' in html
        assert 'HX-Trigger' not in response  # a poll is not a change of the task
        plain = web.get(url('attachment-row', attachment))
        assert plain.status_code == 302
        assert plain['Location'] == reverse('todo:task', args=[task.number])

    def test_a_comment_file_is_answered_with_its_own_row(
        self, web, task, fake_storage, funded_user
    ):
        draft = shrunk(task, fake_storage, for_comment=True)
        add_comment(task, funded_user, 'pic', [str(draft.pk)])

        html = web.get(url('attachment-row', draft), **HTMX).content.decode()

        assert 'name="ctx" value="comment"' in html

    def test_another_users_row_is_a_404(self, web, fake_storage, other_user):
        theirs = big_attachment(make_task(other_user), fake_storage)

        assert web.get(url('attachment-row', theirs), **HTMX).status_code == 404

    def test_a_garbled_poll_count_is_zero(self, web, task, fake_storage):
        attachment = make_attachment(
            task, fake_storage, data=small_png(), shrink=shrinking.pending_state()
        )

        html = web.get(f'{url("attachment-row", attachment)}?polls=abc', **HTMX).content.decode()

        assert '?polls=1' in html


class TestSettings:
    def test_the_section_shows_the_choice_and_the_days_originals_are_kept(self, web):
        html = web.get(reverse('todo:settings')).content.decode()

        assert 'Shrink new images (free)' in html
        assert 'id="id_shrink_new_images" value="1"\n                   checked' in html or (
            'checked' in html.split('id="id_shrink_new_images"')[1].split('>')[0]
        )
        assert 'kept for 30 days' in html

    def test_with_no_days_it_says_there_is_no_undo(self, web):
        CoreSettings.load()
        CoreSettings.objects.filter(pk=1).update(original_retention_days=0)

        html = web.get(reverse('todo:settings')).content.decode()

        assert 'there is no undo' in html and 'not kept' in html

    def test_unticking_saves_it(self, web, funded_user):
        response = web.post(reverse('todo:settings-shrink'), {'shrink_posted': '1'}, **HTMX)

        assert response.status_code == 200
        assert get_account(funded_user).shrink_new_images is False
        assert 'Saved' in response.content.decode()

        web.post(
            reverse('todo:settings-shrink'),
            {'shrink_posted': '1', 'shrink_new_images': '1'},
            **HTMX,
        )
        assert get_account(funded_user).shrink_new_images is True

    def test_a_post_without_the_marker_is_refused(self, web, funded_user):
        response = web.post(reverse('todo:settings-shrink'), {'shrink_new_images': '1'}, **HTMX)

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#shrink-settings-msg'
        assert get_account(funded_user).shrink_new_images is True

    def test_without_htmx_it_redirects(self, web):
        response = web.post(reverse('todo:settings-shrink'), {'shrink_posted': '1'})

        assert response.status_code == 302
        assert response['Location'] == reverse('todo:settings')

    def test_it_is_rate_limited_after_validation(self, web, settings, funded_user):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'TODO_EDIT_USER': (1, 60)}

        assert web.post(reverse('todo:settings-shrink'), {'nope': '1'}, **HTMX).status_code == 422
        assert (
            web.post(reverse('todo:settings-shrink'), {'shrink_posted': '1'}, **HTMX).status_code
            == 200
        )
        assert (
            web.post(reverse('todo:settings-shrink'), {'shrink_posted': '1'}, **HTMX).status_code
            == 429
        )

    def test_it_needs_login(self):
        assert (
            Client().post(reverse('todo:settings-shrink'), {'shrink_posted': '1'}).status_code
            == 302
        )


class TestCostsAndAdmin:
    def test_the_costs_page_lists_it_as_free(self, web, funded_user):
        BillingSettings.load()

        html = web.get(reverse('billing:costs')).content.decode()

        assert 'Shrink images to save storage' in html

    @pytest.fixture
    def admin_client(self):
        client = Client()
        client.force_login(make_user(is_staff=True, is_superuser=True, email='root@example.com'))
        return client

    def test_the_admin_shows_the_state_and_never_the_keys(self, admin_client, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        listing = admin_client.get(reverse('admin:todo_attachment_changelist')).content.decode()
        assert 'Shrunk' in listing
        detail = admin_client.get(
            reverse('admin:todo_attachment_change', args=[attachment.pk])
        ).content.decode()
        assert attachment.file_key not in detail and attachment.kept_file_key not in detail
        assert 'kept_until' in detail or 'Kept until' in detail

    def test_the_filter_by_shrink_state(self, admin_client, task, fake_storage):
        shrunk(task, fake_storage, filename='done.png')
        make_attachment(task, fake_storage, data=small_png(), filename='never.png')

        def names(value):
            response = admin_client.get(
                reverse('admin:todo_attachment_changelist'), {'shrink': value}
            )
            return response.content.decode()

        assert 'done.webp' in names('shrunk') and 'never.png' not in names('shrunk')
        assert 'never.png' in names('none') and 'done.webp' not in names('none')

    def test_the_accounts_list_has_the_setting(self, admin_client, funded_user):
        get_account(funded_user)

        response = admin_client.get(reverse('admin:todo_todoaccount_changelist'))

        assert response.status_code == 200 and 'shrink' in response.content.decode().lower()


class TestPurgeJobIsRegistered:
    def test_the_two_jobs_have_a_description(self):
        from apps.core.scheduler import get_jobs

        jobs = {job.name: job for job in get_jobs()}
        assert jobs['todo.purge_kept_originals'].interval == timedelta(hours=24)
        assert jobs['todo.resume_shrinks'].interval == timedelta(minutes=5)
        assert jobs['todo.purge_kept_originals'].description
        assert jobs['todo.resume_shrinks'].description
