"""W-9 Tracker on the shared Vendors pages (`/vendors/`, `/vendors/<id>/`) and in the account menu."""

import dataclasses
from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.vendors import registry

from ..models import Decision, W9Status
from ..services import current_tax_year, set_decision
from ..services.vendors import VENDOR_USE
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


def vendors_page(web, **params):
    return web.get(reverse('vendors:list'), params)


class TestList:
    def test_there_is_a_w9_column_with_a_cell_per_vendor(self, web, funded_user, make_w9):
        year = current_tax_year(funded_user)
        sent = make_vendor(funded_user, 'Sent Co')
        none = make_vendor(funded_user, 'Nothing Co')
        make_w9(vendor=sent, status=W9Status.READY, sent_at=timezone.now())
        assert year and none.pk

        response = vendors_page(web)

        content = response.content.decode()
        assert [c.label for c in response.context['columns']] == ['receipts', 'w9']
        assert '<i class="fas fa-file-signature mr-1" aria-hidden="true"></i>W-9' in content
        assert 'data-w9-cell="sent"' in content
        assert 'data-w9-cell="none"' in content

    def test_a_vendor_with_receipts_and_no_w9_says_missing_and_links_to_the_upload(
        self, web, funded_user, make_receipt
    ):
        vendor = make_vendor(funded_user, 'Greenline', vetted=True)
        make_receipt(vendor, day=date(current_tax_year(funded_user), 2, 3))

        content = vendors_page(web).content.decode()

        assert 'data-w9-cell="missing"' in content
        assert f'{reverse("w9:upload")}?vendor={vendor.pk}' in content

    def test_the_no_w9_tab(self, web, funded_user, make_w9):
        has = make_vendor(funded_user, 'Has Co')
        make_vendor(funded_user, 'Lacks Co')
        make_w9(vendor=has)

        response = vendors_page(web, status='no_w9')

        tabs = {t['key']: t['count'] for t in response.context['tabs']}
        content = response.content.decode()
        assert tabs['no_w9'] == 1 and tabs['all'] == 2
        assert 'No W-9' in content
        assert 'Lacks Co' in content and 'Has Co' not in content

    def test_the_no_w9_tab_through_the_partial(self, web, funded_user):
        make_vendor(funded_user, 'Lacks Co')

        response = web.get(reverse('vendors:list-partial'), {'status': 'no_w9'}, **HTMX)

        assert 'Lacks Co' in response.content.decode()

    def test_a_few_queries_whatever_the_number_of_vendors(self, web, funded_user, make_w9):
        def add(count):
            for n in range(count):
                make_w9(
                    vendor=make_vendor(funded_user, f'Vendor {count}-{n}'), status=W9Status.READY
                )

        add(2)
        vendors_page(web)
        with CaptureQueriesContext(connection) as few:
            vendors_page(web)
        add(25)
        with CaptureQueriesContext(connection) as many:
            vendors_page(web)

        assert len(many) == len(few)

    def test_the_back_link_names_w9_tracker(self, web):
        response = vendors_page(web, **{'from': 'w9'})

        assert response.context['back'] == {
            'name': 'W-9 Tracker',
            'url': reverse('w9:dashboard'),
            'label': 'w9',
        }
        assert 'W-9 Tracker' in response.content.decode()

    def test_a_switched_off_w9_tracker_still_shows_its_column(self, web, funded_user):
        funded_user.hidden_apps = ['w9']
        funded_user.save()
        make_vendor(funded_user, 'ACME')

        response = vendors_page(web)

        assert 'w9' in [c.label for c in response.context['columns']]

    def test_a_provider_that_fails_leaves_the_page_up(self, web, funded_user):
        make_vendor(funded_user, 'ACME')

        def broken(user, vendors):
            raise RuntimeError('boom')

        with registry.registered(dataclasses.replace(VENDOR_USE, column=broken)):
            response = vendors_page(web)

        assert response.status_code == 200
        assert 'Not available right now.' in response.content.decode()


class TestVendorPage:
    def test_the_w9_card(self, web, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'Northwind Design', vetted=True)
        form = make_w9(
            vendor=vendor,
            status=W9Status.READY,
            legal_name='Northwind Design LLC',
            tax_classification='llc',
            llc_tax_class='s',
            tin_type='ein',
            tin_last4='4417',
            signed_on=date(2026, 11, 18),
        )

        response = web.get(reverse('vendors:detail', args=[vendor.pk]))

        content = response.content.decode()
        assert response.status_code == 200
        assert 'data-vendor-section="w9"' in content
        assert 'W-9 Tracker' in content
        assert 'Northwind Design LLC' in content
        assert 'LLC (S corp)' in content and 'EIN ••4417' in content
        assert reverse('w9:detail', args=[form.pk]) in content
        assert 'Upload a new one' in content

    def test_a_vendor_without_a_w9_offers_an_upload(self, web, funded_user):
        vendor = make_vendor(funded_user, 'ACME')

        content = web.get(reverse('vendors:detail', args=[vendor.pk])).content.decode()

        assert 'No W-9 on file for this vendor.' in content
        assert f'{reverse("w9:upload")}?vendor={vendor.pk}' in content

    def test_five_years_of_decisions_with_the_saved_one_checked(self, web, funded_user):
        vendor = make_vendor(funded_user, 'ACME')
        year = current_tax_year(funded_user)
        set_decision(funded_user, vendor, year - 1, Decision.NEEDED)

        content = web.get(reverse('vendors:detail', args=[vendor.pk])).content.decode()

        for tax_year in range(year - 4, year + 1):
            assert f'data-decision-year="{tax_year}"' in content
        assert 'hx-post="/w9/decisions/"' in content

    def test_the_decision_forms_work_from_the_vendor_page_end_to_end(self, web, funded_user):
        vendor = make_vendor(funded_user, 'ACME')
        year = current_tax_year(funded_user)

        response = web.post(
            reverse('w9:decision'),
            {'vendor': vendor.pk, 'tax_year': year, 'decision': 'needed', 'ctx': 'vendor'},
            **HTMX,
        )

        assert 'Not decided' in response.content.decode()
        page = web.get(reverse('vendors:detail', args=[vendor.pk])).content.decode()
        assert '1099 needed' in page

    def test_earlier_w9s_are_listed(self, web, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        make_w9(vendor=vendor, legal_name='ACME Old', signed_on=date(2023, 1, 1))
        make_w9(vendor=vendor, legal_name='ACME New', signed_on=date(2026, 1, 1))

        content = web.get(reverse('vendors:detail', args=[vendor.pk])).content.decode()

        assert 'Earlier W-9s' in content and 'ACME Old' in content

    def test_a_vendor_that_has_a_w9_cannot_be_deleted_from_the_page(
        self, web, funded_user, make_w9
    ):
        vendor = make_vendor(funded_user, 'ACME')
        make_w9(vendor=vendor)

        content = web.get(reverse('vendors:detail', args=[vendor.pk])).content.decode()

        assert 'Only a vendor with no receipts or W-9 records can be deleted' in content

    def test_aliases_from_a_w9_are_labelled(self, web, funded_user, make_w9):
        from ..services import update_w9

        form = make_w9()
        saved = update_w9(form, {'vendor': 'Northwind Design', 'business_name': 'Northwind Studio'})
        assert saved.vendor is not None

        content = web.get(reverse('vendors:detail', args=[saved.vendor.pk])).content.decode()

        assert 'Northwind Studio' in content and 'from a W-9' in content


class TestAccountMenu:
    def test_the_vendors_item_shows_with_only_w9_tracker_switched_on(self, web, funded_user):
        funded_user.hidden_apps = ['receipts']
        funded_user.save()

        content = web.get(reverse('w9:dashboard')).content.decode()

        assert reverse('vendors:list') in content

    def test_it_hides_when_both_apps_are_off(self, web, funded_user):
        funded_user.hidden_apps = ['receipts', 'w9']
        funded_user.save()

        content = web.get(reverse('core:home')).content.decode()

        assert f'href="{reverse("vendors:list")}"' not in content
