"""The shared Vendors pages (`/vendors/`), end to end in a real browser, on the `receipts_server`
(the site with Receipts' storage and AI faked): opening them from the account menu, renaming a
vendor, merging two, and a vendor's own page with Receipts' section."""

import re
import uuid

from playwright.sync_api import Page, expect

from tests_e2e.conftest import ReceiptsServer
from tests_e2e.test_receipts import _seed_vendor


def _seed(server: ReceiptsServer, tag: str) -> None:
    """Three vendors for the account, one with two receipts, so Receipts has something to show."""
    server.shell(
        'import os\n'
        'from datetime import date\n'
        'from decimal import Decimal\n'
        'from apps.accounts.models import User\n'
        'from apps.receipts.models import Receipt, ReceiptStatus\n'
        'from apps.vendors.services import create_with_alias, normalize_key\n'
        "user = User.objects.get(email=os.environ['E2E_EMAIL'])\n"
        f"for name in ({tag!r} + ' Alpha Supplies', {tag!r} + ' Alpha Supply Co', {tag!r} + ' Zed'):\n"
        "    create_with_alias(user, name, normalize_key(name), vetted=False, source='extracted')\n"
        'from apps.vendors.models import Vendor\n'
        f"alpha = Vendor.objects.get(user=user, name={tag!r} + ' Alpha Supplies')\n"
        'for day in (3, 9):\n'
        '    Receipt.objects.create(user=user, vendor=alpha.name, vendor_ref=alpha,'
        "     status=ReceiptStatus.PROCESSED, amount=Decimal('12.50'), currency='USD',"
        "     receipt_date=date(2026, 10, day), original_filename='r.jpg',"
        "     content_type='image/jpeg', size_bytes=10, uploaded=True)\n"
    )


def test_open_rename_merge_and_a_vendor_page(page: Page, receipts_server: ReceiptsServer):
    tag = f'E{uuid.uuid4().hex[:6]}'
    url = receipts_server.url
    _seed(receipts_server, tag)
    receipts_server.login(page)

    # From Receipts, the Vendors link goes to the shared page with a way back.
    page.goto(f'{url}/receipts/?date_range=any')
    page.click('a:has-text("Vendors")[href*="from=receipts"]')
    expect(page).to_have_url(f'{url}/vendors/?from=receipts')
    expect(page.locator('h1')).to_have_text('Vendors')
    expect(page.locator('a:has-text("Receipts")').first).to_be_visible()

    # The account menu has it too (marked current here).
    page.click('[aria-label="Account menu"]')
    expect(page.locator('#account-menu a[href="/vendors/"]')).to_have_attribute(
        'aria-current', 'page'
    )
    page.keyboard.press('Escape')

    # Search narrows the list (htmx) to this run's vendors.
    page.fill('#vendor-q', tag)
    rows = page.locator('#vendor-list li[id^="vendor-"]')
    expect(rows).to_have_count(3)

    # Rename "Zed" from its row menu.
    zed = page.locator('#vendor-list li', has_text='Zed').first
    zed.get_by_role('button', name='Actions for').click()
    zed.get_by_role('menuitem', name='Rename').click()
    page.fill('#vendor-rename-name', f'{tag} Zed & Sons')
    page.click('#vendor-modal button[type="submit"]')
    expect(page.locator('body')).to_contain_text(f'Renamed to {tag} Zed & Sons.')

    # Merge the two Alpha vendors: tick both, Merge..., keep the one with the receipts.
    page.fill('#vendor-q', f'{tag} Alpha')
    expect(rows).to_have_count(2)
    page.check('input[aria-label="Select ' + tag + ' Alpha Supplies"]')
    page.check('input[aria-label="Select ' + tag + ' Alpha Supply Co"]')
    page.click('button:has-text("Merge")')
    dialog = page.locator('#vendor-modal [role="dialog"]')
    expect(dialog).to_contain_text('Merge 2 vendors')
    dialog.locator('button[type="submit"]').click()
    expect(page.locator('body')).to_contain_text('Merged 1 vendor into')
    page.fill('#vendor-q', f'{tag} Alpha')
    expect(rows).to_have_count(1)

    # Its own page: names it is known by, and Receipts' section.
    page.click(f'#vendor-list a:has-text("{tag} Alpha Supplies")')
    expect(page.locator('h1')).to_contain_text(f'{tag} Alpha Supplies')
    expect(page.locator('#vendor-aliases')).to_contain_text(f'{tag} Alpha Supply Co')
    expect(page.locator('[data-vendor-section="receipts"]')).to_contain_text('2026')
    expect(page.locator('[data-vendor-section="receipts"]')).to_contain_text('25.00')


def test_the_vendors_page_vets_in_bulk_merges_and_filters_the_dashboard(
    page: Page, receipts_server: ReceiptsServer
):
    _seed_vendor(receipts_server, 'Bulk One', receipts=2)
    _seed_vendor(receipts_server, 'Bulk Two')
    _seed_vendor(receipts_server, 'Bulk Three', vetted=True)
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/vendors/')

    page.fill('#vendor-q', 'Bulk')
    rows = page.locator('#vendor-list li[id^="vendor-"]')
    expect(rows).to_have_count(3)
    expect(page).to_have_url(re.compile(r'\?q=Bulk'))

    # The bulk bar appears with the first tick; "Mark as vetted" refreshes the list in place.
    bar = page.get_by_role('region', name='Actions for the selected vendors')
    expect(bar).to_be_hidden()
    page.get_by_label('Select Bulk One').check()
    page.get_by_label('Select Bulk Two').check()
    expect(bar).to_contain_text('2 selected')
    bar.get_by_role('button', name='Mark as vetted').click()
    expect(page.locator('#vendor-list')).to_contain_text('Marked 2 vendors as vetted.')
    expect(page.locator('#vendor-list li', has_text='Bulk Two')).to_contain_text('Vetted')

    # Merge all three into the busiest vetted one.
    for name in ('Bulk One', 'Bulk Two', 'Bulk Three'):
        page.get_by_label(f'Select {name}').check()
    bar.get_by_role('button', name='Merge').click()
    dialog = page.get_by_role('dialog')
    expect(dialog).to_contain_text('Merge 3 vendors')
    expect(dialog).to_contain_text('Which name should the 4 receipts show?')
    dialog.get_by_label('Bulk One').check()
    expect(dialog.get_by_role('button', name='Merge into Bulk One')).to_be_visible()
    dialog.get_by_role('button', name='Merge into Bulk One').click()
    expect(page.locator('body')).to_contain_text('Merged 2 vendors into Bulk One.')
    expect(page.locator('#vendor-list li[id^="vendor-"]')).to_have_count(1)

    # The receipts count leads to the dashboard filtered to the vendor, with a chip to remove it.
    page.get_by_role('link', name='4 receipts from Bulk One').click()
    chip = page.get_by_text('Vendor: Bulk One')
    expect(chip).to_be_visible()
    expect(page.locator('#receipt-list li[id^="receipt-"]')).to_have_count(4)
    page.get_by_role('link', name='Remove the vendor filter').click()
    expect(chip).to_have_count(0)
    expect(page).not_to_have_url(re.compile(r'vendor='))


def test_a_rename_that_clashes_offers_to_merge_and_an_empty_vendor_can_be_deleted(
    page: Page, receipts_server: ReceiptsServer
):
    _seed_vendor(receipts_server, 'Clash Coffee, Inc.', receipts=2, vetted=True)
    _seed_vendor(receipts_server, 'Clash Brew')
    _seed_vendor(receipts_server, 'Clash Empty', receipts=0)
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/vendors/?q=Clash')

    # Deleting is only possible for a vendor without receipts, and asks first.
    page.get_by_role('button', name='Actions for Clash Empty').click()
    expect(page.get_by_role('menuitem', name='Delete')).to_be_visible()
    page.get_by_role('menuitem', name='Delete').click()
    page.get_by_role('dialog').get_by_role('button', name='Delete').click()
    expect(page.locator('body')).to_contain_text('Deleted Clash Empty.')

    page.get_by_role('button', name='Actions for Clash Brew').click()
    page.get_by_role('menuitem', name='Rename').click()
    dialog = page.get_by_role('dialog')
    dialog.get_by_label('Name').fill('Clash Coffee')
    dialog.get_by_role('button', name='Rename').click()
    expect(dialog).to_contain_text('You already have a vendor called Clash Coffee, Inc.')
    expect(dialog).to_contain_text('Merge Clash Brew into it?')
    dialog.get_by_role('button', name='Merge into Clash Coffee, Inc.').click()
    expect(page.locator('body')).to_contain_text('Merged 1 vendor into Clash Coffee, Inc.')
    expect(page.locator('#vendor-list li[id^="vendor-"]')).to_have_count(1)
