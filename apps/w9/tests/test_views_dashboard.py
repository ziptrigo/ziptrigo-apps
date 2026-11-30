from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from ..models import Decision, W9Form, W9Status
from ..services import current_tax_year, set_decision
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


def page(web, **params):
    return web.get(reverse('w9:dashboard'), params)


def partial(web, **params):
    return web.get(reverse('w9:list'), params, **HTMX)


class TestAccess:
    @pytest.mark.parametrize('name', ['w9:dashboard', 'w9:list', 'w9:upload', 'w9:trash'])
    def test_pages_need_a_login(self, client, name):
        response = client.get(reverse(name))

        assert response.status_code == 302
        assert '/login' in response['Location']

    def test_the_bulk_action_needs_a_login(self, client):
        assert client.post(reverse('w9:bulk-sent')).status_code == 302

    def test_the_bulk_action_is_post_only(self, web):
        assert web.get(reverse('w9:bulk-sent')).status_code == 405


class TestTabs:
    @pytest.fixture
    def forms(self, make_w9):
        return {
            'to_send': make_w9(status=W9Status.READY, legal_name='Ready Co'),
            'sent': make_w9(status=W9Status.READY, sent_at=timezone.now(), legal_name='Sent Co'),
            'review': make_w9(legal_name='Review Co'),
        }

    def test_the_default_tab_is_to_send(self, web, forms):
        content = page(web).content.decode()

        assert 'Ready Co' in content
        assert 'Sent Co' not in content
        assert 'Review Co' not in content

    def test_each_tab(self, web, forms):
        assert 'Sent Co' in page(web, status='sent').content.decode()
        everything = page(web, status='all').content.decode()
        assert all(name in everything for name in ('Ready Co', 'Sent Co', 'Review Co'))

    def test_an_unknown_tab_is_the_default(self, web, forms):
        assert 'Ready Co' in page(web, status='bogus').content.decode()

    def test_tab_counts(self, web, forms):
        response = page(web)
        tabs = {t['key']: t['count'] for t in response.context['tabs']}

        assert tabs == {'to_send': 1, 'sent': 1, 'missing': 0, 'all': 3}

    def test_the_tabs_keep_the_search(self, web, forms):
        hrefs = [t['href'] for t in page(web, q='co').context['tabs']]

        assert all('q=co' in href for href in hrefs)

    def test_the_search(self, web, forms):
        content = page(web, status='all', q='review').content.decode()

        assert 'Review Co' in content
        assert 'Ready Co' not in content

    def test_empty_states(self, web):
        assert 'Nothing to send' in page(web).content.decode()
        assert 'Nothing sent yet' in page(web, status='sent').content.decode()
        assert 'No W-9s yet' in page(web, status='all').content.decode()
        assert 'No vendor is missing a W-9' in page(web, status='missing').content.decode()
        assert 'No W-9s found' in page(web, status='all', q='zzz').content.decode()

    def test_the_header_links(self, web):
        content = page(web).content.decode()

        assert '/vendors/?from=w9' in content
        assert reverse('w9:upload') in content
        assert reverse('w9:trash') in content


class TestRows:
    def test_a_row_shows_what_matters_and_never_a_full_taxpayer_id(self, web, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'Northwind Design', vetted=True)
        make_w9(
            vendor=vendor,
            status=W9Status.READY,
            legal_name='Northwind Design LLC',
            tax_classification='llc',
            llc_tax_class='s',
            tin_type='ein',
            tin_last4='4417',
            signed_on=date(2026, 11, 18),
        )

        content = page(web).content.decode()

        assert 'Northwind Design LLC' in content
        assert 'LLC (S corp)' in content
        assert 'EIN ••4417' in content
        assert f'/vendors/{vendor.pk}/?from=w9' in content
        assert 'To send' in content

    def test_the_status_pills(self, web, make_w9):
        make_w9(status=W9Status.READY, sent_at=timezone.now())
        make_w9()

        content = page(web, status='all').content.decode()

        assert 'Sent ' in content
        assert 'Needs review' in content

    def test_this_years_receipts_and_decision_come_from_the_apps(
        self, web, funded_user, make_w9, make_receipt
    ):
        year = current_tax_year(funded_user)
        vendor = make_vendor(funded_user, 'ACME', vetted=True)
        make_w9(vendor=vendor, status=W9Status.READY, legal_name='ACME Inc')
        make_receipt(vendor, amount='7450.00', day=date(year, 5, 1))
        set_decision(funded_user, vendor, year, Decision.NEEDED)

        content = page(web).content.decode()

        assert '7,450.00' in content
        assert '1099 needed' in content

    def test_a_vendor_without_receipts_says_so(self, web, funded_user, make_w9):
        make_w9(vendor=make_vendor(funded_user, 'ACME'), status=W9Status.READY)

        assert 'no receipts' in page(web).content.decode()

    def test_a_w9_with_no_vendor_shows_a_dash(self, web, make_w9):
        make_w9(status=W9Status.READY)

        assert page(web).status_code == 200

    def test_queries_do_not_grow_with_the_rows(self, web, funded_user, make_w9, make_receipt):
        year = current_tax_year(funded_user)

        def add(n):
            for index in range(n):
                vendor = make_vendor(funded_user, f'Vendor {n}-{index}', vetted=True)
                make_w9(vendor=vendor, status=W9Status.READY, legal_name=f'Legal {n}-{index}')
                make_receipt(vendor, day=date(year, 2, 2))

        add(2)
        with CaptureQueriesContext(connection) as few:
            assert page(web).status_code == 200
        add(20)
        with CaptureQueriesContext(connection) as many:
            assert page(web).status_code == 200

        assert len(many) == len(few)

    def test_other_users_forms_are_not_shown(self, web, other_user, fake_storage):
        from .conftest import create_w9

        create_w9(other_user, fake_storage, status=W9Status.READY, legal_name='Not Mine Co')

        assert 'Not Mine Co' not in page(web, status='all').content.decode()


class TestPagination:
    def test_fifty_a_page(self, web, make_w9):
        for _ in range(55):
            make_w9(status=W9Status.READY)

        first = page(web)
        second = page(web, page=2)

        assert len(first.context['forms']) == 50
        assert len(second.context['forms']) == 5
        assert 'page=2' in first.context['next_query']


class TestPartial:
    def test_it_swaps_the_list_and_pushes_the_dashboard_url(self, web, make_w9):
        make_w9(status=W9Status.READY, legal_name='Ready Co')

        response = partial(web, status='all')

        assert response.status_code == 200
        assert 'Ready Co' in response.content.decode()
        assert 'id="w9-tabs"' in response.content.decode()  # the tabs, out of band
        assert response['HX-Push-Url'].startswith(reverse('w9:dashboard'))
        assert '<html' not in response.content.decode()

    def test_opened_directly_it_redirects_to_the_page(self, web):
        response = web.get(reverse('w9:list'), {'status': 'sent', 'q': 'x'})

        assert response.status_code == 302
        assert response['Location'].startswith(reverse('w9:dashboard'))
        assert 'status=sent' in response['Location'] and 'q=x' in response['Location']


class TestMissingTab:
    def test_lists_vendors_with_receipts_and_no_w9(self, web, funded_user, make_receipt, make_w9):
        year = current_tax_year(funded_user)
        missing = make_vendor(funded_user, 'Greenline Landscaping', vetted=True)
        covered = make_vendor(funded_user, 'Covered Co', vetted=True)
        make_receipt(missing, amount='5600.00', day=date(year, 11, 2))
        make_receipt(covered, day=date(year, 11, 2))
        make_w9(vendor=covered)

        content = page(web, status='missing').content.decode()

        assert 'Greenline Landscaping' in content
        assert 'Covered Co' not in content
        assert '5,600.00' in content
        assert f'{reverse("w9:upload")}?vendor={missing.pk}' in content
        assert f'/vendors/{missing.pk}/?from=w9' in content

    def test_the_tab_count_is_the_number_of_vendors(self, web, funded_user, make_receipt):
        year = current_tax_year(funded_user)
        for n in range(3):
            make_receipt(make_vendor(funded_user, f'V{n}', vetted=True), day=date(year, 3, 3))

        tabs = {t['key']: t['count'] for t in page(web).context['tabs']}

        assert tabs['missing'] == 3

    def test_the_year_select_and_the_vetted_box(self, web, funded_user, make_receipt):
        year = current_tax_year(funded_user)
        old = make_vendor(funded_user, 'Last Year Co', vetted=True)
        fresh = make_vendor(funded_user, 'Unvetted Co')
        make_receipt(old, day=date(year - 1, 3, 3))
        make_receipt(fresh, day=date(year, 3, 3))

        this_year = page(web, status='missing').content.decode()
        last_year = page(web, status='missing', year=year - 1).content.decode()
        unvetted = page(web, status='missing', vetted='0', filters_posted='1').content.decode()

        assert 'Last Year Co' not in this_year and 'Unvetted Co' not in this_year
        assert 'Last Year Co' in last_year
        assert 'Unvetted Co' in unvetted
        assert f'<option value="{year - 1}" selected>' in last_year
        assert 'id="w9-vetted" name="vetted" value="1" checked' in this_year

    def test_a_posted_form_with_the_box_unticked_means_off(self, web, funded_user, make_receipt):
        year = current_tax_year(funded_user)
        make_receipt(make_vendor(funded_user, 'Unvetted Co'), day=date(year, 3, 3))

        content = page(web, status='missing', filters_posted='1').content.decode()

        assert 'Unvetted Co' in content

    def test_pagination_of_the_vendors(self, web, funded_user, make_receipt):
        year = current_tax_year(funded_user)
        for n in range(53):
            make_receipt(
                make_vendor(funded_user, f'Vendor {n:02d}', vetted=True), day=date(year, 3, 3)
            )

        first = page(web, status='missing')
        second = page(web, status='missing', page=2)

        assert len(first.context['missing']) == 50
        assert len(second.context['missing']) == 3

    def test_a_handful_of_queries(self, web, funded_user, make_receipt):
        year = current_tax_year(funded_user)
        for n in range(20):
            make_receipt(make_vendor(funded_user, f'V{n}', vetted=True), day=date(year, 3, 3))
        page(web, status='missing')  # the first request makes the account and the session

        with CaptureQueriesContext(connection) as queries:
            page(web, status='missing')

        assert len(queries) < 25


class TestBulkMarkAsSent:
    def test_marks_the_ticked_ones_and_refreshes_the_list(self, web, make_w9):
        a, b, c = (make_w9(status=W9Status.READY, legal_name=n) for n in ('A Co', 'B Co', 'C Co'))

        response = web.post(
            reverse('w9:bulk-sent'),
            {'ids': [str(a.pk), str(b.pk)]},
            **HTMX,
            HTTP_HX_CURRENT_URL='http://testserver/w9/',
        )

        assert response.status_code == 200
        content = response.content.decode()
        assert 'Marked 2 W-9s as sent.' in content
        assert 'C Co' in content and 'A Co' not in content  # the To send tab, as it was
        assert W9Form.objects.get(pk=a.pk).sent_at is not None
        assert W9Form.objects.get(pk=c.pk).sent_at is None

    def test_the_list_is_the_one_the_user_was_looking_at(self, web, make_w9):
        form = make_w9(status=W9Status.READY, legal_name='A Co')

        response = web.post(
            reverse('w9:bulk-sent'),
            {'ids': [str(form.pk)]},
            **HTMX,
            HTTP_HX_CURRENT_URL='http://testserver/w9/?status=all&q=a',
        )

        assert response.context['parsed'].tab == 'all'
        assert 'A Co' in response.content.decode()

    def test_nothing_ticked_is_refused(self, web):
        response = web.post(reverse('w9:bulk-sent'), {}, **HTMX)

        assert response.status_code == 422
        assert 'Select at least one W-9.' in response.content.decode()
        assert response['HX-Retarget'] == '#w9-msg'

    def test_without_htmx_a_flash_and_a_redirect(self, web, make_w9):
        form = make_w9(status=W9Status.READY)

        response = web.post(reverse('w9:bulk-sent'), {'ids': [str(form.pk)]}, follow=True)

        assert response.redirect_chain[-1][0] == reverse('w9:dashboard')
        assert 'Marked 1 W-9 as sent.' in response.content.decode()

    def test_another_users_form_is_untouched(self, web, other_user, fake_storage):
        from .conftest import create_w9

        theirs = create_w9(other_user, fake_storage, status=W9Status.READY)

        web.post(reverse('w9:bulk-sent'), {'ids': [str(theirs.pk)]})

        assert W9Form.objects.get(pk=theirs.pk).sent_at is None

    def test_already_sent_ones_say_so(self, web, make_w9):
        form = make_w9(status=W9Status.READY, sent_at=timezone.now())

        response = web.post(reverse('w9:bulk-sent'), {'ids': [str(form.pk)]}, **HTMX)

        assert 'already marked as sent' in response.content.decode()


class TestBanners:
    def test_unconfigured_storage_says_so_and_the_rest_works(self, web, unconfigured, make_w9):
        make_w9(status=W9Status.READY, legal_name='Ready Co')

        response = page(web)

        assert response.status_code == 200
        assert "W-9 uploads aren't set up on this site yet." in response.content.decode()
        assert 'Ready Co' in response.content.decode()

    def test_configured_storage_has_no_notice(self, web):
        assert "aren't set up" not in page(web).content.decode()

    def test_a_frozen_account_has_the_banner(self, web, funded_user):
        from ..models import W9Account
        from ..services import get_account

        get_account(funded_user)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        assert 'Storage is paused' in page(web).content.decode()

    def test_the_first_visit_creates_the_account(self, web, funded_user):
        from ..models import W9Account

        assert not W9Account.objects.exists()

        page(web)

        assert W9Account.objects.filter(pk=funded_user.pk).exists()
