"""What the apps put on the vendor pages through their hooks (`column`, `section`, `tabs`), the
`from` back link, a vendor's own page and the account menu's Vendors item. A fake second app, `fake`
("Forms"), sits next to Receipts."""

import logging
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.receipts.models import ReceiptStatus
from apps.receipts.tests.factories import create_vendor
from apps.vendors import registry
from apps.vendors.models import Vendor

from .support import FakeApp, fake_product, make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HX = {'HTTP_HX_REQUEST': 'true'}


def column_for(user, vendors):
    return registry.VendorColumn(
        heading='Forms',
        icon='fas fa-file',
        template='vendors/tests/forms_cell.html',
        cells={vendor.pk: {'text': f'form of {vendor.name}'} for vendor in vendors},
    )


def section_for(user, vendor):
    return registry.VendorSection(
        template='vendors/tests/forms_section.html', context={'text': f'W-9 of {vendor.name}'}
    )


@pytest.fixture(autouse=True)
def _test_templates(settings, tmp_path):
    """Two tiny templates for the fake app's cell and section."""
    cell = tmp_path / 'vendors' / 'tests' / 'forms_cell.html'
    cell.parent.mkdir(parents=True)
    cell.write_text('<span class="forms-cell">{{ cell.text }}</span>')
    (cell.parent / 'forms_section.html').write_text('<p class="forms-section">{{ text }}</p>')
    engine = settings.TEMPLATES[0]
    settings.TEMPLATES = [{**engine, 'DIRS': [str(tmp_path), *engine.get('DIRS', [])]}]


@pytest.fixture
def forms_app(monkeypatch):
    """The fake app, registered with a column, a section and a tab, and as a product."""
    fake_product(monkeypatch)
    app = FakeApp()
    use = replace(
        app.use(),
        column=column_for,
        section=section_for,
        tabs=lambda user: [
            registry.VendorTab(
                key='no_forms',
                label='No form',
                narrow=lambda qs: qs.exclude(pk__in=set(app.rows.values())),
            )
        ],
    )
    registry.register(use)
    return SimpleNamespace(rows=app.rows, registered=use)


class TestColumns:
    def test_each_app_has_a_column_in_the_users_app_order(self, web, funded_user, forms_app):
        make_vendor(funded_user, 'ACME')

        content = web.get(reverse('vendors:list')).content.decode()

        assert content.index('Receipts</span>') < content.index('Forms</span>')
        assert 'form of ACME' in content and 'data-app-cell="fake"' in content

        funded_user.app_order = ['fake', 'receipts']
        funded_user.save()
        content = web.get(reverse('vendors:list')).content.decode()
        assert content.index('Forms</span>') < content.index('Receipts</span>')

    def test_a_switched_off_apps_column_still_shows(self, web, funded_user, forms_app):
        make_vendor(funded_user, 'ACME')
        funded_user.hidden_apps = ['receipts', 'fake']
        funded_user.save()

        content = web.get(reverse('vendors:list')).content.decode()

        assert 'Receipts</span>' in content and 'Forms</span>' in content

    def test_a_column_that_raises_says_so_and_the_page_stays_up(
        self, web, funded_user, forms_app, caplog
    ):
        make_vendor(funded_user, 'ACME')

        def boom(user, vendors):
            raise RuntimeError('column broke')

        registry.register(replace(forms_app.registered, column=boom))

        with caplog.at_level(logging.ERROR):
            response = web.get(reverse('vendors:list'))

        content = response.content.decode()
        assert response.status_code == 200 and 'ACME' in content
        assert 'Not available right now.' in content
        assert 'Vendor column of fake failed' in caplog.text
        assert 'form of' not in content

    def test_the_grid_has_a_track_per_column(self, web, funded_user, forms_app):
        make_vendor(funded_user, 'ACME')

        content = web.get(reverse('vendors:list')).content.decode()

        assert 'md:grid-cols-[1.5rem_minmax(0,1fr)_9rem_9rem_2.5rem]' in content

    def test_the_list_costs_the_same_queries_for_any_number_of_vendors(
        self, web, funded_user, forms_app, make_receipt
    ):
        def queries() -> int:
            with CaptureQueriesContext(connection) as captured:
                assert web.get(reverse('vendors:list')).status_code == 200
            return len(captured)

        for index in range(3):
            vendor = create_vendor(funded_user, f'Small {index}')
            make_receipt(vendor=vendor.name, vendor_ref=vendor, status=ReceiptStatus.PROCESSED)
        few = queries()
        for index in range(30):
            vendor = create_vendor(funded_user, f'Big {index:02d}')
            make_receipt(vendor=vendor.name, vendor_ref=vendor, status=ReceiptStatus.PROCESSED)

        assert queries() == few

    def test_the_receipts_cell_counts_live_and_trashed_receipts_and_links_to_the_dashboard(
        self, web, funded_user, make_receipt
    ):
        from django.utils import timezone

        vendor = create_vendor(funded_user, 'ACME', vetted=True)
        make_receipt(vendor='ACME', vendor_ref=vendor, receipt_date=date(2026, 10, 9))
        make_receipt(vendor='ACME', vendor_ref=vendor, deleted_at=timezone.now())

        content = web.get(reverse('vendors:list')).content.decode()

        assert f'{reverse("receipts:dashboard")}?vendor={vendor.pk}' in content
        assert '+1 in Trash' in content and 'last 10/09/2026' in content


class TestTabs:
    def test_an_app_adds_a_tab_with_its_own_count_and_list(self, web, funded_user, forms_app):
        used = make_vendor(funded_user, 'Used')
        make_vendor(funded_user, 'Unused')
        forms_app.rows[1] = used.pk

        page = web.get(reverse('vendors:list'), {'status': 'no_forms'}).content.decode()

        tabs = page.split('aria-label="Vendor status"')[1].split('</nav>')[0]
        assert 'No form' in tabs and '>1</span>' in tabs
        assert 'Select Unused' in page and 'Select Used' not in page
        assert 'aria-current="page"' in tabs.split('No form')[0].rsplit('<a ', 1)[1]

    def test_the_partial_serves_the_tab_and_pushes_its_url(self, web, funded_user, forms_app):
        make_vendor(funded_user, 'Unused')

        response = web.get(reverse('vendors:list-partial'), {'status': 'no_forms'}, **HX)

        assert response['HX-Push-Url'] == f'{reverse("vendors:list")}?status=no_forms'
        assert 'Select Unused' in response.content.decode()

    def test_the_tab_combines_with_the_search(self, web, funded_user, forms_app):
        make_vendor(funded_user, 'Alpha')
        make_vendor(funded_user, 'Beta')

        page = web.get(reverse('vendors:list'), {'status': 'no_forms', 'q': 'alp'}).content.decode()

        assert 'Select Alpha' in page and 'Select Beta' not in page

    def test_a_tab_nobody_registered_falls_back_to_all(self, web, funded_user):
        make_vendor(funded_user, 'Alpha')

        page = web.get(reverse('vendors:list'), {'status': 'no_forms'}).content.decode()

        assert 'Select Alpha' in page

    def test_tabs_that_raise_are_left_out(self, web, funded_user, forms_app, caplog):
        make_vendor(funded_user, 'Alpha')

        def boom(user):
            raise RuntimeError('tabs broke')

        registry.register(replace(forms_app.registered, tabs=boom))

        with caplog.at_level(logging.ERROR):
            response = web.get(reverse('vendors:list'))

        assert response.status_code == 200 and 'No form' not in response.content.decode()
        assert 'Vendor tabs of fake failed' in caplog.text


class TestFrom:
    def test_from_sets_the_back_link(self, web, funded_user):
        content = web.get(reverse('vendors:list'), {'from': 'receipts'}).content.decode()

        assert f'href="{reverse("receipts:dashboard")}"' in content
        assert 'fa-arrow-left mr-1" aria-hidden="true"></i>Receipts' in content

    def test_without_it_the_first_visible_app_that_uses_vendors_is_the_back_link(
        self, web, funded_user, forms_app
    ):
        funded_user.app_order = ['fake', 'receipts']
        funded_user.save()

        content = web.get(reverse('vendors:list')).content.decode()

        assert 'aria-hidden="true"></i>Forms' in content

    def test_an_unknown_from_is_ignored(self, web, funded_user):
        content = web.get(reverse('vendors:list'), {'from': 'nonsense'}).content.decode()

        assert 'aria-hidden="true"></i>Receipts' in content and 'from=nonsense' not in content

    def test_with_every_app_switched_off_there_is_no_back_link(self, web, funded_user):
        funded_user.hidden_apps = ['receipts']
        funded_user.save()

        content = web.get(reverse('vendors:list')).content.decode()

        assert 'fa-arrow-left' not in content

    def test_from_is_carried_by_the_tabs_the_search_the_pager_and_the_row_links(
        self, web, funded_user
    ):
        for index in range(55):
            create_vendor(funded_user, f'Vendor {index:02d}')

        content = web.get(reverse('vendors:list'), {'from': 'receipts'}).content.decode()

        assert 'status=to_vet&amp;from=receipts' in content  # a tab
        assert '<input type="hidden" name="from" value="receipts">' in content  # the search form
        assert 'page=2&amp;from=receipts' in content  # the pager
        vendor = Vendor.objects.get(name='Vendor 00')
        assert f'{reverse("vendors:detail", args=[vendor.pk])}?from=receipts' in content
        assert 'next=%2Fvendors%2F%3Ffrom%3Dreceipts' in content  # where the actions come back to

    def test_the_partial_pushes_a_url_with_from(self, web, funded_user):
        create_vendor(funded_user, 'ACME')

        response = web.get(reverse('vendors:list-partial'), {'from': 'receipts', 'q': 'ac'}, **HX)

        assert response['HX-Push-Url'] == f'{reverse("vendors:list")}?q=ac&from=receipts'

    def test_from_is_not_a_filter(self, web, funded_user):
        content = web.get(reverse('vendors:list'), {'from': 'receipts'}).content.decode()

        assert 'No vendors yet.' in content  # not "No vendors found."


class TestDetail:
    @pytest.fixture
    def acme(self, funded_user, make_receipt):
        vendor = create_vendor(
            funded_user, 'ACME', vetted=True, aliases=('ACME Industries, LLC', 'Acme Oakland')
        )
        for day, amount, currency in (
            (date(2026, 10, 9), '100.50', 'USD'),
            (date(2026, 3, 1), '20.00', 'USD'),
            (date(2025, 6, 6), '7.25', 'EUR'),
        ):
            make_receipt(
                vendor='ACME',
                vendor_ref=vendor,
                receipt_date=day,
                amount=Decimal(amount),
                currency=currency,
                status=ReceiptStatus.PROCESSED,
            )
        return vendor

    def test_it_shows_the_vendor_and_where_its_names_came_from(self, web, acme):
        from apps.vendors.models import VendorAlias, VendorAliasSource

        VendorAlias.objects.filter(vendor=acme, name='Acme Oakland').update(
            source=VendorAliasSource.EXTRACTED
        )

        response = web.get(reverse('vendors:detail', args=[acme.pk]))
        content = response.content.decode()

        assert response.status_code == 200
        assert '<title>ACME - Vendors - ZipTrigo</title>' in content
        assert '<h1' in content and 'Vetted' in content
        assert '&ldquo;ACME Industries, LLC&rdquo; (set by you)' in content
        assert '&ldquo;Acme Oakland&rdquo; (read on a receipt)' in content
        assert '&ldquo;ACME&rdquo;' not in content  # its own name is not "also known as"

    def test_the_receipts_section_has_receipts_per_year_and_totals_by_currency(self, web, acme):
        content = web.get(reverse('vendors:detail', args=[acme.pk])).content.decode()

        section = content.split('data-vendor-section="receipts"')[1].split('</section>')[0]
        assert '2026' in section and '120.50' in section and 'USD' in section
        assert '2025' in section and '7.25' in section and 'EUR' in section
        assert section.index('2026') < section.index('2025')
        assert 'last receipt 10/09/2026'.lower() in section.lower()
        assert 'Processed receipts only' in section
        assert f'{reverse("receipts:dashboard")}?vendor={acme.pk}' in section

    def test_only_processed_live_receipts_are_totalled(self, web, acme, make_receipt):
        from django.utils import timezone

        make_receipt(
            vendor='ACME',
            vendor_ref=acme,
            receipt_date=date(2026, 5, 5),
            amount=Decimal('999'),
            currency='USD',
            status=ReceiptStatus.NEEDS_REVIEW,
        )
        make_receipt(
            vendor='ACME',
            vendor_ref=acme,
            receipt_date=date(2026, 5, 6),
            amount=Decimal('888'),
            currency='USD',
            status=ReceiptStatus.PROCESSED,
            deleted_at=timezone.now(),
        )

        content = web.get(reverse('vendors:detail', args=[acme.pk])).content.decode()

        section = content.split('data-vendor-section="receipts"')[1].split('</section>')[0]
        assert '120.50' in section and '999' not in section and '888' not in section
        assert '1 more in the Trash' in section

    def test_a_vendor_without_receipts_says_so_and_can_be_deleted(self, web, funded_user):
        vendor = create_vendor(funded_user, 'Empty Shop')

        content = web.get(reverse('vendors:detail', args=[vendor.pk])).content.decode()

        assert 'No processed receipts from this vendor yet.' in content
        assert f'data-url="{reverse("vendors:delete", args=[vendor.pk])}' in content
        assert 'New vendor' in content and 'Mark as vetted' in content

    def test_a_vendor_in_use_cannot_be_deleted_from_its_page(self, web, acme):
        content = web.get(reverse('vendors:detail', args=[acme.pk])).content.decode()

        assert f'data-url="{reverse("vendors:delete", args=[acme.pk])}' not in content
        assert 'Only a vendor with no receipts can be deleted' in content
        assert 'Mark as not vetted' in content

    def test_the_actions_come_back_to_the_page(self, web, acme):
        content = web.get(
            reverse('vendors:detail', args=[acme.pk]), {'from': 'receipts'}
        ).content.decode()

        page = f'{reverse("vendors:detail", args=[acme.pk])}?from=receipts'
        assert f'{reverse("vendors:rename", args=[acme.pk])}?next=' in content
        assert 'then=detail' in content
        assert f'name="next" value="{page}"' in content  # the vet form

    def test_another_users_vendor_is_a_404(self, web, other_user):
        theirs = create_vendor(other_user, 'Theirs')

        assert web.get(reverse('vendors:detail', args=[theirs.pk])).status_code == 404

    def test_anonymous_users_are_sent_to_login(self, client, funded_user):
        vendor = create_vendor(funded_user, 'ACME')

        response = client.get(reverse('vendors:detail', args=[vendor.pk]))

        assert response.status_code == 302 and response['Location'].startswith(
            reverse('accounts:login')
        )

    def test_every_app_gets_a_section_in_the_users_order(self, web, funded_user, forms_app):
        vendor = make_vendor(funded_user, 'ACME')

        content = web.get(reverse('vendors:detail', args=[vendor.pk])).content.decode()

        assert 'W-9 of ACME' in content
        assert content.index('data-vendor-section="receipts"') < content.index(
            'data-vendor-section="fake"'
        )

    def test_a_section_that_raises_says_so_and_the_page_stays_up(
        self, web, funded_user, forms_app, caplog
    ):
        vendor = make_vendor(funded_user, 'ACME')

        def boom(user, vendor):
            raise RuntimeError('section broke')

        registry.register(replace(forms_app.registered, section=boom))

        with caplog.at_level(logging.ERROR):
            response = web.get(reverse('vendors:detail', args=[vendor.pk]))

        content = response.content.decode()
        assert response.status_code == 200 and 'Not available right now.' in content
        assert 'Vendor section of fake failed' in caplog.text
        assert 'data-vendor-section="receipts"' in content

    def test_html_in_a_name_is_escaped(self, web, funded_user):
        vendor = create_vendor(funded_user, '<script>alert(1)</script>')

        content = web.get(reverse('vendors:detail', args=[vendor.pk])).content.decode()

        assert '<script>alert(1)' not in content and '&lt;script&gt;' in content


class TestActionsFromTheVendorPage:
    def test_a_rename_from_the_page_stays_on_it(self, web, funded_user):
        vendor = create_vendor(funded_user, 'Blue Bottle')
        page = reverse('vendors:detail', args=[vendor.pk])

        response = web.post(
            reverse('vendors:rename', args=[vendor.pk]),
            {'name': 'Blue Bottle Coffee', 'vetted': '1', 'next': page, 'then': 'detail'},
            **HX,
        )

        assert response['HX-Redirect'] == page

    def test_merging_into_another_goes_to_the_page_of_the_vendor_kept(self, web, funded_user):
        keep = create_vendor(funded_user, 'ACME', vetted=True)
        gone = create_vendor(funded_user, 'ACME Ind.')

        response = web.post(
            reverse('vendors:merge'),
            {
                'mode': 'into',
                'ids': [gone.pk],
                'keep': keep.pk,
                'next': f'{reverse("vendors:detail", args=[gone.pk])}?from=receipts',
                'then': 'detail',
            },
            **HX,
        )

        assert (
            response['HX-Redirect'] == f'{reverse("vendors:detail", args=[keep.pk])}?from=receipts'
        )
        assert not Vendor.objects.filter(pk=gone.pk).exists()

    def test_the_merge_dialog_of_the_page_carries_then(self, web, funded_user):
        vendor = create_vendor(funded_user, 'ACME')
        create_vendor(funded_user, 'Other')

        response = web.get(
            reverse('vendors:merge'),
            {'from': vendor.pk, 'then': 'detail', 'next': '/vendors/'},
            **HX,
        )

        assert 'name="then" value="detail"' in response.content.decode()

    def test_deleting_from_the_page_goes_to_the_list(self, web, funded_user):
        vendor = create_vendor(funded_user, 'Empty Shop')
        page = reverse('vendors:detail', args=[vendor.pk])

        response = web.post(reverse('vendors:delete', args=[vendor.pk]), {'next': page})

        assert response.status_code == 302 and response['Location'] == reverse('vendors:list')

    def test_marking_it_vetted_from_the_page_goes_back_to_the_page(self, web, funded_user):
        vendor = create_vendor(funded_user, 'ACME')
        page = reverse('vendors:detail', args=[vendor.pk])

        response = web.post(reverse('vendors:vet'), {'ids': [vendor.pk], 'next': page})

        assert response.status_code == 302 and response['Location'] == page
        vendor.refresh_from_db()
        assert vendor.vetted_at is not None


class TestTheAccountMenu:
    def item(self, web) -> str:
        content = web.get(reverse('accounts:account')).content.decode()
        menu = content.split('id="account-menu"')[1].split('</form>')[0]
        return menu

    def test_the_menu_has_a_vendors_item_after_settings(self, web):
        menu = self.item(web)

        assert f'href="{reverse("vendors:list")}"' in menu and 'fa-store' in menu
        assert menu.index('Settings') < menu.index('Vendors') < menu.index('Logout')

    def test_it_is_hidden_when_no_app_that_uses_vendors_is_switched_on(self, web, funded_user):
        funded_user.hidden_apps = ['receipts']
        funded_user.save()

        assert 'Vendors' not in self.item(web)

    def test_another_app_that_uses_vendors_brings_it_back(self, web, funded_user, forms_app):
        funded_user.hidden_apps = ['receipts']
        funded_user.save()

        assert 'Vendors' in self.item(web)

        funded_user.hidden_apps = ['receipts', 'fake']
        funded_user.save()
        assert 'Vendors' not in self.item(web)

    def test_it_is_marked_current_on_the_vendors_pages(self, web, funded_user):
        vendor = create_vendor(funded_user, 'ACME')
        for page in (reverse('vendors:list'), reverse('vendors:detail', args=[vendor.pk])):
            content = web.get(page).content.decode()
            menu = content.split('id="account-menu"')[1].split('</form>')[0]
            assert 'aria-current="page"' in menu

        assert 'aria-current' not in self.item(web)

    def test_an_anonymous_visitor_has_no_item(self, client):
        content = client.get(reverse('accounts:login')).content.decode()

        assert 'fa-store' not in content


class TestEveryPage:
    @pytest.mark.parametrize('name', ['list', 'detail'])
    def test_pages_follow_the_design_checklist(self, web, funded_user, name):
        vendor = create_vendor(funded_user, 'ACME')
        args = [vendor.pk] if name == 'detail' else []

        response = web.get(reverse(f'vendors:{name}', args=args))
        content = response.content.decode()

        assert ' - ZipTrigo</title>' in content and content.count('<h1') == 1
        assert 'alert(' not in content and 'window.confirm' not in content
        assert '<script src="/static/core/js/fragment_modal.js"></script>' in content
        assert 'csrftoken' in response.cookies
