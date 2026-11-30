"""Marking a vendor "W-9 not needed" (issue #381): the service, what it changes in the Missing W-9
list and on the Vendors pages, the views, the vendors registry (merge, delete) and the admin."""

from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.vendors.models import Vendor
from apps.vendors.services import delete_vendor, merge_vendors

from ..models import W9NotNeeded, W9Status
from ..services import (
    UnknownVendorError,
    current_tax_year,
    is_not_needed,
    not_needed_ids,
    set_not_needed,
)
from ..services.listing import missing_count, missing_vendors
from ..services.vendors import (
    VENDOR_USE,
    cell_state,
    count_by_vendor,
    exists_for_vendor,
    vendor_column,
)
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


@pytest.fixture
def vendor(funded_user):
    return make_vendor(funded_user, 'Ross', vetted=True)


class TestService:
    def test_marks_and_unmarks_idempotently(self, funded_user, vendor):
        assert set_not_needed(funded_user, vendor, True) is True
        assert set_not_needed(funded_user, vendor, True) is False
        assert is_not_needed(funded_user, vendor.pk)
        assert W9NotNeeded.objects.count() == 1

        assert set_not_needed(funded_user, vendor, False) is True
        assert set_not_needed(funded_user, vendor, False) is False
        assert not is_not_needed(funded_user, vendor.pk)

    def test_another_users_vendor_is_unknown(self, funded_user, other_user):
        theirs = make_vendor(other_user, 'Theirs')

        with pytest.raises(UnknownVendorError):
            set_not_needed(funded_user, theirs, True)
        assert W9NotNeeded.objects.count() == 0

    def test_a_vendor_deleted_since_it_was_read_is_unknown(self, funded_user, vendor):
        stale = Vendor.objects.get(pk=vendor.pk)
        Vendor.objects.filter(pk=vendor.pk).delete()

        with pytest.raises(UnknownVendorError):
            set_not_needed(funded_user, stale, True)

    def test_not_needed_ids_is_one_query(self, funded_user, vendor):
        other = make_vendor(funded_user, 'Other')
        set_not_needed(funded_user, vendor, True)

        with CaptureQueriesContext(connection) as queries:
            found = not_needed_ids(funded_user, [vendor.pk, other.pk])

        assert found == {vendor.pk}
        assert len(queries) == 1

    def test_a_row_inserted_with_only_its_required_columns(self, funded_user, vendor):
        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO w9_w9notneeded (user_id, vendor_id, created_at) '
                'VALUES (%s, %s, CURRENT_TIMESTAMP)',
                [str(funded_user.pk).replace('-', ''), vendor.pk],
            )

        assert is_not_needed(funded_user, vendor.pk)


class TestMissingList:
    def test_a_marked_vendor_is_not_missing(self, funded_user, make_receipt):
        year = current_tax_year(funded_user)
        marked = make_vendor(funded_user, 'Ross', vetted=True)
        missing = make_vendor(funded_user, 'Greenline', vetted=True)
        make_receipt(marked, day=date(year, 3, 1))
        make_receipt(missing, day=date(year, 3, 1))
        set_not_needed(funded_user, marked, True)

        rows = missing_vendors(funded_user, year)

        assert [row.vendor.name for row in rows] == ['Greenline']
        assert missing_count(funded_user, year) == 1

    def test_undoing_it_brings_the_vendor_back(self, funded_user, make_receipt):
        year = current_tax_year(funded_user)
        vendor = make_vendor(funded_user, 'Ross', vetted=True)
        make_receipt(vendor, day=date(year, 3, 1))
        set_not_needed(funded_user, vendor, True)
        assert missing_count(funded_user, year) == 0

        set_not_needed(funded_user, vendor, False)

        assert missing_count(funded_user, year) == 1


class TestCell:
    def test_the_state_says_not_needed_only_without_a_w9(self, funded_user, make_w9):
        form = make_w9(vendor=make_vendor(funded_user, 'Has'))

        assert cell_state(None, has_activity=True, not_needed=True) == 'not_needed'
        assert cell_state(None, has_activity=True) == 'missing'
        assert cell_state(form, has_activity=False, not_needed=True) == 'needs_review'

    def test_the_column_marks_the_vendor_and_a_w9_on_file_still_shows(
        self, funded_user, make_w9, make_receipt
    ):
        year = current_tax_year(funded_user)
        marked = make_vendor(funded_user, 'Marked')
        both = make_vendor(funded_user, 'Both')
        make_receipt(marked, day=date(year, 3, 1))
        make_w9(vendor=both, status=W9Status.READY, sent_at=timezone.now())
        set_not_needed(funded_user, marked, True)
        set_not_needed(funded_user, both, True)

        column = vendor_column(funded_user, [marked, both])

        assert column.cells[marked.pk]['state'] == 'not_needed'
        assert column.cells[both.pk]['state'] == 'sent'


class TestRegistry:
    def test_it_is_not_a_use_and_never_blocks_a_delete(self, funded_user, vendor):
        set_not_needed(funded_user, vendor, True)

        assert count_by_vendor(funded_user.pk, [vendor.pk]) == {}
        assert exists_for_vendor(funded_user.pk, vendor.pk) is False
        assert VENDOR_USE.noun == 'W-9 records'
        delete_vendor(vendor)
        assert W9NotNeeded.objects.count() == 0

    def test_a_merge_keeps_the_kept_vendors_flag(self, funded_user):
        keep = make_vendor(funded_user, 'Ross', vetted=True)
        other = make_vendor(funded_user, 'Ross Dress')
        set_not_needed(funded_user, keep, True)
        set_not_needed(funded_user, other, True)

        merge_vendors(keep, [other])

        assert list(W9NotNeeded.objects.values_list('vendor_id', flat=True)) == [keep.pk]

    def test_a_merge_takes_a_merged_vendors_flag_when_the_kept_one_has_none(self, funded_user):
        keep = make_vendor(funded_user, 'Ross', vetted=True)
        first = make_vendor(funded_user, 'Ross Dress')
        second = make_vendor(funded_user, 'Ross Inc2')
        set_not_needed(funded_user, first, True)
        set_not_needed(funded_user, second, True)

        merge_vendors(keep, [first, second])

        assert list(W9NotNeeded.objects.values_list('vendor_id', flat=True)) == [keep.pk]

    def test_a_merge_with_no_flags_makes_none(self, funded_user):
        keep = make_vendor(funded_user, 'Ross', vetted=True)
        other = make_vendor(funded_user, 'Ross Dress')

        merge_vendors(keep, [other])

        assert W9NotNeeded.objects.count() == 0


class TestTabs:
    def test_no_w9_leaves_out_marked_vendors_and_a_second_tab_lists_them(self, web, funded_user):
        make_vendor(funded_user, 'Lacks Co')
        marked = make_vendor(funded_user, 'Marked Co')
        set_not_needed(funded_user, marked, True)

        no_w9 = web.get(reverse('vendors:list'), {'status': 'no_w9'})
        not_needed = web.get(reverse('vendors:list'), {'status': 'w9_not_needed'})

        tabs = {t['key']: t['count'] for t in no_w9.context['tabs']}
        assert tabs['no_w9'] == 1 and tabs['w9_not_needed'] == 1 and tabs['all'] == 2
        assert 'Lacks Co' in no_w9.content.decode() and 'Marked Co' not in no_w9.content.decode()
        assert 'Marked Co' in not_needed.content.decode()
        assert 'W-9 not needed' in not_needed.content.decode()

    def test_the_list_shows_the_cell(self, web, funded_user):
        set_not_needed(funded_user, make_vendor(funded_user, 'Marked Co'), True)

        content = web.get(reverse('vendors:list')).content.decode()

        assert 'data-w9-cell="not_needed"' in content and 'Not needed' in content


class TestView:
    def url(self, vendor):
        return reverse('w9:not-needed', args=[vendor.pk])

    def test_needs_a_login_and_post(self, client, web, vendor):
        assert client.post(self.url(vendor)).status_code == 302
        assert web.get(self.url(vendor)).status_code == 405

    def test_the_vendor_card_marks_and_answers_the_card(self, web, funded_user, vendor):
        response = web.post(self.url(vendor), {'ctx': 'vendor', 'not_needed': '1'}, **HTMX)

        content = response.content.decode()
        assert response.status_code == 200
        assert 'id="w9-vendor-section"' in content
        assert 'W-9 not needed for this vendor.' in content
        assert 'W-9 needed after all' in content
        assert is_not_needed(funded_user, vendor.pk)

        undone = web.post(self.url(vendor), {'ctx': 'vendor', 'not_needed': '0'}, **HTMX)

        assert 'Mark as W-9 not needed' in undone.content.decode()
        assert not is_not_needed(funded_user, vendor.pk)

    def test_the_vendor_page_offers_it(self, web, vendor):
        content = web.get(reverse('vendors:detail', args=[vendor.pk])).content.decode()

        assert 'Mark as W-9 not needed' in content
        assert 'data-w9-not-needed="0"' in content

    def test_the_missing_list_marks_and_answers_the_list(
        self, web, funded_user, vendor, make_receipt
    ):
        year = current_tax_year(funded_user)
        make_receipt(vendor, day=date(year, 3, 1))
        listing = web.get(reverse('w9:dashboard'), {'status': 'missing'})
        assert f'data-not-needed-vendor="{vendor.pk}"' in listing.content.decode()

        response = web.post(
            self.url(vendor),
            {'ctx': 'list', 'not_needed': '1'},
            HTTP_HX_REQUEST='true',
            HTTP_HX_CURRENT_URL=f'http://testserver{reverse("w9:dashboard")}?status=missing',
        )

        content = response.content.decode()
        assert response.status_code == 200
        assert 'Ross: W-9 not needed.' in content
        assert 'data-missing-vendor' not in content
        assert 'No vendor is missing a W-9' in content
        assert f'data-not-needed-undo="{vendor.pk}"' in content
        assert 'hx-params="ctx,not_needed"' in content

        undone = web.post(
            self.url(vendor),
            {'ctx': 'list', 'not_needed': '0'},
            HTTP_HX_REQUEST='true',
            HTTP_HX_CURRENT_URL=f'http://testserver{reverse("w9:dashboard")}?status=missing',
        )

        assert 'Ross needs a W-9 again.' in undone.content.decode()
        assert 'data-not-needed-undo' not in undone.content.decode()
        assert 'data-missing-vendor' in undone.content.decode()

    def test_without_htmx_it_flashes_and_goes_back(self, web, funded_user, vendor):
        response = web.post(self.url(vendor), {'not_needed': '1'})

        assert response.status_code == 302
        assert response['Location'] == reverse('vendors:detail', args=[vendor.pk]) + '?from=w9'
        assert is_not_needed(funded_user, vendor.pk)

    def test_next_must_be_a_page_of_this_site(self, web, vendor):
        response = web.post(self.url(vendor), {'not_needed': '1', 'next': 'https://evil.example/'})

        assert response['Location'].startswith('/vendors/')

    def test_another_users_vendor_is_a_404(self, web, other_user):
        theirs = make_vendor(other_user, 'Theirs')

        assert web.post(self.url(theirs), {'not_needed': '1'}, **HTMX).status_code == 404
        assert W9NotNeeded.objects.count() == 0

    def test_an_unknown_vendor_is_a_404(self, web):
        assert web.post(reverse('w9:not-needed', args=[999999]), {}, **HTMX).status_code == 404

    def test_a_change_spends_the_budget_and_repeating_it_spends_nothing(
        self, web, vendor, settings, ratelimit_clock
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_EDIT_USER': (1, 60)}

        first = web.post(self.url(vendor), {'ctx': 'vendor', 'not_needed': '1'}, **HTMX)
        again = web.post(self.url(vendor), {'ctx': 'vendor', 'not_needed': '1'}, **HTMX)
        over = web.post(self.url(vendor), {'ctx': 'vendor', 'not_needed': '0'}, **HTMX)

        assert (first.status_code, again.status_code, over.status_code) == (200, 200, 429)
        assert W9NotNeeded.objects.count() == 1


def test_the_admin_lists_it(admin_client, funded_user, vendor):
    set_not_needed(funded_user, vendor, True)

    response = admin_client.get('/admin/w9/w9notneeded/')

    assert response.status_code == 200
