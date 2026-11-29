"""The Markdown message of a file request (issue #356), end to end in a real browser: the sender
previews it with the Write / Preview switch, a second, anonymous browser context opens the link and
sees it formatted (and raw HTML as text), and a request's settings have the same switch.

Runs on the shared e2e server (`receipts_server`). Every request this makes has the title prefix
`E2E markdown`; each test removes what it made first.
"""

import re

from playwright.sync_api import Browser, Page, expect

from tests_e2e.conftest import ReceiptsServer

CLEANUP = (
    'import os\n'
    'from apps.file_transfer.models import Transfer\n'
    "Transfer.objects.filter(owner__email=os.environ['E2E_EMAIL'], title__startswith='E2E markdown')"
    '.delete()\n'
)

MESSAGE = '# Big\n\nPlease send **signed** copies via [our form](https://evil.example/x):\n\n- the contract\n- the receipt\n\n<script>window.pwned = 1</script>'


def test_preview_then_formatted_on_the_public_page(
    page: Page, browser: Browser, receipts_server: ReceiptsServer
):
    receipts_server.shell(CLEANUP)
    visitor_context = browser.new_context()
    try:
        receipts_server.login(page)
        page.goto(f'{receipts_server.url}/transfer/request/new/')
        page.fill('#id_title', 'E2E markdown request')
        page.fill('#id_message', MESSAGE)

        preview = page.get_by_role('button', name='Preview')
        write = page.get_by_role('button', name='Write')
        expect(write).to_have_attribute('aria-pressed', 'true')
        preview.click()
        pane = page.get_by_label('Message preview')
        expect(pane.locator('strong')).to_have_text('signed')
        expect(pane.locator('li')).to_have_count(2)
        expect(pane).to_contain_text('<script>window.pwned = 1</script>')
        expect(page.locator('#id_message')).to_be_hidden()
        assert page.evaluate('window.pwned') is None

        write.click()
        expect(page.locator('#id_message')).to_be_focused()
        expect(page.locator('#id_message')).to_have_value(MESSAGE)

        page.get_by_role('button', name='Create the request').click()
        page.wait_for_url(re.compile(r'/transfer/requests/[0-9a-f-]{36}/created/$'))
        link = page.locator('#download-url-input').input_value()

        visitor = visitor_context.new_page()
        visitor.goto(link)
        message = visitor.locator('[data-transfer-message]')
        expect(message.locator('strong')).to_have_text('signed')
        expect(message.locator('li')).to_have_count(2)
        expect(message.locator('h3')).to_have_text('Big')
        expect(message.locator('h1')).to_have_count(0)
        expect(message.locator('.ft-link-host')).to_have_text('(evil.example)')
        expect(message).to_contain_text('<script>window.pwned = 1</script>')
        assert visitor.evaluate('window.pwned') is None
        expect(visitor.get_by_text('Raw', exact=True)).to_have_count(0)

        # The dashboard's request settings have the same switch.
        page.goto(f'{receipts_server.url}/transfer/?kind=request')
        page.get_by_role('button', name='Manage').first.click()
        settings_preview = page.get_by_role('button', name='Preview').first
        settings_preview.click()
        expect(page.get_by_label('Message preview').first.locator('strong')).to_have_text('signed')
    finally:
        visitor_context.close()
        receipts_server.shell(CLEANUP)
