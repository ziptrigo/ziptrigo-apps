"""W-9 Tracker (issue #360, phases 3a, 3b and 4), end to end in a real browser, on the `receipts_server`
(the site with the W-9 bucket faked at `/__e2e__/w9-s3/` and the W-9 reader faked by
`w9_fakes.py`): upload a PDF, have it read, fix the details and file it under a vendor, mark it as
sent from the dashboard, set a 1099 decision, see the W-9 on the vendor's page and the vendors list,
and find a vendor with a receipt in "Missing W-9". A second test reads a file that is not a W-9, a
third one with a whole taxpayer ID in the reading. The last sends a W-9 to accounting and opens the
link as someone with no account (a code by email, a download, the zip), then revokes it. The
last one (phase 5b) asks a vendor for a W-9 by email and uploads it through the link as someone
with no account; a revoked request is the neutral page."""

import re
import uuid
from datetime import date

from playwright.sync_api import Browser, Page, expect

from apps.receipts.tests.samples import text_pdf_bytes
from tests_e2e.conftest import ReceiptsServer
from tests_e2e.w9_fakes import NORTHWIND, NOT_A_W9_MARKER, READABLE_MARKER, WHOLE_TIN_MARKER

#: Real PDFs (the reading prepares them for real); the fake reader is scripted by their one line.
PDF = text_pdf_bytes(f'{READABLE_MARKER} for the browser test')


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
    expect(page.locator('[data-w9-reading-price]')).to_contain_text(
        'Reading each W-9 costs 1 credit'
    )
    page.set_input_files('#file-input', str(pdf))
    expect(page.locator('#upload-list')).to_contain_text('Uploaded, now being read')
    page.click('#upload-list a:has-text("Open it")')
    page.wait_for_url(re.compile(r'/w9/[0-9a-f-]{36}/$'))

    # It was read (the page shows the progress and polls until it has, so this waits for it): the
    # details are filled in for the user to check, and with no vendor yet it still needs review.
    expect(page.locator('#w9-form')).to_be_visible(timeout=30000)
    expect(page.locator('#w9-heading h1')).to_have_text(NORTHWIND)
    expect(page.locator('#w9-heading')).to_contain_text('Needs review')
    expect(page.locator('#id_legal_name')).to_have_value(NORTHWIND)
    expect(page.locator('#id_tin_last4')).to_have_value('4417')
    expect(page.locator('#id_tax_classification')).to_have_value('llc')
    expect(page.locator('#w9-preview iframe')).to_be_visible()
    expect(page.locator('#w9-reprocess')).to_contain_text('Read again (1 credit)')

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


def _upload(page: Page, url: str, tmp_path, name: str, line: str) -> None:
    pdf = tmp_path / name
    pdf.write_bytes(text_pdf_bytes(line))
    page.goto(f'{url}/w9/upload/')
    page.set_input_files('#file-input', str(pdf))
    expect(page.locator('#upload-list')).to_contain_text('Uploaded')
    page.click('#upload-list a:has-text("Open it")')
    page.wait_for_url(re.compile(r'/w9/[0-9a-f-]{36}/$'))


def test_a_file_that_is_not_a_w9_fails_and_can_be_read_again(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    url = receipts_server.url
    receipts_server.login(page)

    _upload(page, url, tmp_path, 'not-a-w9.pdf', f'{NOT_A_W9_MARKER} an invoice')

    expect(page.locator('[data-w9-failed]')).to_contain_text("This doesn't look like a W-9.")
    expect(page.locator('#w9-heading')).to_contain_text('Failed')
    # The banner is above the form, not in place of it: the details can be typed in.
    expect(page.locator('#w9-form')).to_be_visible()
    expect(page.locator('#w9-accounting')).to_be_visible()
    expect(page.locator('#w9-preview iframe')).to_be_visible()

    # "Read again" asks first, names the cost, and reads it again (still not a W-9).
    page.click('#w9-reprocess')
    dialog = page.locator(
        '[aria-labelledby="confirm-modal-title"]'
    )  # (the form has a calendar too)
    expect(dialog).to_contain_text('This costs 1 credit.')
    dialog.locator('button[type="submit"]').click()
    expect(page.locator('body')).to_contain_text('Reading the W-9 again.')
    expect(page.locator('[data-w9-failed]')).to_contain_text("This doesn't look like a W-9.")

    # The dashboard's All tab lists it with its status.
    page.goto(f'{url}/w9/?status=all&q=not-a-w9')
    expect(page.locator('#w9-list')).to_contain_text('Failed')
    page.click('#w9-list a:has-text("not-a-w9")')

    # A whole taxpayer ID written with en dashes is refused in a name, like a hyphenated one.
    page.fill('#id_legal_name', 'Typed Name 123\u201345\u20136789')
    page.click('#w9-form button[type="submit"]')
    expect(page.locator('#w9-form-msg')).to_contain_text(
        'Legal name: Only the last 4 digits are kept. Remove the full number.'
    )
    expect(page.locator('#w9-form-msg')).not_to_contain_text('6789')

    # Typing it in instead works: the failure goes and it is ready to send.
    page.fill('#id_vendor', f'Typed in {uuid.uuid4().hex[:6]}')
    page.fill('#id_legal_name', 'Typed Name LLC')
    page.click('#w9-form button[type="submit"]')
    expect(page.locator('body')).to_contain_text('Saved.')
    expect(page.locator('[data-w9-failed]')).to_have_count(0)
    expect(page.locator('#w9-heading')).to_contain_text('To send')


def test_a_whole_taxpayer_id_in_the_reading_is_never_kept(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    url = receipts_server.url
    receipts_server.login(page)

    _upload(page, url, tmp_path, 'whole-tin.pdf', f'{WHOLE_TIN_MARKER} on the form')

    expect(page.locator('#w9-form')).to_be_visible(timeout=30000)
    expect(page.locator('#id_legal_name')).to_have_value(f'{NORTHWIND} ••6789')
    expect(page.locator('#id_business_name')).to_have_value('Northwind Studio ••6789')
    expect(page.locator('#id_address')).to_have_value('410 Harbor St\n••6789\nPortland, OR 97201')
    expect(page.locator('#id_tin_last4')).to_have_value('6789')
    content = page.content()
    assert '12-3456789' not in content and '123-45-6789' not in content
    assert '123\u201345' not in content


def test_send_w9s_to_accounting_open_the_link_with_a_code_download_and_revoke(
    page: Page, browser: Browser, receipts_server: ReceiptsServer, tmp_path
):
    """Phase 4: an accounting contact, "Send to accounting" from the dashboard, the link opened by
    someone with no account (a code emailed to them first, read from `/__e2e__/mail/`), a download
    and the zip, the owner seeing the download log and the notice, then revoking: the neutral page."""
    tag = f'S{uuid.uuid4().hex[:6]}'
    url = receipts_server.url
    contact_email = f'{tag.lower()}-books@example.com'
    visitor_context = browser.new_context()
    try:
        receipts_server.login(page)

        # A ready W-9: uploaded, read, filed under a new vendor.
        _upload(page, url, tmp_path, 'w9-accounting.pdf', f'{READABLE_MARKER} for accounting')
        expect(page.locator('#w9-form')).to_be_visible(timeout=30000)
        page.fill('#id_vendor', f'{tag} Northwind Design')
        page.fill('#id_legal_name', f'{tag} Northwind Design LLC')
        page.fill('#id_tin_last4', '4417')
        page.click('#w9-form button[type="submit"]')
        expect(page.locator('body')).to_contain_text('Saved.')
        expect(page.locator('#w9-heading')).to_contain_text('To send')

        # An accounting contact in Settings.
        page.goto(f'{url}/w9/')
        page.click('a[href="/w9/settings/"]')
        expect(page).to_have_url(f'{url}/w9/settings/')
        page.fill('#new-contact-name', f'{tag} Sam Rivera')
        page.fill('#new-contact-email', 'not-an-address')
        page.click('#w9-contacts form button[type="submit"]')
        page.fill('#new-contact-email', contact_email)
        page.click('#w9-contacts form button[type="submit"]')
        expect(page.locator('#w9-contact-list')).to_contain_text(f'{tag} Sam Rivera')
        expect(page.locator('#w9-contact-list')).to_contain_text(contact_email)

        # Send it from the dashboard's bulk bar.
        page.goto(f'{url}/w9/?q={tag}')
        page.check(f'input[aria-label="Select {tag} Northwind Design LLC"]')
        page.click(
            '[aria-label="Actions for the selected W-9s"] button:has-text("Send to accounting")'
        )
        dialog = page.locator('#w9-share-modal [role="dialog"]')
        expect(dialog).to_contain_text('Send 1 W-9 to accounting')
        expect(dialog).to_contain_text('EIN ••4417')
        expect(dialog.locator('input[name="contacts"]')).to_be_checked()
        dialog.get_by_label('Message (optional)').fill('New vendor for Q4.')
        dialog.get_by_role('button', name='Send').click()
        expect(page.locator('body')).to_contain_text('Sent 1 W-9 to 1 person.')
        link = page.locator('[data-share-link]').inner_text().strip()
        share_url = page.url
        assert '/w9s/' in link

        # The email carries a link and the names, never a file or a taxpayer ID.
        page.goto(f'{url}/__e2e__/mail/?to={contact_email}')
        email = page.locator('article.email')
        expect(email).to_have_count(1)
        expect(email.locator('.subject')).to_have_text('W-9 forms were shared with you')
        expect(email.locator('.text-body')).to_contain_text(link)
        expect(email.locator('.text-body')).to_contain_text('New vendor for Q4.')
        assert '4417' not in email.locator('.text-body').inner_text()

        # Someone with no account opens the link: nothing is listed until a code is typed.
        visitor = visitor_context.new_page()
        visitor.goto(link)
        expect(visitor.locator('h1')).to_contain_text('shared 1 W-9 form with you')
        expect(visitor.locator('body')).not_to_contain_text('Northwind')
        visitor.fill('#w9s-email', 'someone-else@example.com')
        visitor.get_by_role('button', name='Email me a code').click()
        expect(visitor.locator('#w9s-sent')).to_contain_text('If that address is one these W-9s')
        # The same answer for a stranger, and no email went to them.
        page.goto(f'{url}/__e2e__/mail/?to=someone-else@example.com')
        expect(page.locator('article.email')).to_have_count(0)

        visitor.goto(link)
        visitor.fill('#w9s-email', contact_email)
        visitor.get_by_role('button', name='Email me a code').click()
        expect(visitor.locator('#w9s-sent')).to_be_visible()
        page.goto(f'{url}/__e2e__/mail/?to={contact_email}')
        code_mail = page.locator('article.email', has_text='Your code to open the W-9 forms')
        expect(code_mail).to_have_count(1)
        body = code_mail.locator('.text-body').inner_text()
        assert link not in body
        code = re.search(r'\n(\d{6,10})\n', body).group(1)

        visitor.fill('#w9s-code', '000000' if code != '000000' else '111111')
        visitor.get_by_role('button', name='Open the W-9s').click()
        expect(visitor.locator('#w9s-error')).to_contain_text('That code is not valid.')
        visitor.fill('#w9s-code', code)
        visitor.get_by_role('button', name='Open the W-9s').click()
        files = visitor.locator('#w9s-files')
        expect(files).to_contain_text(f'{tag} Northwind Design')
        expect(files).to_contain_text(f'{tag} Northwind Design LLC')
        expect(files).to_contain_text('EIN ••4417')
        expect(visitor.locator('[data-share-message]')).to_contain_text('New vendor for Q4.')

        # A download, and the zip of everything.
        with visitor.expect_download() as one:
            files.get_by_role('link', name='Download').click()
        assert one.value.suggested_filename == (
            f'{tag} Northwind Design - {tag} Northwind Design LLC.pdf'
        )
        visitor.get_by_role('button', name='Download all as a zip').click()
        with visitor.expect_download(timeout=30000) as everything:
            visitor.get_by_role('link', name='Download all as a zip').click()
        assert everything.value.suggested_filename == 'W-9 forms.zip'

        # The owner sees who downloaded what, and a notice.
        page.goto(share_url)
        downloads = page.locator('#w9-share-downloads')
        expect(downloads).to_contain_text(contact_email)
        expect(downloads).to_contain_text(f'{tag} Northwind Design')
        expect(downloads).to_contain_text('All W-9s (zip)')
        page.goto(f'{url}/notifications/')
        expect(page.locator('body')).to_contain_text(f'{contact_email} downloaded W-9s you shared')

        # Revoke: the owner confirms, the visitor's next request is the neutral page.
        page.goto(share_url)
        page.get_by_role('button', name='Revoke').click()
        page.locator('[role="dialog"] button[type="submit"]').click()
        expect(page.locator('body')).to_contain_text('Link revoked.')
        expect(page.locator('#w9-share-recipients')).not_to_contain_text('Resend')
        visitor.reload()
        expect(visitor.locator('h1')).to_have_text("This link isn't available")
        expect(visitor.locator('body')).not_to_contain_text('Northwind')
    finally:
        visitor_context.close()


def test_request_a_w9_from_a_vendor_who_uploads_it_through_the_link_and_a_revoked_one_is_neutral(
    page: Page, browser: Browser, receipts_server: ReceiptsServer, tmp_path
):
    """Phase 5b: the owner asks a vendor for a W-9 by email, the vendor (no account, a second
    browser context) opens the link from the email and uploads a PDF, the owner finds it read and
    filed under the vendor, and the link now says thank you; a second request, revoked, is the
    neutral page."""
    tag = f'R{uuid.uuid4().hex[:6]}'
    url = receipts_server.url
    vendor_email = f'{tag.lower()}-ar@example.com'
    visitor_context = browser.new_context()
    try:
        receipts_server.login(page)

        # The dashboard's button opens the dialog; a new vendor, an address and a message.
        page.goto(f'{url}/w9/')
        page.click('#w9-request-open')
        dialog = page.locator('#w9-request-modal [role="dialog"]')
        expect(dialog).to_contain_text('Request a W-9')
        dialog.locator('#id_vendor').fill(f'Zephyr {tag} Traders')
        dialog.locator('#w9-request-email').fill('nobody@vendor')
        dialog.get_by_role('button', name='Request W-9').click()
        expect(dialog.locator('#w9-request-msg')).to_contain_text('is not a valid email address')
        expect(dialog.locator('#w9-request-email')).to_have_attribute('aria-invalid', 'true')
        dialog.locator('#w9-request-email').fill(vendor_email)
        dialog.get_by_label('Message (optional)').fill('Please send your W-9 for 2026.')
        dialog.get_by_role('button', name='Request W-9').click()
        expect(page.locator('body')).to_contain_text(f'Asked Zephyr {tag} Traders for a W-9')
        expect(page.locator('h1')).to_contain_text(f'W-9 requested from Zephyr {tag} Traders')
        expect(page.locator('.rounded-full', has_text='Waiting').first).to_be_visible()
        link = page.locator('[data-request-link]').inner_text().strip()
        request_url = page.url
        assert '/w9r/' in link

        # The email has the link, the message and the IRS's blank form, in a fixed subject.
        page.goto(f'{url}/__e2e__/mail/?to={vendor_email}')
        email = page.locator('article.email')
        expect(email).to_have_count(1)
        expect(email.locator('.subject')).to_have_text('A W-9 form was requested from you')
        expect(email.locator('.text-body')).to_contain_text(link)
        expect(email.locator('.text-body')).to_contain_text('Please send your W-9 for 2026.')
        expect(email.locator('.text-body')).to_contain_text(
            'https://www.irs.gov/pub/irs-pdf/fw9.pdf'
        )

        # The vendor, with no account, opens the link and uploads a PDF.
        visitor = visitor_context.new_page()
        visitor.goto(link)
        expect(visitor.locator('h1')).to_contain_text(
            f'asked you for a W-9 for Zephyr {tag} Traders'
        )
        expect(visitor.locator('[data-request-message]')).to_contain_text('for 2026.')
        pdf = tmp_path / 'vendor-w9.pdf'
        pdf.write_bytes(text_pdf_bytes(f'{READABLE_MARKER} from the vendor'))
        visitor.set_input_files('#file-input', str(pdf))
        expect(visitor.locator('[data-request-thanks]')).to_contain_text(
            'has your W-9', timeout=30000
        )

        # The owner: the request is received, and the W-9 was read and filed under the vendor.
        page.goto(request_url)
        expect(page.locator('[data-request-fulfilled]')).to_contain_text(
            'The vendor sent their W-9'
        )
        page.click('[data-request-fulfilled] a:has-text("Open the W-9")')
        page.wait_for_url(re.compile(r'/w9/[0-9a-f-]{36}/$'))
        expect(page.locator('#w9-form')).to_be_visible(timeout=30000)
        expect(page.locator('#id_legal_name')).to_have_value(NORTHWIND)
        expect(page.locator('#id_vendor')).to_have_value(f'Zephyr {tag} Traders')
        expect(page.locator('#w9-from-request')).to_contain_text('through a request you made')
        page.goto(f'{url}/notifications/')
        expect(page.locator('body')).to_contain_text(f'Zephyr {tag} Traders sent a W-9')

        # The link says thank you, and takes no second file.
        visitor.reload()
        expect(visitor.locator('[data-request-thanks]')).to_be_visible()
        expect(visitor.locator('#file-input')).to_have_count(0)

        # A second request with no address: copy the link, then revoke it: the neutral page.
        page.goto(f'{url}/w9/requests/')
        page.get_by_role('button', name='Request a W-9').click()
        dialog = page.locator('#w9-request-modal [role="dialog"]')
        dialog.locator('#id_vendor').fill(f'Quill {tag} Supply')
        dialog.get_by_role('button', name='Request W-9').click()
        expect(page.locator('body')).to_contain_text('Copy the link below and send it.')
        second_link = page.locator('[data-request-link]').inner_text().strip()
        second_request_url = page.url
        expect(page.locator('[data-request-email]')).to_contain_text('you copy the link yourself')
        visitor.goto(second_link)
        expect(visitor.locator('h1')).to_contain_text('for ' + f'Quill {tag} Supply')

        # The vendor can report a request they don't trust: a collapsed form, a thank-you box,
        # and the owner is told nothing.
        report_box = visitor.locator('#report-box')
        expect(report_box).to_be_hidden()
        visitor.get_by_role('button', name='Report this request').click()
        expect(report_box).to_be_visible()
        visitor.locator('#id_reason').select_option('phishing')
        visitor.locator('#id_details').fill('I never heard of this person.')
        visitor.locator('#report-box button[type="submit"]').click()
        expect(report_box).to_contain_text('Thank you, your report has been submitted.')
        page.goto(f'{url}/notifications/')
        expect(page.locator('body')).not_to_contain_text('report')
        page.goto(second_request_url)
        page.get_by_role('button', name='Revoke').click()
        page.locator('[role="dialog"] button[type="submit"]').click()
        expect(page.locator('body')).to_contain_text('Link revoked.')
        visitor.reload()
        expect(visitor.locator('h1')).to_have_text("This link isn't available")
        expect(visitor.locator('body')).not_to_contain_text('Supply')
    finally:
        visitor_context.close()


def test_a_w9_that_landed_in_receipts_is_moved_to_w9_tracker(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    """Phase 5f: a W-9 uploaded to Receipts fails there as "not a receipt" (the e2e Receipts AI
    says so for any document that mentions a W-9). The failure panel offers "Move to W-9 Tracker":
    the confirmation names the reading cost, the file lands in W-9 Tracker (read, with its source
    `Moved from Receipts`) and the receipt is in Receipts' Trash."""
    url = receipts_server.url
    name = f'moved-{uuid.uuid4().hex[:6]}.pdf'
    pdf = tmp_path / name
    pdf.write_bytes(PDF)
    receipts_server.login(page)

    page.goto(f'{url}/receipts/upload/')
    page.set_input_files('#file-input', str(pdf))
    expect(page.locator('#upload-list')).to_contain_text('Uploaded')
    page.click('#upload-list a:has-text("View receipt")')
    page.wait_for_url(re.compile(r'/receipts/[0-9a-f-]{36}/$'))
    receipt_url = page.url

    expect(page.locator('[data-move-hint]')).to_contain_text(
        "This looks like it isn't a receipt. If it's a W-9, move it to W-9 Tracker."
    )
    page.click('#receipt-panel button:has-text("Move to W-9 Tracker")')
    dialog = page.locator('[aria-labelledby="confirm-modal-title"]')
    expect(dialog).to_contain_text('Move to W-9 Tracker?')
    expect(dialog).to_contain_text('read automatically for 1 credit')
    expect(dialog).to_contain_text('this receipt is moved to the Trash')
    dialog.locator('button[type="submit"]').click()

    # Landed on the new W-9, which is read like an uploaded one.
    page.wait_for_url(re.compile(r'/w9/[0-9a-f-]{36}/$'))
    expect(page.locator('body')).to_contain_text('Moved to W-9 Tracker.')
    expect(page.locator('#w9-form')).to_be_visible(timeout=30000)
    expect(page.locator('#id_legal_name')).to_have_value(NORTHWIND)
    expect(page.locator('#w9-preview iframe')).to_be_visible()

    # The receipt is in Receipts' Trash, with no Move button.
    page.goto(receipt_url)
    expect(page.locator('body')).to_contain_text('This receipt is in the Trash.')
    expect(page.locator('button:has-text("Move to W-9 Tracker")')).to_have_count(0)
    page.goto(f'{url}/receipts/trash/')
    expect(page.locator('main')).to_contain_text(name, ignore_case=True)

    # (The server is shared by the other tests, one of which counts the Trash: leave it empty.)
    receipts_server.shell(
        'from apps.receipts.models import Receipt\n'
        f'Receipt.objects.filter(original_filename={name!r}).delete()\n'
    )
