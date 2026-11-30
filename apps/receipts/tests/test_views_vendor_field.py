"""The receipt-side parts of vendors: the dashboard's Vendors link and vendor filter, the vendor
field on a receipt's page (its suggestions, rename dialog and "Mark as vetted" button point at the
shared `apps.vendors` pages) and saving it. The Vendors pages themselves are tested in
`apps/vendors/tests/test_views.py`."""

import csv
import io
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from ..models import ReceiptStatus
from .factories import create_receipt, create_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit, pytest.mark.usefixtures('all_dates')]

HX = {'HTTP_HX_REQUEST': 'true'}


def url(name, *args):
    return reverse(f'receipts:{name}', args=args)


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


class TestVendorsLink:
    def test_the_dashboard_links_to_the_vendors_page_with_the_number_to_vet(
        self, web, acme, funded_user
    ):
        create_vendor(funded_user, 'Blue Bottle')
        create_vendor(funded_user, 'Zed')

        content = web.get(url('dashboard')).content.decode()

        assert f'{reverse("vendors:list")}?from=receipts' in content and '2 to vet' in content

    def test_the_dashboard_link_has_no_count_when_nothing_is_waiting(self, web, acme):
        content = web.get(url('dashboard')).content.decode()

        assert reverse('vendors:list') in content and 'to vet' not in content

    def test_the_old_receipts_vendor_pages_are_gone(self, web):
        assert web.get('/receipts/vendors/').status_code == 404
        assert web.get('/receipts/vendors/suggest/').status_code == 404


class TestVettingFromAReceipt:
    def test_it_answers_with_that_receipts_vendor_field(self, web, funded_user, make):
        vendor = create_vendor(funded_user, 'ACME Industries, LLC')
        receipt = make(vendor=vendor.name, vendor_ref=vendor)

        response = web.post(url('vet-vendor', receipt.pk), **HX)

        content = response.content.decode()
        assert response.status_code == 200 and 'id="vendor-field"' in content
        assert 'Vetted' in content and 'Mark as vetted' not in content
        vendor.refresh_from_db()
        assert vendor.vetted_at is not None

    def test_without_htmx_it_goes_back_to_the_receipt(self, web, funded_user, make):
        vendor = create_vendor(funded_user, 'ACME')
        receipt = make(vendor=vendor.name, vendor_ref=vendor)

        response = web.post(url('vet-vendor', receipt.pk))

        assert response.status_code == 302 and response['Location'] == url('detail', receipt.pk)

    def test_a_receipt_without_a_vendor_is_refused(self, web, make):
        receipt = make(status=ReceiptStatus.NEEDS_REVIEW)

        response = web.post(url('vet-vendor', receipt.pk), **HX)

        assert response.status_code == 422 and response['HX-Retarget'] == '#receipt-form-msg'

    def test_without_htmx_a_refusal_is_a_flash_message_and_a_redirect_to_the_receipt(
        self, web, make
    ):
        receipt = make(status=ReceiptStatus.NEEDS_REVIEW)

        response = web.post(url('vet-vendor', receipt.pk))

        assert response.status_code == 302 and response['Location'] == url('detail', receipt.pk)
        flashed = [str(message) for message in get_messages(response.wsgi_request)]
        assert flashed == ['This receipt has no vendor.']

    def test_a_receipt_in_the_trash_is_a_404_and_vets_nothing(self, web, funded_user, make):
        vendor = create_vendor(funded_user, 'ACME')
        receipt = make(vendor=vendor.name, vendor_ref=vendor, deleted_at=timezone.now())

        for extra in ({}, HX):
            assert web.post(url('vet-vendor', receipt.pk), **extra).status_code == 404

        vendor.refresh_from_db()
        assert vendor.vetted_at is None

    def test_a_receipt_that_does_not_exist_is_a_404_and_vets_nothing(self, web, funded_user):
        vendor = create_vendor(funded_user, 'ACME')

        response = web.post(url('vet-vendor', '6f1e0f9e-0000-4000-8000-000000000000'), **HX)

        assert response.status_code == 404
        vendor.refresh_from_db()
        assert vendor.vetted_at is None

    def test_the_receipt_has_to_be_the_users(self, web, other_user, fake_storage):
        vendor = create_vendor(other_user, 'Theirs')
        theirs = create_receipt(
            other_user,
            fake_storage,
            status=ReceiptStatus.PROCESSED,
            vendor='Theirs',
            vendor_ref=vendor,
        )

        response = web.post(url('vet-vendor', theirs.pk), **HX)

        assert response.status_code == 404
        vendor.refresh_from_db()
        assert vendor.vetted_at is None

    def test_it_is_post_only(self, web, funded_user, make):
        receipt = make()

        assert web.get(url('vet-vendor', receipt.pk)).status_code == 405

    def test_anonymous_users_are_sent_to_login(self, client, funded_user, make):
        receipt = make()

        response = client.post(url('vet-vendor', receipt.pk))

        assert response.status_code == 302 and response['Location'].startswith(
            reverse('accounts:login')
        )


class TestDashboardFilter:
    def test_the_vendor_chip_and_the_filtered_list(self, web, acme, funded_user, make):
        make(vendor='Staples', vendor_ref=create_vendor(funded_user, 'Staples'))

        response = web.get(url('dashboard'), {'vendor': acme.pk})
        content = response.content.decode()

        assert 'Vendor: <strong class="font-semibold">ACME</strong>' in content
        assert 'aria-label="Remove the vendor filter"' in content
        assert f'<input type="hidden" name="vendor" value="{acme.pk}">' in content
        assert content.count('<li id="receipt-') == 2
        assert 'Staples' not in content.split('id="receipt-list"')[1]

    def test_the_chip_removes_only_the_vendor(self, web, acme):
        content = web.get(
            url('dashboard'), {'vendor': acme.pk, 'q': 'x', 'date_range': 'last_30_days'}
        ).content.decode()

        assert f'hx-get="{url("list")}?q=x"' in content

    def test_it_travels_with_the_tabs_and_the_pager(self, web, acme):
        content = web.get(
            url('dashboard'), {'vendor': acme.pk, 'date_range': 'last_30_days'}
        ).content.decode()

        assert f'status=needs_review&amp;vendor={acme.pk}' in content or (
            f'vendor={acme.pk}&amp;status=needs_review' in content
        )

    def test_the_list_partial_keeps_it(self, web, acme):
        response = web.get(url('list'), {'vendor': acme.pk, 'date_range': 'last_30_days'}, **HX)

        assert response.status_code == 200
        assert response['HX-Push-Url'] == f'{url("dashboard")}?vendor={acme.pk}'
        assert 'Vendor: <strong' in response.content.decode()

    def test_a_vendor_that_is_not_the_users_is_dropped(self, web, acme, other_user, make):
        theirs = create_vendor(other_user, 'Theirs')

        response = web.get(url('dashboard'), {'vendor': theirs.pk})
        content = response.content.decode()

        assert 'Vendor: <strong' not in content
        assert content.count('<li id="receipt-') == 2

    def test_a_vendor_that_does_not_exist_is_dropped(self, web, acme):
        content = web.get(url('dashboard'), {'vendor': '999999', 'q': 'x'}).content.decode()

        assert 'Vendor: <strong' not in content

    @pytest.mark.parametrize('value', ['abc', '-1', '1.5', ''])
    def test_a_junk_vendor_is_ignored(self, web, acme, value):
        response = web.get(url('dashboard'), {'vendor': value})

        assert response.status_code == 200
        assert 'Vendor: <strong' not in response.content.decode()

    def test_the_export_takes_the_filter(self, web, acme, funded_user, make):
        make(vendor='Staples', vendor_ref=create_vendor(funded_user, 'Staples'))

        response = web.get(url('export'), {'vendor': acme.pk})

        rows = list(csv.DictReader(io.StringIO(b''.join(response.streaming_content).decode())))
        assert {row['vendor'] for row in rows} == {'ACME'} and len(rows) == 2


class TestReceiptPage:
    def field(self, web, receipt) -> str:
        content = web.get(url('detail', receipt.pk)).content.decode()
        return content.split('id="vendor-field"')[1].split('id="id_receipt_date"')[0]

    def test_a_vetted_vendor(self, web, acme, make):
        receipt = make(
            vendor='ACME',
            vendor_ref=acme,
            vendor_extracted='ACME Industries, LLC',
            amount=Decimal('275.50'),
        )

        field = self.field(web, receipt)

        assert 'value="ACME"' in field and f'name="vendor_id" value="{acme.pk}"' in field
        assert 'Vetted' in field
        assert 'role="combobox"' in field and reverse('vendors:suggest') in field
        assert 'Rename vendor' in field and reverse('vendors:rename', args=[acme.pk]) in field
        assert f'next={url("detail", receipt.pk).replace("/", "%2F")}' in field
        assert 'Read on the receipt as' in field and 'ACME Industries, LLC' in field
        assert 'Filed under your vendor ACME (3 receipts)' in field
        assert 'Mark as vetted' not in field
        assert 'data-extracted="ACME Industries, LLC"' in field

    def test_the_hint_promises_teaching_the_name_the_ai_read(self, web, funded_user, make):
        vendor = create_vendor(funded_user, 'Hetzner Online GmbH')
        receipt = make(vendor=vendor.name, vendor_ref=vendor, vendor_extracted='Hetzner')

        field = self.field(web, receipt)

        assert 'On save, future receipts read as' in field and 'x-show="showHint"' in field

    def test_there_is_no_hint_when_a_vetted_vendor_keeps_the_name_the_ai_read(
        self, web, funded_user, make
    ):
        # Staples keeps "Staples", whichever vendor this receipt is moved to: nothing to promise.
        staples = create_vendor(funded_user, 'Staples', vetted=True)
        receipt = make(vendor='Staples', vendor_ref=staples, vendor_extracted='STAPLES INC')

        field = self.field(web, receipt)

        assert 'future receipts read as' not in field and 'showHint' not in field

    def test_a_new_vendor_offers_to_mark_it_vetted(self, web, funded_user, make):
        vendor = create_vendor(funded_user, 'ACME Industries, LLC')
        receipt = make(
            vendor=vendor.name, vendor_ref=vendor, vendor_extracted='ACME Industries, LLC'
        )

        field = self.field(web, receipt)

        assert 'New vendor' in field and 'First receipt from this vendor.' in field
        assert 'Mark as vetted' in field and url('vet-vendor', receipt.pk) in field
        assert 'Read on the receipt as' not in field  # it is the vendor's own name

    def test_a_new_vendor_with_several_receipts_says_how_many(self, web, funded_user, make):
        vendor = create_vendor(funded_user, 'Hetzner')
        make(vendor='Hetzner', vendor_ref=vendor)
        receipt = make(vendor='Hetzner', vendor_ref=vendor)

        field = self.field(web, receipt)

        assert '2 receipts from this vendor so far.' in field

    def test_the_name_read_is_not_repeated_when_it_only_differs_in_case(self, web, acme, make):
        receipt = make(vendor='ACME', vendor_ref=acme, vendor_extracted='acme')

        assert 'Read on the receipt as' not in self.field(web, receipt)

    def test_a_receipt_without_a_vendor_has_no_chip_or_rename(self, web, make):
        receipt = make(status=ReceiptStatus.NEEDS_REVIEW)

        field = self.field(web, receipt)

        assert "couldn't read the vendor" in field and 'border-amber-600' in field
        assert 'Rename vendor' not in field and 'Mark as vetted' not in field
        assert 'name="vendor_id" value=""' in field

    def test_a_trashed_receipt_cannot_rename_or_vet(self, web, funded_user, make):
        vendor = create_vendor(funded_user, 'Hetzner')
        receipt = make(vendor='Hetzner', vendor_ref=vendor, deleted_at=timezone.now())

        field = self.field(web, receipt)

        assert 'Rename vendor' not in field and 'Mark as vetted' not in field

    def test_the_page_loads_the_combobox_and_has_a_host_for_the_dialog(self, web, acme, make):
        receipt = make(vendor='ACME', vendor_ref=acme)

        content = web.get(url('detail', receipt.pk)).content.decode()

        assert 'vendors/js/vendor_combobox.js' in content and 'id="vendor-modal"' in content

    def test_a_name_with_html_in_it_is_escaped_in_the_field(self, web, funded_user, make):
        vendor = create_vendor(funded_user, '"><script>alert(1)</script>')
        receipt = make(vendor=vendor.name, vendor_ref=vendor, vendor_extracted='<i>x</i>')

        content = web.get(url('detail', receipt.pk)).content.decode()

        assert '<script>alert(1)' not in content and '<i>x</i>' not in content


class TestSavingTheVendorField:
    def post(self, web, receipt, **fields):
        data = {
            'vendor': receipt.vendor,
            'vendor_id': receipt.vendor_ref_id or '',
            'receipt_date': receipt.receipt_date.isoformat() if receipt.receipt_date else '',
            'amount': '' if receipt.amount is None else str(receipt.amount),
            'currency': receipt.currency,
        }
        data.update(fields)
        return web.post(url('detail', receipt.pk), data)

    @pytest.fixture
    def receipt(self, funded_user, make):
        vendor = create_vendor(funded_user, 'ACME Industries, LLC')
        return make(
            vendor=vendor.name,
            vendor_ref=vendor,
            vendor_extracted='ACME Industries, LLC',
            amount=Decimal('1'),
            receipt_date=date(2026, 10, 9),
        )

    def test_saving_without_touching_the_vendor_does_not_vet_it(self, web, receipt):
        response = self.post(web, receipt, amount='2.00')

        assert response.status_code == 302
        receipt.refresh_from_db()
        assert receipt.vendor_ref.vetted_at is None
        assert receipt.user_edited_fields == ['amount']

    def test_a_picked_vendor_is_sent_by_id(self, web, receipt, funded_user):
        chosen = create_vendor(funded_user, 'ACME', vetted=True)

        self.post(web, receipt, vendor='ACME', vendor_id=str(chosen.pk))

        receipt.refresh_from_db()
        assert receipt.vendor_ref == chosen and receipt.vendor == 'ACME'

    def test_a_typed_name_wins_over_a_stale_id(self, web, receipt, funded_user):
        chosen = create_vendor(funded_user, 'ACME', vetted=True)

        self.post(web, receipt, vendor='Totally Different', vendor_id=str(chosen.pk))

        receipt.refresh_from_db()
        assert receipt.vendor == 'Totally Different' and receipt.vendor_ref != chosen
        assert receipt.vendor_ref.vetted_at is not None

    def test_another_users_id_falls_back_to_the_typed_name(self, web, receipt, other_user):
        theirs = create_vendor(other_user, 'Theirs', vetted=True)

        self.post(web, receipt, vendor='Theirs', vendor_id=str(theirs.pk))

        receipt.refresh_from_db()
        assert receipt.vendor == 'Theirs' and receipt.vendor_ref != theirs
        assert receipt.vendor_ref.user_id == receipt.user_id

    def test_a_junk_id_is_ignored(self, web, receipt):
        response = self.post(web, receipt, vendor='ACME', vendor_id='abc')

        assert response.status_code == 302
        receipt.refresh_from_db()
        assert receipt.vendor == 'ACME'

    def test_clearing_the_field_clears_the_vendor(self, web, receipt):
        self.post(web, receipt, vendor='', vendor_id='')

        receipt.refresh_from_db()
        assert receipt.vendor == '' and receipt.vendor_ref is None
        assert receipt.status == ReceiptStatus.NEEDS_REVIEW

    def test_a_typed_name_teaches_the_name_the_ai_read(self, web, receipt, make, fake_ai):
        from ..services import processing
        from .fakes import sample_extraction

        self.post(web, receipt, vendor='ACME', vendor_id='')
        fake_ai.default = sample_extraction(vendor='ACME Industries, LLC')
        again = make(status=ReceiptStatus.RECEIVED)
        processing.process(str(again.pk))

        again.refresh_from_db()
        receipt.refresh_from_db()
        assert again.vendor_ref == receipt.vendor_ref and again.vendor == 'ACME'
