"""Shrinking image attachments through the JWT API (issue #403, PR 3): the optional `shrink` of
`POST /tasks/{number}/attachments`, the `shrink` report on every attachment, `POST
/attachments/{id}/shrink` and `.../shrink/undo`, `GET /attachments/{id}/url?original=true` and the
`shrink_new_images` / `original_retention_days` settings. Over Django's test client, the real
`/api/todo/...` URLs, against the fake storage and the real image engine."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.core.models import CoreSettings

from ..models import Attachment, TodoAccount
from ..services import add_comment, shrinking, trash_task
from ..services.storage import attachment_key
from .api_support import (  # noqa: F401 -- the fixtures are used by name
    auth,
    bearer,
    get,
    limit_rule,
    other_auth,
    patch,
    post,
)
from .factories import PNG_BYTES, make_attachment, make_task
from .fakes import b64_sha256
from .shrink_support import big_attachment, big_png

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

SHRINK_KEYS = {
    'state',
    'reason',
    'from_bytes',
    'to_bytes',
    'at',
    'original_kept_until',
    'original_size_bytes',
}


@pytest.fixture
def task(funded_user):
    return make_task(funded_user)


def shrunk(task, fake_storage, **fields) -> Attachment:
    attachment = big_attachment(task, fake_storage, **fields)
    Attachment.objects.filter(pk=attachment.pk).update(**shrinking.pending_fields())
    assert shrinking.shrink_attachment(attachment.pk, attachment.object_key) == 'shrunk'
    attachment.refresh_from_db()
    return attachment


def start(client, auth, task, *, data=PNG_BYTES, **extra):
    return post(
        client,
        f'/tasks/{task.number}/attachments',
        auth,
        {
            'filename': 'photo.png',
            'size': len(data),
            'content_type': 'image/png',
            'checksum_sha256': b64_sha256(data),
            **extra,
        },
    )


def set_retention(days: int) -> None:
    CoreSettings.load()
    CoreSettings.objects.filter(pk=1).update(original_retention_days=days)


def queries(call) -> int:
    with CaptureQueriesContext(connection) as captured:
        call()
    return len(captured)


class TestTheShrinkField:
    @pytest.mark.parametrize(
        ('account', 'sent', 'expected'),
        [
            (True, {}, True),
            (False, {}, False),
            (True, {'shrink': None}, True),
            (False, {'shrink': None}, False),
            (True, {'shrink': False}, False),
            (False, {'shrink': True}, True),
        ],
    )
    def test_it_follows_the_account_unless_the_upload_says(
        self, client, auth, task, funded_user, account, sent, expected
    ):
        TodoAccount.objects.filter(pk=funded_user.pk).update(shrink_new_images=account)

        response = start(client, auth, task, **sent)

        assert response.status_code == 201
        stored = Attachment.objects.get(pk=response.json()['attachment_id'])
        assert stored.shrink_requested is expected

    def test_a_value_that_is_not_a_boolean_is_a_422(self, client, auth, task):
        assert start(client, auth, task, shrink='maybe').status_code == 422
        assert start(client, auth, task, shrink=[1]).status_code == 422

    def test_an_unknown_key_is_still_a_422(self, client, auth, task):
        assert start(client, auth, task, shrinkk=True).status_code == 422

    @pytest.mark.auto_shrink
    def test_an_upload_is_shrunk_end_to_end(
        self, client, auth, task, funded_user, fake_storage, monkeypatch
    ):
        monkeypatch.setattr(
            'django.db.transaction.on_commit', lambda func, using=None, robust=False: func()
        )
        data = big_png()
        ticket = start(client, auth, task, data=data, filename='big.png').json()
        fake_storage.seed(attachment_key(funded_user.pk, ticket['attachment_id']), data)

        done = post(
            client, f'/tasks/{task.number}/attachments/{ticket["attachment_id"]}/complete', auth
        )

        assert done.status_code == 200
        assert done.json()['shrink']['state'] == 'pending'
        listed = get(client, f'/tasks/{task.number}', auth).json()['attachments']
        assert len(listed) == 1
        assert listed[0]['filename'] == 'big.webp'
        assert listed[0]['inline_type'] == 'image/webp'
        assert listed[0]['shrink']['state'] == 'shrunk'
        assert listed[0]['shrink']['from_bytes'] == len(data)
        assert listed[0]['size_bytes'] == listed[0]['shrink']['to_bytes'] < len(data)

    @pytest.mark.auto_shrink
    def test_shrink_false_leaves_the_image_as_uploaded(
        self, client, auth, task, funded_user, fake_storage, monkeypatch
    ):
        monkeypatch.setattr(
            'django.db.transaction.on_commit', lambda func, using=None, robust=False: func()
        )
        data = big_png()
        ticket = start(client, auth, task, data=data, filename='big.png', shrink=False).json()
        fake_storage.seed(attachment_key(funded_user.pk, ticket['attachment_id']), data)

        done = post(
            client, f'/tasks/{task.number}/attachments/{ticket["attachment_id"]}/complete', auth
        ).json()

        assert done['shrink'] is None
        assert done['filename'] == 'big.png' and done['size_bytes'] == len(data)


class TestTheReportOnAnAttachment:
    def test_a_file_never_tried_has_none(self, client, auth, task, fake_storage):
        make_attachment(task, fake_storage)

        body = get(client, f'/tasks/{task.number}', auth).json()

        assert body['attachments'][0]['shrink'] is None

    def test_a_shrunk_file_says_what_happened_and_what_is_kept(
        self, client, auth, task, fake_storage
    ):
        attachment = shrunk(task, fake_storage)

        shrink = get(client, f'/tasks/{task.number}', auth).json()['attachments'][0]['shrink']

        assert set(shrink) == SHRINK_KEYS
        assert shrink['state'] == 'shrunk' and shrink['reason'] is None
        assert shrink['from_bytes'] == attachment.kept_size_bytes
        assert shrink['to_bytes'] == attachment.size_bytes
        assert shrink['original_size_bytes'] == attachment.kept_size_bytes
        assert attachment.kept_until is not None
        assert shrink['original_kept_until'].startswith(str(attachment.kept_until.date()))
        assert shrink['at'] is not None

    def test_the_original_is_null_once_it_is_gone(self, client, auth, task, fake_storage):
        attachment = shrunk(task, fake_storage)
        assert shrinking.delete_kept(attachment.pk, force=True)

        shrink = get(client, f'/tasks/{task.number}', auth).json()['attachments'][0]['shrink']

        assert shrink['state'] == 'shrunk'
        assert shrink['original_kept_until'] is None and shrink['original_size_bytes'] is None

    @pytest.mark.parametrize(
        ('report', 'reason'),
        [
            ({'state': 'pending', 'at': '2026-12-01T10:00:00+00:00'}, None),
            ({'state': 'kept', 'from_bytes': 9, 'to_bytes': 9}, None),
            ({'state': 'failed', 'error': 'ClientError'}, None),
            ({'state': 'undone'}, None),
            ({'state': 'refused', 'reason': 'animated', 'from_bytes': 9}, 'animated'),
        ],
    )
    def test_every_state_and_only_a_refusal_has_a_reason(
        self, client, auth, task, fake_storage, report, reason
    ):
        make_attachment(task, fake_storage, shrink=report)

        shrink = get(client, f'/tasks/{task.number}', auth).json()['attachments'][0]['shrink']

        assert shrink['state'] == report['state'] and shrink['reason'] == reason
        assert shrink['original_kept_until'] is None

    def test_a_damaged_report_reads_as_never_tried(self, client, auth, task, fake_storage):
        make_attachment(task, fake_storage, shrink={'state': 'mystery'})
        make_attachment(task, fake_storage, shrink={'state': 'shrunk', 'at': 'not a date'})

        shrinks = [
            item['shrink']
            for item in get(client, f'/tasks/{task.number}', auth).json()['attachments']
        ]

        assert None in shrinks
        assert any(item and item['at'] is None for item in shrinks)

    def test_a_comment_file_has_it_too(self, client, auth, task, funded_user, fake_storage):
        draft = shrunk(task, fake_storage, for_comment=True)
        add_comment(task, funded_user, 'with a picture', [str(draft.pk)])

        comment = get(client, f'/tasks/{task.number}/comments', auth).json()[0]

        assert comment['attachments'][0]['shrink']['state'] == 'shrunk'

    def test_it_costs_no_query_per_file(self, client, auth, task, funded_user, fake_storage):
        def add_files(count):
            for _ in range(count):
                file = shrunk(task, fake_storage)
                draft = shrunk(task, fake_storage, for_comment=True)
                add_comment(task, funded_user, 'c', [str(draft.pk)])
                assert file.pk

        add_files(1)
        few_task = queries(lambda: get(client, f'/tasks/{task.number}', auth))
        few_comments = queries(lambda: get(client, f'/tasks/{task.number}/comments', auth))
        add_files(5)
        many_task = queries(lambda: get(client, f'/tasks/{task.number}', auth))
        many_comments = queries(lambda: get(client, f'/tasks/{task.number}/comments', auth))

        assert few_task == many_task and few_comments == many_comments

    def test_the_list_costs_no_query_per_file(self, client, auth, task, fake_storage):
        shrunk(task, fake_storage)
        few = queries(lambda: get(client, '/tasks', auth, view='all'))
        for _ in range(4):
            shrunk(task, fake_storage)
        many = queries(lambda: get(client, '/tasks', auth, view='all'))
        assert few == many


class TestShrinkByHand:
    def test_it_queues_the_shrink_and_answers_the_attachment(
        self, client, auth, task, fake_storage, django_capture_on_commit_callbacks
    ):
        attachment = big_attachment(task, fake_storage)

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            response = post(client, f'/attachments/{attachment.pk}/shrink', auth)

        assert response.status_code == 200
        body = response.json()
        assert body['id'] == str(attachment.pk) and body['task'] == task.number
        assert body['shrink']['state'] == 'pending'
        assert body['filename'] == 'photo.png'
        assert len(callbacks) == 1
        attachment.refresh_from_db()
        assert attachment.shrink['state'] == 'pending' and attachment.shrink_pending_at

    def test_the_queued_task_then_shrinks_it(
        self, client, auth, task, fake_storage, django_capture_on_commit_callbacks
    ):
        attachment = big_attachment(task, fake_storage)

        with django_capture_on_commit_callbacks(execute=True):
            post(client, f'/attachments/{attachment.pk}/shrink', auth)

        shrink = get(client, f'/tasks/{task.number}', auth).json()['attachments'][0]
        assert shrink['shrink']['state'] == 'shrunk' and shrink['filename'] == 'photo.webp'

    @pytest.mark.parametrize(
        ('fields', 'message'),
        [
            ({'shrink': {'state': 'kept'}}, 'already as small as it gets'),
            ({'shrink': {'state': 'pending'}}, 'already being shrunk'),
            ({'shrink': {'state': 'refused', 'reason': 'animated'}}, 'cannot be shrunk'),
            ({'shrink': {'state': 'shrunk'}}, 'already shrunk'),
            (
                {'filename': 'notes.txt', 'inline_type': '', 'declared_type': 'text/plain'},
                'Only a JPEG, PNG, WebP or HEIC image',
            ),
        ],
    )
    def test_refusals_are_a_400_with_the_services_message(
        self, client, auth, task, fake_storage, fields, message
    ):
        attachment = big_attachment(task, fake_storage, **fields)

        response = post(client, f'/attachments/{attachment.pk}/shrink', auth)

        assert response.status_code == 400
        assert message in response.json()['detail']

    def test_a_shrunk_file_cannot_be_shrunk_again(self, client, auth, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        response = post(client, f'/attachments/{attachment.pk}/shrink', auth)

        assert response.status_code == 400 and 'already shrunk' in response.json()['detail']

    def test_a_task_in_the_trash_is_a_400(self, client, auth, task, fake_storage):
        attachment = big_attachment(task, fake_storage)
        trash_task(task)

        response = post(client, f'/attachments/{attachment.pk}/shrink', auth)

        assert response.status_code == 400
        assert 'Restore the task' in response.json()['detail']

    def test_a_failed_or_undone_file_can_be_tried_again(self, client, auth, task, fake_storage):
        failed = big_attachment(task, fake_storage, shrink={'state': 'failed'})
        undone = big_attachment(task, fake_storage, shrink={'state': 'undone'})

        for attachment in (failed, undone):
            response = post(client, f'/attachments/{attachment.pk}/shrink', auth)
            assert response.status_code == 200
            assert response.json()['shrink']['state'] == 'pending'

    def test_another_users_file_and_a_pending_upload_are_a_404(
        self, client, auth, other_auth, task, fake_storage
    ):
        attachment = big_attachment(task, fake_storage)
        uploading = make_attachment(task, fake_storage, uploaded=False)

        assert post(client, f'/attachments/{attachment.pk}/shrink', other_auth).status_code == 404
        assert post(client, f'/attachments/{uploading.pk}/shrink', auth).status_code == 404
        attachment.refresh_from_db()
        assert attachment.shrink == {}

    def test_it_is_allowed_while_storage_is_paused(
        self, client, auth, task, funded_user, fake_storage
    ):
        from django.utils import timezone

        attachment = big_attachment(task, fake_storage)
        TodoAccount.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        assert post(client, f'/attachments/{attachment.pk}/shrink', auth).status_code == 200

    def test_a_refused_request_spends_no_budget(self, client, auth, task, fake_storage, settings):
        limit_rule(settings, 'TODO_SHRINK_USER', limit=1)
        refused = big_attachment(task, fake_storage, shrink={'state': 'kept'})
        first = big_attachment(task, fake_storage)
        second = big_attachment(task, fake_storage)

        for _ in range(3):
            assert post(client, f'/attachments/{refused.pk}/shrink', auth).status_code == 400
        assert post(client, f'/attachments/{first.pk}/shrink', auth).status_code == 200
        assert post(client, f'/attachments/{second.pk}/shrink', auth).status_code == 429
        second.refresh_from_db()
        assert second.shrink == {}


class TestUndo:
    def test_the_original_comes_back(
        self, client, auth, task, funded_user, fake_storage, django_capture_on_commit_callbacks
    ):
        attachment = shrunk(task, fake_storage)
        original_size = attachment.kept_size_bytes

        with django_capture_on_commit_callbacks(execute=True):
            response = post(client, f'/attachments/{attachment.pk}/shrink/undo', auth)

        assert response.status_code == 200
        body = response.json()
        assert body['filename'] == 'photo.png' and body['size_bytes'] == original_size
        assert body['inline_type'] == 'image/png'
        assert body['shrink']['state'] == 'undone'
        assert body['shrink']['original_kept_until'] is None
        assert body['shrink']['original_size_bytes'] is None

    def test_a_name_given_to_the_smaller_file_is_kept(self, client, auth, task, fake_storage):
        attachment = shrunk(task, fake_storage)
        Attachment.objects.filter(pk=attachment.pk).update(filename='Whiteboard.webp')

        body = post(client, f'/attachments/{attachment.pk}/shrink/undo', auth).json()

        assert body['filename'] == 'Whiteboard.png'

    def test_it_is_a_400_when_no_original_is_kept(self, client, auth, task, fake_storage):
        plain = make_attachment(task, fake_storage)
        gone = shrunk(task, fake_storage)
        shrinking.delete_kept(gone.pk, force=True)

        for attachment in (plain, gone):
            response = post(client, f'/attachments/{attachment.pk}/shrink/undo', auth)
            assert response.status_code == 400
            assert 'no longer kept' in response.json()['detail']

    def test_a_task_in_the_trash_is_a_400(self, client, auth, task, fake_storage):
        attachment = shrunk(task, fake_storage)
        trash_task(task)

        response = post(client, f'/attachments/{attachment.pk}/shrink/undo', auth)

        assert response.status_code == 400

    def test_another_users_file_is_a_404(self, client, other_auth, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        assert (
            post(client, f'/attachments/{attachment.pk}/shrink/undo', other_auth).status_code == 404
        )
        attachment.refresh_from_db()
        assert attachment.kept_file_key

    def test_it_is_never_rate_limited_and_works_while_paused(
        self, client, auth, task, funded_user, fake_storage, settings
    ):
        from django.utils import timezone

        for rule in ('TODO_SHRINK_USER', 'TODO_EDIT_USER', 'TODO_DOWNLOAD_USER'):
            limit_rule(settings, rule, limit=1)
        files = [shrunk(task, fake_storage) for _ in range(3)]
        TodoAccount.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        for attachment in files:
            assert (
                post(client, f'/attachments/{attachment.pk}/shrink/undo', auth).status_code == 200
            )


class TestDownloadOriginal:
    def test_the_url_is_the_kept_original_as_an_attachment(self, client, auth, task, fake_storage):
        attachment = shrunk(task, fake_storage)
        kept_key = attachment.kept_file_key

        response = get(client, f'/attachments/{attachment.pk}/url', auth, original='true')

        assert response.status_code == 200
        body = response.json()
        assert body['disposition'] == 'attachment' and body['filename'] == 'photo.png'
        assert body['url'] and body['expires_in'] > 0
        assert fake_storage.get_urls[-1]['key'] == kept_key
        assert fake_storage.get_urls[-1]['disposition'] == 'attachment'

    def test_the_name_is_the_one_an_undo_would_give(self, client, auth, task, fake_storage):
        attachment = shrunk(task, fake_storage)
        Attachment.objects.filter(pk=attachment.pk).update(filename='Whiteboard.webp')

        body = get(client, f'/attachments/{attachment.pk}/url', auth, original='true').json()

        assert body['filename'] == 'Whiteboard.png'

    def test_without_it_the_url_is_the_shrunk_file(self, client, auth, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        body = get(client, f'/attachments/{attachment.pk}/url', auth).json()

        assert body['filename'] == 'photo.webp'
        assert fake_storage.get_urls[-1]['key'] == attachment.object_key

    def test_inline_with_the_original_is_a_400(self, client, auth, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        response = get(
            client, f'/attachments/{attachment.pk}/url', auth, original='true', disposition='inline'
        )

        assert response.status_code == 400

    def test_the_inline_refusal_spends_no_budget(self, client, auth, task, fake_storage, settings):
        attachment = shrunk(task, fake_storage)
        limit_rule(settings, 'TODO_DOWNLOAD_USER', limit=1)

        for _ in range(3):
            response = get(
                client,
                f'/attachments/{attachment.pk}/url',
                auth,
                original='true',
                disposition='inline',
            )
            assert response.status_code == 400
        assert get(client, f'/attachments/{attachment.pk}/url', auth).status_code == 200

    def test_it_is_a_400_once_the_original_is_gone_or_never_kept(
        self, client, auth, task, fake_storage
    ):
        plain = make_attachment(task, fake_storage)
        gone = shrunk(task, fake_storage)
        shrinking.delete_kept(gone.pk, force=True)

        for attachment in (plain, gone):
            response = get(client, f'/attachments/{attachment.pk}/url', auth, original='true')
            assert response.status_code == 400
            assert 'no longer kept' in response.json()['detail']

    def test_it_is_a_402_while_storage_is_paused(
        self, client, auth, task, funded_user, fake_storage
    ):
        from django.utils import timezone

        attachment = shrunk(task, fake_storage)
        TodoAccount.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        response = get(client, f'/attachments/{attachment.pk}/url', auth, original='true')

        assert response.status_code == 402

    def test_another_users_file_is_a_404(self, client, other_auth, task, fake_storage):
        attachment = shrunk(task, fake_storage)

        response = get(client, f'/attachments/{attachment.pk}/url', other_auth, original='true')

        assert response.status_code == 404

    def test_it_shares_the_download_budget(self, client, auth, task, fake_storage, settings):
        limit_rule(settings, 'TODO_DOWNLOAD_USER', limit=1)
        attachment = shrunk(task, fake_storage)

        first = get(client, f'/attachments/{attachment.pk}/url', auth, original='true')
        second = get(client, f'/attachments/{attachment.pk}/url', auth, original='true')

        assert (first.status_code, second.status_code) == (200, 429)


class TestSettings:
    def test_get_shows_the_account_choice_and_the_sites_days(self, client, auth, funded_user):
        body = get(client, '/settings', auth).json()
        assert body['shrink_new_images'] is True and body['original_retention_days'] == 30

        TodoAccount.objects.filter(pk=funded_user.pk).update(shrink_new_images=False)
        set_retention(7)
        body = get(client, '/settings', auth).json()
        assert body['shrink_new_images'] is False and body['original_retention_days'] == 7

    def test_patch_changes_it_and_the_next_upload_follows(self, client, auth, task, funded_user):
        response = patch(client, '/settings', auth, {'shrink_new_images': False})

        assert response.status_code == 200 and response.json()['shrink_new_images'] is False
        assert TodoAccount.objects.get(pk=funded_user.pk).shrink_new_images is False
        ticket = start(client, auth, task).json()
        assert Attachment.objects.get(pk=ticket['attachment_id']).shrink_requested is False

        assert patch(client, '/settings', auth, {'shrink_new_images': True}).status_code == 200
        ticket = start(client, auth, task).json()
        assert Attachment.objects.get(pk=ticket['attachment_id']).shrink_requested is True

    def test_it_is_saved_with_the_other_fields_or_not_at_all(self, client, auth, funded_user):
        response = patch(
            client,
            '/settings',
            auth,
            {'shrink_new_images': False, 'default_reminder_channel': 'sms'},
        )

        assert response.status_code == 400
        assert get(client, '/settings', auth).json()['shrink_new_images'] is True

        ok = patch(
            client, '/settings', auth, {'shrink_new_images': False, 'snooze_minutes': 60}
        ).json()
        assert ok['shrink_new_images'] is False and ok['snooze_minutes'] == 60

    def test_null_is_a_400_that_spends_nothing(self, client, auth, settings):
        limit_rule(settings, 'TODO_EDIT_USER')

        for _ in range(3):
            response = patch(client, '/settings', auth, {'shrink_new_images': None})
            assert response.status_code == 400
            assert 'shrink_new_images' in response.json()['detail']
        assert get(client, '/settings', auth).json()['shrink_new_images'] is True
        assert patch(client, '/settings', auth, {'shrink_new_images': False}).status_code == 200

    def test_the_value_it_already_has_spends_nothing(self, client, auth, settings):
        limit_rule(settings, 'TODO_EDIT_USER')

        for _ in range(3):
            assert patch(client, '/settings', auth, {'shrink_new_images': True}).status_code == 200
        assert patch(client, '/settings', auth, {'shrink_new_images': False}).status_code == 200
        assert patch(client, '/settings', auth, {'shrink_new_images': True}).status_code == 429

    def test_the_days_are_read_only(self, client, auth):
        response = patch(client, '/settings', auth, {'original_retention_days': 5})

        assert response.status_code == 422
        assert CoreSettings.load().original_retention_days == 30

    def test_a_non_boolean_is_a_422(self, client, auth):
        assert patch(client, '/settings', auth, {'shrink_new_images': 'maybe'}).status_code == 422
