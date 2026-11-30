"""W-9 Tracker "Download files" and "Export CSV" (issue #360, phase 5c), end to end in a real
browser: upload a W-9 and fill it in under a vendor with a 1099 decision, open W-9 Tracker's block
of the account page's "App actions", choose a "Date added" range, open the dialog, confirm the cost,
land on the export's page (the zip files are built by the inline task backend during the request),
download a zip and look inside it (the file in `<vendor>/<name> - <date>.pdf`, `w9s.csv` holding only
the last 4 digits of the taxpayer ID, `1099_decisions.csv`), download the CSV on its own, then
delete the export.

Runs on `receipts_server` (the W-9 bucket faked at `/__e2e__/w9-s3/`, see `site_fakes.W9E2EStorage`,
which serves the zip like S3 would; the W-9 reader faked by `w9_fakes.py`).
"""

import csv
import io
import re
import uuid
import zipfile

from playwright.sync_api import Page, expect

from apps.receipts.tests.samples import text_pdf_bytes
from tests_e2e.conftest import ReceiptsServer
from tests_e2e.w9_fakes import READABLE_MARKER


def _whole_taxpayer_id(text: str) -> bool:
    return re.search(r'(?<!\d)(\d{9}|\d{3}-\d{2}-\d{4}|\d{2}-\d{7})(?!\d)', text) is not None


def test_download_files_and_export_csv(page: Page, receipts_server: ReceiptsServer, tmp_path):
    url = receipts_server.url
    tag = f'X{uuid.uuid4().hex[:6]}'
    pdf_bytes = text_pdf_bytes(f'{READABLE_MARKER} export {tag}')
    # The export covers every W-9 the shared test account made so far, 3 credits each: top up.
    receipts_server.shell(
        'import os\n'
        'from apps.accounts.models import User\n'
        'from apps.billing.services import add_credits\n'
        "user = User.objects.get(email=os.environ['E2E_EMAIL'])\n"
        "add_credits(user, 500, description='e2e export', source='e2e')\n"
    )
    receipts_server.login(page)

    # A W-9, read and filed under a vendor of its own, with a 1099 decision.
    pdf = tmp_path / 'w9.pdf'
    pdf.write_bytes(pdf_bytes)
    page.goto(f'{url}/w9/upload/')
    page.set_input_files('#file-input', str(pdf))
    expect(page.locator('#upload-list')).to_contain_text('Uploaded, now being read')
    page.click('#upload-list a:has-text("Open it")')
    page.wait_for_url(re.compile(r'/w9/[0-9a-f-]{36}/$'))
    expect(page.locator('#w9-form')).to_be_visible(timeout=30000)
    page.fill('#id_vendor', f'{tag} Vendor')
    page.fill('#id_legal_name', f'{tag} Legal LLC')
    page.fill('#id_signed_on', '11/18/2026')
    page.press('#id_signed_on', 'Tab')
    page.click('#w9-form button[type="submit"]')
    expect(page.locator('body')).to_contain_text('Saved.')
    page.check('#w9-decision input[value="needed"]')
    expect(page.locator('#w9-decision input[value="needed"]')).to_be_checked()
    page.reload()  # saved on change: the reload shows it was kept
    expect(page.locator('#w9-heading')).to_contain_text('1099 needed')

    # The account page: W-9 Tracker's block, with its own range.
    page.goto(f'{url}/account/')
    block = page.locator('[data-app-actions=w9]')
    expect(block).to_contain_text('Download your W-9s as zip files, or the list as a CSV.')
    expect(block.locator('legend')).to_have_text('Date added')
    expect(block.locator('input[name=date_from]')).to_be_hidden()
    block.locator('select[name=date_range]').select_option('custom')
    expect(block.locator('#w9-export-from')).to_be_visible()
    block.locator('select[name=date_range]').select_option('last_15_days')
    expect(block.locator('#w9-export-from')).to_be_hidden()

    page.click('#w9-export-files')
    dialog = page.locator('#w9-export-modal [role=dialog]')
    expect(dialog).to_contain_text(re.compile(r'\d+ W-9s?'))
    expect(dialog).to_contain_text('1 zip file')
    expect(dialog).to_contain_text('(3 per W-9)')
    expect(dialog).to_contain_text('w9s.csv')

    # Confirm: charged, and the export's page lists the zip (built inline).
    dialog.locator('button[type=submit]').click()
    page.wait_for_url(re.compile(r'/w9/exports/[0-9a-f-]{36}/$'))
    expect(page.locator('body')).to_contain_text('preparing your zip files')
    expect(page.locator('#w9-export-panel')).to_contain_text('Ready')
    expect(page.locator('#w9-export-panel')).to_contain_text('with w9s.csv and 1099_decisions.csv')

    with page.expect_download() as download_info:
        page.locator('#w9-export-panel a:has-text("Download")').first.click()
    download = download_info.value
    assert download.suggested_filename.startswith('w9s-')
    assert download.suggested_filename.endswith('.zip')
    saved = tmp_path / 'saved.zip'
    download.save_as(saved)

    path = f'{tag} Vendor/{tag} Legal LLC - 2026-11-18.pdf'
    with zipfile.ZipFile(saved) as archive:
        assert archive.testzip() is None
        assert path in archive.namelist()
        assert archive.read(path) == pdf_bytes
        w9s_text = archive.read('w9s.csv').decode()
        decisions_text = archive.read('1099_decisions.csv').decode()

    rows = list(csv.DictReader(io.StringIO(w9s_text, newline='')))
    [mine] = [row for row in rows if row['legal name'] == f'{tag} Legal LLC']
    assert mine['vendor'] == f'{tag} Vendor' and mine['file'] == path and mine['part'] == '1'
    assert mine['taxpayer ID last 4'] == '="4417"' and mine['taxpayer ID type'] == 'EIN'
    assert mine['signed on'] == '2026-11-18'
    assert not _whole_taxpayer_id(w9s_text)
    decided = [r for r in csv.DictReader(io.StringIO(decisions_text, newline=''))]
    assert any(r['vendor'] == f'{tag} Vendor' and r['decision'] == '1099 needed' for r in decided)

    # The free CSV: the same list on its own, with no file columns.
    page.goto(f'{url}/account/')
    block = page.locator('[data-app-actions=w9]')
    with page.expect_download() as csv_info:
        block.locator('#w9-export-csv').click()
    saved_csv = csv_info.value
    assert saved_csv.suggested_filename.startswith('w9s-')
    assert saved_csv.suggested_filename.endswith('.csv')
    quick_path = tmp_path / 'w9s.csv'
    saved_csv.save_as(quick_path)
    quick_text = quick_path.read_text()
    quick = list(csv.DictReader(io.StringIO(quick_text, newline='')))
    [only] = [row for row in quick if row['legal name'] == f'{tag} Legal LLC']
    assert 'file' not in only and only['taxpayer ID last 4'] == '="4417"'
    assert not _whole_taxpayer_id(quick_text)

    # It is listed, and deleting it (a confirmation first) removes it.
    block.locator('a:has-text("Your exports")').click()
    expect(page.locator('main')).to_contain_text('zip file')
    page.locator('main a:has-text("Open")').first.click()
    page.click('button:has-text("Delete")')
    page.locator('[role=dialog] button:has-text("Delete")').click()
    expect(page.locator('body')).to_contain_text('The export was deleted.')
