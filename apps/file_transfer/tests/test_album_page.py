"""The photo album page (issue #491): what a recipient sees, and what nobody may see before the
password: no photo, name, count or address."""

from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone

from ..models import AlbumPhoto, AlbumPhotoStatus, Transfer, TransferFile, TransferStatus
from ..services import album
from ..services.password import hash_password
from .support import new_user

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

READY = AlbumPhotoStatus.READY


def _file(transfer, name, *, status=READY, photo_type='image/jpeg', **photo):
    file = TransferFile.objects.create(
        transfer=transfer,
        name=name,
        size=2048,
        part_size_bytes=2048,
        uploaded=True,
        photo_type=photo_type,
        preview_type=photo_type or 'text/plain',
    )
    if photo_type:
        position = AlbumPhoto.objects.filter(file__transfer=transfer).count()
        AlbumPhoto.objects.create(
            file=file, position=position, status=status, **{'width': 40, 'height': 30, **photo}
        )
    return file


@pytest.fixture
def sent_album(draft_transfer, fake_storage) -> Transfer:
    """A sent album of two photos and a text file, in the order b, a."""
    _file(
        draft_transfer,
        'b-beach.jpg',
        taken_at='2026-06-14T21:05:00',
        info={
            'camera': 'NIKON Z 6',
            'lens': '24-70mm',
            'exposure_time': '1/500',
            'f_number': 8.0,
            'iso': 100,
            'focal_length': 35.0,
        },
        has_location=True,
    )
    _file(draft_transfer, 'a-dunes.jpg', taken_at='2026-06-15T09:00:00')
    _file(draft_transfer, 'secret-notes.txt', photo_type='')
    Transfer.objects.filter(pk=draft_transfer.pk).update(
        is_album=True,
        album_sort='manual',
        status=TransferStatus.ACTIVE,
        completed_at=timezone.now(),
        title='Algarve',
    )
    draft_transfer.refresh_from_db()
    return draft_transfer


def _lock(transfer, password='sesame'):
    Transfer.objects.filter(pk=transfer.pk).update(password_hash=hash_password(password))
    transfer.refresh_from_db()


def _page(transfer, photo=None):
    url = reverse('t:download', args=[transfer.slug])
    return f'{url}?photo={photo}' if photo else url


def _photo(transfer, name) -> TransferFile:
    return transfer.files.get(name=name)


def _copies(transfer):
    file = _photo(transfer, 'b-beach.jpg')
    return [
        reverse('t:album', args=[transfer.slug]),
        reverse('t:album-thumb', args=[transfer.slug, file.pk]),
        reverse('t:album-low', args=[transfer.slug, file.pk]),
    ]


class TestPage:
    def test_shows_the_photos_and_never_the_other_files(self, client, sent_album):
        response = client.get(_page(sent_album))
        html = response.content.decode()
        assert response.status_code == 200
        assert 'Algarve' in html and '2 photos' in html
        assert 'secret-notes.txt' not in html
        assert [p['name'] for p in response.context['album']['photos']] == [
            'b-beach.jpg',
            'a-dunes.jpg',
        ]

    def test_an_ordinary_transfer_keeps_its_page(self, client, sent_album):
        Transfer.objects.filter(pk=sent_album.pk).update(is_album=False)
        html = client.get(_page(sent_album)).content.decode()
        assert 'secret-notes.txt' in html and 'album-data' not in html
        for url in _copies(sent_album):
            assert client.get(url).status_code == 404

    def test_the_sender_sees_the_banner_and_no_password(self, client, sent_album):
        _lock(sent_album)
        client.force_login(sent_album.owner)
        response = client.get(_page(sent_album))
        assert 'data-owner-banner' in response.content.decode()
        assert 'no-store' in response['Cache-Control']
        assert response.context['album']['photos']

    def test_an_ended_album_shows_nothing(self, client, sent_album):
        Transfer.objects.filter(pk=sent_album.pk).update(status=TransferStatus.DISABLED)
        assert client.get(_page(sent_album)).status_code == 404
        for url in _copies(sent_album):
            assert client.get(url).status_code == 404

    def test_the_queries_dont_grow_with_the_photos(
        self, client, sent_album, django_assert_max_num_queries
    ):
        for number in range(20):
            _file(sent_album, f'{number}.jpg')
        with django_assert_max_num_queries(8):
            client.get(_page(sent_album))


class TestPassword:
    def test_nothing_of_the_photos_before_it_is_entered(self, client, sent_album):
        _lock(sent_album)
        photo = _photo(sent_album, 'b-beach.jpg')
        response = client.get(_page(sent_album))
        html = response.content.decode()
        assert response.status_code == 200
        assert 'Algarve' in html
        for hidden in (
            'b-beach',
            'a-dunes',
            'secret',
            '2 photos',
            str(photo.pk),
            'NIKON',
            '/album/',
        ):
            assert hidden not in html
        assert response.context['album'] is None

    def test_an_untitled_album_doesnt_name_a_file(self, client, sent_album):
        # `display_name` would.
        _lock(sent_album)
        Transfer.objects.filter(pk=sent_album.pk).update(title='')
        html = client.get(_page(sent_album)).content.decode()
        assert 'Photo album' in html
        assert not any(name in html for name in ('b-beach', 'a-dunes', 'secret'))

    def test_the_calls_are_refused(self, client, sent_album):
        _lock(sent_album)
        for url in _copies(sent_album):
            response = client.get(url)
            assert (response.status_code, response.content) == (403, b'')

    def test_the_link_to_a_photo_goes_through_it(self, client, sent_album):
        _lock(sent_album)
        photo = _photo(sent_album, 'a-dunes.jpg').pk
        action = f'{reverse("t:unlock", args=[sent_album.slug])}?photo={photo}'
        assert f'action="{action}"' in client.get(_page(sent_album, photo)).content.decode()

        wrong = client.post(action, {'password': 'nope'})
        assert wrong.status_code == 422
        assert f'action="{action}"' in wrong.content.decode()

        right = client.post(action, {'password': 'sesame'})
        assert right['Location'] == _page(sent_album, photo)
        assert client.get(_copies(sent_album)[1]).status_code == 302

    def test_a_visitor_already_let_in_is_not_checked_again(self, client, sent_album):
        # The password was entered in another tab.
        _lock(sent_album)
        photo = _photo(sent_album, 'a-dunes.jpg').pk
        action = f'{reverse("t:unlock", args=[sent_album.slug])}?photo={photo}'
        client.post(action, {'password': 'sesame'})
        again = client.post(action, {'password': 'wrong'})
        assert (again.status_code, again['Location']) == (302, _page(sent_album, photo))

    @pytest.mark.parametrize('photo', ['', 'x', '"><script>', '//evil.example'])
    def test_a_photo_that_is_no_id_is_dropped(self, client, sent_album, photo):
        _lock(sent_album)
        response = client.post(
            f'{reverse("t:unlock", args=[sent_album.slug])}?photo={photo}', {'password': 'sesame'}
        )
        assert response['Location'] == _page(sent_album)


class TestState:
    def _photos(self, client, transfer):
        body = client.get(reverse('t:album', args=[transfer.slug])).json()
        return body, {photo['name']: photo for photo in body['photos']}

    def test_facts_without_a_place(self, client, sent_album):
        response = client.get(reverse('t:album', args=[sent_album.slug]))
        assert 'no-store' in response['Cache-Control']
        assert 'location' not in response.content.decode()
        body, photos = self._photos(client, sent_album)
        beach = photos['b-beach.jpg']
        assert beach['taken'] == 'Jun 14, 2026, 9:05 PM'
        assert (beach['camera'], beach['lens']) == ('NIKON Z 6', '24-70mm')
        assert beach['exposure'] == '1/500 s, f/8, ISO 100, 35 mm'
        assert (beach['width'], beach['height'], beach['state']) == (40, 30, 'ready')
        dunes = photos['a-dunes.jpg']
        assert (dunes['camera'], dunes['exposure']) == ('', '')

    def test_the_orders_and_the_cover(self, client, sent_album):
        body, photos = self._photos(client, sent_album)
        beach, dunes = photos['b-beach.jpg']['id'], photos['a-dunes.jpg']['id']
        assert [p['id'] for p in body['photos']] == [beach, dunes]
        assert body['orders'] == {'taken': [beach, dunes], 'name': [dunes, beach]}
        assert body['cover'] == beach

    def test_a_cover_that_cant_be_shown_gives_way(self, client, sent_album):
        bad = _file(sent_album, 'bad.jpg', status=AlbumPhotoStatus.UNAVAILABLE)
        Transfer.objects.filter(pk=sent_album.pk).update(cover_file=bad)
        body, photos = self._photos(client, sent_album)
        assert body['cover'] == photos['b-beach.jpg']['id']

    def test_states(self, client, sent_album):
        _file(sent_album, 'wait.jpg', status=AlbumPhotoStatus.PENDING)
        _file(sent_album, 'bad.jpg', status=AlbumPhotoStatus.UNAVAILABLE)
        _, photos = self._photos(client, sent_album)
        assert photos['wait.jpg']['state'] == 'preparing'
        assert photos['bad.jpg']['state'] == 'none'


class TestImages:
    @pytest.mark.parametrize('size', ['thumb', 'low'])
    def test_redirects_to_the_copy_only(self, client, sent_album, size):
        file = _photo(sent_album, 'b-beach.jpg')
        response = client.get(reverse(f't:album-{size}', args=[sent_album.slug, file.pk]))
        key = getattr(album, f'{size}_key')(sent_album.pk, file.pk)
        assert response.status_code == 302
        assert key in response['Location']
        assert response['Cache-Control'] == 'private, max-age=600'
        assert response['X-Robots-Tag'] == 'noindex, nofollow'

    def test_nothing_for_what_has_no_copy(self, client, sent_album):
        waiting = _file(sent_album, 'wait.jpg', status=AlbumPhotoStatus.PENDING)
        other = _photo(sent_album, 'secret-notes.txt')
        for file_id in (waiting.pk, other.pk, uuid4()):
            for size in ('thumb', 'low'):
                url = reverse(f't:album-{size}', args=[sent_album.slug, file_id])
                assert client.get(url).status_code == 404

    def test_looking_counts_as_nothing(self, client, sent_album):
        Transfer.objects.filter(pk=sent_album.pk).update(max_downloads=1)
        for url in [_page(sent_album), *_copies(sent_album)]:
            client.get(url)
        sent_album.refresh_from_db()
        assert sent_album.download_events.count() == 0
        assert sent_album.status == TransferStatus.ACTIVE

    def test_rate_limit(self, client, sent_album, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'FT_ALBUM_VIEW_IP': (1, 60)}
        url = _copies(sent_album)[1]
        assert client.get(url).status_code == 302
        limited = client.get(url)
        assert limited.status_code == 429
        assert limited['Retry-After']


@pytest.mark.parametrize('name', ['b-beach.jpg', 'secret-notes.txt'])
@pytest.mark.parametrize('signed_in', [None, 'owner', 'stranger'])
def test_no_file_of_an_album_can_be_previewed(client, sent_album, name, signed_in):
    if signed_in:
        client.force_login(sent_album.owner if signed_in == 'owner' else new_user())
    args = [sent_album.slug, _photo(sent_album, name).pk]
    for route in ('preview', 'preview-status', 'preview-full'):
        assert client.get(reverse(f't:{route}', args=args)).status_code == 404
    assert client.get(reverse('t:preview-page', args=[*args, 1])).status_code == 404
