"""Shrinking stored files through the JWT API (issue #391, PR 3): a page's `shrink`, shrinking and
undoing a page, the original's URL, the settings and the bulk shrink."""

import pytest
from django.utils import timezone

from ..models import Receipt, ReceiptStatus
from ..services import merging, shrinking
from . import shrink_samples
from .api_support import auth, get, limit_rule, other_auth, patch, post  # noqa: F401 -- fixtures

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def photo(make_receipt):
    return make_receipt(
        data=shrink_samples.clean_photo(),
        status=ReceiptStatus.PROCESSED,
        original_filename='IMG_1.jpg',
    )


@pytest.fixture
def shrunk(photo):
    shrinking.shrink_page(photo.pk, 1)
    photo.refresh_from_db()
    return photo


def page_shrink(response, number=1):
    return response.json()['pages'][number - 1]['shrink']


class TestThePagesShrink:
    def test_a_page_never_shrunk_has_none(self, client, auth, photo):
        assert page_shrink(get(client, f'/receipts/{photo.pk}', auth)) is None

    def test_a_shrunk_page(self, client, auth, shrunk):
        data = page_shrink(get(client, f'/receipts/{shrunk.pk}', auth))
        assert data['state'] == 'shrunk'
        assert data['kind'] == 'bw'
        assert data['from_bytes'] > data['to_bytes']
        assert data['at']
        assert data['original_kept_until']
        assert data['original_size_bytes'] == shrunk.kept_size_bytes
        page = get(client, f'/receipts/{shrunk.pk}', auth).json()['pages'][0]
        assert page['content_type'] == 'image/png'
        assert page['original_filename'] == 'IMG_1.png'

    def test_once_the_original_is_gone(self, client, auth, shrunk):
        shrinking.delete_kept(shrunk.pk, shrunk.file_key, force=True)
        data = page_shrink(get(client, f'/receipts/{shrunk.pk}', auth))
        assert data['state'] == 'shrunk'
        assert data['original_kept_until'] is None
        assert data['original_size_bytes'] is None

    def test_the_list_has_it_too(self, client, auth, shrunk):
        results = get(client, '/receipts', auth, date_range='any').json()['results']
        assert results[0]['pages'][0]['shrink']['state'] == 'shrunk'


class TestShrinkAPage:
    def test_it_is_pending_then_shrunk(
        self, client, auth, photo, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=False):
            response = post(client, f'/receipts/{photo.pk}/pages/1/shrink', auth)
        assert response.status_code == 200
        assert page_shrink(response)['state'] == 'pending'
        shrinking.shrink_page(photo.pk, file_key=photo.file_key, automatic=True)
        assert page_shrink(get(client, f'/receipts/{photo.pk}', auth))['state'] == 'shrunk'

    def test_page_two(self, client, auth, funded_user, make_receipt):
        first = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        second = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        merged = merging.merge_receipts(funded_user, [first.pk, second.pk])
        response = post(client, f'/receipts/{merged.pk}/pages/2/shrink', auth)
        assert page_shrink(response, 2)['state'] == 'pending'
        assert page_shrink(response, 1) is None

    @pytest.mark.parametrize(
        ('change', 'message'),
        [
            ({'deleted_at': timezone.now()}, shrinking.TRASHED_MESSAGE),
            ({'status': ReceiptStatus.PROCESSING}, shrinking.BEING_READ_MESSAGE),
        ],
    )
    def test_refusals_are_a_400(self, client, auth, photo, change, message):
        Receipt.objects.filter(pk=photo.pk).update(**change)
        response = post(client, f'/receipts/{photo.pk}/pages/1/shrink', auth)
        assert response.status_code == 400
        assert response.json()['detail'] == message

    def test_already_shrunk_and_pending_are_a_400(self, client, auth, shrunk, make_receipt):
        response = post(client, f'/receipts/{shrunk.pk}/pages/1/shrink', auth)
        assert response.json()['detail'] == shrinking.ALREADY_SHRUNK_MESSAGE
        other = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        post(client, f'/receipts/{other.pk}/pages/1/shrink', auth)
        response = post(client, f'/receipts/{other.pk}/pages/1/shrink', auth)
        assert response.status_code == 400
        assert response.json()['detail'] == shrinking.PENDING_MESSAGE

    def test_an_email_body_is_a_400(self, client, auth, make_receipt):
        receipt = make_receipt(
            data=b'<p>x</p>', content_type='text/html', status=ReceiptStatus.PROCESSED
        )
        response = post(client, f'/receipts/{receipt.pk}/pages/1/shrink', auth)
        assert response.json()['detail'] == shrinking.NOT_SHRINKABLE_MESSAGE

    def test_no_such_page_is_a_404(self, client, auth, photo):
        assert post(client, f'/receipts/{photo.pk}/pages/3/shrink', auth).status_code == 404
        assert post(client, f'/receipts/{photo.pk}/pages/0/shrink', auth).status_code == 404

    def test_another_users_receipt_is_a_404(self, client, other_auth, photo):
        assert post(client, f'/receipts/{photo.pk}/pages/1/shrink', other_auth).status_code == 404

    def test_the_rate_limit_after_the_refusals(
        self, client, auth, settings, ratelimit_clock, photo, make_receipt
    ):
        limit_rule(settings, 'RECEIPTS_SHRINK_USER')
        Receipt.objects.filter(pk=photo.pk).update(status=ReceiptStatus.PROCESSING)
        assert post(client, f'/receipts/{photo.pk}/pages/1/shrink', auth).status_code == 400
        other = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        assert post(client, f'/receipts/{other.pk}/pages/1/shrink', auth).status_code == 200
        third = make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        response = post(client, f'/receipts/{third.pk}/pages/1/shrink', auth)
        assert response.status_code == 429
        assert 'Retry-After' in response

    def test_a_token_is_needed(self, client, photo):
        assert post(client, f'/receipts/{photo.pk}/pages/1/shrink', {}).status_code == 401


class TestUndo:
    def test_undo(self, client, auth, shrunk):
        original = shrunk.kept_file_key
        response = post(client, f'/receipts/{shrunk.pk}/pages/1/shrink/undo', auth)
        assert response.status_code == 200
        assert page_shrink(response)['state'] == 'undone'
        assert response.json()['content_type'] == 'image/jpeg'
        shrunk.refresh_from_db()
        assert shrunk.file_key == original

    def test_nothing_kept_is_a_400(self, client, auth, photo):
        response = post(client, f'/receipts/{photo.pk}/pages/1/shrink/undo', auth)
        assert response.status_code == 400
        assert response.json()['detail'] == shrinking.NO_ORIGINAL_MESSAGE

    def test_another_users_receipt_is_a_404(self, client, other_auth, shrunk):
        response = post(client, f'/receipts/{shrunk.pk}/pages/1/shrink/undo', other_auth)
        assert response.status_code == 404


class TestTheOriginalsUrl:
    def test_it_is_the_kept_original(self, client, auth, shrunk, fake_storage):
        response = get(client, f'/receipts/{shrunk.pk}/file', auth, original='true')
        assert response.status_code == 200
        data = response.json()
        assert data['filename'] == 'IMG_1.jpg'
        assert data['disposition'] == 'attachment'
        assert fake_storage.get_urls[-1]['key'] == shrunk.kept_file_key

    def test_without_it_the_stored_file(self, client, auth, shrunk):
        assert get(client, f'/receipts/{shrunk.pk}/file', auth).json()['filename'] == 'IMG_1.png'

    def test_none_kept_is_a_400(self, client, auth, photo):
        response = get(client, f'/receipts/{photo.pk}/file', auth, original='true')
        assert response.status_code == 400

    def test_inline_is_a_400(self, client, auth, shrunk):
        response = get(
            client, f'/receipts/{shrunk.pk}/file', auth, original='true', disposition='inline'
        )
        assert response.status_code == 400

    def test_frozen_is_a_402(self, client, auth, shrunk, freeze):
        response = get(client, f'/receipts/{shrunk.pk}/file', auth, original='true')
        assert response.status_code == 402


class TestSettings:
    def test_read(self, client, auth, photo):
        data = get(client, '/shrink', auth).json()
        assert data == {
            'shrink_new_files': True,
            'original_retention_days': 30,
            'unshrunk_count': 1,
            'pending_count': 0,
        }

    def test_change(self, client, auth, shrunk):
        before = shrunk.kept_until
        response = patch(client, '/shrink', auth, {'original_retention_days': 10})
        assert response.status_code == 200
        assert response.json()['original_retention_days'] == 10
        assert response.json()['shrink_new_files'] is True
        shrunk.refresh_from_db()
        assert (before - shrunk.kept_until).days == 20
        response = patch(client, '/shrink', auth, {'shrink_new_files': False})
        assert response.json()['shrink_new_files'] is False
        assert response.json()['original_retention_days'] == 10

    def test_null_is_unchanged(self, client, auth):
        response = patch(client, '/shrink', auth, {'shrink_new_files': None})
        assert response.json()['shrink_new_files'] is True

    @pytest.mark.parametrize(
        'payload', [{'original_retention_days': 400}, {'original_retention_days': -1}, {'x': 1}]
    )
    def test_bad_bodies_are_a_422(self, client, auth, payload):
        assert patch(client, '/shrink', auth, payload).status_code == 422


class TestShrinkAll:
    def test_it_shrinks_every_file(self, client, auth, photo, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            response = post(client, '/shrink/all', auth)
        assert response.json() == {'count': 1}
        photo.refresh_from_db()
        assert photo.shrink['state'] == 'shrunk'
        assert get(client, '/shrink', auth).json()['unshrunk_count'] == 0

    def test_nothing_spends_nothing(self, client, auth, settings, ratelimit_clock, make_receipt):
        limit_rule(settings, 'RECEIPTS_SHRINK_ALL_USER')
        assert post(client, '/shrink/all', auth).json() == {'count': 0}
        make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        assert post(client, '/shrink/all', auth).json() == {'count': 1}
        make_receipt(data=shrink_samples.clean_photo(), status=ReceiptStatus.PROCESSED)
        assert post(client, '/shrink/all', auth).status_code == 429

    def test_another_users_files_are_not_touched(self, client, other_auth, photo):
        assert post(client, '/shrink/all', other_auth).json() == {'count': 0}
        photo.refresh_from_db()
        assert photo.shrink == {}


class TestSettingsAreLocked:
    def test_the_account_row_is_locked_and_the_shift_read_from_it(self, funded_user, monkeypatch):
        """Two changes at once must not both shift from the same stale value: the shift is
        computed from the row read under `select_for_update` (SQLite has no row locks, so the
        lock is checked by spying on the call)."""
        from ..models import ReceiptsAccount

        shrinking.get_account(funded_user)
        locked = []
        original = ReceiptsAccount.objects.select_for_update

        def spy(*args, **kwargs):
            locked.append(True)
            return original(*args, **kwargs)

        monkeypatch.setattr(ReceiptsAccount.objects, 'select_for_update', spy)
        # A stale copy says 30; another request already saved 10.
        ReceiptsAccount.objects.filter(pk=funded_user.pk).update(original_retention_days=10)
        assert shrinking.update_settings(funded_user, retention_days=10) is False
        assert locked
