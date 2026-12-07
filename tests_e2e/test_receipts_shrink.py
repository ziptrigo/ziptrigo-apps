"""Shrinking a receipt's file by hand (issue #391), end to end in a real browser.

Runs on `receipts_server` (fake S3 and AI, tasks run inline). Only the test's own receipt is
shrunk: the server and its account are shared, and other browser tests check the colours of what
they uploaded, so "Shrink my existing files" is left to the unit tests. A photo is uploaded,
**Shrink file** makes it a small black and white file with the original kept, **Undo shrink** puts
the original back, and the button is offered again.
"""

from playwright.sync_api import Page, expect

from apps.receipts.tests import shrink_samples
from tests_e2e.conftest import ReceiptsServer


def test_shrink_file_and_undo(page: Page, receipts_server: ReceiptsServer, tmp_path):
    photo = tmp_path / 'long-receipt.jpg'
    photo.write_bytes(shrink_samples.clean_photo())
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/receipts/upload/')
    page.set_input_files('#file-input', str(photo))
    expect(page.locator('#upload-list')).to_contain_text('Uploaded')
    # The upload row links to its own receipt (the dashboard is shared with other tests).
    page.locator('#upload-list').get_by_role('link', name='View receipt').first.click()
    expect(page.locator('h1')).to_contain_text('Staples')

    line = page.locator('#receipt-shrink')
    expect(line).to_contain_text('The original is kept 30 days so you can undo it.')
    line.get_by_role('button', name='Shrink file').click()

    # The tasks run inline here, so the page comes back with the file shrunk.
    expect(page.get_by_text('Shrinking the file. This takes a moment.')).to_be_visible()
    expect(line).to_contain_text('Shrunk from')
    expect(line).to_contain_text('(black and white)')
    expect(line).to_contain_text('The original is kept until')
    expect(line.get_by_role('link', name='Download original')).to_be_visible()
    expect(line.get_by_role('button', name='Shrink file')).to_have_count(0)

    line.get_by_role('button', name='Undo shrink').click()
    expect(page.get_by_text('The original file is back.')).to_be_visible()
    expect(line).not_to_contain_text('Shrunk from')
    expect(line.get_by_role('button', name='Shrink file')).to_be_visible()
