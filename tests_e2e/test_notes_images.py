"""Images in notes (issue #407), end to end in a real browser: a screenshot pasted into the editor
is uploaded, appears in the preview and, saved, on the note page; a share link shows it to a second,
anonymous browser context, and revoking the link takes the picture away with the page. A dropped
file and the "Add image" button upload too, and an image can be shrunk, undone and deleted.

Run on the shared e2e server (`receipts_server`, whose Notes bucket is an in-memory one the browser
PUTs to and reads from, with tasks run inline). Every note this makes has the title prefix `Zi `;
each test removes what it made first and last.
"""

import base64
import re

from playwright.sync_api import Browser, Page, expect

from apps.todo.tests.shrink_images import big_png, small_png
from tests_e2e.conftest import ReceiptsServer

CLEANUP = (
    'import os\n'
    'from apps.notes.models import Note\n'
    "Note.objects.filter(user__email=os.environ['E2E_EMAIL'], title__startswith='Zi ').delete()\n"
)

# A screenshot on the clipboard is an anonymous bitmap: `image.png` is the browser's own name for
# it, so the script names it by the time and converts it to WebP.
PASTE_SCREENSHOT_JS = """
async () => {
    const canvas = document.createElement('canvas');
    canvas.width = 120;
    canvas.height = 80;
    const context = canvas.getContext('2d');
    context.fillStyle = '#d33';
    context.fillRect(0, 0, 120, 80);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
    const dt = new DataTransfer();
    dt.items.add(new File([blob], 'image.png', { type: 'image/png' }));
    const area = document.getElementById('note-content');
    area.focus();
    area.setSelectionRange(area.value.length, area.value.length);  // as after a click at the end
    const event = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
    area.dispatchEvent(event);
    return event.defaultPrevented;
}
"""

DROP_JS = """
async (base64) => {
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    const dt = new DataTransfer();
    dt.items.add(new File([bytes], 'dropped.png', { type: 'image/png' }));
    const area = document.getElementById('note-content');
    for (const type of ['dragenter', 'dragover', 'drop']) {
        area.dispatchEvent(new DragEvent(type, { dataTransfer: dt, bubbles: true, cancelable: true }));
    }
}
"""


def _new_note(page: Page, server: ReceiptsServer, title: str) -> str:
    """Create a note (images need it to exist), open its editor and return the note's address."""
    page.goto(f'{server.url}/notes/new/')
    page.fill('#note-title', title)
    page.fill('#note-content', 'Meeting notes\n')
    expect(page.get_by_text('Save the note first, then you can add images to it.')).to_be_visible()
    page.click('#editor-form button[type="submit"]')
    page.wait_for_url(re.compile(r'/notes/[0-9a-f-]{36}/$'))
    address = page.url
    page.goto(f'{address}edit/')
    expect(page.locator('[data-note-images][data-images-wired="1"]')).to_be_attached()
    return address


def _drawn(page: Page, selector: str) -> None:
    """The picture at `selector` really loaded."""
    page.wait_for_function(
        '(selector) => { const img = document.querySelector(selector); '
        'return !!img && img.complete && img.naturalWidth > 0; }',
        arg=selector,
        timeout=15_000,
    )


def test_paste_a_screenshot_preview_save_share_and_revoke(
    page: Page, browser: Browser, receipts_server: ReceiptsServer
):
    receipts_server.shell(CLEANUP)
    visitor_context = browser.new_context()
    try:
        receipts_server.login(page)
        address = _new_note(page, receipts_server, 'Zi Screenshot')
        content = page.locator('#note-content')

        assert page.evaluate(PASTE_SCREENSHOT_JS) is True

        # The reference lands in the text, named after the moment it was pasted.
        expect(content).to_have_value(
            re.compile(r'!\[\d{4}-\d\d-\d\d-\d\d-\d\d-\d\d\]\(image:[0-9a-f-]{36}\)')
        )
        expect(content).to_have_value(re.compile(r'^Meeting notes\n'))

        # The live preview shows the picture.
        page.get_by_role('button', name='Content + preview').click()
        _drawn(page, '#editor-form .note-body img')

        page.click('#editor-form button[type="submit"]')
        page.wait_for_url(address)
        _drawn(page, '#note-body img')
        expect(page.locator('#note-images li[data-image-row]')).to_have_count(1)

        page.click('a:has-text("Share")')
        panel = page.locator('#share-panel')
        page.fill('#share-label', 'visitor')
        page.click('#share-form button[type="submit"]')
        item = panel.locator('#share-links li', has_text='visitor')
        link = item.locator('code').inner_text().strip()

        visitor = visitor_context.new_page()
        visitor.goto(link)
        _drawn(visitor, '.note-body img')
        source = visitor.locator('.note-body img').get_attribute('src')
        assert source is not None and source.startswith('/n/'), source

        # Revoking stops the picture at once, with the page.
        item.get_by_role('button', name='Revoke').click()
        page.get_by_role('dialog').get_by_role('button', name=re.compile('Revoke')).click()
        expect(page.get_by_text('Link revoked')).to_be_visible()
        origin = receipts_server.url
        assert visitor.request.get(f'{origin}{source}', max_redirects=0).status == 404
    finally:
        visitor_context.close()
        receipts_server.shell(CLEANUP)


def test_add_drop_shrink_undo_and_delete(page: Page, receipts_server: ReceiptsServer):
    receipts_server.shell(CLEANUP)
    try:
        receipts_server.login(page)
        address = _new_note(page, receipts_server, 'Zi Files')
        content = page.locator('#note-content')
        # Unticked here, so the Shrink button has something to do afterwards.
        page.locator('#note-shrink-images').uncheck()

        page.locator('[data-image-input]').set_input_files(
            {'name': 'whiteboard.png', 'mimeType': 'image/png', 'buffer': big_png()}
        )
        # The cursor was never put in the text, so the reference goes to the end.
        expect(content).to_have_value(re.compile(r'^Meeting notes\n!\[whiteboard\]\(image:'))
        page.evaluate(DROP_JS, base64.b64encode(small_png()).decode())
        expect(content).to_have_value(re.compile(r'!\[dropped\]\(image:'))

        # A file that isn't an image says why and adds nothing.
        page.locator('[data-image-input]').set_input_files(
            {'name': 'fake.png', 'mimeType': 'image/png', 'buffer': b'not a picture at all'}
        )
        expect(page.locator('[data-image-uploads]')).to_contain_text(
            'Only JPEG, PNG, WebP, GIF and HEIC images can be added.'
        )

        page.click('#editor-form button[type="submit"]')
        page.wait_for_url(address)
        rows = page.locator('#note-images li[data-image-row]')
        expect(rows).to_have_count(2)

        board = rows.filter(has_text='whiteboard')
        board.get_by_role('button', name='Shrink whiteboard.png').click()
        board = rows.filter(has_text='whiteboard')
        expect(board).to_contain_text('whiteboard.webp')
        expect(board).to_contain_text('Shrunk from')
        board.get_by_role('button', name=re.compile('^Undo the shrink')).click()
        expect(rows.filter(has_text='whiteboard.png')).to_have_count(1)
        expect(page.locator('#note-images')).not_to_contain_text('Shrunk from')

        rows.filter(has_text='dropped').get_by_role('button', name='Delete dropped.png').click()
        dialog = page.get_by_role('dialog')
        expect(dialog).to_contain_text(
            'It is used in the note; it will show as its description instead.'
        )
        dialog.get_by_role('button', name='Delete image').click()
        expect(page.get_by_text('Removed dropped.png.')).to_be_visible()
        expect(rows).to_have_count(1)
        expect(page.locator('#note-body')).to_contain_text('dropped')
        expect(page.locator('#note-body img')).to_have_count(1)
    finally:
        receipts_server.shell(CLEANUP)
