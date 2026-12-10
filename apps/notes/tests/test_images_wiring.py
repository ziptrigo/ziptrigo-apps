"""How the images of notes are wired in (issue #407): the admin, the system check and the
database defaults."""

from typing import Any

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from ..checks import check_notes_storage_configuration
from ..models import NoteImage, NotesAccount, NotesSettings
from ..services import create_note
from .factories import make_user
from .images_support import add_image

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def superuser(client):
    admin = make_user(is_staff=True, is_superuser=True, email='root@example.com')
    client.force_login(admin)
    return admin


@pytest.fixture
def image(funded_user):
    note = create_note(funded_user, title='Findable note')
    picture = add_image(note, filename='findable.png')
    NoteImage.objects.filter(pk=picture.pk).update(
        file_key='notes/users/secret-key',
        kept_file_key='notes/users/secret-original',
        kept_until=timezone.now(),
    )
    return NoteImage.objects.get(pk=picture.pk)


class TestAdmin:
    def test_the_list_and_the_search(self, client, superuser, image):
        url = reverse('admin:notes_noteimage_changelist')

        page = client.get(url, {'q': 'findable'}).content.decode()

        assert 'findable.png' in page

    def test_no_object_key_is_shown(self, client, superuser, image):
        for url in (
            reverse('admin:notes_noteimage_changelist'),
            reverse('admin:notes_noteimage_change', args=[image.pk]),
            reverse('admin:notes_note_change', args=[image.note_id]),
        ):
            page = client.get(url)

            assert page.status_code == 200, url
            assert 'secret-key' not in page.content.decode()
            assert 'secret-original' not in page.content.decode()

    @pytest.mark.parametrize('query', ['file_key__startswith', 'kept_file_key__startswith'])
    def test_a_key_cannot_be_filtered_on(self, client, superuser, image, query):
        response = client.get(reverse('admin:notes_noteimage_changelist'), {query: 'notes/'})

        assert response.status_code == 400

    @pytest.mark.parametrize('value', ['shrunk', 'pending', 'none'])
    def test_the_shrink_filter(self, client, superuser, image, value):
        url = reverse('admin:notes_noteimage_changelist')

        assert client.get(url, {'shrink': value}).status_code == 200

    def test_nothing_can_be_added_or_deleted(self, client, superuser, image):
        assert client.get(reverse('admin:notes_noteimage_add')).status_code == 403
        assert (
            client.get(reverse('admin:notes_noteimage_delete', args=[image.pk])).status_code == 403
        )

    def test_the_account_list_and_the_settings(self, client, superuser, image):
        assert client.get(reverse('admin:notes_notesaccount_changelist')).status_code == 200
        row = NotesSettings.load()
        page = client.get(reverse('admin:notes_notessettings_change', args=[row.pk])).content
        for name in ('max_image_bytes', 'max_images_per_note', 'allowed_image_types'):
            assert name.encode() in page

    def test_deleting_the_user_is_not_blocked(self, client, superuser, image):
        url = reverse('admin:accounts_user_delete', args=[image.user_id])

        page = client.get(url).content.decode()

        assert 'would require deleting' not in page
        assert "doesn't have permission to delete" not in page

    def test_an_unknown_type_is_refused(self):
        from django.core.exceptions import ValidationError

        row = NotesSettings.load()
        row.allowed_image_types = 'image/png,image/svg+xml'

        with pytest.raises(ValidationError):
            row.full_clean()


class TestCheck:
    @pytest.mark.parametrize(
        'bucket, key, secret, warns',
        [
            ('', '', '', False),
            ('b', 'k', 's', False),
            ('b', '', '', True),
            ('', 'k', 's', True),
            ('b', 'k', '', True),
        ],
    )
    def test_a_partial_configuration_warns(self, settings, bucket, key, secret, warns):
        settings.NOTES_S3_BUCKET = bucket
        settings.NOTES_AWS_ACCESS_KEY_ID = key
        settings.NOTES_AWS_SECRET_ACCESS_KEY = secret

        found = check_notes_storage_configuration()

        assert [item.id for item in found] == (['notes.W001'] if warns else [])


class TestDatabaseDefaults:
    """The previous release's container keeps inserting while the migration runs."""

    @pytest.mark.parametrize(
        'model, name',
        [
            (NotesAccount, 'shrink_new_images'),
            (NotesAccount, 'stored_bytes'),
            (NotesAccount, 'accrued'),
            (NotesAccount, 'billed_days'),
            (NotesSettings, 'max_image_bytes'),
            (NotesSettings, 'max_images_per_note'),
            (NotesSettings, 'allowed_image_types'),
        ],
    )
    def test_every_new_column_has_one(self, model: Any, name: str):
        assert model._meta.get_field(name).has_db_default()

    @pytest.mark.parametrize('name', ['last_billed_at', 'frozen_at'])
    def test_the_others_may_be_empty(self, name):
        model: Any = NotesAccount

        assert model._meta.get_field(name).null

    def test_an_account_inserted_the_old_way(self, user):
        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO notes_notesaccount (user_id, created_at) VALUES (%s, %s)',
                [user.pk.hex, timezone.now()],
            )

        account = NotesAccount.objects.get(user=user)

        assert account.stored_bytes == 0 and account.shrink_new_images is True
