"""What a receipt's page shows and does about a shrunk file (issue #391): the line with the sizes
and the kept original, Undo shrink, Download original, and Crop & rotate on the original."""

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from ..models import Receipt, ReceiptStatus
from ..services import image_edit, shrinking
from ..services.pages import page_file
from . import shrink_samples
from .conftest import keep_originals

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def url(name, receipt):
    return reverse(f'receipts:{name}', args=[receipt.pk])


def flashed(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request)]


@pytest.fixture
def shrunk(make_receipt):
    receipt = make_receipt(
        data=shrink_samples.clean_photo(),
        status=ReceiptStatus.PROCESSED,
        original_filename='IMG_9.jpg',
        image_edit={'quarter': 0, 'fine': 0, 'crop': [0.0, 0.0, 0.5, 0.5]},
    )
    shrinking.shrink_page(receipt.pk, 1)
    receipt.refresh_from_db()
    return receipt


class TestThePage:
    def test_it_says_how_much_smaller_and_until_when_the_original_is_kept(self, web, shrunk):
        content = web.get(url('detail', shrunk)).content.decode()
        assert 'data-shrink-state="shrunk"' in content
        assert 'Shrunk from' in content
        assert '(black and white)' in content
        assert 'The original is kept until' in content
        assert 'Undo shrink' in content
        assert f'{url("download", shrunk)}?original=1' in content
        # The Download button is the shrunk file now, not "the original".
        assert '</i>Download original' not in content

    def test_the_dialog_edits_the_kept_original(self, web, shrunk, fake_storage):
        content = web.get(url('detail', shrunk)).content.decode()
        assert 'data-edit-original' in content
        assert any(entry['key'] == shrunk.kept_file_key for entry in fake_storage.get_urls)
        token = image_edit.page_token(page_file(shrunk, 1))
        assert f'value="{token}"' in content
        # The dialog starts from the crop the original had.
        assert '&quot;crop&quot;:[0.0,0.0,0.5,0.5]' in content

    def test_once_the_original_is_gone_there_is_no_undo(self, web, shrunk):
        shrinking.delete_kept(shrunk.pk, shrunk.file_key, force=True)
        content = web.get(url('detail', shrunk)).content.decode()
        assert 'Shrunk from' in content
        assert 'Undo shrink' not in content
        assert 'kept until' not in content
        assert '?original=1' not in content

    def test_a_file_that_could_not_be_made_smaller_says_so(self, web, make_receipt):
        receipt = make_receipt(data=shrink_samples.bilevel_png(), status=ReceiptStatus.PROCESSED)
        shrinking.shrink_page(receipt.pk, 1)
        content = web.get(url('detail', receipt)).content.decode()
        assert 'Already as small as it gets' in content

    def test_a_file_that_failed_says_so(self, web, make_receipt):
        receipt = make_receipt(data=b'%PDF-1.7 broken', status=ReceiptStatus.PROCESSED)
        shrinking.shrink_page(receipt.pk, 1)
        assert "Couldn't shrink this file" in web.get(url('detail', receipt)).content.decode()

    def test_a_frozen_account_gets_no_original_link(self, web, shrunk, freeze):
        content = web.get(url('detail', shrunk)).content.decode()
        assert '?original=1' not in content

    def test_a_file_never_shrunk_offers_the_button(self, web, make_receipt):
        receipt = make_receipt(status=ReceiptStatus.PROCESSED)
        content = web.get(url('detail', receipt)).content.decode()
        assert 'data-shrink-state=""' in content
        assert '</i>Shrink file' in content
        assert 'Shrunk from' not in content


class TestUndo:
    def test_undo_puts_the_original_back(self, web, shrunk):
        original = shrunk.kept_file_key
        response = web.post(url('shrink-undo', shrunk), {'page': 1})
        assert response.status_code == 302
        assert response['Location'] == url('detail', shrunk)
        assert flashed(response) == ['The original file is back.']
        shrunk.refresh_from_db()
        assert shrunk.file_key == original

    def test_a_refusal_is_a_message(self, web, shrunk):
        Receipt.objects.filter(pk=shrunk.pk).update(deleted_at=timezone.now())
        response = web.post(url('shrink-undo', shrunk), {'page': 1})
        assert response.status_code == 302
        assert 'Restore' in flashed(response)[0]

    def test_htmx_gets_a_redirect_header(self, web, shrunk):
        response = web.post(url('shrink-undo', shrunk), {'page': 1}, HTTP_HX_REQUEST='true')
        assert response['HX-Redirect'] == url('detail', shrunk)

    def test_another_users_receipt_is_a_404(self, client, other_user, shrunk):
        client.force_login(other_user)
        assert client.post(url('shrink-undo', shrunk), {'page': 1}).status_code == 404

    def test_a_page_it_has_not_is_a_404(self, web, shrunk):
        assert web.post(url('shrink-undo', shrunk), {'page': 3}).status_code == 404
        assert web.post(url('shrink-undo', shrunk), {'page': 'x'}).status_code == 404

    def test_get_is_not_allowed(self, web, shrunk):
        assert web.get(url('shrink-undo', shrunk)).status_code == 405


class TestDownloadOriginal:
    def test_it_redirects_to_the_kept_original(self, web, shrunk, fake_storage):
        response = web.get(f'{url("download", shrunk)}?original=1')
        assert response.status_code == 302
        assert shrunk.kept_file_key in response['Location']
        assert fake_storage.get_urls[-1]['filename'] == 'IMG_9.jpg'

    def test_the_plain_download_is_the_shrunk_file(self, web, shrunk, fake_storage):
        response = web.get(url('download', shrunk))
        assert shrunk.file_key in response['Location']
        assert fake_storage.get_urls[-1]['filename'] == 'IMG_9.png'

    def test_with_no_original_kept_it_goes_back_with_a_message(self, web, make_receipt):
        receipt = make_receipt(status=ReceiptStatus.PROCESSED)
        response = web.get(f'{url("download", receipt)}?original=1')
        assert response['Location'] == url('detail', receipt)
        assert 'no longer kept' in flashed(response)[0]


def test_the_settings_default_to_on_and_30_days(funded_user):
    from ..models import ReceiptsSettings
    from ..services.accounts import get_account

    assert get_account(funded_user).shrink_new_files is True
    assert ReceiptsSettings.load().original_retention_days == 30
    field = ReceiptsSettings._meta.get_field('original_retention_days')  # ty: ignore[missing-attribute]
    assert field.db_default == 30


class TestSettings:
    def test_the_settings_page_has_the_storage_section(self, web):
        content = web.get(reverse('receipts:settings')).content.decode()
        assert 'Shrink new files to save storage (free)' in content
        # How long originals are kept is the site's: shown, not a field the user edits.
        assert 'name="original_retention_days"' not in content
        assert 'Originals of shrunk files are kept for 30 days, then deleted.' in content

    def test_the_page_warns_when_originals_are_not_kept(self, web):
        keep_originals(0)
        content = web.get(reverse('receipts:settings')).content.decode()
        assert 'shrinking a file deletes its original at once, with no undo.' in content
        assert 'The original is deleted as soon as the file is shrunk: there is no undo.' in content

    def test_turning_it_off(self, web, funded_user, shrunk):
        from ..services.accounts import get_account

        before = shrunk.kept_until
        response = web.post(
            reverse('receipts:settings-shrink'),
            {'shrink_posted': '1', 'original_retention_days': '7'},
            HTTP_HX_REQUEST='true',
        )
        assert response.status_code == 200
        assert 'Saved' in response.content.decode()
        assert get_account(funded_user).shrink_new_files is False
        # A posted number of days is ignored: the user can't change it.
        shrunk.refresh_from_db()
        assert shrunk.kept_until == before
        from ..models import ReceiptsSettings

        assert ReceiptsSettings.load().original_retention_days == 30

    def test_without_htmx_it_redirects(self, web):
        response = web.post(
            reverse('receipts:settings-shrink'), {'shrink_posted': '1', 'shrink_new_files': '1'}
        )
        assert response.status_code == 302
        assert flashed(response) == ['Saved.']

    def test_it_needs_a_session(self, client):
        response = client.post(reverse('receipts:settings-shrink'), {'shrink_posted': '1'})
        assert response.status_code == 302 and '/login' in response['Location']


def test_the_privacy_policy_says_files_may_be_shrunk(client):
    content = client.get(reverse('core:privacy')).content.decode()
    assert 'shrunk' in content
    assert 'never changed' not in content
