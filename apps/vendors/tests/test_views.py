"""The shared Vendors pages (`apps/vendors/views/`): the list and its htmx partial, a vendor's page,
the vendor field's suggestions and the actions on vendors (vet, rename, merge, delete). Receipts is
the app that uses vendors today, so these tests use its receipts to give vendors something to show;
`test_providers.py` covers the hooks with a fake second app."""

from datetime import date

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from apps.receipts.models import Receipt, ReceiptStatus
from apps.receipts.tests.factories import create_receipt, create_vendor
from apps.vendors.models import Vendor, VendorAlias

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HX = {'HTTP_HX_REQUEST': 'true'}


def url(name, *args):
    return reverse(f'vendors:{name}', args=args)


def flashed(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request)]


def hx_from(path: str) -> dict:
    """The headers of an htmx request made from the page at `path`."""
    return {**HX, 'HTTP_HX_CURRENT_URL': f'http://testserver{path}'}


@pytest.fixture
def make(funded_user, fake_storage):
    def _make(**fields):
        fields.setdefault('status', ReceiptStatus.PROCESSED)
        return create_receipt(funded_user, fake_storage, **fields)

    return _make


@pytest.fixture
def acme(funded_user, make):
    vendor = create_vendor(
        funded_user, 'ACME', vetted=True, aliases=('ACME Industries, LLC', 'Acme Ind. Oakland')
    )
    for day in (3, 9):
        make(vendor='ACME', vendor_ref=vendor, receipt_date=date(2026, 10, day))
    return vendor


class TestAccess:
    @pytest.mark.parametrize(
        ('method', 'name', 'args'),
        [
            ('get', 'list', ()),
            ('get', 'list-partial', ()),
            ('get', 'suggest', ()),
            ('post', 'vet', ()),
            ('get', 'merge', ()),
            ('post', 'merge', ()),
            ('get', 'rename', (1,)),
            ('post', 'rename', (1,)),
            ('post', 'delete', (1,)),
        ],
    )
    def test_anonymous_users_are_sent_to_login(self, client, method, name, args):
        response = getattr(client, method)(url(name, *args))

        assert response.status_code == 302
        assert response['Location'].startswith(reverse('accounts:login'))

    @pytest.mark.parametrize(
        ('method', 'name'),
        [('get', 'rename'), ('post', 'rename'), ('post', 'delete')],
    )
    def test_another_users_vendor_is_a_404_never_a_403(self, web, other_user, method, name):
        theirs = create_vendor(other_user, 'Theirs', vetted=True)

        response = getattr(web, method)(url(name, theirs.pk), **HX)

        assert response.status_code == 404
        assert Vendor.objects.filter(pk=theirs.pk, name='Theirs').exists()


class TestPage:
    def test_it_lists_the_users_vendors_with_their_chip_names_and_counts(
        self, web, acme, funded_user, other_user
    ):
        create_vendor(funded_user, 'Blue Bottle')
        create_vendor(other_user, 'Theirs')

        response = web.get(url('list'))
        content = response.content.decode()

        assert response.status_code == 200
        assert '<title>Vendors - ZipTrigo</title>' in content
        assert 'ACME' in content and 'Blue Bottle' in content and 'Theirs' not in content
        assert 'Vetted' in content and '>New<' in content
        assert (
            'Also read as &ldquo;ACME Industries, LLC&rdquo;, &ldquo;Acme Ind. Oakland&rdquo;'
            in (content)
        )
        assert f'{reverse("receipts:dashboard")}?vendor={acme.pk}' in content
        assert '10/09/2026' in content

    def test_the_tabs_count_all_to_vet_and_vetted(self, web, acme, funded_user):
        create_vendor(funded_user, 'Blue Bottle')
        create_vendor(funded_user, 'Zed')

        content = web.get(url('list')).content.decode()

        assert 'aria-label="Vendor status"' in content
        tabs = content.split('aria-label="Vendor status"')[1].split('</nav>')[0]
        assert '>3</span>' in tabs and '>2</span>' in tabs and '>1</span>' in tabs
        assert 'bg-amber-50' in tabs  # the "To vet" count

    def test_a_tab_filters_and_the_list_says_when_nothing_matches(self, web, acme, funded_user):
        create_vendor(funded_user, 'Blue Bottle')

        to_vet = web.get(url('list'), {'status': 'to_vet'}).content.decode()
        vetted = web.get(url('list'), {'status': 'vetted'}).content.decode()
        none = web.get(url('list'), {'q': 'nothing like it'}).content.decode()

        assert 'Blue Bottle' in to_vet and 'Select ACME' not in to_vet
        assert 'Select ACME' in vetted and 'Blue Bottle' not in vetted
        assert 'No vendors found' in none

    def test_a_bad_status_falls_back_to_all(self, web, acme):
        content = web.get(url('list'), {'status': 'bogus'}).content.decode()

        assert 'Select ACME' in content

    def test_an_empty_list_says_how_vendors_appear(self, web):
        content = web.get(url('list')).content.decode()

        assert 'No vendors yet' in content

    def test_search_covers_the_names_vendors_were_read_as(self, web, acme, funded_user):
        create_vendor(funded_user, 'Blue Bottle')

        content = web.get(url('list'), {'q': 'oakland'}).content.decode()

        assert 'Select ACME' in content and 'Blue Bottle' not in content

    def test_it_pages_fifty_at_a_time(self, web, funded_user):
        for index in range(55):
            create_vendor(funded_user, f'Vendor {index:02d}')

        first = web.get(url('list')).content.decode()
        second = web.get(url('list'), {'page': 2}).content.decode()

        assert 'Page 1 of 2' in first and 'Vendor 49' in first and 'Vendor 50' not in first
        assert 'Vendor 50' in second and 'Vendor 54' in second

    def test_the_row_menu_offers_every_action_and_only_deletes_an_empty_vendor(
        self, web, acme, funded_user
    ):
        empty = create_vendor(funded_user, 'Empty Shop')

        content = web.get(url('list')).content.decode()

        assert url('rename', acme.pk) in content
        assert f'{url("merge")}?source={acme.pk}' in content
        assert 'Mark as not vetted' in content and 'Mark as vetted' in content
        assert f'data-url="{url("delete", empty.pk)}' in content
        assert f'data-url="{url("delete", acme.pk)}' not in content
        assert 'Only a vendor with no receipts can be deleted' in content

    def test_receipts_in_the_trash_are_counted_apart(self, web, acme, make):
        make(vendor='ACME', vendor_ref=acme, deleted_at=timezone.now())

        content = web.get(url('list')).content.decode()

        assert '+1 in Trash' in content

    def test_the_page_has_a_host_for_the_dialogs_and_loads_its_script(self, web):
        content = web.get(url('list')).content.decode()

        assert 'id="vendor-modal"' in content and 'vendors/js/vendors.js' in content
        assert 'id="vendor-bulk"' in content

    def test_the_list_partial_is_for_htmx_and_pushes_the_pages_url(self, web, acme):
        response = web.get(url('list-partial'), {'status': 'vetted', 'q': 'ac'}, **HX)

        assert response.status_code == 200
        assert response['HX-Push-Url'] == f'{url("list")}?status=vetted&q=ac'
        content = response.content.decode()
        assert 'id="vendor-msg"' in content and 'hx-swap-oob="true"' in content  # the tabs

    def test_opened_directly_the_list_partial_goes_to_the_page(self, web):
        response = web.get(url('list-partial'), {'status': 'to_vet', 'page': 2})

        assert response.status_code == 302
        assert response['Location'] == f'{url("list")}?status=to_vet&page=2'


class TestVet:
    def test_marking_vendors_as_vetted_refreshes_the_list(self, web, funded_user):
        a = create_vendor(funded_user, 'A Shop')
        b = create_vendor(funded_user, 'B Shop')

        response = web.post(
            url('vet'), {'ids': [a.pk, b.pk]}, **hx_from(f'{url("list")}?status=to_vet')
        )

        assert response.status_code == 200
        assert 'Marked 2 vendors as vetted.' in response.content.decode()
        a.refresh_from_db()
        b.refresh_from_db()
        assert a.vetted_at is not None and b.vetted_at is not None
        # The list is the one the user was looking at: the To vet tab, now empty.
        assert 'No vendors found' in response.content.decode()

    def test_one_vendor_can_be_marked_not_vetted(self, web, acme):
        response = web.post(url('vet'), {'ids': [acme.pk], 'vetted': '0'}, **HX)

        assert 'Marked 1 vendor as not vetted.' in response.content.decode()
        acme.refresh_from_db()
        assert acme.vetted_at is None

    def test_nothing_selected_is_a_message(self, web):
        response = web.post(url('vet'), {}, **HX)

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#vendor-msg'
        assert 'Select at least one vendor.' in response.content.decode()

    def test_another_users_vendor_is_refused_and_nothing_changes(
        self, web, funded_user, other_user
    ):
        mine = create_vendor(funded_user, 'Mine')
        theirs = create_vendor(other_user, 'Theirs')

        response = web.post(url('vet'), {'ids': [mine.pk, theirs.pk]}, **HX)

        assert response.status_code == 422 and 'Unknown vendor' in response.content.decode()
        mine.refresh_from_db()
        assert mine.vetted_at is None

    def test_without_htmx_it_redirects_with_a_flash(self, web, funded_user):
        vendor = create_vendor(funded_user, 'A Shop')

        response = web.post(url('vet'), {'ids': [vendor.pk]})

        assert response.status_code == 302 and response['Location'] == url('list')
        assert flashed(response) == ['Marked 1 vendor as vetted.']


class TestSuggest:
    def test_vetted_first_then_unvetted_with_the_match_in_bold(self, web, funded_user):
        create_vendor(funded_user, 'ACME', vetted=True)
        create_vendor(funded_user, 'Account Fees Ltd', vetted=True)
        create_vendor(funded_user, 'Acme Coffee Roasters')

        content = web.get(url('suggest'), {'q': 'ac'}, **HX).content.decode()

        assert content.index('Vetted') < content.index('Not vetted yet')
        assert '<strong>AC</strong>ME' in content and '<strong>Ac</strong>count Fees' in content
        assert '<strong>Ac</strong>me Coffee Roasters' in content
        assert 'data-vendor-name="ACME"' in content
        assert 'Use &ldquo;ac&rdquo; as a new vendor' in content

    def test_the_field_sends_its_text_as_vendor(self, web, funded_user):
        create_vendor(funded_user, 'Blue Bottle', vetted=True)

        content = web.get(url('suggest'), {'vendor': 'blue'}).content.decode()

        assert 'Blue Bottle' in content

    def test_no_new_vendor_entry_when_one_has_that_name(self, web, funded_user):
        create_vendor(funded_user, 'Acme', vetted=True)

        content = web.get(url('suggest'), {'q': 'acme'}).content.decode()

        assert 'as a new vendor' not in content

    def test_an_empty_box_lists_the_users_vendors_and_offers_nothing_new(self, web, funded_user):
        create_vendor(funded_user, 'Blue Bottle', vetted=True)

        content = web.get(url('suggest')).content.decode()

        assert 'Blue Bottle' in content and 'as a new vendor' not in content

    def test_it_matches_the_names_a_vendor_is_read_as(self, web, acme):
        content = web.get(url('suggest'), {'q': 'oakland'}).content.decode()

        assert 'data-vendor-name="ACME"' in content

    def test_only_the_users_own_vendors(self, web, other_user):
        create_vendor(other_user, 'Theirs Inc', vetted=True)

        content = web.get(url('suggest'), {'q': 'theirs'}).content.decode()

        assert 'data-vendor-name="Theirs Inc"' not in content
        assert 'Use &ldquo;theirs&rdquo; as a new vendor' in content

    def test_text_is_escaped(self, web, funded_user):
        create_vendor(funded_user, '<b>x</b>', vetted=True)

        content = web.get(url('suggest'), {'q': '<b>'}).content.decode()

        assert '<b>x' not in content and '&lt;b&gt;' in content


class TestRename:
    def test_the_dialog_is_a_fragment_for_htmx(self, web, acme):
        response = web.get(url('rename', acme.pk), {'next': url('list')}, **HX)
        content = response.content.decode()

        assert response.status_code == 200
        assert 'x-data="fragmentModal"' in content and 'role="dialog"' in content
        assert 'name="name" type="text" value="ACME"' in content
        assert 'All 2 receipts from ACME will show the new name.' in content
        assert (
            '&ldquo;ACME&rdquo;, &ldquo;ACME Industries, LLC&rdquo; or &ldquo;Acme Ind. Oakland&rdquo;'
            in (content)
        )
        assert f'name="next" value="{url("list")}"' in content
        assert 'name="vetted" value="1" checked' in content

    def test_opened_directly_it_goes_to_the_page(self, web, acme):
        response = web.get(url('rename', acme.pk))

        assert response.status_code == 302 and response['Location'] == url('list')

    def test_renaming_updates_every_receipt_and_goes_back_with_a_flash(self, web, acme):
        response = web.post(
            url('rename', acme.pk),
            {'name': 'ACME, LTD', 'vetted': '1', 'next': '/vendors/?status=vetted'},
            **HX,
        )

        assert response.status_code == 200
        assert response['HX-Redirect'] == '/vendors/?status=vetted'
        assert flashed(response) == ['Renamed to ACME, LTD.']
        acme.refresh_from_db()
        assert acme.name == 'ACME, LTD'
        assert set(Receipt.objects.filter(vendor_ref=acme).values_list('vendor', flat=True)) == {
            'ACME, LTD'
        }

    def test_without_htmx_it_is_a_redirect(self, web, acme):
        response = web.post(url('rename', acme.pk), {'name': 'ACME, LTD', 'vetted': '1'})

        assert response.status_code == 302 and response['Location'] == url('list')

    def test_unchecking_vetted_un_vets_it(self, web, acme):
        web.post(url('rename', acme.pk), {'name': 'ACME, LTD'}, **HX)

        acme.refresh_from_db()
        assert acme.vetted_at is None

    def test_next_can_only_be_a_page_of_this_site(self, web, acme):
        response = web.post(
            url('rename', acme.pk),
            {'name': 'ACME, LTD', 'vetted': '1', 'next': 'https://evil.example/phish'},
            **HX,
        )

        assert response['HX-Redirect'] == url('list')

    def test_a_blank_name_comes_back_in_the_form_with_a_422(self, web, acme):
        response = web.post(url('rename', acme.pk), {'name': '  '}, **HX)

        content = response.content.decode()
        assert response.status_code == 422
        assert 'Enter a vendor name' in content and 'role="alert"' in content
        assert content.lstrip().startswith('<form')
        acme.refresh_from_db()
        assert acme.name == 'ACME'

    def test_a_name_that_is_too_long_is_refused(self, web, acme):
        response = web.post(url('rename', acme.pk), {'name': 'x' * 300}, **HX)

        assert response.status_code == 422
        assert '255' in response.content.decode()

    def test_a_name_another_vendor_has_offers_the_merge(self, web, acme, funded_user, make):
        other = create_vendor(funded_user, 'Blue Bottle Coffee, Inc.')
        mine = create_vendor(funded_user, 'Blue Bottle')
        make(vendor='Blue Bottle Coffee, Inc.', vendor_ref=other)
        make(vendor='Blue Bottle', vendor_ref=mine)

        response = web.post(
            url('rename', mine.pk),
            {'name': 'Blue Bottle Coffee', 'vetted': '1', 'next': url('list')},
            **HX,
        )

        content = response.content.decode()
        assert response.status_code == 422
        assert (
            'You already have a vendor called <strong>Blue Bottle Coffee, Inc.</strong> (1 receipt)'
            in content
        )
        assert 'Merge <strong>Blue Bottle</strong> into it? Its 1 receipt will show' in content
        assert f'action="{url("merge")}"' in content
        assert f'name="keep" value="{other.pk}"' in content
        assert (
            f'name="ids" value="{mine.pk}"' in content
            and f'name="ids" value="{other.pk}"' in content
        )
        assert 'Merge into Blue Bottle Coffee, Inc.' in content
        mine.refresh_from_db()
        assert mine.name == 'Blue Bottle'

    def test_use_a_different_name_does_not_inherit_the_merge_forms_disabled_elt(
        self, web, funded_user
    ):
        """The "Use a different name" button sits inside the merge form, whose
        `hx-disabled-elt="find button[type='submit']"` it would inherit; with no such button inside
        itself htmx 2.0 throws and the click does nothing (E2E run #152, RCPT-18)."""
        create_vendor(funded_user, 'Blue Bottle Coffee, Inc.')
        mine = create_vendor(funded_user, 'Blue Bottle')

        response = web.post(
            url('rename', mine.pk),
            {'name': 'Blue Bottle Coffee', 'next': url('list')},
            **HX,
        )

        content = response.content.decode()
        button = content[content.index(f'hx-get="{url("rename", mine.pk)}') :]
        button = button[: button.index('>')]
        assert 'hx-disabled-elt="unset"' in button

    def test_without_htmx_a_clash_is_a_flash_and_a_redirect(self, web, funded_user):
        create_vendor(funded_user, 'Blue Bottle Coffee, Inc.')
        mine = create_vendor(funded_user, 'Blue Bottle')

        response = web.post(url('rename', mine.pk), {'name': 'Blue Bottle Coffee'})

        assert response.status_code == 302
        assert flashed(response) == ['You already have a vendor called Blue Bottle Coffee, Inc..']


class TestMerge:
    @pytest.fixture
    def trio(self, funded_user, make, acme):
        one = create_vendor(funded_user, 'ACME Industrial Supply')
        two = create_vendor(funded_user, 'A.C.M.E. Ind.')
        make(vendor=one.name, vendor_ref=one)
        make(vendor=one.name, vendor_ref=one)
        make(vendor=two.name, vendor_ref=two)
        return [acme, one, two]

    def test_the_dialog_asks_which_name_to_keep(self, web, trio):
        acme, one, two = trio

        response = web.get(
            url('merge'),
            {'ids': [one.pk, two.pk, acme.pk], 'next': url('list')},
            **HX,
        )
        content = response.content.decode()

        assert response.status_code == 200
        assert 'Merge 3 vendors' in content and 'Which name should the 5 receipts show?' in content
        # The vetted one with the most receipts is the default.
        assert f'name="keep" value="{acme.pk}" checked' in content
        assert f'name="keep" value="{one.pk}" checked' not in content
        assert 'Merge into <span x-text="keep">' in content
        assert 'data-keep="ACME"' in content

    def test_one_vendor_can_be_merged_into_another(self, web, trio):
        acme, one, _ = trio

        content = web.get(url('merge'), {'source': one.pk}, **HX).content.decode()

        assert 'Merge ACME Industrial Supply into another vendor' in content
        assert '<select id="vendor-merge-keep" name="keep"' in content
        assert (
            'ACME (vetted) &middot; 2 receipts' in content
            or 'ACME (vetted) · 2 receipts' in content
        )
        assert f'<option value="{one.pk}"' not in content  # not into itself
        assert 'name="mode" value="into"' in content

    @pytest.mark.parametrize('query', ['ids=1', 'source=999999', 'source=abc', ''])
    def test_a_selection_that_cannot_be_merged_is_a_404(self, web, query):
        assert web.get(f'{url("merge")}?{query}', **HX).status_code == 404

    def test_other_users_vendors_cannot_be_opened(self, web, acme, other_user):
        theirs = create_vendor(other_user, 'Theirs')

        response = web.get(url('merge'), {'ids': [acme.pk, theirs.pk]}, **HX)

        assert response.status_code == 404

    def test_merging_moves_the_receipts_and_goes_back_with_a_flash(self, web, trio):
        acme, one, two = trio

        response = web.post(
            url('merge'),
            {'keep': acme.pk, 'ids': [acme.pk, one.pk, two.pk], 'next': url('list')},
            **HX,
        )

        assert response.status_code == 200 and response['HX-Redirect'] == url('list')
        assert flashed(response) == ['Merged 2 vendors into ACME. 5 receipts now show ACME.']
        assert set(Receipt.objects.filter(vendor_ref=acme).values_list('vendor', flat=True)) == {
            'ACME'
        }
        assert Receipt.objects.filter(vendor_ref=acme).count() == 5
        assert not Vendor.objects.filter(pk__in=[one.pk, two.pk]).exists()

    def test_merging_one_vendor_into_another(self, web, trio):
        acme, one, _ = trio

        response = web.post(
            url('merge'),
            {'mode': 'into', 'ids': [one.pk], 'keep': acme.pk},
            **HX,
        )

        assert response.status_code == 200
        assert not Vendor.objects.filter(pk=one.pk).exists()
        assert Receipt.objects.filter(vendor_ref=acme).count() == 4

    def test_the_rename_clash_offer_posts_the_same_thing(self, web, funded_user, make):
        other = create_vendor(funded_user, 'Blue Bottle Coffee, Inc.')
        mine = create_vendor(funded_user, 'Blue Bottle')
        receipt = make(vendor='Blue Bottle', vendor_ref=mine)

        response = web.post(url('merge'), {'keep': other.pk, 'ids': [mine.pk, other.pk]}, **HX)

        assert response.status_code == 200
        receipt.refresh_from_db()
        assert receipt.vendor_ref == other and receipt.vendor == 'Blue Bottle Coffee, Inc.'

    def test_a_refused_merge_comes_back_in_the_form_with_a_422(self, web, trio):
        acme, one, two = trio

        response = web.post(url('merge'), {'ids': [acme.pk, one.pk, two.pk]}, **HX)

        content = response.content.decode()
        assert response.status_code == 422
        assert 'Choose which vendor to keep.' in content and 'Merge 3 vendors' in content
        assert Vendor.objects.filter(pk__in=[acme.pk, one.pk, two.pk]).count() == 3

    def test_another_users_vendor_is_refused(self, web, acme, other_user):
        theirs = create_vendor(other_user, 'Theirs')

        response = web.post(url('merge'), {'keep': acme.pk, 'ids': [acme.pk, theirs.pk]}, **HX)

        assert response.status_code == 422
        assert Vendor.objects.filter(pk=theirs.pk).exists()

    def test_merging_nothing_is_refused(self, web, acme):
        response = web.post(url('merge'), {'keep': acme.pk, 'ids': [acme.pk]}, **HX)

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#vendor-msg'

    def test_without_htmx_it_is_a_redirect_with_a_flash(self, web, trio):
        acme, one, _ = trio

        response = web.post(url('merge'), {'keep': acme.pk, 'ids': [acme.pk, one.pk]})

        assert response.status_code == 302
        assert 'Merged 1 vendor into ACME.' in flashed(response)[0]


class TestDelete:
    def test_an_empty_vendor_is_deleted(self, web, funded_user):
        vendor = create_vendor(funded_user, 'Empty Shop')

        response = web.post(url('delete', vendor.pk), {'next': url('list')})

        assert response.status_code == 302 and response['Location'] == url('list')
        assert flashed(response) == ['Deleted Empty Shop.']
        assert not Vendor.objects.filter(pk=vendor.pk).exists()
        assert not VendorAlias.objects.filter(user=funded_user).exists()

    def test_a_vendor_with_receipts_is_kept_and_the_reason_flashed(self, web, acme):
        response = web.post(url('delete', acme.pk))

        assert response.status_code == 302
        assert 'Merge it into another vendor' in flashed(response)[0]
        assert Vendor.objects.filter(pk=acme.pk).exists()

    def test_a_vendor_with_a_receipt_in_the_trash_is_kept(self, web, funded_user, make):
        vendor = create_vendor(funded_user, 'ACME')
        make(vendor='ACME', vendor_ref=vendor, deleted_at=timezone.now())

        web.post(url('delete', vendor.pk))

        assert Vendor.objects.filter(pk=vendor.pk).exists()

    def test_it_is_post_only(self, web, funded_user):
        vendor = create_vendor(funded_user, 'Empty Shop')

        assert web.get(url('delete', vendor.pk)).status_code == 405
