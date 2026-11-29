"""The registry: what the vendor services ask of an app that uses vendors, shown with a fake second
app next to Receipts' (which `ReceiptsConfig.ready()` registered)."""

import pytest
from django.core.exceptions import ValidationError

from apps.vendors import registry
from apps.vendors.models import Vendor, VendorAlias
from apps.vendors.services import (
    delete_vendor,
    drop_if_orphan,
    list_vendors,
    merge_vendors,
    rename_vendor,
)

from .support import FakeApp, make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


class TestTheRegistry:
    def test_receipts_is_registered_by_its_app_config(self):
        assert 'receipts' in [use.label for use in registry.uses()]

    def test_registering_a_label_again_replaces_it(self):
        first, second = FakeApp().use(), FakeApp().use()
        registry.register(first)
        registry.register(second)

        assert [use for use in registry.uses() if use.label == 'fake'] == [second]

    def test_registered_puts_the_registry_back(self):
        before = registry.uses()

        with registry.registered(FakeApp().use()):
            assert len(registry.uses()) == len(before) + 1

        assert registry.uses() == before

    def test_a_use_that_only_counts_can_leave_the_other_hooks_out(self, user):
        keep, other = make_vendor(user, 'ACME'), make_vendor(user, 'Acme Supplies')
        registry.register(registry.VendorUse(label='minimal', count=lambda user_id, ids: {}))

        merge_vendors(keep, [other])
        rename_vendor(keep, 'ACME Corp')

        assert Vendor.objects.count() == 1

    def test_in_use_says_which_apps_use_a_vendor(self, user):
        vendor = make_vendor(user, 'ACME')
        app = FakeApp(rows={1: vendor.pk})
        registry.register(app.use())

        used = registry.in_use(user.pk, [vendor.pk])

        assert [use.label for use in used[vendor.pk]] == ['fake']
        assert registry.is_in_use(user.pk, vendor.pk)
        assert not registry.is_in_use(user.pk, vendor.pk + 1000)


class TestMerge:
    def test_every_app_moves_its_rows_and_hears_what_moved(self, user):
        keep, other = make_vendor(user, 'ACME'), make_vendor(user, 'Acme Supplies')
        app = FakeApp(rows={1: other.pk, 2: keep.pk, 3: other.pk})
        registry.register(app.use())

        merge_vendors(keep, [other])

        assert app.rows == {1: keep.pk, 2: keep.pk, 3: keep.pk}
        assert app.calls == [('reassign', keep.pk, [other.pk]), ('merged', keep.pk, [1, 3])]
        assert not Vendor.objects.filter(pk=other.pk).exists()

    def test_the_aliases_and_the_vetting_still_move(self, user):
        keep, other = make_vendor(user, 'ACME'), make_vendor(user, 'Acme Supplies')
        registry.register(FakeApp().use())

        merge_vendors(keep, [other])

        keep.refresh_from_db()
        assert keep.vetted_at is not None
        assert VendorAlias.objects.filter(vendor=keep).count() == 2

    @pytest.mark.parametrize('hook', ['reassign', 'merged'])
    def test_a_hook_that_raises_rolls_the_whole_merge_back(self, user, hook):
        keep, other = make_vendor(user, 'ACME'), make_vendor(user, 'Acme Supplies')
        app = FakeApp(rows={1: other.pk}, fail_on=hook)
        registry.register(app.use())

        with pytest.raises(RuntimeError, match=hook):
            merge_vendors(keep, [other])

        keep.refresh_from_db()
        assert Vendor.objects.filter(pk=other.pk).exists()
        assert keep.vetted_at is None
        assert VendorAlias.objects.get(vendor=other).vendor_id == other.pk
        assert VendorAlias.objects.filter(vendor=keep).count() == 1


class TestRename:
    def test_the_hook_hears_the_new_name_on_the_vendor_and_the_old_one(self, user):
        vendor = make_vendor(user, 'ACME')
        app = FakeApp()
        registry.register(app.use())

        rename_vendor(vendor, 'ACME, LTD')

        assert app.calls == [('renamed', vendor.pk, 'ACME, LTD', 'ACME')]

    def test_a_refused_rename_calls_no_hook(self, user):
        vendor, _ = make_vendor(user, 'ACME'), make_vendor(user, 'Staples')
        app = FakeApp()
        registry.register(app.use())

        with pytest.raises(ValidationError):
            rename_vendor(vendor, 'Staples')

        assert app.calls == []

    def test_a_hook_that_raises_rolls_the_rename_back(self, user):
        vendor = make_vendor(user, 'ACME', vetted=True)
        registry.register(FakeApp(fail_on='renamed').use())

        with pytest.raises(RuntimeError):
            rename_vendor(vendor, 'ACME, LTD')

        assert Vendor.objects.get(pk=vendor.pk).name == 'ACME'
        assert not VendorAlias.objects.filter(key='acme ltd').exists()


class TestDelete:
    def test_it_is_refused_while_an_app_has_rows_and_names_them(self, user):
        vendor = make_vendor(user, 'ACME')
        registry.register(FakeApp(rows={1: vendor.pk}).use())

        with pytest.raises(ValidationError, match='ACME still has forms. Merge it'):
            delete_vendor(vendor)

        assert Vendor.objects.filter(pk=vendor.pk).exists()

    def test_it_works_once_no_app_has_rows(self, user):
        vendor = make_vendor(user, 'ACME')
        registry.register(FakeApp(rows={1: vendor.pk + 1000}).use())

        delete_vendor(vendor)

        assert not Vendor.objects.filter(pk=vendor.pk).exists()
        assert not VendorAlias.objects.filter(user=user).exists()

    def test_the_message_names_every_app_that_uses_it(self, user):
        vendor = make_vendor(user, 'ACME')
        registry.register(FakeApp(rows={1: vendor.pk}).use())

        with pytest.raises(ValidationError) as caught:
            delete_vendor(vendor)

        assert caught.value.messages == [
            'ACME still has forms. Merge it into another vendor instead of deleting it.'
        ]


class TestDropIfOrphan:
    def test_an_unvetted_vendor_another_app_uses_is_kept(self, user):
        vendor = make_vendor(user, 'ACME')
        registry.register(FakeApp(rows={1: vendor.pk}).use())

        assert drop_if_orphan(vendor.pk) is False

        assert Vendor.objects.filter(pk=vendor.pk).exists()

    def test_it_goes_when_no_app_uses_it(self, user):
        vendor = make_vendor(user, 'ACME')
        registry.register(FakeApp().use())

        assert drop_if_orphan(vendor.pk) is True

    def test_a_vetted_vendor_stays_whoever_uses_it(self, user):
        vendor = make_vendor(user, 'ACME', vetted=True)

        assert drop_if_orphan(vendor.pk) is False


class TestListing:
    def test_the_list_can_be_annotated_by_an_app(self, user):
        make_vendor(user, 'ACME')

        vendors = list_vendors(user, annotate=lambda qs: qs.extra(select={'extra_n': '7'}))

        assert vendors[0].extra_n == 7


class TestAdmin:
    def test_the_list_says_which_apps_use_each_vendor(self, client, admin_user, user):
        from django.urls import reverse

        vendor = make_vendor(user, 'ACME')
        registry.register(FakeApp(rows={1: vendor.pk, 2: vendor.pk}).use())
        client.force_login(admin_user)

        response = client.get(reverse('custom_admin:vendors_vendor_changelist'))

        assert response.status_code == 200
        assert 'forms: 2' in response.content.decode()
