"""Requests for a W-9 and the rest of the site: the vendors registry's guards and merge, the vendor's
remembered address, the admin (a code is never shown, the revoke action and its permission), the job,
the setting, the prefix and the migration's defaults."""

from datetime import timedelta
from importlib import import_module

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.vendors import registry
from apps.vendors.models import Vendor
from apps.vendors.services import delete_vendor, merge_vendors
from apps.w9.models import W9Form, W9Request, W9Settings, W9VendorEmail
from apps.w9.services import vendor_requests as vr
from apps.w9.services.vendors import (
    VENDOR_USE,
    annotate_w9_count,
    count_by_vendor,
    exists_for_vendor,
    vendor_section,
)

from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def make(user, name='Northwind Studio', **kwargs) -> W9Request:
    return vr.create_request(user, vendor_name=name, **kwargs)


class TestVendorGuards:
    def test_an_open_request_counts_and_blocks_the_delete_an_ended_one_does_not(self, funded_user):
        found = make(funded_user)
        vendor = found.vendor
        assert vendor is not None

        assert count_by_vendor(funded_user.pk, [vendor.pk]) == {vendor.pk: 1}
        assert exists_for_vendor(funded_user.pk, vendor.pk) is True
        with pytest.raises(ValidationError) as caught:
            delete_vendor(vendor)
        assert 'W-9 record' in caught.value.messages[0]

        vr.revoke_request(found)
        assert exists_for_vendor(funded_user.pk, vendor.pk) is False
        assert count_by_vendor(funded_user.pk, [vendor.pk]) == {}

    def test_the_remembered_address_is_not_a_use(self, funded_user):
        vendor = make_vendor(funded_user, 'ACME')
        W9VendorEmail.objects.create(user=funded_user, vendor=vendor, email='a@x.org')

        assert count_by_vendor(funded_user.pk, [vendor.pk]) == {}
        assert exists_for_vendor(funded_user.pk, vendor.pk) is False
        delete_vendor(vendor)  # and it goes with the vendor
        assert not W9VendorEmail.objects.exists()

    def test_it_is_not_in_the_display_number(self, funded_user):
        make(funded_user)

        (row,) = annotate_w9_count(Vendor.objects.filter(user=funded_user))
        assert row.w9_count == 0

    def test_the_registry_still_says_w9_records(self):
        assert (VENDOR_USE.noun, VENDOR_USE.singular) == ('W-9 records', 'W-9 record')
        assert any(use.label == 'w9' for use in registry.uses())


class TestUserDeletion:
    def test_deleting_a_user_takes_their_requests_forms_and_addresses_with_them(
        self, funded_user, make_w9
    ):
        found = make(funded_user, email='a@x.org')
        form = make_w9(vendor=found.vendor)
        W9Request.objects.filter(pk=found.pk).update(form=form, fulfilled_at=timezone.now())

        funded_user.delete()

        assert not W9Request.objects.exists() and not W9VendorEmail.objects.exists()
        assert not W9Form.objects.exists() and not Vendor.objects.exists()


class TestMerge:
    def test_requests_follow_the_vendor_and_keep_their_wording(self, funded_user):
        keep = make_vendor(funded_user, 'Northwind Studio')
        other = make_vendor(funded_user, 'Northwind Design')
        found = vr.create_request(funded_user, vendor_name='Northwind Design', vendor_id=other.pk)

        merge_vendors(keep, [other])

        found.refresh_from_db()
        assert found.vendor_id == keep.pk and found.vendor_name == 'Northwind Design'
        assert not Vendor.objects.filter(pk=other.pk).exists()
        assert vr.open_request_for_vendor(funded_user, keep) == found

    def test_the_kept_vendors_address_wins(self, funded_user):
        keep = make_vendor(funded_user, 'Alpha Studio')
        other = make_vendor(funded_user, 'Omega Design')
        W9VendorEmail.objects.create(user=funded_user, vendor=keep, email='keep@x.org')
        W9VendorEmail.objects.create(user=funded_user, vendor=other, email='other@x.org')

        merge_vendors(keep, [other])

        assert list(W9VendorEmail.objects.values_list('vendor_id', 'email')) == [
            (keep.pk, 'keep@x.org')
        ]

    def test_with_none_kept_the_most_recent_of_the_others_moves(self, funded_user):
        keep = make_vendor(funded_user, 'Alpha Studio')
        older = make_vendor(funded_user, 'Omega Design')
        newer = make_vendor(funded_user, 'Sigma Works')
        first = W9VendorEmail.objects.create(user=funded_user, vendor=older, email='old@x.org')
        W9VendorEmail.objects.create(user=funded_user, vendor=newer, email='new@x.org')
        W9VendorEmail.objects.filter(pk=first.pk).update(
            updated_at=timezone.now() - timedelta(days=9)
        )

        merge_vendors(keep, [older, newer])

        assert list(W9VendorEmail.objects.values_list('vendor_id', 'email')) == [
            (keep.pk, 'new@x.org')
        ]

    def test_a_merge_with_no_addresses_is_fine(self, funded_user):
        keep = make_vendor(funded_user, 'Alpha Studio')
        other = make_vendor(funded_user, 'Omega Design')

        merge_vendors(keep, [other])

        assert not W9VendorEmail.objects.exists()


class TestVendorSection:
    def test_it_offers_the_dialog_and_the_open_request(self, funded_user):
        vendor = make_vendor(funded_user, 'ACME', vetted=True)

        before = vendor_section(funded_user, vendor).context
        found = vr.create_request(funded_user, vendor_name='ACME', vendor_id=vendor.pk)
        after = vendor_section(funded_user, vendor).context

        assert before['open_request'] is None and after['open_request'] == found
        assert before['request_new_url'] == f'{reverse("w9:request-new")}?vendor={vendor.pk}'

    def test_one_more_query_not_one_per_anything(self, funded_user):
        vendor = make_vendor(funded_user, 'ACME', vetted=True)
        with CaptureQueriesContext(connection) as without:
            vendor_section(funded_user, vendor)
        vr.create_request(funded_user, vendor_name='ACME', vendor_id=vendor.pk)
        with CaptureQueriesContext(connection) as with_one:
            vendor_section(funded_user, vendor)

        assert len(with_one) == len(without)


@pytest.fixture
def staff_client(client, db):
    from apps.receipts.tests.factories import make_user

    def _log_in(*codenames, superuser=False):
        user = make_user(is_staff=True, is_superuser=superuser)
        for codename in codenames:
            user.user_permissions.add(  # ty: ignore[missing-attribute]
                Permission.objects.get(codename=codename)
            )
        client.force_login(user)
        return user

    return _log_in


class TestAdmin:
    def test_the_list_shows_six_characters_of_the_code_never_the_whole_one(
        self, client, staff_client, funded_user
    ):
        found = make(funded_user, email='ar@northwind.com', message='Private words')
        staff_client(superuser=True)

        response = client.get(reverse('admin:w9_w9request_changelist'))
        detail = client.get(reverse('admin:w9_w9request_change', args=[found.pk]))

        body = response.content.decode() + detail.content.decode()
        assert response.status_code == 200 and detail.status_code == 200
        assert f'{found.code[:6]}...' in body and found.code not in body
        assert 'ar@northwind.com' in body and 'Northwind Studio' in body
        assert 'Private words' not in body

    @pytest.mark.parametrize('query', ['code__startswith=Ab', 'code=x', 'code__contains=a'])
    def test_no_lookup_reaches_a_code(self, client, staff_client, funded_user, query):
        make(funded_user)
        staff_client(superuser=True)

        response = client.get(f'{reverse("admin:w9_w9request_changelist")}?{query}')

        assert response.status_code == 400

    def test_it_is_read_only(self, client, staff_client, funded_user):
        found = make(funded_user)
        staff_client(superuser=True)

        assert client.get(reverse('admin:w9_w9request_add')).status_code == 403
        assert client.post(reverse('admin:w9_w9request_delete', args=[found.pk])).status_code == 403
        assert client.get(reverse('admin:w9_w9vendoremail_add')).status_code == 403

    def test_the_vendor_addresses_are_listed(self, client, staff_client, funded_user):
        make(funded_user, email='ar@northwind.com')
        staff_client(superuser=True)

        response = client.get(reverse('admin:w9_w9vendoremail_changelist'))

        assert 'ar@northwind.com' in response.content.decode()

    def test_a_constant_number_of_queries(
        self, client, staff_client, funded_user, django_assert_max_num_queries
    ):
        for n in range(8):
            make(funded_user, f'{chr(97 + n) * 3} Industries')
        staff_client(superuser=True)

        with django_assert_max_num_queries(15):
            assert client.get(reverse('admin:w9_w9request_changelist')).status_code == 200


class TestAdminRevoke:
    def post(self, client, *found):
        return client.post(
            reverse('admin:w9_w9request_changelist'),
            {
                'action': 'revoke_action',
                '_selected_action': [str(r.pk) for r in found],
                'index': 0,
            },
            follow=True,
        )

    def test_the_permission_exists(self):
        assert Permission.objects.filter(
            content_type__app_label='w9', codename='revoke_request'
        ).exists()

    def test_a_superuser_revokes_and_it_is_logged(self, client, staff_client, funded_user):
        live = make(funded_user, 'Live Co')
        done = make(funded_user, 'Done Co')
        vr.revoke_request(done)
        user = staff_client(superuser=True)

        response = self.post(client, live, done)

        assert 'Revoked 1 request(s). 1 had already been revoked.' in response.content.decode()
        live.refresh_from_db()
        assert live.revoked_at is not None
        (entry,) = LogEntry.objects.filter(object_id=str(live.pk), user=user)
        assert 'Revoked the request' in entry.change_message
        assert not LogEntry.objects.filter(object_id=str(done.pk)).exists()

    def test_staff_with_the_permission_can(self, client, staff_client, funded_user):
        found = make(funded_user)
        staff_client('view_w9request', 'revoke_request')

        self.post(client, found)

        found.refresh_from_db()
        assert found.revoked_at is not None

    def test_staff_who_can_only_view_cannot_even_by_posting(
        self, client, staff_client, funded_user
    ):
        found = make(funded_user)
        staff_client('view_w9request')

        listing = client.get(reverse('admin:w9_w9request_changelist'))
        assert 'Revoke selected requests' not in listing.content.decode()
        self.post(client, found)

        found.refresh_from_db()
        assert found.revoked_at is None
        assert not LogEntry.objects.filter(object_id=str(found.pk)).exists()

    def test_the_explicit_check_also_refuses(self, client, staff_client, funded_user):
        from django.contrib import messages
        from django.test import RequestFactory

        from apps.core.admin_site import custom_admin_site

        found = make(funded_user)
        model_admin = custom_admin_site._registry[W9Request]
        request = RequestFactory().post('/')
        request.user = staff_client('view_w9request')
        request.session = {}
        request._messages = messages.storage.default_storage(request)

        model_admin.revoke_action(request, W9Request.objects.filter(pk=found.pk))

        found.refresh_from_db()
        assert found.revoked_at is None


class TestWiring:
    def test_the_job_is_registered_with_a_description(self):
        from apps.core.scheduler import registry as job_registry

        jobs = {spec.name: spec for spec in job_registry.get_jobs()}

        assert 'w9.purge_requests' in jobs and jobs['w9.purge_requests'].description

    def test_the_setting_defaults_to_30_days_and_is_editable(self):
        config = W9Settings.load()

        assert config.request_days == 30
        config.request_days = 7
        config.save()
        assert W9Settings.load().request_days == 7

    def test_a_request_expires_after_the_setting(self, funded_user):
        config = W9Settings.load()
        config.request_days = 5
        config.save()

        found = make(funded_user)

        assert found.expires_at - found.created_at == pytest.approx(
            timedelta(days=5), abs=timedelta(seconds=5)
        )

    def test_the_prefix_skips_the_timezone_and_terms_middleware(self, settings):
        assert '/w9r/' in settings.TIMEZONE_MIDDLEWARE_SKIP_PREFIXES

    def test_the_rules_exist(self, settings):
        for rule in ('W9_REQUEST_USER', 'W9_REQUEST_VIEW_IP', 'W9_REQUEST_UPLOAD_IP'):
            assert rule in settings.RATELIMIT_RULES

    def test_a_public_page_is_never_terms_gated(self, client, funded_user):
        # A signed-in user who has not accepted the terms is not sent to the accept page here.
        found = make(funded_user)
        client.force_login(funded_user)

        assert client.get(f'/w9r/{found.code}').status_code == 200

    def test_the_new_columns_have_database_defaults(self):
        migration = import_module('apps.w9.migrations.0008_requesting_a_w9')
        columns = {}
        for operation in migration.Migration.operations:
            kind = operation.__class__.__name__
            if kind in ('AddField', 'AlterField'):
                columns[f'{operation.model_name}.{operation.name}'] = operation.field
            elif kind == 'CreateModel':
                for name, field in operation.fields:
                    columns[f'{operation.name.lower()}.{name}'] = field
        assert columns['w9settings.request_days'].db_default == 30
        assert columns['w9request.email'].db_default == ''
        assert columns['w9request.message'].db_default == ''
        assert columns['w9form.source'].db_default == 'upload'

    def test_the_review_columns_have_database_defaults_too(self):
        migration = import_module('apps.w9.migrations.0009_request_reports_and_caps')
        columns = {
            f'{operation.model_name}.{operation.name}': operation.field
            for operation in migration.Migration.operations
            if operation.__class__.__name__ == 'AddField'
        }
        assert columns['w9request.upload_starts'].db_default == 0
        assert columns['w9account.request_intake_count'].db_default == 0
        assert columns['w9settings.max_request_files_per_day'].db_default == 20

    def test_the_new_rules_are_configured(self, settings):
        assert settings.RATELIMIT_RULES['W9_REQUEST_REPORT_IP'] == (5, 3600)
        assert settings.RATELIMIT_RULES['W9_REQUEST_REPORT_CODE'] == (20, 3600)

    def test_a_source_choice_exists(self):
        from apps.w9.models import FormSource

        assert FormSource.REQUEST == 'request' and FormSource.REQUEST.label == 'Requested'
