"""The image endpoints of the Notes API (issue #407)."""

import uuid

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from ..models import Note, NoteImage
from ..services import create_note, storage, trash
from .api_support import (  # noqa: F401 -- `auth` and `other_auth` are fixtures
    auth,
    delete,
    get,
    limit_rule,
    other_auth,
    patch,
    post,
)
from .factories import make_link, make_note
from .images_support import (
    account_of,
    add_image,
    b64_sha256,
    big_png,
    reference,
    small_png,
    start,
    stored_bytes,
)

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

IMAGE_KEYS = {
    'id',
    'note',
    'filename',
    'size_bytes',
    'content_type',
    'width',
    'height',
    'reference',
    'used',
    'created_at',
    'shrink',
}


@pytest.fixture
def note(funded_user):
    return create_note(funded_user, title='Plan')


def base(note):
    return f'/notes/{note.pk}/images'


def body(data=None, **changes):
    data = data or small_png()
    return {'filename': 'a.png', 'size': len(data), 'checksum_sha256': b64_sha256(data), **changes}


def freeze(user):
    account = account_of(user)
    account.frozen_at = timezone.now()
    account.save(update_fields=['frozen_at'])


class TestUpload:
    def test_start_put_complete(self, client, auth, note, fake_storage):
        data = small_png()

        started = post(client, base(note), auth, body(data, shrink=False))

        assert started.status_code == 201, started.content
        ticket = started.json()
        assert set(ticket) == {'image_id', 'url', 'headers', 'expires_in'}
        fake_storage.seed(storage.image_key(note.user_id, ticket['image_id']), data)
        done = post(client, f'{base(note)}/{ticket["image_id"]}/complete', auth)
        assert done.status_code == 200, done.content
        image = done.json()
        assert set(image) == IMAGE_KEYS
        assert image['reference'] == f'![a](image:{ticket["image_id"]})'
        assert image['used'] is False and image['shrink'] is None
        assert (image['width'], image['height']) == (60, 40)

    @pytest.mark.parametrize(
        'changes, status',
        [({'size': 0}, 400), ({'checksum_sha256': 'x'}, 400), ({'nonsense': 1}, 422)],
    )
    def test_refusals_spend_nothing(
        self, client, auth, note, settings, ratelimit_clock, changes, status
    ):
        limit_rule(settings, 'NOTES_UPLOAD_USER')

        assert post(client, base(note), auth, body(**changes)).status_code == status

        assert post(client, base(note), auth, body()).status_code == 201
        assert post(client, base(note), auth, body()).status_code == 429

    def test_states(self, client, auth, note, funded_user):
        trashed = create_note(funded_user, title='t')
        trash(trashed)
        locked = create_note(funded_user, title='l')
        Note.objects.filter(pk=locked.pk).update(locked_at=timezone.now())
        taken = create_note(funded_user, title='d')
        Note.objects.filter(pk=taken.pk).update(taken_down_at=timezone.now())

        assert post(client, base(trashed), auth, body()).status_code == 400
        assert post(client, base(locked), auth, body()).status_code == 402
        assert post(client, base(taken), auth, body()).status_code == 409
        freeze(funded_user)
        response = post(client, base(note), auth, body())
        assert response.status_code == 402
        assert 'Image storage is paused' in response.json()['detail']

    def test_without_storage(self, client, auth, note, unconfigured):
        response = post(client, base(note), auth, body())

        assert response.status_code == 503
        assert response.json()['detail'] == "Images aren't available on this site yet."

    def test_another_users_note(self, client, auth, other_user):
        theirs = make_note(other_user)

        assert post(client, base(theirs), auth, body()).status_code == 404
        assert get(client, base(theirs), auth).status_code == 404

    def test_a_rejected_file(self, client, auth, note):
        ticket = start(note, b'not an image')

        response = post(client, f'{base(note)}/{ticket.image.pk}/complete', auth)

        assert response.status_code == 400
        assert response.json()['detail'].startswith('Only JPEG')

    def test_storage_paused_while_uploading(self, client, auth, note, funded_user, fake_storage):
        ticket = start(note, small_png())
        freeze(funded_user)

        response = post(client, f'{base(note)}/{ticket.image.pk}/complete', auth)

        assert response.status_code == 402, response.content
        assert not NoteImage.objects.exists() and fake_storage.objects == {}

    def test_completing_what_is_gone(self, client, auth, note, fake_storage):
        image_id = uuid.uuid4()
        fake_storage.seed(storage.image_key(note.user_id, image_id), b'x')

        response = post(client, f'{base(note)}/{image_id}/complete', auth)

        assert response.status_code == 404 and fake_storage.objects == {}


class TestList:
    def test_images_say_whether_they_are_used(self, client, auth, note):
        used = add_image(note, filename='used.png')
        add_image(note, filename='spare.png')
        start(note, small_png())  # still uploading: not listed
        Note.objects.filter(pk=note.pk).update(content=reference(used))

        data = get(client, base(note), auth).json()

        assert data['count'] == 2
        assert [(item['filename'], item['used']) for item in data['results']] == [
            ('used.png', True),
            ('spare.png', False),
        ]

    def test_a_note_counts_its_images(self, client, auth, note):
        add_image(note)
        add_image(note)

        assert get(client, f'/notes/{note.pk}', auth).json()['image_count'] == 2
        listed = get(client, '/notes', auth).json()['results'][0]
        assert listed['image_count'] == 2

    def test_the_html_has_presigned_images(self, client, auth, note):
        image = add_image(note)
        Note.objects.filter(pk=note.pk).update(content=reference(image))

        html = get(client, f'/notes/{note.pk}', auth).json()['content_html']

        assert f'<img src="https://fake-s3.test/{image.object_key}?get&amp;disposition=inline"' in (
            html
        )

    def test_the_html_has_the_description_while_paused(self, client, auth, note, funded_user):
        image = add_image(note)
        Note.objects.filter(pk=note.pk).update(content=reference(image))
        freeze(funded_user)

        html = get(client, f'/notes/{note.pk}', auth).json()['content_html']

        assert '<img' not in html and 'photo.png' in html

    def test_the_list_costs_the_same_with_images(self, client, auth, funded_user):
        def count():
            with CaptureQueriesContext(connection) as queries:
                assert get(client, '/notes', auth).status_code == 200
            return len(queries)

        create_note(funded_user, title='one')
        before = count()
        for index in range(5):
            add_image(create_note(funded_user, title=f'n{index}'))

        assert count() == before


class TestUrl:
    def test_download_and_original(self, client, auth, note, django_capture_on_commit_callbacks):
        from ..services import shrinking

        image = add_image(note, big_png(), filename='Board.png')
        url = f'{base(note)}/{image.pk}/url'
        assert get(client, url, auth).json()['filename'] == 'Board.png'
        assert get(client, url, auth, original='true').status_code == 400
        with django_capture_on_commit_callbacks(execute=True):
            shrinking.request_shrink(image)

        data = get(client, url, auth, original='true').json()

        assert data['filename'] == 'Board.png' and 'disposition=attachment' in data['url']
        assert get(client, url, auth).json()['filename'] == 'Board.webp'

    def test_paused(self, client, auth, note, funded_user):
        image = add_image(note)
        freeze(funded_user)

        assert get(client, f'{base(note)}/{image.pk}/url', auth).status_code == 402

    def test_another_users_image(self, client, other_auth, note):
        image = add_image(note)

        assert get(client, f'{base(note)}/{image.pk}/url', other_auth).status_code == 404


class TestDelete:
    def test_delete(self, client, auth, note):
        image = add_image(note)

        assert delete(client, f'{base(note)}/{image.pk}', auth).status_code == 204

        assert not NoteImage.objects.exists() and stored_bytes(note.user) == 0
        assert delete(client, f'{base(note)}/{image.pk}', auth).status_code == 404

    def test_delete_cancels_a_pending_upload(self, client, auth, note):
        image = start(note, small_png()).image

        assert delete(client, f'{base(note)}/{image.pk}', auth).status_code == 204
        assert not NoteImage.objects.exists()

    def test_a_storage_failure_is_a_503(self, client, auth, note, fake_storage):
        image = add_image(note)
        fake_storage.failing_deletes.add(image.object_key)

        assert delete(client, f'{base(note)}/{image.pk}', auth).status_code == 503
        assert NoteImage.objects.exists()

    def test_without_storage_a_delete_spends_nothing(
        self, client, auth, note, settings, ratelimit_clock, fake_storage, monkeypatch
    ):
        limit_rule(settings, 'NOTES_EDIT_USER')
        image = add_image(note)
        settings.NOTES_S3_BUCKET = ''
        monkeypatch.setattr(storage, '_storage', None)

        refused = delete(client, f'{base(note)}/{image.pk}', auth)

        assert refused.status_code == 503
        assert refused.json()['detail'] == "Images aren't available on this site yet."
        monkeypatch.setattr(storage, '_storage', fake_storage)
        assert delete(client, f'{base(note)}/{image.pk}', auth).status_code == 204

    def test_delete_forever_reports_it_too(self, client, auth, note, fake_storage):
        image = add_image(note)
        fake_storage.failing_deletes.add(image.object_key)
        trash(note)

        assert post(client, f'/notes/{note.pk}/delete-forever', auth).status_code == 503
        assert Note.objects.filter(pk=note.pk).exists()


class TestShrink:
    def test_shrink_and_undo(self, client, auth, note, django_capture_on_commit_callbacks):
        image = add_image(note, big_png())
        url = f'{base(note)}/{image.pk}'
        with django_capture_on_commit_callbacks(execute=False):
            queued = post(client, f'{url}/shrink', auth)
        assert queued.status_code == 200, queued.content
        assert queued.json()['shrink']['state'] == 'pending'
        assert post(client, f'{url}/shrink', auth).status_code == 400

        from ..services import shrinking

        shrinking.shrink_note_image(image.pk, image.object_key)
        shrunk = get(client, base(note), auth).json()['results'][0]
        assert shrunk['shrink']['state'] == 'shrunk' and shrunk['content_type'] == 'image/webp'
        assert shrunk['shrink']['original_size_bytes'] == image.size_bytes

        back = post(client, f'{url}/shrink/undo', auth).json()

        assert back['shrink']['state'] == 'undone' and back['content_type'] == 'image/png'
        assert post(client, f'{url}/shrink/undo', auth).status_code == 400

    def test_a_locked_note(self, client, auth, note):
        image = add_image(note)
        Note.objects.filter(pk=note.pk).update(locked_at=timezone.now())

        assert post(client, f'{base(note)}/{image.pk}/shrink', auth).status_code == 402
        assert post(client, f'{base(note)}/{image.pk}/shrink/undo', auth).status_code == 402


class TestDuplicate:
    def test_the_images_are_copied(self, client, auth, note):
        image = add_image(note)
        Note.objects.filter(pk=note.pk).update(content=reference(image))

        response = post(client, f'/notes/{note.pk}/duplicate', auth)

        assert response.status_code == 201 and response.json()['image_count'] == 1

    def test_paused_is_a_402_that_spends_nothing(
        self, client, auth, note, funded_user, settings, ratelimit_clock
    ):
        limit_rule(settings, 'NOTES_CREATE_USER')
        image = add_image(note)
        Note.objects.filter(pk=note.pk).update(content=reference(image))
        freeze(funded_user)

        for _ in range(2):
            assert post(client, f'/notes/{note.pk}/duplicate', auth).status_code == 402
        assert Note.objects.count() == 1

    def test_a_shared_copy(self, client, auth, other_user):
        theirs = make_note(other_user)
        image = add_image(theirs)
        Note.objects.filter(pk=theirs.pk).update(content=reference(image))
        link = make_link(theirs)

        response = post(client, f'/shared/{link.code}/duplicate', auth)

        assert response.status_code == 201 and response.json()['image_count'] == 1


class TestSettings:
    def test_changing_the_setting(self, client, auth, funded_user):
        response = patch(client, '/settings', auth, {'shrink_new_images': False})

        assert response.status_code == 200 and response.json()['shrink_new_images'] is False
        assert account_of(funded_user).shrink_new_images is False

    def test_no_change_spends_nothing(self, client, auth, settings, ratelimit_clock):
        limit_rule(settings, 'NOTES_EDIT_USER')

        for payload in ({}, {'shrink_new_images': True}):
            assert patch(client, '/settings', auth, payload).status_code == 200
        assert patch(client, '/settings', auth, {'shrink_new_images': False}).status_code == 200
        assert patch(client, '/settings', auth, {'shrink_new_images': True}).status_code == 429

    def test_only_that_setting_can_change(self, client, auth):
        assert patch(client, '/settings', auth, {'max_image_bytes': 1}).status_code == 422

    def test_a_paused_account_and_a_site_without_storage(
        self, client, auth, funded_user, unconfigured
    ):
        freeze(funded_user)

        data = get(client, '/settings', auth).json()

        assert data['storage_paused'] is True and data['images_available'] is False
