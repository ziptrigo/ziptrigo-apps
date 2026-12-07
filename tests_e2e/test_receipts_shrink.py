"""Shrinking a receipt's file (issue #391), end to end in a real browser.

Runs on `receipts_server` (fake S3 and AI, tasks run inline): a photo is uploaded, **Shrink my
existing files** on the Settings page makes it a small black and white file with the original
kept, **Undo shrink** puts the original back, and the page's **Shrink file** shrinks it again.
"""

import re

from playwright.sync_api import Page, expect

from apps.receipts.tests import shrink_samples
from tests_e2e.conftest import ReceiptsServer


def test_shrink_all_undo_and_shrink_file(page: Page, receipts_server: ReceiptsServer, tmp_path):
    photo = tmp_path / 'long-receipt.jpg'
    photo.write_bytes(shrink_samples.clean_photo())
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/receipts/upload/')
    page.set_input_files('#file-input', str(photo))
    expect(page.locator('#upload-list')).to_contain_text('Uploaded')

    # The Settings page offers the files never shrunk (other tests' too: the server is shared).
    page.goto(f'{receipts_server.url}/receipts/settings/')
    shrink_all = page.locator('#shrink-all')
    shrink_all.get_by_role('button', name=re.compile(r'^Shrink \d+ existing files?$')).click()
    expect(page.get_by_text(re.compile(r'Shrinking \d+ files?\.'))).to_be_visible()
    expect(shrink_all).to_contain_text('Every file you have was shrunk, or tried.')

    receipts_server.open_receipts(page)
    page.locator('#receipt-list li', has_text='Staples').first.click()
    expect(page.locator('h1')).to_contain_text('Staples')
    line = page.locator('#receipt-shrink')
    expect(line).to_contain_text('Shrunk from')
    expect(line).to_contain_text('(black and white)')
    expect(line).to_contain_text('The original is kept until')
    expect(line.get_by_role('link', name='Download original')).to_be_visible()
    expect(line.get_by_role('button', name='Shrink file')).to_have_count(0)

    line.get_by_role('button', name='Undo shrink').click()
    expect(page.get_by_text('The original file is back.')).to_be_visible()
    expect(line).not_to_contain_text('Shrunk from')

    # Shrunk by hand again, from the button.
    expect(line).to_contain_text('The original is kept 30 days so you can undo it.')
    line.get_by_role('button', name='Shrink file').click()
    expect(page.get_by_text('Shrinking the file. This takes a moment.')).to_be_visible()
    expect(line).to_contain_text('Shrunk from')
