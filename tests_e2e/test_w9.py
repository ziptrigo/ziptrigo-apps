"""W-9 Tracker (issue #360, phase 3a), end to end in a real browser, on the `receipts_server` (the
site with the W-9 bucket faked at `/__e2e__/w9-s3/`): upload a PDF, fill the form in under a
vendor, mark it as sent from the dashboard, set a 1099 decision, see the W-9 on the vendor's page
and the vendors list, and find a vendor with a receipt in "Missing W-9"."""

import re
import uuid
from datetime import date

from playwright.sync_api import Page, expect

from tests_e2e.conftest import ReceiptsServer

PDF = b'%PDF-1.4\n% a W-9 for the browser test\n%%EOF\n'


def _seed_missing_vendor(server: ReceiptsServer, name: str) -> None:
    """A vetted vendor with a processed receipt dated this year and no W-9."""
    server.shell(
        'import os\n'
        'from datetime import date\n'
        'from decimal import Decimal\n'
        'from apps.accounts.models import User\n'
        'from apps.receipts.models import Receipt, ReceiptStatus\n'
        'from apps.vendors.services import create_with_alias, normalize_key\n'
        "user = User.objects.get(email=os.environ['E2E_EMAIL'])\n"
        f'vendor = create_with_alias(user, {name!r}, normalize_key({name!r}), vetted=True, '
        "source='user')\n"
        'Receipt.objects.create(user=user, vendor=vendor.name, vendor_ref=vendor,'
        " status=ReceiptStatus.PROCESSED, amount=Decimal('5600.00'), currency='USD',"
        f' receipt_date=date({date.today().year}, 1, 15), original_filename="r.jpg",'
        " content_type='image/jpeg', size_bytes=10, uploaded=True)\n"
    )


def test_upload_fill_in_send_decide_and_find_a_missing_vendor(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    tag = f'E{uuid.uuid4().hex[:6]}'
    url = receipts_server.url
    missing_name = f'{tag} Greenline'
    _seed_missing_vendor(receipts_server, missing_name)
    receipts_server.login(page)

    # The product is in the menu, and the dashboard is empty.
    page.goto(f'{url}/')
    page.click('#product-nav a[aria-label="W-9 Tracker"]')
    expect(page).to_have_url(f'{url}/w9/')
    expect(page.locator('h1')).to_have_text('W-9 Tracker')
    expect(page.locator('body')).to_contain_text('Nothing to send')
    expect(page.locator('[data-w9-unconfigured]')).to_have_count(0)

    # Upload a PDF straight to the (fake) bucket.
    pdf = tmp_path / 'w9-northwind.pdf'
    pdf.write_bytes(PDF)
    page.click('a:has-text("Upload W-9")')
    expect(page).to_have_url(f'{url}/w9/upload/')
    page.set_input_files('#file-input', str(pdf))
    expect(page.locator('#upload-list')).to_contain_text('Uploaded')
    page.click('#upload-list a:has-text("Fill in the details")')
    page.wait_for_url(re.compile(r'/w9/[0-9a-f-]{36}/$'))
    expect(page.locator('#w9-heading h1')).to_have_text('w9-northwind.pdf')
    expect(page.locator('#w9-heading')).to_contain_text('Needs review')
    expect(page.locator('#w9-preview iframe')).to_be_visible()

    # Fill the form in: a new vendor, the names, an LLC taxed as S, the last 4 of an EIN.
    page.fill('#id_vendor', f'{tag} Northwind Design')
    page.fill('#id_legal_name', f'{tag} Northwind Design LLC')
    page.fill('#id_business_name', f'{tag} Northwind Studio')
    page.select_option('#id_tax_classification', 'llc')
    page.select_option('#id_llc_tax_class', 's')
    page.select_option('#id_tin_type', 'ein')
    page.fill('#id_tin_last4', '123-45-6789')
    page.fill('#id_signed_on', '11/18/2026')
    page.press('#id_signed_on', 'Tab')

    # A whole taxpayer ID is refused, under the field and in the message line, and not kept.
    page.click('#w9-form button[type="submit"]')
    expect(page.locator('#w9-form-msg')).to_contain_text(
        'Last 4 digits: Only the last 4 digits are kept.'
    )
    expect(page.locator('#id_tin_last4')).to_have_attribute('aria-invalid', 'true')
    expect(page.locator('#w9-form-msg')).not_to_contain_text('6789')

    page.fill('#id_tin_last4', '4417')
    page.click('#w9-form button[type="submit"]')
    expect(page.locator('body')).to_contain_text('Saved.')
    expect(page.locator('#w9-heading h1')).to_have_text(f'{tag} Northwind Design LLC')
    expect(page.locator('#w9-heading')).to_contain_text('To send')
    expect(page.locator('#vendor-field')).to_contain_text('Vetted')
    vendor_href = page.locator('#vendor-field a:has-text("Open vendor")').get_attribute('href')
    assert vendor_href and '?from=w9' in vendor_href
    w9_url = page.url

    # The dashboard: one row to send, with only the last 4 digits; mark it as sent in bulk.
    page.goto(f'{url}/w9/?q={tag}')
    row = page.locator('#w9-list li[id^="w9-"]')
    expect(row).to_have_count(1)
    expect(row).to_contain_text(f'{tag} Northwind Design LLC')
    expect(row).to_contain_text('LLC (S corp)')
    expect(row).to_contain_text('EIN ••4417')
    page.check(f'input[aria-label="Select {tag} Northwind Design LLC"]')
    expect(page.locator('[aria-label="Actions for the selected W-9s"]')).to_contain_text(
        '1 selected'
    )
    page.click('[aria-label="Actions for the selected W-9s"] button:has-text("Mark as sent")')
    expect(page.locator('#w9-msg')).to_contain_text('Marked 1 W-9 as sent.')
    expect(row).to_have_count(0)
    page.click('#w9-tabs a:has-text("Sent")')
    expect(page.locator('#w9-list')).to_contain_text(f'{tag} Northwind Design LLC')
    expect(page.locator('#w9-list')).to_contain_text('Sent ')

    # The 1099 decision for this year saves on change, and persists.
    page.goto(w9_url)
    expect(page.locator('#w9-accounting')).to_contain_text('Sent to accounting')
    page.check('#w9-decision input[value="needed"]')
    expect(page.locator('#w9-decision input[value="needed"]')).to_be_checked()
    page.reload()
    expect(page.locator('#w9-decision input[value="needed"]')).to_be_checked()
    expect(page.locator('#w9-heading')).to_contain_text('1099 needed')

    # The vendor's page shows the W-9 and the decision; the vendors list has the W-9 column.
    page.goto(f'{url}{vendor_href}')
    card = page.locator('[data-vendor-section="w9"]')
    expect(card).to_contain_text(f'{tag} Northwind Design LLC')
    expect(card).to_contain_text('EIN ••4417')
    expect(page.locator('#vendor-aliases')).to_contain_text(f'{tag} Northwind Studio')
    expect(page.locator('#vendor-aliases')).to_contain_text('from a W-9')
    last_year = date.today().year - 1
    with page.expect_response(lambda r: r.url.endswith('/w9/decisions/')) as saved:
        page.check(f'[data-decision-year="{last_year}"] input[value="not_needed"]')
    assert saved.value.status == 200
    expect(
        page.locator(f'[data-decision-year="{last_year}"] input[value="not_needed"]')
    ).to_be_checked()

    page.goto(f'{url}/vendors/?q={tag}')
    expect(page.locator('#vendor-list [data-w9-cell="sent"]')).to_have_count(1)
    expect(page.locator('#vendor-list [data-w9-cell="missing"]')).to_have_count(1)

    # "Missing W-9": the vendor with a receipt this year and no W-9, and the upload for it.
    page.goto(f'{url}/w9/?status=missing')
    missing = page.locator('[data-missing-table] tr', has_text=missing_name)
    expect(missing).to_have_count(1)
    expect(missing).to_contain_text('5,600.00')
    expect(page.locator('#w9-vetted')).to_be_checked()
    missing.get_by_role('link', name='Upload W-9').click()
    expect(page.locator('[data-w9-for-vendor]')).to_contain_text(missing_name)

    # Trash and restore.
    page.goto(w9_url)
    page.click('button:has-text("Move to trash")')
    page.click('[role="dialog"] button[type="submit"]')
    expect(page.locator('body')).to_contain_text('Moved to the trash.')
    page.goto(f'{url}/w9/trash/')
    expect(page.locator('body')).to_contain_text(f'{tag} Northwind Design LLC')
    page.click('button:has-text("Restore")')
    expect(page.locator('body')).to_contain_text(f'Restored {tag} Northwind Design LLC.')
