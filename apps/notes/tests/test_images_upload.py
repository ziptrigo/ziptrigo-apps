"""Adding images to a note (issue #407): the service, and the editor's JSON endpoints."""

import json
import uuid
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from ..models import NoteImage, NotesSettings
from ..services import (
    StorageFrozenError,
    StorageNotConfiguredError,
    create_note,
    images,
    storage,
    trash,
)
from ..services.errors import NoteLockedError, NoteTakenDownError
from .factories import make_link, make_note, utc
from .images_support import (
    account_of,
    add_image,
    b64_sha256,
    heic_bytes,
    small_png,
    start,
    stored_bytes,
)

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def note(funded_user):
    return create_note(funded_user, title='Plan')


def freeze(user) -> None:
    account = account_of(user)
    account.frozen_at = timezone.now()
    account.save(update_fields=['frozen_at'])


class TestUpload:
    def test_an_upload_is_verified_and_counted(self, note, fake_storage):
        data = small_png()
        ticket = start(note, data, filename='White board.png')

        assert ticket.headers == {'x-amz-checksum-sha256': b64_sha256(data)}
        assert fake_storage.put_urls[-1]['content_length'] == len(data)
        assert fake_storage.put_urls[-1]['checksum_sha256'] == b64_sha256(data)
        assert stored_bytes(note.user) == 0  # nothing is counted before it is verified

        image = images.complete_upload(ticket.image)

        assert image.uploaded and image.content_type == 'image/png'
        assert (image.width, image.height) == (60, 40)
        assert image.size_bytes == len(data)
        assert stored_bytes(note.user) == len(data)
        assert images.reference_for(image) == f'![White board](image:{image.pk})'
        assert image.object_key == f'notes/users/{note.user_id}/images/{image.pk}'

    def test_completing_twice_counts_once(self, note):
        image = add_image(note)

        images.complete_upload(image)

        assert stored_bytes(note.user) == image.size_bytes

    @pytest.mark.parametrize(
        'data',
        [b'%PDF-1.7 not an image', b'<svg xmlns="http://www.w3.org/2000/svg"/>', b'plain text'],
    )
    def test_only_images_are_taken(self, note, fake_storage, data):
        ticket = start(note, data, filename='photo.png')

        with pytest.raises(ValidationError) as caught:
            images.complete_upload(ticket.image)

        assert caught.value.messages == ['Only JPEG, PNG, WebP, GIF and HEIC images can be added.']
        assert not NoteImage.objects.exists()
        assert fake_storage.objects == {}
        assert stored_bytes(note.user) == 0

    def test_a_heic_is_an_image(self, note):
        image = add_image(note, heic_bytes(), filename='IMG_1.heic')

        assert image.content_type == 'image/heic'
        assert image.is_displayable is False

    def test_a_type_the_site_switched_off_is_refused(self, note, config):
        config.allowed_image_types = 'image/jpeg'
        config.save()

        with pytest.raises(ValidationError) as caught:
            add_image(note)

        assert caught.value.messages == ['Only JPEG images can be added.']

    def test_other_bytes_than_declared_are_refused(self, note, fake_storage):
        data = small_png()
        ticket = start(note, data)
        fake_storage.seed(storage.image_key(note.user_id, ticket.image.pk), data[:-1] + b'x')

        with pytest.raises(ValidationError) as caught:
            images.complete_upload(ticket.image)

        assert caught.value.messages == ['The upload did not complete correctly.']
        assert not NoteImage.objects.exists() and fake_storage.objects == {}

    def test_a_shorter_object_is_refused(self, note, fake_storage):
        data = small_png()
        ticket = start(note, data)
        fake_storage.seed(storage.image_key(note.user_id, ticket.image.pk), data[:-5])

        with pytest.raises(ValidationError):
            images.complete_upload(ticket.image)

        assert not NoteImage.objects.exists()

    def test_an_object_that_is_not_there_keeps_the_upload(self, note, fake_storage):
        ticket = start(note, small_png())
        fake_storage.objects.clear()

        with pytest.raises(ValidationError) as caught:
            images.complete_upload(ticket.image)

        assert caught.value.messages == ['The image has not been uploaded.']
        assert NoteImage.objects.count() == 1

    def test_completing_a_deleted_upload_removes_its_object(self, note, fake_storage):
        ticket = start(note, small_png())
        NoteImage.objects.all().delete()
        fake_storage.objects.clear()

        with pytest.raises(NoteImage.DoesNotExist):
            images.complete_upload(ticket.image)

    @pytest.mark.parametrize(
        'size, message',
        [(0, 'The image is empty.'), (21 * 1024 * 1024, 'The image is too large (max 20 MB).')],
    )
    def test_the_size_is_checked(self, note, size, message):
        with pytest.raises(ValidationError) as caught:
            images.start_upload(note, filename='a.png', size=size, checksum_sha256=b64_sha256(b'x'))

        assert caught.value.messages == [message]

    def test_a_malformed_checksum(self, note):
        with pytest.raises(ValidationError) as caught:
            images.start_upload(note, filename='a.png', size=10, checksum_sha256='abc')

        assert caught.value.messages == ['The file checksum must be a base64-encoded SHA-256.']

    def test_the_cap_counts_pending_uploads(self, note, config):
        config.max_images_per_note = 2
        config.save()
        add_image(note)
        start(note, small_png())

        with pytest.raises(ValidationError) as caught:
            start(note, small_png())

        assert caught.value.messages == ['A note can have up to 2 images.']

    def test_a_note_in_the_trash(self, note):
        trash(note)
        note.refresh_from_db()

        with pytest.raises(ValidationError) as caught:
            start(note, small_png())

        assert caught.value.messages == ['This note is in the Trash.']

    def test_a_locked_note(self, note):
        note.locked_at = timezone.now()
        note.save(update_fields=['locked_at'])

        with pytest.raises(NoteLockedError):
            start(note, small_png())

    def test_a_taken_down_note(self, note):
        note.taken_down_at = timezone.now()
        note.save(update_fields=['taken_down_at'])

        with pytest.raises(NoteTakenDownError):
            start(note, small_png())

    def test_paused_storage(self, note):
        freeze(note.user)

        with pytest.raises(StorageFrozenError):
            start(note, small_png())

    def test_a_site_without_storage(self, note, unconfigured):
        with pytest.raises(StorageNotConfiguredError) as caught:
            images.start_upload(note, filename='a.png', size=1, checksum_sha256=b64_sha256(b'x'))

        assert caught.value.messages == ["Images aren't available on this site yet."]

    def test_a_note_trashed_while_uploading(self, note, fake_storage):
        ticket = start(note, small_png())
        trash(note)

        with pytest.raises(ValidationError) as caught:
            images.complete_upload(ticket.image)

        assert caught.value.messages == ['This note is in the Trash.']
        assert not NoteImage.objects.exists() and fake_storage.objects == {}

    def test_storage_paused_while_uploading(self, note, fake_storage):
        ticket = start(note, small_png())
        freeze(note.user)

        with pytest.raises(StorageFrozenError):
            images.complete_upload(ticket.image)

        assert not NoteImage.objects.exists() and fake_storage.objects == {}
        assert stored_bytes(note.user) == 0

    def test_the_shrink_box_is_stored_and_defaults_to_the_account(self, note):
        account = account_of(note.user)
        account.shrink_new_images = False
        account.save()

        assert start(note, small_png()).image.shrink_requested is False
        assert start(note, small_png(), shrink=True).image.shrink_requested is True

    @pytest.mark.parametrize(
        'given, cleaned',
        [
            ('a/b\\c.png', 'a_b_c.png'),
            ('\x00\x1f', 'image'),
            ('x' * 300, 'x' * 255),
        ],
    )
    def test_the_name_is_cleaned(self, given, cleaned):
        assert images.clean_filename(given) == cleaned

    def test_the_reference_cannot_break_out_of_the_markdown(self, note):
        image = add_image(note, filename='a](javascript:x) [b`<c>.png')

        reference = images.reference_for(image)

        assert reference == f'![a (javascript:x) b c](image:{image.pk})'


class TestCancelAndCleanup:
    def test_cancel_removes_the_row_and_the_object(self, note, fake_storage):
        ticket = start(note, small_png())

        images.cancel_upload(ticket.image)

        assert not NoteImage.objects.exists() and fake_storage.objects == {}

    def test_an_uploaded_image_is_not_cancelled(self, note):
        image = add_image(note)

        with pytest.raises(ValidationError):
            images.cancel_upload(image)

        assert NoteImage.objects.filter(pk=image.pk).exists()

    def test_uploads_never_finished_are_removed_after_a_day(self, note, fake_storage):
        old = start(note, small_png()).image
        recent = start(note, small_png()).image
        kept = add_image(note)
        NoteImage.objects.filter(pk__in=[old.pk, kept.pk]).update(
            created_at=timezone.now() - timedelta(hours=25)
        )

        assert images.abandon_uploads() == 1

        assert set(NoteImage.objects.values_list('pk', flat=True)) == {recent.pk, kept.pk}
        assert old.object_key not in fake_storage.objects

    def test_nothing_is_removed_without_storage(self, note, unconfigured):
        NoteImage.objects.create(note=note, user=note.user, created_at=utc(2020, 1, 1))

        assert images.abandon_uploads() == 0


def post_json(client, url, body=None):
    return client.post(url, json.dumps(body or {}), content_type='application/json')


def start_url(note):
    return reverse('notes:image-start', args=[note.pk])


def start_body(data=None, **changes):
    data = data or small_png()
    return {'name': 'a.png', 'size': len(data), 'checksum_sha256': b64_sha256(data), **changes}


class TestEndpoints:
    def test_start_put_complete(self, web, note, fake_storage):
        data = small_png()
        response = post_json(web, start_url(note), start_body(data, shrink=False))

        assert response.status_code == 201
        ticket = response.json()
        fake_storage.seed(storage.image_key(note.user_id, ticket['image_id']), data)
        done = post_json(web, reverse('notes:image-complete', args=[note.pk, ticket['image_id']]))

        assert done.status_code == 200
        assert done.json()['reference'] == f'![a](image:{ticket["image_id"]})'
        assert NoteImage.objects.get().shrink_requested is False

    @pytest.mark.parametrize(
        'body, message',
        [
            ({'size': 'many'}, 'The file size must be a whole number of bytes.'),
            ({'size': 1e400}, 'The file size must be a whole number of bytes.'),
            ({'size': 0}, 'The image is empty.'),
            ({'checksum_sha256': 'nope'}, 'The file checksum must be a base64-encoded SHA-256.'),
        ],
    )
    def test_a_refused_start_spends_nothing(
        self, web, note, settings, ratelimit_clock, body, message
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'NOTES_UPLOAD_USER': (1, 60)}

        refused = web.post(
            start_url(note), json.dumps(start_body(**body)), content_type='application/json'
        )

        assert refused.status_code == 422, refused.content
        assert refused.json()['error'] == message
        assert post_json(web, start_url(note), start_body()).status_code == 201
        assert post_json(web, start_url(note), start_body()).status_code == 429

    def test_paused_storage_says_so(self, web, note):
        freeze(note.user)

        response = post_json(web, start_url(note), start_body())

        assert response.status_code == 422
        assert response.json()['frozen'] is True
        assert response.json()['top_up_url'] == '/billing/credits/?tab=history'

    def test_completing_after_storage_was_paused_offers_a_top_up(self, web, note):
        image = start(note, small_png()).image
        freeze(note.user)

        response = post_json(web, reverse('notes:image-complete', args=[note.pk, image.pk]))

        assert response.status_code == 422
        assert response.json()['frozen'] is True
        assert response.json()['top_up_url'] == '/billing/credits/?tab=history'
        assert not NoteImage.objects.exists()

    def test_a_locked_note_offers_a_top_up(self, web, note):
        note.locked_at = timezone.now()
        note.save(update_fields=['locked_at'])

        response = post_json(web, start_url(note), start_body())

        assert response.status_code == 422 and 'top_up_url' in response.json()

    def test_without_storage_it_is_a_503(self, web, note, unconfigured):
        response = post_json(web, start_url(note), start_body())

        assert response.status_code == 503
        assert response.json() == {
            'error': "Images aren't available on this site yet.",
            'unavailable': True,
        }

    def test_another_users_note_is_a_404(self, web, other_user):
        theirs = make_note(other_user)

        assert post_json(web, start_url(theirs), start_body()).status_code == 404

    def test_a_visitor_of_an_editable_link_cannot_upload(self, client, note):
        make_link(note, mode='edit')

        response = post_json(client, start_url(note), start_body())

        assert response.status_code == 302  # sign in
        assert not NoteImage.objects.exists()

    def test_completing_a_gone_upload_is_a_404_and_removes_the_object(
        self, web, note, fake_storage
    ):
        image_id = uuid.uuid4()
        key = storage.image_key(note.user_id, image_id)
        fake_storage.seed(key, b'left over')

        response = post_json(web, reverse('notes:image-complete', args=[note.pk, image_id]))

        assert response.status_code == 404
        assert key not in fake_storage.objects

    def test_complete_is_rate_limited_first(self, web, note, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {
            **settings.RATELIMIT_RULES,
            'NOTES_UPLOAD_COMPLETE_USER': (1, 60),
        }
        url = reverse('notes:image-complete', args=[note.pk, uuid.uuid4()])

        assert post_json(web, url).status_code == 404
        assert post_json(web, url).status_code == 429

    def test_cancel(self, web, note):
        image = start(note, small_png()).image

        response = post_json(web, reverse('notes:image-cancel', args=[note.pk, image.pk]))

        assert response.json() == {'ok': True}
        assert not NoteImage.objects.exists()

    def test_cancel_refuses_a_finished_image(self, web, note):
        image = add_image(note)

        response = post_json(web, reverse('notes:image-cancel', args=[note.pk, image.pk]))

        assert response.status_code == 422

    def test_the_upload_needs_the_csrf_token(self, note, funded_user):
        from django.test import Client

        client = Client(enforce_csrf_checks=True)
        client.force_login(funded_user)

        assert post_json(client, start_url(note), start_body()).status_code == 403


class TestEditor:
    def test_the_editor_offers_images(self, web, note):
        html = web.get(reverse('notes:edit', args=[note.pk])).content.decode()

        assert 'data-note-images' in html and 'Add image' in html
        assert 'Shrink images' in html and 'data-image-shrink checked' in ' '.join(html.split())
        assert f'?note={note.pk}' in html
        assert 'notes/js/images.js' in html

    def test_the_box_follows_the_setting(self, web, note):
        account = account_of(note.user)
        account.shrink_new_images = False
        account.save()

        html = web.get(reverse('notes:edit', args=[note.pk])).content.decode()

        assert 'data-image-shrink checked' not in ' '.join(html.split())

    def test_a_new_note_is_saved_first(self, web):
        html = web.get(reverse('notes:new')).content.decode()

        assert 'Save the note first, then you can add images to it.' in html
        assert 'data-note-images' not in html

    def test_paused_storage(self, web, note):
        freeze(note.user)

        html = web.get(reverse('notes:edit', args=[note.pk])).content.decode()

        assert 'Image storage is paused' in html and 'data-note-images' not in html

    def test_a_site_without_storage(self, web, note, unconfigured):
        html = web.get(reverse('notes:edit', args=[note.pk])).content.decode()

        assert 'available on this site yet' in html and 'data-note-images' not in html

    def test_the_settings_limits_are_on_the_page(self, web, note):
        NotesSettings.objects.filter().update(max_image_bytes=1234)

        html = web.get(reverse('notes:edit', args=[note.pk])).content.decode()

        assert 'data-max-bytes="1234"' in html

    def test_a_shared_editor_has_no_upload(self, client, note):
        link = make_link(note, mode='edit')

        html = client.get(reverse('n:edit', args=[link.code])).content.decode()

        assert 'data-note-images' not in html and 'Add image' not in html
