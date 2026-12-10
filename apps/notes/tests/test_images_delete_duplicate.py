"""Every way an image of a note goes away, and copying a note with its images (issue #407)."""

from datetime import timedelta

import pytest
from django.db import OperationalError
from django.urls import reverse
from django.utils import timezone

from ..models import Note, NoteImage
from ..services import (
    ImageStorageError,
    LinkUnavailableError,
    StorageFrozenError,
    create_note,
    delete_forever,
    duplicate,
    duplicate_shared,
    images,
    lifecycle,
    purge_trash,
    restore,
    storage,
    trash,
)
from .conftest import balance
from .factories import make_link, make_note
from .images_support import (
    account_of,
    add_image,
    big_png,
    reference,
    small_png,
    start,
    stored_bytes,
)

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def note(funded_user):
    return create_note(funded_user, title='Plan')


def with_original(image, fake_storage) -> NoteImage:
    """Give `image` a kept original, as a shrink leaves it, and count its bytes."""
    key = f'{image.object_key}.original'
    fake_storage.seed(key, b'o' * 500)
    NoteImage.objects.filter(pk=image.pk).update(
        kept_file_key=key,
        kept_filename='photo.png',
        kept_content_type='image/png',
        kept_size_bytes=500,
        kept_until=timezone.now() + timedelta(days=30),
        shrink={'state': 'shrunk'},
    )
    account = account_of(image.user)
    account.stored_bytes += 500
    account.save(update_fields=['stored_bytes'])
    return NoteImage.objects.get(pk=image.pk)


def freeze(user):
    account = account_of(user)
    account.frozen_at = timezone.now()
    account.save(update_fields=['frozen_at'])


def set_text(note, *shown):
    Note.objects.filter(pk=note.pk).update(content='\n\n'.join(reference(i) for i in shown))
    note.refresh_from_db()
    return note


class TestDeleteOne:
    def test_the_file_the_original_and_the_bytes_go(self, note, fake_storage):
        image = with_original(add_image(note), fake_storage)
        other = add_image(note)

        images.delete_image(image)

        assert set(fake_storage.objects) == {other.object_key}
        assert stored_bytes(note.user) == other.size_bytes
        assert not NoteImage.objects.filter(pk=image.pk).exists()

    def test_twice_is_once(self, note):
        image = add_image(note)
        keep = add_image(note)

        images.delete_image(image)
        images.delete_image(image)

        assert stored_bytes(note.user) == keep.size_bytes

    def test_the_text_is_left_alone(self, note):
        image = add_image(note)
        set_text(note, image)
        before = note.content

        images.delete_image(image)

        note.refresh_from_db()
        assert note.content == before

    def test_a_storage_failure_changes_nothing(self, note, fake_storage):
        image = add_image(note)
        fake_storage.failing_deletes.add(image.object_key)

        with pytest.raises(ImageStorageError):
            images.delete_image(image)

        assert NoteImage.objects.filter(pk=image.pk).exists()
        assert stored_bytes(note.user) == image.size_bytes

    def test_the_web_button(self, web, note):
        image = add_image(note)

        response = web.post(reverse('notes:image-delete', args=[note.pk, image.pk]), follow=True)

        assert 'Removed photo.png.' in response.content.decode()
        assert not NoteImage.objects.exists()

    def test_the_web_button_reports_a_failure(self, web, note, fake_storage):
        image = add_image(note)
        fake_storage.failing_deletes.add(image.object_key)

        response = web.post(reverse('notes:image-delete', args=[note.pk, image.pk]), follow=True)

        assert 'The image could not be removed right now.' in response.content.decode()
        assert NoteImage.objects.exists()

    def test_without_storage_the_web_button_spends_nothing(
        self, web, note, settings, ratelimit_clock, fake_storage, monkeypatch
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'NOTES_EDIT_USER': (1, 60)}
        image = add_image(note)
        url = reverse('notes:image-delete', args=[note.pk, image.pk])
        settings.NOTES_S3_BUCKET = ''
        monkeypatch.setattr(storage, '_storage', None)

        response = web.post(url, follow=True)

        assert 'available on this site yet' in response.content.decode()
        assert NoteImage.objects.exists()
        monkeypatch.setattr(storage, '_storage', fake_storage)
        web.post(url)
        assert not NoteImage.objects.exists()

    @pytest.mark.parametrize('state', ['trash', 'lock', 'takedown', 'freeze'])
    def test_deleting_works_whatever_the_state(self, web, note, state):
        image = add_image(note)
        if state == 'trash':
            trash(note)
        elif state == 'lock':
            Note.objects.filter(pk=note.pk).update(locked_at=timezone.now())
        elif state == 'takedown':
            Note.objects.filter(pk=note.pk).update(taken_down_at=timezone.now())
        else:
            freeze(note.user)

        web.post(reverse('notes:image-delete', args=[note.pk, image.pk]))

        assert not NoteImage.objects.exists()

    def test_another_users_image(self, web, other_user):
        theirs = make_note(other_user)
        image = add_image(theirs)

        response = web.post(reverse('notes:image-delete', args=[theirs.pk, image.pk]))

        assert response.status_code == 404
        assert NoteImage.objects.exists()


class TestDeleteTheNote:
    def test_trash_keeps_the_images_and_restore_brings_them_back(self, note, fake_storage):
        image = add_image(note)

        trash(note)

        assert image.object_key in fake_storage.objects
        assert stored_bytes(note.user) == image.size_bytes
        note.refresh_from_db()
        restore(note)
        assert NoteImage.objects.filter(pk=image.pk).exists()

    def test_delete_forever_removes_everything(self, note, fake_storage):
        with_original(add_image(note), fake_storage)
        pending = start(note, small_png()).image
        other_note = create_note(note.user, title='Other')
        other = add_image(other_note)
        trash(note)
        note.refresh_from_db()

        delete_forever(note)

        assert set(fake_storage.objects) == {other.object_key}
        assert list(NoteImage.objects.values_list('pk', flat=True)) == [other.pk]
        assert stored_bytes(note.user) == other.size_bytes
        assert pending.object_key not in fake_storage.objects

    def test_a_storage_failure_keeps_the_note(self, note, fake_storage):
        image = add_image(note)
        fake_storage.failing_deletes.add(image.object_key)
        trash(note)
        note.refresh_from_db()

        with pytest.raises(ImageStorageError):
            delete_forever(note)

        assert Note.objects.filter(pk=note.pk).exists()
        assert NoteImage.objects.filter(pk=image.pk).exists()
        assert stored_bytes(note.user) == image.size_bytes

    def test_the_web_reports_the_failure(self, web, note, fake_storage):
        image = add_image(note)
        fake_storage.failing_deletes.add(image.object_key)
        trash(note)

        response = web.post(reverse('notes:delete', args=[note.pk]), follow=True)

        assert 'could not be deleted right now' in response.content.decode()
        assert Note.objects.filter(pk=note.pk).exists()

    def test_a_lock_that_cannot_be_had_leaves_the_files(self, note, fake_storage, monkeypatch):
        image = add_image(note)
        trash(note)
        note.refresh_from_db()

        def locked_out(*args, **kwargs):
            raise OperationalError('lock timeout')

        monkeypatch.setattr(NoteImage.objects, 'select_for_update', locked_out)

        with pytest.raises(OperationalError):
            delete_forever(note)

        # A bucket delete can't be rolled back, so nothing was deleted yet.
        assert image.object_key in fake_storage.objects
        assert Note.objects.filter(pk=note.pk).exists()

    def test_an_upload_landing_during_the_delete_goes_once_it_commits(
        self, note, fake_storage, monkeypatch, django_capture_on_commit_callbacks
    ):
        pending = start(note, small_png()).image
        trash(note)
        note.refresh_from_db()
        real = fake_storage.delete_objects

        def delete_then_the_put_lands(keys):
            real(keys)
            fake_storage.seed(pending.object_key, b'late')

        monkeypatch.setattr(fake_storage, 'delete_objects', delete_then_the_put_lands)

        with django_capture_on_commit_callbacks() as callbacks:
            delete_forever(note)

        assert pending.object_key in fake_storage.objects  # not before the commit
        for callback in callbacks:
            callback()
        assert fake_storage.objects == {}

    def test_the_purge_deletes_the_images(self, note, fake_storage):
        with_original(add_image(note), fake_storage)
        trash(note)
        Note.objects.filter(pk=note.pk).update(deleted_at=timezone.now() - timedelta(days=31))

        purge_trash()

        assert fake_storage.objects == {} and not NoteImage.objects.exists()
        assert stored_bytes(note.user) == 0

    def test_the_purge_leaves_a_note_whose_files_cannot_go(self, note, funded_user, fake_storage):
        image = add_image(note)
        fine = create_note(funded_user, title='Fine')
        add_image(fine)
        trash(note)
        trash(fine)
        Note.objects.all().update(deleted_at=timezone.now() - timedelta(days=31))
        fake_storage.failing_deletes.add(image.object_key)

        purge_trash()

        assert list(Note.objects.values_list('pk', flat=True)) == [note.pk]
        assert stored_bytes(funded_user) == image.size_bytes

    def test_deleting_the_user_deletes_the_prefix(
        self, note, fake_storage, django_capture_on_commit_callbacks
    ):
        add_image(note)
        user_id = note.user_id

        with django_capture_on_commit_callbacks(execute=True):
            note.user.delete()

        assert fake_storage.deleted_prefixes == [f'notes/users/{user_id}/']
        assert fake_storage.objects == {}

    def test_a_failing_prefix_delete_tries_again(self, fake_storage, monkeypatch):
        fake_storage.failing_prefix_delete = True
        queued = []

        class Task:
            def get_backend(self):
                return type('Backend', (), {'supports_defer': False})()

            def enqueue(self, *args):
                queued.append(args)

        call = lifecycle.delete_user_storage.call
        monkeypatch.setattr(lifecycle, 'delete_user_storage', Task())

        call('00000000-0000-0000-0000-000000000001', 1)

        assert queued == [('00000000-0000-0000-0000-000000000001', 2)]
        call('00000000-0000-0000-0000-000000000001', 5)
        assert len(queued) == 1  # gave up


class TestDuplicate:
    def test_the_copy_has_its_own_images(self, note, fake_storage):
        shown = add_image(note, filename='a.png')
        add_image(note, filename='unused.png')
        set_text(note, shown)

        copy = duplicate(note, note.user)

        new = NoteImage.objects.get(note=copy)
        assert new.pk != shown.pk and new.filename == 'a.png'
        assert copy.content == f'![a.png](image:{new.pk})'
        assert fake_storage.objects[new.object_key] == fake_storage.objects[shown.object_key]
        assert new.object_key.startswith(f'notes/users/{note.user_id}/')
        assert stored_bytes(note.user) == 3 * shown.size_bytes
        note.refresh_from_db()
        assert note.content == f'![a.png](image:{shown.pk})'

    def test_deleting_the_original_leaves_the_copy_working(self, note, fake_storage):
        image = add_image(note)
        set_text(note, image)
        copy = duplicate(note, note.user)

        trash(note)
        note.refresh_from_db()
        delete_forever(note)

        assert NoteImage.objects.get(note=copy).object_key in fake_storage.objects

    def test_a_reference_in_other_case_is_rewritten_too(self, note):
        image = add_image(note)
        Note.objects.filter(pk=note.pk).update(content=f'![x](image:{str(image.pk).upper()})')
        note.refresh_from_db()

        copy = duplicate(note, note.user)

        assert str(NoteImage.objects.get(note=copy).pk) in copy.content

    def test_paused_storage_refuses_and_charges_nothing(self, note, fake_storage):
        image = add_image(note)
        set_text(note, image)
        freeze(note.user)
        objects, notes, credits = (
            set(fake_storage.objects),
            Note.objects.count(),
            balance(note.user),
        )

        with pytest.raises(StorageFrozenError):
            duplicate(note, note.user)

        assert set(fake_storage.objects) == objects
        assert Note.objects.count() == notes and balance(note.user) == credits

    def test_paused_storage_copies_a_note_without_images(self, note):
        freeze(note.user)

        assert duplicate(note, note.user).pk != note.pk

    def test_too_few_credits_leaves_no_copied_file(self, note, fake_storage, config):
        from apps.billing.services import InsufficientCreditsError, spend_credits

        image = add_image(note)
        set_text(note, image)
        config.free_notes = 0
        config.save()
        spend_credits(note.user, balance(note.user), description='drain', source='test')

        with pytest.raises(InsufficientCreditsError):
            duplicate(note, note.user)

        assert set(fake_storage.objects) == {image.object_key}
        assert Note.objects.count() == 1

    def test_a_copy_that_fails_leaves_nothing(self, note, fake_storage, monkeypatch):
        from botocore.exceptions import ClientError

        first, second = add_image(note), add_image(note)
        set_text(note, first, second)
        real = fake_storage.copy_object
        calls = []

        def flaky(source, destination):
            calls.append(destination)
            if len(calls) == 2:
                raise ClientError({'Error': {'Code': 'InternalError'}}, 'CopyObject')
            real(source, destination)

        monkeypatch.setattr(fake_storage, 'copy_object', flaky)

        with pytest.raises(ImageStorageError):
            duplicate(note, note.user)

        assert set(fake_storage.objects) == {first.object_key, second.object_key}
        assert Note.objects.count() == 1

    def test_an_image_gone_from_the_bucket_is_left_out(self, note, fake_storage):
        image = add_image(note)
        set_text(note, image)
        del fake_storage.objects[image.object_key]

        copy = duplicate(note, note.user)

        assert not NoteImage.objects.filter(note=copy).exists()

    def test_a_copy_of_a_shrunk_image_has_no_original(self, note, fake_storage):
        image = with_original(add_image(note, big_png()), fake_storage)
        set_text(note, image)

        copy = duplicate(note, note.user)

        new = NoteImage.objects.get(note=copy)
        assert new.kept_file_key == '' and new.shrink == {'state': 'kept'}

    def test_the_dialog_says_how_many_images(self, web, note, config):
        first, second = add_image(note), add_image(note)
        set_text(note, first, second)
        config.free_notes = 0
        config.save()

        for url in (reverse('notes:note', args=[note.pk]), reverse('notes:list')):
            html = web.get(url).content.decode()
            assert 'Its 2 images are copied too, and count toward your storage.' in html, url

    def test_one_image_reads_in_the_singular(self, web, note, config):
        set_text(note, add_image(note))
        config.free_notes = 0
        config.save()

        html = web.get(reverse('notes:note', args=[note.pk])).content.decode()

        assert 'Its 1 image is copied too, and counts toward your storage.' in html

    def test_the_web_refuses_while_paused(self, web, note):
        set_text(note, add_image(note))
        freeze(note.user)

        response = web.post(reverse('notes:duplicate', args=[note.pk]), follow=True)

        assert 'Image storage is paused' in response.content.decode()
        assert Note.objects.count() == 1


class TestDuplicateShared:
    @pytest.fixture
    def theirs(self, other_user):
        source = make_note(other_user, title='Shared')
        image = add_image(source)
        set_text(source, image)
        return source, image, make_link(source)

    def test_the_images_land_in_the_visitors_account(self, funded_user, theirs, fake_storage):
        source, image, link = theirs

        copy = duplicate_shared(link, funded_user)

        new = NoteImage.objects.get(note=copy)
        assert new.user == funded_user
        assert new.object_key.startswith(f'notes/users/{funded_user.pk}/')
        assert stored_bytes(funded_user) == image.size_bytes
        assert stored_bytes(source.user) == image.size_bytes
        assert str(new.pk) in copy.content

    def test_a_paused_visitor_is_refused(self, funded_user, theirs):
        freeze(funded_user)

        with pytest.raises(StorageFrozenError):
            duplicate_shared(theirs[2], funded_user)

        assert not Note.objects.filter(user=funded_user).exists()

    def test_a_paused_owner_gives_the_text_only(self, funded_user, theirs):
        source, image, link = theirs
        freeze(source.user)

        copy = duplicate_shared(link, funded_user)

        assert not NoteImage.objects.filter(note=copy).exists()
        assert copy.content == source.content

    def test_a_dead_link_copies_nothing(self, funded_user, theirs, fake_storage):
        source, image, link = theirs
        link.revoked_at = timezone.now()
        link.save()

        with pytest.raises(LinkUnavailableError):
            duplicate_shared(link, funded_user)

        assert set(fake_storage.objects) == {image.object_key}

    def test_a_link_revoked_while_copying_leaves_nothing(
        self, funded_user, theirs, fake_storage, monkeypatch
    ):
        source, image, link = theirs
        real = fake_storage.copy_object

        def revoke_then_copy(src, dst):
            type(link).objects.filter(pk=link.pk).update(revoked_at=timezone.now())
            real(src, dst)

        monkeypatch.setattr(fake_storage, 'copy_object', revoke_then_copy)

        with pytest.raises(LinkUnavailableError):
            duplicate_shared(link, funded_user)

        assert set(fake_storage.objects) == {image.object_key}
        assert not Note.objects.filter(user=funded_user).exists()

    def test_the_shared_page_button(self, web, funded_user, theirs):
        _, _, link = theirs

        web.post(reverse('n:duplicate', args=[link.code]), {'confirm_cost': '0'})

        assert NoteImage.objects.filter(user=funded_user).count() == 1

    def test_without_storage_the_text_is_copied(self, funded_user, theirs, unconfigured):
        _, _, link = theirs

        copy = duplicate_shared(link, funded_user)

        assert copy.title == 'Shared'
        assert storage.is_configured() is False
        assert not NoteImage.objects.filter(note=copy).exists()
