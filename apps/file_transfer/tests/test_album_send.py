"""Photo albums (issue #491), the send page: the order and the cover, the sender's choices and the
endpoints that save them, sending, and what the dashboard and the sent page say."""

import json
from datetime import timedelta
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .. import services
from ..models import (
    AlbumPhoto,
    AlbumPhotoStatus,
    Transfer,
    TransferFile,
    TransferStatus,
)
from ..services import album, album_choices
from . import album_images as images
from .support import new_user

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def albums_on(ft_settings):
    ft_settings.albums_enabled = True
    ft_settings.save()
    return ft_settings


@pytest.fixture
def draft(draft_transfer, albums_on):
    return draft_transfer


@pytest.fixture
def album_draft(draft):
    services.set_album(draft, True)
    return draft


@pytest.fixture
def web(client, funded_user):
    client.force_login(funded_user)
    return client


@pytest.fixture
def run_queue(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def _photo_file(transfer, name, *, taken='', status=AlbumPhotoStatus.PENDING, uploaded=True):
    """A finished upload of a photo with its album row, written directly (no worker)."""
    file = TransferFile.objects.create(
        transfer=transfer,
        name=name,
        size=100,
        part_size_bytes=100,
        uploaded=uploaded,
        photo_type='image/jpeg',
    )
    position = AlbumPhoto.objects.filter(file__transfer=transfer).count()
    AlbumPhoto.objects.create(file=file, position=position, taken_at=taken, status=status)
    return file


def _other_file(transfer, name='notes.txt'):
    return TransferFile.objects.create(
        transfer=transfer, name=name, size=50, part_size_bytes=50, uploaded=True
    )


def _fresh(transfer) -> Transfer:
    return Transfer.objects.get(pk=transfer.pk)


def _names(transfer, sort=None) -> list[str]:
    return [str(photo.file.name) for photo in album_choices.ordered_photos(_fresh(transfer), sort)]


def _url(name, *args):
    return reverse(f'file_transfer:{name}', args=args)


def _post(client, name, transfer, body):
    return client.post(_url(name, transfer.pk), json.dumps(body), content_type='application/json')


# -- Order and cover -------------------------------------------------------------------------------


class TestOrder:
    def test_date_taken_puts_the_undated_last_by_name(self, album_draft):
        _photo_file(album_draft, 'b-undated.jpg')
        _photo_file(album_draft, 'late.jpg', taken='2026-05-02T10:00:00')
        _photo_file(album_draft, 'A-undated.jpg')
        _photo_file(album_draft, 'early.jpg', taken='2026-05-01T10:00:00')
        assert _names(album_draft, 'taken') == [
            'early.jpg',
            'late.jpg',
            'A-undated.jpg',
            'b-undated.jpg',
        ]

    def test_name_ignores_case_and_reads_numbers_as_numbers(self, album_draft):
        for name in ('IMG_10.jpg', 'img_9.jpg', 'IMG_100.jpg', 'beach.jpg', '2.jpg', '10.jpg'):
            _photo_file(album_draft, name)
        assert _names(album_draft, 'name') == [
            '2.jpg',
            '10.jpg',
            'beach.jpg',
            'img_9.jpg',
            'IMG_10.jpg',
            'IMG_100.jpg',
        ]

    def test_choosing_manual_freezes_the_order_shown(self, album_draft):
        _photo_file(album_draft, 'b.jpg')
        _photo_file(album_draft, 'a.jpg')
        album_choices.set_sort(album_draft, 'name')
        album_choices.set_sort(album_draft, 'manual')
        assert _fresh(album_draft).album_sort == 'manual'
        assert _names(album_draft) == ['a.jpg', 'b.jpg']

    def test_a_photo_uploaded_while_manual_goes_last(self, album_draft, fake_storage, run_queue):
        _photo_file(album_draft, 'b.jpg')
        _photo_file(album_draft, 'c.jpg')
        album_choices.set_sort(album_draft, 'manual')
        content = images.jpeg()
        with run_queue():
            file = services.add_file(album_draft, 'a.jpg', len(content), storage=fake_storage)
            fake_storage.seed_object(file.storage_key, len(content), content)
            services.complete_file_upload(
                file, [{'PartNumber': 1, 'ETag': 'e'}], storage=fake_storage
            )
        assert _names(album_draft) == ['b.jpg', 'c.jpg', 'a.jpg']

    def test_a_new_order_ties_nothing_and_ignores_strangers(self, album_draft):
        first = _photo_file(album_draft, 'a.jpg')
        _photo_file(album_draft, 'b.jpg')
        third = _photo_file(album_draft, 'c.jpg')
        _photo_file(album_draft, 'd.jpg')
        other = _other_file(album_draft)
        album_choices.set_order(album_draft, [third.pk, other.pk, uuid4(), first.pk, third.pk])
        assert _fresh(album_draft).album_sort == 'manual'
        assert _names(album_draft) == ['c.jpg', 'a.jpg', 'b.jpg', 'd.jpg']
        positions = AlbumPhoto.objects.values_list('position', flat=True)
        assert sorted(positions) == [0, 1, 2, 3]

    def test_the_cover_is_the_chosen_photo_else_the_first(self, album_draft):
        _photo_file(album_draft, 'a.jpg')
        second = _photo_file(album_draft, 'b.jpg')

        def cover():
            transfer = _fresh(album_draft)
            photo = album_choices.cover_photo(transfer, album_choices.ordered_photos(transfer))
            assert photo is not None
            return str(photo.file.name)

        assert cover() == 'a.jpg'
        album_choices.set_cover(album_draft, second.pk)
        assert cover() == 'b.jpg'
        album_choices.set_cover(album_draft, None)
        assert cover() == 'a.jpg'

    def test_the_first_cover_is_a_photo_that_can_be_shown(self, album_draft):
        _photo_file(album_draft, 'a.jpg', status=AlbumPhotoStatus.UNAVAILABLE)
        second = _photo_file(album_draft, 'b.jpg')

        assert album_choices.draft_album(_fresh(album_draft)).cover == second.pk

        AlbumPhoto.objects.filter(file=second).update(status=AlbumPhotoStatus.UNAVAILABLE)
        photos = album_choices.ordered_photos(album_draft)
        assert album_choices.cover_photo(_fresh(album_draft), photos) == photos[0]

    def test_removing_the_cover_falls_back_to_the_first(self, album_draft, fake_storage):
        _photo_file(album_draft, 'a.jpg')
        second = _photo_file(album_draft, 'b.jpg')
        album_choices.set_cover(album_draft, second.pk)
        services.remove_file(second, storage=fake_storage)
        assert _fresh(album_draft).cover_file_id is None
        assert [tile.name for tile in album_choices.draft_album(_fresh(album_draft)).photos] == [
            'a.jpg'
        ]

    def test_only_a_photo_of_this_album_can_be_the_cover(self, album_draft):
        other = _other_file(album_draft)
        with pytest.raises(ValidationError, match='Choose a photo'):
            album_choices.set_cover(album_draft, other.pk)


class TestChoices:
    @pytest.mark.parametrize(
        'change',
        [
            lambda t: album_choices.set_sort(t, 'name'),
            lambda t: album_choices.set_order(t, []),
            lambda t: album_choices.set_cover(t, None),
            lambda t: album_choices.set_quality(t, 'low'),
        ],
    )
    @pytest.mark.parametrize(
        'spoil, message',
        [
            (dict(status=TransferStatus.ACTIVE), 'already been sent'),
            (dict(is_album=False), 'Tick Photo album'),
        ],
    )
    def test_refused_once_sent_or_unticked(self, album_draft, change, spoil, message):
        Transfer.objects.filter(pk=album_draft.pk).update(**spoil)
        with pytest.raises(ValidationError, match=message):
            change(album_draft)

    def test_refused_while_switched_off(self, album_draft, albums_on):
        albums_on.albums_enabled = False
        albums_on.save()
        with pytest.raises(ValidationError, match='not available'):
            album_choices.set_quality(album_draft, 'low')

    @pytest.mark.parametrize(
        'change',
        [
            lambda t: album_choices.set_sort(t, 'colour'),
            lambda t: album_choices.set_quality(t, 'medium'),
        ],
    )
    def test_refuses_an_unknown_value(self, album_draft, change):
        with pytest.raises(ValidationError):
            change(album_draft)

    def test_a_change_keeps_the_draft_alive(self, album_draft):
        old = timezone.now() - timedelta(hours=20)
        Transfer.objects.filter(pk=album_draft.pk).update(last_activity_at=old)
        album_choices.set_quality(album_draft, 'low')
        fresh = _fresh(album_draft)
        assert fresh.album_quality == 'low'
        assert fresh.last_activity_at > old

    def test_the_draft_as_the_page_shows_it(self, album_draft):
        _photo_file(album_draft, 'a.jpg', status=AlbumPhotoStatus.READY)
        _photo_file(album_draft, 'b.jpg', status=AlbumPhotoStatus.BUILDING)
        _photo_file(album_draft, 'c.jpg', status=AlbumPhotoStatus.UNAVAILABLE)
        _photo_file(album_draft, 'd.jpg', status=AlbumPhotoStatus.FAILED)
        _photo_file(album_draft, 'e.jpg', status=AlbumPhotoStatus.FAILED)
        AlbumPhoto.objects.filter(file__name='e.jpg').update(attempts=album.MAX_ATTEMPTS)
        _photo_file(album_draft, 'unfinished.jpg', uploaded=False, status='unavailable')
        _other_file(album_draft)
        TransferFile.objects.create(
            transfer=album_draft,
            name='no-row.jpg',
            size=1,
            part_size_bytes=1,
            uploaded=True,
            photo_type='image/png',
        )
        AlbumPhoto.objects.filter(file__name__in=['a.jpg', 'c.jpg']).update(has_location=True)
        AlbumPhoto.objects.filter(file__name='unfinished.jpg').delete()

        state = album_choices.draft_album(_fresh(album_draft))

        assert [(tile.name, tile.state) for tile in state.photos] == [
            ('a.jpg', 'ready'),
            ('b.jpg', 'preparing'),
            ('c.jpg', 'none'),
            ('d.jpg', 'preparing'),  # Tried again by itself.
            ('e.jpg', 'none'),
            ('no-row.jpg', 'preparing'),
        ]
        assert state.location_count == 1
        assert state.cover == state.photos[0].file_id


# -- Endpoints -------------------------------------------------------------------------------------

_WRITES = [
    ('send-album-toggle', {'on': True}),
    ('send-album-sort', {'sort': 'name'}),
    ('send-album-order', {'file_ids': []}),
    ('send-album-cover', {'file_id': None}),
    ('send-album-quality', {'quality': 'low'}),
]


class TestEndpoints:
    def test_each_choice_is_saved_and_answers_the_album(self, web, draft):
        first = _photo_file(draft, 'b.jpg', status=AlbumPhotoStatus.READY)
        second = _photo_file(draft, 'a.jpg')
        response = _post(web, 'send-album-toggle', draft, {'on': True})
        assert response.status_code == 200
        assert response.json()['album'] is True

        assert _post(web, 'send-album-sort', draft, {'sort': 'name'}).json()['sort'] == 'name'
        data = _post(
            web, 'send-album-order', draft, {'file_ids': [str(first.pk), str(second.pk)]}
        ).json()
        assert (data['sort'], [p['name'] for p in data['photos']]) == ('manual', ['b.jpg', 'a.jpg'])
        data = _post(web, 'send-album-cover', draft, {'file_id': str(second.pk)}).json()
        assert data['cover'] == str(second.pk)
        data = _post(web, 'send-album-quality', draft, {'quality': 'low'}).json()
        assert data['quality'] == 'low'

        assert web.get(_url('send-album', draft.pk)).json() == data
        data = _post(web, 'send-album-toggle', draft, {'on': False}).json()
        assert data['album'] is False
        assert _fresh(draft).is_album is False

    @pytest.mark.parametrize(
        'name, body',
        [
            ('send-album-toggle', {'on': 'yes'}),
            ('send-album-toggle', []),
            ('send-album-sort', {'sort': 'colour'}),
            ('send-album-order', {'file_ids': 'all'}),
            ('send-album-cover', {}),
            ('send-album-cover', {'file_id': 'x'}),
            ('send-album-quality', {'quality': 'medium'}),
        ],
    )
    def test_refuses_a_bad_value(self, web, album_draft, name, body):
        response = _post(web, name, album_draft, body)
        assert response.status_code == 422
        assert response.json()['error']

    @pytest.mark.parametrize('name, body', _WRITES)
    def test_another_users_draft_is_a_404(self, client, album_draft, name, body):
        client.force_login(new_user(email='else@example.com'))
        assert _post(client, name, album_draft, body).status_code == 404
        assert client.get(_url('send-album', album_draft.pk)).status_code == 404

    @pytest.mark.parametrize('name, body', _WRITES)
    def test_a_sent_transfer_is_a_404(self, web, album_draft, name, body):
        Transfer.objects.filter(pk=album_draft.pk).update(status=TransferStatus.ACTIVE)
        assert _post(web, name, album_draft, body).status_code == 404
        assert web.get(_url('send-album', album_draft.pk)).status_code == 404

    @pytest.mark.parametrize('name, body', _WRITES)
    def test_refused_while_switched_off(self, web, draft_transfer, name, body):
        response = _post(web, name, draft_transfer, body)
        assert (response.status_code, response.json()) == (
            422,
            {'error': album.NOT_AVAILABLE_MESSAGE},
        )
        assert web.get(_url('send-album', draft_transfer.pk)).status_code == 422

    @pytest.mark.parametrize('name, body', _WRITES)
    def test_signed_out_is_sent_to_sign_in(self, client, album_draft, name, body):
        assert _post(client, name, album_draft, body).status_code == 302

    def test_changes_need_a_csrf_token(self, funded_user, album_draft):
        from django.test import Client

        strict = Client(enforce_csrf_checks=True)
        strict.force_login(funded_user)
        response = _post(strict, 'send-album-quality', album_draft, {'quality': 'low'})
        assert response.status_code == 403

    @pytest.mark.parametrize(
        'rule, name, body',
        [
            ('FT_ALBUM_TOGGLE_USER', 'send-album-toggle', {'on': True}),
            ('FT_ALBUM_EDIT_USER', 'send-album-quality', {'quality': 'low'}),
            ('FT_ALBUM_STATE_USER', 'send-album', None),
        ],
    )
    def test_rate_limits(self, web, album_draft, settings, ratelimit_clock, rule, name, body):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = settings.RATELIMIT_RULES | {rule: (2, 60)}

        def call():
            if body is None:
                return web.get(_url(name, album_draft.pk))
            return _post(web, name, album_draft, body)

        assert [call().status_code for _ in range(3)] == [200, 200, 429]
        assert int(call()['Retry-After']) > 0

    def test_a_bad_value_spends_nothing(self, web, album_draft, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = settings.RATELIMIT_RULES | {'FT_ALBUM_EDIT_USER': (1, 60)}
        _post(web, 'send-album-quality', album_draft, {'quality': 'medium'})
        response = _post(web, 'send-album-quality', album_draft, {'quality': 'low'})
        assert response.status_code == 200

    def test_the_thumbnail_redirects_once_ready(self, web, album_draft, fake_storage):
        file = _photo_file(album_draft, 'a.jpg')
        url = _url('send-album-thumb', album_draft.pk, file.pk)
        assert web.get(url).status_code == 404

        AlbumPhoto.objects.update(status=AlbumPhotoStatus.READY)
        response = web.get(url)
        assert response.status_code == 302
        assert response['Cache-Control'] == 'private, max-age=600'
        key = album.thumb_key(album_draft.pk, file.pk)
        assert fake_storage.get_url_calls == [(key, 'inline', 'image/webp')]

    def test_the_thumbnail_is_the_owners_only(self, client, web, album_draft, fake_storage):
        file = _photo_file(album_draft, 'a.jpg', status=AlbumPhotoStatus.READY)
        client.force_login(new_user(email='else@example.com'))
        url = _url('send-album-thumb', album_draft.pk, file.pk)
        assert client.get(url).status_code == 404

    def test_thumbnails_have_their_own_limit(
        self, web, album_draft, fake_storage, settings, ratelimit_clock
    ):
        file = _photo_file(album_draft, 'a.jpg', status=AlbumPhotoStatus.READY)
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = settings.RATELIMIT_RULES | {'FT_ALBUM_THUMB_USER': (1, 60)}
        url = _url('send-album-thumb', album_draft.pk, file.pk)
        assert [web.get(url).status_code for _ in range(2)] == [302, 429]

    def test_completing_an_upload_says_whether_it_is_a_photo(
        self, web, draft_transfer, fake_storage
    ):
        answers = []
        for name, content in (('a.bin', images.png()), ('b.jpg', b'not a picture')):
            file = services.add_file(draft_transfer, name, len(content), storage=fake_storage)
            fake_storage.seed_object(file.storage_key, len(content), content)
            response = web.post(
                _url('send-complete-file', draft_transfer.pk, file.pk),
                json.dumps({'parts': [{'PartNumber': 1, 'ETag': 'e'}]}),
                content_type='application/json',
            )
            answers.append(response.json()['is_photo'])
        # By the bytes, never the name.
        assert answers == [True, False]

        page = web.get(_url('send') + f'?resume={draft_transfer.pk}')
        assert {f['name']: f['is_photo'] for f in page.context['existing_files']} == {
            'a.bin': True,
            'b.jpg': False,
        }


# -- The send page ---------------------------------------------------------------------------------


class TestSendPage:
    def test_nothing_of_albums_while_switched_off(self, web, draft_transfer):
        content = web.get(_url('send')).content.decode()
        for marker in ('album-on', 'album-section', 'album_send.js', 'name="album"'):
            assert marker not in content

    def test_the_box_and_the_choices_of_a_resumed_draft(self, web, album_draft):
        _photo_file(album_draft, 'a.jpg')
        album_choices.set_quality(album_draft, 'low')
        response = web.get(_url('send') + f'?resume={album_draft.pk}')
        content = response.content.decode()
        assert 'id="album-on"' in content
        assert 'id="send-album" value="1"' in content
        assert 'id="send-album-quality" value="low"' in content
        assert response.context['album_state']['quality'] == 'low'

    def test_a_draft_ticked_before_albums_were_switched_off_is_unticked(
        self, web, album_draft, albums_on
    ):
        _photo_file(album_draft, 'a.jpg')
        albums_on.albums_enabled = False
        albums_on.save()
        assert web.get(_url('send') + f'?resume={album_draft.pk}').status_code == 200
        assert _fresh(album_draft).is_album is False


# -- Sending ---------------------------------------------------------------------------------------


def _send(web, transfer, **data):
    return web.post(
        _url('send-submit', transfer.pk),
        {'expiry_choice': 'none', 'notify_on_download': 'on', **data},
        HTTP_HX_REQUEST='true',
    )


class TestSending:
    def test_an_album_is_sent(self, web, album_draft):
        _photo_file(album_draft, 'a.jpg')
        response = _send(web, album_draft, album='1', album_quality='both', max_downloads='3')
        assert response['HX-Redirect'] == _url('sent', album_draft.pk)
        sent = _fresh(album_draft)
        assert (sent.status, sent.is_album, sent.max_downloads) == ('active', True, 3)

    def test_low_res_only_stores_no_max_downloads(self, web, album_draft):
        _photo_file(album_draft, 'a.jpg')
        album_choices.set_quality(album_draft, 'low')
        _send(web, album_draft, album='1', album_quality='low', max_downloads='3')
        sent = _fresh(album_draft)
        assert (sent.status, sent.max_downloads) == ('active', None)

    @pytest.mark.parametrize(
        'data',
        [
            {},
            {'album': ''},
            {'album': '1', 'album_quality': 'low'},
        ],
    )
    def test_a_page_that_shows_something_else_is_refused(self, web, album_draft, data):
        _photo_file(album_draft, 'a.jpg')
        response = _send(web, album_draft, **data)
        assert response.status_code == 422
        assert 'changed in another tab. Reload the page' in response.content.decode()
        assert _fresh(album_draft).status == 'draft'

    def test_a_page_with_a_box_the_draft_lacks_is_refused(self, web, draft):
        _photo_file(draft, 'a.jpg')
        response = _send(web, draft, album='1', album_quality='both')
        assert response.status_code == 422
        assert _fresh(draft).status == 'draft'

    def test_an_album_needs_a_photo(self, web, album_draft):
        _other_file(album_draft)
        response = _send(web, album_draft, album='1', album_quality='both')
        assert response.status_code == 422
        assert 'untick Photo album' in response.content.decode()
        assert _fresh(album_draft).status == 'draft'

    def test_refused_while_switched_off(self, web, album_draft, albums_on):
        _photo_file(album_draft, 'a.jpg')
        albums_on.albums_enabled = False
        albums_on.save()
        response = _send(web, album_draft, album='1', album_quality='both')
        assert response.status_code == 422
        assert 'not available' in response.content.decode()
        assert _fresh(album_draft).status == 'draft'

    def test_the_api_checks_nothing_about_the_page(self, album_draft):
        _photo_file(album_draft, 'a.jpg')
        services.finalize_send(album_draft, services.SendOptions())
        assert _fresh(album_draft).is_album is True


# -- After sending ---------------------------------------------------------------------------------


def _sent_album(user, *, quality='both', photos=2, others=1, **fields):
    transfer = Transfer.objects.create(
        owner=user,
        status=TransferStatus.ACTIVE,
        is_album=True,
        album_quality=quality,
        completed_at=timezone.now(),
        size_bytes=5 * 1024 * 1024,
        derived_bytes=2 * 1024 * 1024,
        **fields,
    )
    for number in range(photos):
        _photo_file(transfer, f'{number}.jpg')
    for number in range(others):
        _other_file(transfer, f'{number}.txt')
    return transfer


def _text(response) -> str:
    return ' '.join(response.content.decode().split()).replace('\xa0', ' ')


class TestAfterSending:
    @pytest.mark.parametrize(
        'quality, says', [('both', 'low and high res'), ('low', 'low res only')]
    )
    def test_the_dashboard_and_the_sent_page(self, web, funded_user, quality, says):
        transfer = _sent_album(funded_user, quality=quality)
        for url in (_url('dashboard'), _url('sent', transfer.pk)):
            content = _text(web.get(url))
            assert 'Photo album &middot; 2 photos &middot; 1 other file &middot;' in content
            assert f'Recipients can download {says}' in content
            assert 'Files: 5.0 MB &middot; Photo copies: 2.0 MB' in content

    def test_an_ended_album_shows_no_sizes(self, web, funded_user):
        _sent_album(funded_user)
        Transfer.objects.update(status=TransferStatus.DELETED)
        content = _text(web.get(_url('dashboard') + '?filter=ended'))
        assert 'Photo album' in content
        assert 'Photo copies' not in content

    def test_an_ordinary_transfer_says_nothing(self, web, funded_user):
        transfer = _sent_album(funded_user)
        Transfer.objects.update(is_album=False)
        for url in (_url('dashboard'), _url('sent', transfer.pk)):
            assert 'data-album-summary' not in web.get(url).content.decode()

    def test_the_dashboard_queries_dont_grow_with_albums(self, web, funded_user):
        def queries():
            with CaptureQueriesContext(connection) as captured:
                web.get(_url('dashboard'))
            return len(captured)

        _sent_album(funded_user)
        web.get(_url('dashboard'))
        one = queries()
        for _ in range(3):
            _sent_album(funded_user)
        assert queries() == one

    def test_low_res_only_takes_no_max_downloads(self, web, funded_user):
        transfer = _sent_album(funded_user, quality='low')
        content = web.get(_url('dashboard')).content.decode()
        assert 'name="max_downloads"' not in content
        assert 'data-no-max-downloads' in content

        response = web.post(
            _url('update-settings', transfer.pk),
            {'expiry_choice': 'none', 'max_downloads': '5'},
            HTTP_HX_REQUEST='true',
        )
        assert response.status_code == 422
        assert 'nothing to limit' in response.content.decode()
        assert _fresh(transfer).max_downloads is None
        with pytest.raises(ValidationError):
            services.set_max_downloads(transfer, 5)

        response = web.post(
            _url('update-settings', transfer.pk),
            {'expiry_choice': '5'},
            HTTP_HX_REQUEST='true',
        )
        assert response.status_code == 200
        assert _fresh(transfer).expires_at is not None

    def test_high_res_albums_keep_the_setting(self, web, funded_user):
        transfer = _sent_album(funded_user)
        services.set_max_downloads(transfer, 5)
        assert _fresh(transfer).max_downloads == 5
