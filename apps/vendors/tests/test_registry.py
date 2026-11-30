"""The registry: what the vendor services ask of an app that uses vendors, shown with a fake second
app next to Receipts' (which `ReceiptsConfig.ready()` registered)."""

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models.deletion import RestrictedError
from django.test.utils import CaptureQueriesContext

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

    def test_is_in_use_stops_at_the_first_app_that_uses_the_vendor(self, user):
        vendor = make_vendor(user, 'ACME')
        first, second = FakeApp(label='a', rows={1: vendor.pk}), FakeApp(label='b')
        with registry.registered(first.use(), second.use()):
            registry.unregister('receipts')

            assert registry.is_in_use(user.pk, vendor.pk)

        assert (first.exists_calls, second.exists_calls) == (1, 0)

    def test_an_app_with_no_exists_hook_is_asked_through_count(self, user):
        vendor = make_vendor(user, 'ACME')
        use = registry.VendorUse(label='plain', count=lambda user_id, ids: {ids[0]: 2})

        assert use.has_rows(user.pk, vendor.pk)
        assert not registry.VendorUse(label='none').has_rows(user.pk, vendor.pk)

    def test_in_use_says_which_apps_use_a_vendor(self, user):
        vendor = make_vendor(user, 'ACME')
        app = FakeApp(rows={1: vendor.pk})
        registry.register(app.use())

        used = registry.in_use(user.pk, [vendor.pk])

        assert [use.label for use in used[vendor.pk]] == ['fake']
        assert registry.is_in_use(user.pk, vendor.pk)
        assert not registry.is_in_use(user.pk, vendor.pk + 1000)


class TestUsageOf:
    """`usage_of` reads the counts `annotate_usage` put on the vendors, and counts only what is
    missing: one source of truth for the list, the suggestions and the merge dialogs."""

    def test_the_annotations_are_read_without_counting_again(self, user):
        vendor = make_vendor(user, 'ACME')
        app = FakeApp(rows={1: vendor.pk, 2: vendor.pk})
        registry.register(app.use())
        annotated = list(registry.annotate_usage(Vendor.objects.filter(pk=vendor.pk)))
        app.rows.clear()  # (a recount would now say nothing)

        usage = registry.usage_of(user.pk, annotated)

        assert [(use.label, rows) for use, rows in usage[vendor.pk] if use.label == 'fake'] == [
            ('fake', 2)
        ]

    def test_a_vendor_loaded_without_the_annotation_is_counted(self, user):
        vendor = make_vendor(user, 'ACME')
        registry.register(FakeApp(rows={1: vendor.pk}).use())

        usage = registry.usage_of(user.pk, [vendor])

        assert [(use.label, rows) for use, rows in usage[vendor.pk]] == [('fake', 1)]

    def test_an_app_without_annotate_is_counted_once_for_all_the_vendors(self, user):
        first, second = make_vendor(user, 'ACME'), make_vendor(user, 'Beta')
        app = FakeApp(rows={1: first.pk, 2: second.pk}, with_annotate=False)
        counted = []
        use = app.use()
        registry.register(
            registry.VendorUse(
                label=use.label,
                count=lambda user_id, ids: counted.append(list(ids)) or app.count(user_id, ids),
            )
        )
        vendors = list(registry.annotate_usage(Vendor.objects.filter(user=user)))

        usage = registry.usage_of(user.pk, vendors)

        assert counted == [[first.pk, second.pk]] or counted == [[second.pk, first.pk]]
        assert set(usage) == {first.pk, second.pk}

    def test_vendors_nobody_uses_are_absent(self, user):
        vendor = make_vendor(user, 'ACME')
        registry.register(FakeApp().use())

        assert registry.usage_of(user.pk, [vendor]) == {}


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


class TestMessagesNameTheAppsThatHaveRows:
    """With two apps registered, a refusal names only the apps that really have rows."""

    @staticmethod
    def fail_the_delete(monkeypatch):
        """Deleting a vendor finds a row an app filed under it meanwhile (`RESTRICT`)."""
        from django.db.models.query import QuerySet

        real = QuerySet.delete

        def refuse_queryset(self):
            if self.model is Vendor:
                raise RestrictedError('restricted', set())
            return real(self)

        def refuse_instance(self, *args, **kwargs):
            raise RestrictedError('restricted', set())

        monkeypatch.setattr(QuerySet, 'delete', refuse_queryset)
        monkeypatch.setattr(Vendor, 'delete', refuse_instance)

    @staticmethod
    def files_a_row_when_merged(app: FakeApp) -> None:
        """After the app moved its rows, one more is filed under a merged vendor."""
        real = app.reassign

        def reassign(keep, others):
            moved = real(keep, others)
            app.rows[99] = others[0].pk
            return moved

        app.reassign = reassign

    def test_a_merge_that_loses_a_race_names_the_app_that_filed_a_row(self, user, monkeypatch):
        keep, other = make_vendor(user, 'ACME'), make_vendor(user, 'Acme Supplies')
        app = FakeApp()
        self.files_a_row_when_merged(app)
        registry.register(app.use())
        self.fail_the_delete(monkeypatch)

        with pytest.raises(ValidationError) as caught:
            merge_vendors(keep, [other])

        assert caught.value.messages == [
            'A form was just filed under one of these vendors. Try again.'
        ]

    def test_a_merge_with_no_row_found_again_is_neutral(self, user, monkeypatch):
        keep, other = make_vendor(user, 'ACME'), make_vendor(user, 'Acme Supplies')
        registry.register(FakeApp().use())
        self.fail_the_delete(monkeypatch)

        with pytest.raises(ValidationError) as caught:
            merge_vendors(keep, [other])

        assert caught.value.messages == [
            'Something was just filed under one of these vendors. Try again.'
        ]

    def test_a_merge_names_only_the_apps_with_rows(self, user, monkeypatch):
        keep, other = make_vendor(user, 'ACME'), make_vendor(user, 'Acme Supplies')
        filing, quiet = FakeApp(label='filing'), FakeApp(label='quiet')
        self.files_a_row_when_merged(filing)
        registry.register(filing.use())
        registry.register(quiet.use())
        self.fail_the_delete(monkeypatch)

        with pytest.raises(ValidationError) as caught:
            merge_vendors(keep, [other])

        assert caught.value.messages == [
            'A form was just filed under one of these vendors. Try again.'
        ]

    def test_a_delete_that_loses_a_race_names_the_apps_that_have_rows(self, user, monkeypatch):
        vendor = make_vendor(user, 'ACME')
        filing, quiet = FakeApp(label='filing'), FakeApp(label='quiet')
        registry.register(filing.use())
        registry.register(quiet.use())
        self.fail_the_delete(monkeypatch)
        original = registry.in_use
        calls = []

        def in_use(user_id, ids):
            calls.append(1)
            if len(calls) == 1:  # the check before the delete: nothing yet
                return original(user_id, ids)
            filing.rows[1] = vendor.pk  # filed in between
            return original(user_id, ids)

        monkeypatch.setattr(registry, 'in_use', in_use)

        with pytest.raises(ValidationError) as caught:
            delete_vendor(vendor)

        assert caught.value.messages == [
            'ACME still has forms. Merge it into another vendor instead of deleting it.'
        ]

    def test_a_delete_that_finds_no_row_again_is_neutral(self, user, monkeypatch):
        vendor = make_vendor(user, 'ACME')
        registry.register(FakeApp().use())
        self.fail_the_delete(monkeypatch)

        with pytest.raises(ValidationError) as caught:
            delete_vendor(vendor)

        assert caught.value.messages == [
            'ACME is still in use. Merge it into another vendor instead of deleting it.'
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

    def test_receipts_counts_live_and_trashed_receipts_in_the_column(
        self, client, admin_user, user
    ):
        from django.urls import reverse
        from django.utils import timezone

        from apps.receipts.models import Receipt

        vendor = make_vendor(user, 'ACME')
        Receipt.objects.create(user=user, vendor='ACME', vendor_ref=vendor)
        Receipt.objects.create(
            user=user, vendor='ACME', vendor_ref=vendor, deleted_at=timezone.now()
        )
        client.force_login(admin_user)

        response = client.get(reverse('custom_admin:vendors_vendor_changelist'))

        assert 'receipts: 2' in response.content.decode()

    def test_an_app_with_no_annotate_hook_is_still_counted(self, client, admin_user, user):
        from django.urls import reverse

        vendor = make_vendor(user, 'ACME')
        registry.register(FakeApp(rows={1: vendor.pk}, with_annotate=False).use())
        client.force_login(admin_user)

        response = client.get(reverse('custom_admin:vendors_vendor_changelist'))

        assert 'forms: 1' in response.content.decode()

    def test_the_column_sorts_by_the_total(self, client, admin_user, user):
        from django.urls import reverse

        busy, quiet = make_vendor(user, 'Busy'), make_vendor(user, 'Quiet')
        registry.register(FakeApp(rows={1: busy.pk, 2: busy.pk, 3: busy.pk}).use())
        client.force_login(admin_user)
        url = reverse('custom_admin:vendors_vendor_changelist')

        def order(sort: str) -> list[str]:
            page = client.get(url, {'o': sort}).content.decode()
            return sorted(['Busy', 'Quiet'], key=lambda name: page.index(f'>{name}</a>'))

        columns = ['name', 'user', 'vetted', 'in_use', 'created_at']
        in_use = columns.index('in_use')  # `o` counts the columns of `list_display` from 0
        assert order(str(in_use)) == ['Quiet', 'Busy']
        assert order(str(-in_use)) == ['Busy', 'Quiet']
        assert quiet.pk and busy.pk

    def test_the_changelist_costs_the_same_queries_for_any_number_of_vendors(
        self, client, admin_user, user
    ):
        from django.urls import reverse

        app = FakeApp()
        registry.register(app.use())
        client.force_login(admin_user)
        url = reverse('custom_admin:vendors_vendor_changelist')

        def queries() -> int:
            with CaptureQueriesContext(connection) as captured:
                assert client.get(url).status_code == 200
            return len(captured)

        for n in range(2):
            app.rows[n] = make_vendor(user, f'Few {n}').pk
        few = queries()
        for n in range(8):
            app.rows[100 + n] = make_vendor(user, f'Many {n}').pk
        many = queries()

        assert many == few
