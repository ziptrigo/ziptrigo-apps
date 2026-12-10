"""Shrinking a note's images (issue #407): the flow through the engine, HEIC, Undo, the kept
original and the site's retention."""

import io
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.core.models import CoreSettings
from apps.core.services import retention

from .. import jobs
from ..models import Note, NoteImage
from ..services import create_note, images, shrinking, storage, trash
from ..services.errors import NoteLockedError
from .images_support import (
    account_of,
    add_image,
    big_png,
    heic_bytes,
    small_png,
    start,
    stored_bytes,
)

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def note(funded_user):
    return create_note(funded_user, title='Plan')


def upload(note, django_capture_on_commit_callbacks, data=None, **options):
    """Add an image and let the queued shrink run."""
    with django_capture_on_commit_callbacks(execute=True):
        image = add_image(note, data or big_png(), shrink=True, **options)
    return NoteImage.objects.get(pk=image.pk)


def shrink_by_hand(image, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        shrinking.request_shrink(image)
    return NoteImage.objects.get(pk=image.pk)


def set_retention(days):
    retention.set_retention(days)


@pytest.mark.auto_shrink
class TestAfterUpload:
    def test_a_big_image_becomes_a_webp_and_keeps_its_original(
        self, note, fake_storage, django_capture_on_commit_callbacks
    ):
        original = big_png()

        image = upload(note, django_capture_on_commit_callbacks, filename='Board.png')

        assert image.shrink['state'] == 'shrunk'
        assert image.content_type == 'image/webp' and image.filename == 'Board.webp'
        assert image.width == 2000
        assert image.kept_content_type == 'image/png' and image.kept_filename == 'Board.png'
        assert fake_storage.objects[image.kept_file_key] == original
        assert image.size_bytes == len(fake_storage.objects[image.object_key])
        assert stored_bytes(note.user) == image.size_bytes + len(original)
        assert timezone.now() + timedelta(days=29) < image.kept_until

    def test_the_reference_does_not_change(self, note, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=False):
            before = add_image(note, big_png(), shrink=True)
        reference = images.reference_for(before)

        shrinking.shrink_note_image(before.pk, before.object_key)

        after = NoteImage.objects.get(pk=before.pk)
        assert after.object_key != before.object_key
        assert images.reference_for(after) == reference

    def test_unticked_leaves_it_alone(self, note, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            image = add_image(note, big_png(), shrink=False)

        assert NoteImage.objects.get(pk=image.pk).shrink == {}

    def test_a_small_image_is_kept(self, note, django_capture_on_commit_callbacks):
        image = upload(note, django_capture_on_commit_callbacks, small_png())

        assert image.shrink['state'] == 'kept' and image.kept_file_key == ''
        assert image.shrink_pending_at is None

    @pytest.mark.parametrize('box', [True, False])
    def test_a_heic_is_always_converted(
        self, note, fake_storage, django_capture_on_commit_callbacks, box
    ):
        data = heic_bytes()

        with django_capture_on_commit_callbacks(execute=True):
            image = add_image(note, data, filename='IMG_1.heic', shrink=box)
        image = NoteImage.objects.get(pk=image.pk)

        assert image.content_type == 'image/webp' and image.filename == 'IMG_1.webp'
        assert image.shrink['converted'] is True
        assert (image.width, image.height) == (64, 48)
        assert image.is_displayable
        assert fake_storage.objects[image.kept_file_key] == data
        with Image.open(io.BytesIO(fake_storage.objects[image.object_key])) as made:
            assert made.format == 'WEBP'

    def test_an_animation_is_refused(self, note, django_capture_on_commit_callbacks):
        out = io.BytesIO()
        frames = [Image.new('RGB', (2200, 100), color) for color in ('red', 'blue')]
        frames[0].save(out, 'GIF', save_all=True, append_images=frames[1:])

        image = upload(note, django_capture_on_commit_callbacks, out.getvalue())

        # A GIF isn't a type the engine takes at all.
        assert image.shrink == {} and image.content_type == 'image/gif'

    def test_a_file_the_engine_cannot_read_is_remembered(
        self, note, django_capture_on_commit_callbacks
    ):
        # Whole as a file, but its picture data is noise.
        broken = bytearray(big_png())
        at = broken.find(b'IDAT') + 4
        broken[at : at + 400] = bytes(range(200)) * 2
        broken = bytes(broken)

        image = upload(note, django_capture_on_commit_callbacks, broken)

        assert image.shrink['state'] in ('refused', 'failed')
        assert image.shrink_pending_at is None

    def test_it_runs_while_storage_is_paused(self, note, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=False):
            image = add_image(note, big_png(), shrink=True)
        account = account_of(note.user)
        account.frozen_at = timezone.now()
        account.save()

        assert shrinking.shrink_note_image(image.pk, image.object_key) == 'shrunk'


class TestByHand:
    def test_shrink_then_undo(self, note, fake_storage, django_capture_on_commit_callbacks):
        original = big_png()
        image = add_image(note, original, filename='Board.png')

        shrunk = shrink_by_hand(image, django_capture_on_commit_callbacks)
        assert shrunk.shrink['state'] == 'shrunk'

        with django_capture_on_commit_callbacks(execute=True):
            back = shrinking.undo(shrunk)

        assert back.content_type == 'image/png' and back.filename == 'Board.png'
        assert back.size_bytes == len(original) and back.kept_file_key == ''
        assert back.shrink['state'] == 'undone'
        assert set(fake_storage.objects) == {back.object_key}
        assert stored_bytes(note.user) == len(original)
        assert (back.width, back.height) == (2300, 160)

    def test_a_heic_cannot_be_undone(self, note, django_capture_on_commit_callbacks):
        image = add_image(note, heic_bytes(), filename='a.heic')
        converted = shrink_by_hand(image, django_capture_on_commit_callbacks)

        with pytest.raises(ValidationError) as caught:
            shrinking.undo(converted)

        assert "browser can't show HEIC" in caught.value.messages[0]

    def test_a_task_that_comes_late_does_nothing(self, note, django_capture_on_commit_callbacks):
        image = add_image(note, big_png())
        shrunk = shrink_by_hand(image, django_capture_on_commit_callbacks)
        with django_capture_on_commit_callbacks(execute=True):
            shrinking.undo(shrunk)

        assert shrinking.shrink_note_image(image.pk, image.object_key) is None
        assert NoteImage.objects.get(pk=image.pk).shrink['state'] == 'undone'

    def test_an_image_deleted_while_shrinking_leaves_no_object(
        self, note, fake_storage, monkeypatch
    ):
        image = add_image(note, big_png())
        NoteImage.objects.filter(pk=image.pk).update(**shrinking.pending_fields())
        real = fake_storage.put_object

        def delete_then_put(key, body, **kwargs):
            NoteImage.objects.filter(pk=image.pk).delete()
            real(key, body, **kwargs)

        monkeypatch.setattr(fake_storage, 'put_object', delete_then_put)

        assert shrinking.shrink_note_image(image.pk, image.object_key) is None
        assert set(fake_storage.objects) == {image.object_key}

    def test_the_lock_order(self, note, django_capture_on_commit_callbacks, monkeypatch):
        image = add_image(note, big_png())
        order = []
        real_account, real_row = shrinking.lock_account, shrinking._lock
        monkeypatch.setattr(
            shrinking, 'lock_account', lambda u: order.append('account') or real_account(u)
        )
        shrunk = shrink_by_hand(image, django_capture_on_commit_callbacks)
        monkeypatch.setattr(shrinking, '_lock', lambda i: order.append('image') or real_row(i))
        order.clear()

        shrinking.undo(shrunk)

        assert order[:2] == ['account', 'image']

    def test_retention_zero_deletes_the_original_at_once(
        self, note, fake_storage, django_capture_on_commit_callbacks
    ):
        set_retention(0)
        image = add_image(note, big_png())

        shrunk = shrink_by_hand(image, django_capture_on_commit_callbacks)

        assert shrunk.kept_file_key == ''
        assert set(fake_storage.objects) == {shrunk.object_key}
        assert stored_bytes(note.user) == shrunk.size_bytes

    @pytest.mark.parametrize(
        'shrink, message',
        [
            ({'state': 'shrunk'}, 'This image is already shrunk.'),
            ({'state': 'pending'}, 'This image is already being shrunk.'),
            ({'state': 'kept'}, 'This image is already as small as it gets.'),
            ({'state': 'refused'}, 'This image cannot be shrunk.'),
        ],
    )
    def test_refusals(self, note, shrink, message):
        image = add_image(note)
        image.shrink = shrink

        with pytest.raises(ValidationError) as caught:
            shrinking.check_shrink(image, note)

        assert caught.value.messages == [message]

    def test_a_locked_note(self, note):
        image = add_image(note)
        note.locked_at = timezone.now()

        with pytest.raises(NoteLockedError):
            shrinking.check_shrink(image, note)


class TestOriginals:
    @pytest.fixture
    def shrunk(self, note, django_capture_on_commit_callbacks):
        image = add_image(note, big_png(), filename='Board.png')
        return shrink_by_hand(image, django_capture_on_commit_callbacks)

    def test_the_job_deletes_an_expired_original(
        self, note, shrunk, fake_storage, django_capture_on_commit_callbacks
    ):
        NoteImage.objects.filter(pk=shrunk.pk).update(
            kept_until=timezone.now() - timedelta(minutes=1)
        )

        with django_capture_on_commit_callbacks(execute=True):
            jobs.purge_kept_originals()

        row = NoteImage.objects.get(pk=shrunk.pk)
        assert row.kept_file_key == '' and row.kept_until is None
        assert set(fake_storage.objects) == {row.object_key}
        assert stored_bytes(note.user) == row.size_bytes

    def test_one_not_yet_due_stays(self, shrunk):
        assert shrinking.purge_expired_originals() == 0

    def test_the_sites_setting_moves_it(self, shrunk):
        days = CoreSettings.load().original_retention_days

        assert retention.kept_original_count() == 1
        retention.set_retention(days + 10)

        assert NoteImage.objects.get(pk=shrunk.pk).kept_until == shrunk.kept_until + timedelta(
            days=10
        )

    def test_notes_is_registered(self):
        from apps.core import kept_originals

        assert 'notes' in [use.label for use in kept_originals.registered()]

    def test_download_the_original(self, web, note, shrunk, fake_storage):
        response = web.get(
            reverse('notes:image-download', args=[note.pk, shrunk.pk]) + '?original=1'
        )

        assert response.status_code == 302
        assert fake_storage.get_urls[-1]['key'] == shrunk.kept_file_key
        assert fake_storage.get_urls[-1]['filename'] == 'Board.png'

    def test_no_original_says_so(self, web, note):
        image = add_image(note)

        response = web.get(
            reverse('notes:image-download', args=[note.pk, image.pk]) + '?original=1',
            follow=True,
        )

        assert 'The original of this image is no longer kept.' in response.content.decode()


class TestLostTasks:
    def pending(self, note, minutes, attempts=0):
        image = add_image(note, big_png())
        NoteImage.objects.filter(pk=image.pk).update(
            shrink={'state': 'pending', 'attempts': attempts},
            shrink_pending_at=timezone.now() - timedelta(minutes=minutes),
        )
        return image

    def test_a_stale_one_is_queued_again(self, note, django_capture_on_commit_callbacks):
        image = self.pending(note, 31)

        with django_capture_on_commit_callbacks(execute=True):
            jobs.resume_shrinks()

        assert NoteImage.objects.get(pk=image.pk).shrink['state'] == 'shrunk'

    def test_a_recent_one_is_left(self, note):
        self.pending(note, 5)

        assert shrinking.resume_stale_pending() == 0

    def test_it_gives_up_after_two_attempts(self, note):
        image = self.pending(note, 31, attempts=2)

        assert shrinking.resume_stale_pending() == 0

        assert NoteImage.objects.get(pk=image.pk).shrink['state'] == 'failed'


class TestPage:
    def rows(self, web, note):
        return web.get(reverse('notes:note', args=[note.pk])).content.decode()

    def test_a_shrunk_row_offers_undo_and_the_original(
        self, web, note, django_capture_on_commit_callbacks
    ):
        shrink_by_hand(add_image(note, big_png()), django_capture_on_commit_callbacks)

        html = self.rows(web, note)

        assert 'Shrunk from' in html and 'The original is kept until' in html
        assert 'Undo shrink' in html and 'Download original' in html

    def test_a_never_shrunk_row_offers_shrink(self, web, note):
        image = add_image(note, big_png())

        assert reverse('notes:image-shrink', args=[note.pk, image.pk]) in self.rows(web, note)

    def test_a_pending_row_polls(self, web, note):
        image = add_image(note, big_png())
        NoteImage.objects.filter(pk=image.pk).update(**shrinking.pending_fields())

        html = self.rows(web, note)
        row = web.get(
            reverse('notes:image-row', args=[note.pk, image.pk]) + '?polls=20',
            headers={'HX-Request': 'true'},
        ).content.decode()

        assert 'Shrinking this image' in html and '?polls=1' in html
        assert 'Reload the page in a moment.' in row and 'hx-get' not in row

    def test_a_polled_row_is_built_for_its_image_only(self, web, note, monkeypatch):
        image = add_image(note, big_png(), filename='mine.png')
        other = add_image(note, filename='other.png')

        def whole_section(*args, **kwargs):
            raise AssertionError('the poll must not read every image of the note')

        monkeypatch.setattr(images, 'list_images', whole_section)

        row = web.get(
            reverse('notes:image-row', args=[note.pk, image.pk]),
            headers={'HX-Request': 'true'},
        ).content.decode()

        assert f'id="image-{image.pk}"' in row and 'mine.png' in row
        assert str(other.pk) not in row

    @pytest.mark.parametrize(
        'shrink, says',
        [
            ({}, 'Not converted.'),
            ({'state': 'failed', 'error': 'child_failed'}, 'Couldn&#x27;t convert this image.'),
            ({'state': 'refused', 'reason': 'unreadable'}, 'Not converted: it could not be read.'),
        ],
    )
    def test_a_heic_that_was_not_converted_says_it_is_hidden_and_billed(
        self, web, note, shrink, says
    ):
        image = add_image(note, heic_bytes(), filename='a.heic')
        NoteImage.objects.filter(pk=image.pk).update(shrink=shrink)

        html = self.rows(web, note).replace("Couldn't convert", 'Couldn&#x27;t convert')

        assert says in html
        assert "A browser can't show HEIC, so the note shows its description." in html
        assert 'The file still counts toward your storage' in html
        assert 'Couldn&#x27;t shrink' not in html and "Couldn't shrink" not in html
        # Trying again is offered unless the engine refused the file.
        assert ('Convert a.heic' in html) is (shrink.get('state') != 'refused')

    def test_it_still_says_so_when_nothing_can_be_done(self, web, note):
        add_image(note, heic_bytes(), filename='a.heic')
        trash(note)

        html = self.rows(web, note)

        assert 'The file still counts toward your storage' in html
        assert 'Convert a.heic' not in html

    def test_a_heic_being_converted_does_not_say_it_failed(self, web, note):
        image = add_image(note, heic_bytes(), filename='a.heic')
        NoteImage.objects.filter(pk=image.pk).update(**shrinking.pending_fields())

        html = self.rows(web, note)

        assert 'Converting this HEIC image' in html
        assert 'The file still counts toward your storage' not in html

    def test_the_button(self, web, note, django_capture_on_commit_callbacks):
        image = add_image(note, big_png())

        with django_capture_on_commit_callbacks(execute=True):
            response = web.post(
                reverse('notes:image-shrink', args=[note.pk, image.pk]),
                headers={'HX-Request': 'true'},
            )

        assert response.status_code == 200 and 'id="note-images"' in response.content.decode()
        assert NoteImage.objects.get(pk=image.pk).shrink['state'] == 'shrunk'

    def test_a_refused_shrink_spends_nothing(self, web, note, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'NOTES_SHRINK_USER': (1, 60)}
        done = add_image(note)
        NoteImage.objects.filter(pk=done.pk).update(shrink={'state': 'kept'})
        fresh = add_image(note, big_png())
        url = reverse('notes:image-shrink', args=[note.pk, done.pk])

        refused = web.post(url, headers={'HX-Request': 'true'})

        assert refused.status_code == 422
        assert 'already as small as it gets' in refused.content.decode()
        ok = web.post(
            reverse('notes:image-shrink', args=[note.pk, fresh.pk]),
            headers={'HX-Request': 'true'},
        )
        assert ok.status_code == 200

    def test_undo_button(self, web, note, django_capture_on_commit_callbacks):
        shrunk = shrink_by_hand(add_image(note, big_png()), django_capture_on_commit_callbacks)

        response = web.post(
            reverse('notes:image-shrink-undo', args=[note.pk, shrunk.pk]), follow=True
        )

        assert 'The original image is back.' in response.content.decode()

    def test_a_trashed_note_offers_neither(self, web, note, django_capture_on_commit_callbacks):
        shrink_by_hand(add_image(note, big_png()), django_capture_on_commit_callbacks)
        add_image(note, big_png())
        trash(note)

        html = self.rows(web, note)

        assert 'Undo shrink' not in html
        assert '/shrink/"' not in html

    def test_a_pending_upload_cannot_be_shrunk(self, web, note):
        image = start(note, small_png()).image

        response = web.post(reverse('notes:image-shrink', args=[note.pk, image.pk]))

        assert response.status_code == 404
        assert storage.is_configured()
        assert Note.objects.filter(pk=note.pk).exists()
