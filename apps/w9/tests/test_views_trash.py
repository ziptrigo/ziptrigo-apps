from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from ..models import W9Form, W9Settings
from ..services import get_account
from .conftest import create_w9
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


class TestTrashPage:
    def test_lists_trashed_w9s_with_the_days_left(self, web, make_w9):
        W9Settings.objects.update_or_create(pk=1, defaults={'trash_days': 30})
        old = make_w9(legal_name='Old Co', deleted_at=timezone.now() - timedelta(days=25))
        make_w9(legal_name='Live Co')
        make_w9(legal_name='Pending Co', uploaded=False, deleted_at=timezone.now())

        response = web.get(reverse('w9:trash'))

        content = response.content.decode()
        assert 'Old Co' in content and 'deleted in 5 days' in content
        assert 'Live Co' not in content and 'Pending Co' not in content
        assert (
            'deleted 30 days after being trashed' in content
            or '30 days after being trashed' in content
        )
        assert old.pk

    def test_an_empty_trash(self, web):
        assert 'The trash is empty.' in web.get(reverse('w9:trash')).content.decode()

    def test_other_users_trash_is_not_shown(self, web, other_user, fake_storage):
        create_w9(other_user, fake_storage, legal_name='Theirs Co', deleted_at=timezone.now())

        assert 'Theirs Co' not in web.get(reverse('w9:trash')).content.decode()

    def test_paginates(self, web, make_w9):
        for _ in range(51):
            make_w9(deleted_at=timezone.now())

        assert len(web.get(reverse('w9:trash')).context['rows']) == 50
        assert len(web.get(reverse('w9:trash'), {'page': 2}).context['rows']) == 1


class TestRestore:
    def test_restores_and_goes_back_to_the_trash(self, web, make_w9):
        form = make_w9(legal_name='ACME Inc', deleted_at=timezone.now())

        response = web.post(reverse('w9:restore', args=[form.pk]), follow=True)

        assert response.redirect_chain[-1][0] == reverse('w9:trash')
        assert 'Restored ACME Inc.' in response.content.decode()
        form.refresh_from_db()
        assert form.deleted_at is None

    def test_from_its_page_it_goes_back_to_the_page(self, web, make_w9):
        form = make_w9(deleted_at=timezone.now())

        response = web.post(reverse('w9:restore', args=[form.pk]), {'next': 'detail'})

        assert response['Location'] == reverse('w9:detail', args=[form.pk])

    def test_a_w9_that_is_not_trashed_is_a_404(self, web, make_w9):
        form = make_w9()

        assert web.post(reverse('w9:restore', args=[form.pk])).status_code == 404


class TestDeleteForever:
    def test_deletes_the_row_the_file_and_the_bytes(self, web, funded_user, make_w9, fake_storage):
        form = make_w9(legal_name='ACME Inc', deleted_at=timezone.now())
        key = form.file_key
        assert get_account(funded_user).stored_bytes == form.size_bytes

        response = web.post(reverse('w9:delete', args=[form.pk]), follow=True)

        assert 'Deleted ACME Inc forever.' in response.content.decode()
        assert not W9Form.objects.filter(pk=form.pk).exists()
        assert key not in fake_storage.objects
        assert get_account(funded_user).stored_bytes == 0

    def test_an_unvetted_vendor_nothing_else_uses_goes_too(self, web, funded_user, make_w9):
        from apps.vendors.models import Vendor

        vendor = make_vendor(funded_user, 'ACME')
        form = make_w9(vendor=vendor, deleted_at=timezone.now())

        web.post(reverse('w9:delete', args=[form.pk]))

        assert not Vendor.objects.filter(pk=vendor.pk).exists()

    def test_a_vetted_vendor_stays(self, web, funded_user, make_w9):
        from apps.vendors.models import Vendor

        vendor = make_vendor(funded_user, 'ACME', vetted=True)
        form = make_w9(vendor=vendor, deleted_at=timezone.now())

        web.post(reverse('w9:delete', args=[form.pk]))

        assert Vendor.objects.filter(pk=vendor.pk).exists()

    def test_a_w9_that_is_not_trashed_is_a_404_and_stays(self, web, make_w9):
        form = make_w9()

        assert web.post(reverse('w9:delete', args=[form.pk])).status_code == 404
        assert W9Form.objects.filter(pk=form.pk).exists()

    def test_a_storage_failure_is_a_message_and_nothing_is_lost(self, web, make_w9, fake_storage):
        form = make_w9(deleted_at=timezone.now())
        fake_storage.failing_deletes.add(form.file_key)

        response = web.post(reverse('w9:delete', args=[form.pk]), follow=True)

        assert 'delete it just now' in response.content.decode()
        assert W9Form.objects.filter(pk=form.pk).exists()

    def test_unconfigured_storage_is_a_message(self, web, make_w9, unconfigured):
        form = make_w9(deleted_at=timezone.now())

        response = web.post(reverse('w9:delete', args=[form.pk]), follow=True)

        assert "aren't set up" in response.content.decode()
        assert W9Form.objects.filter(pk=form.pk).exists()

    def test_needs_a_login(self, web, make_w9):
        form = make_w9(deleted_at=timezone.now())

        assert Client().post(reverse('w9:delete', args=[form.pk])).status_code == 302
