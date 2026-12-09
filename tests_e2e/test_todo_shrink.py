"""To-do: shrinking image attachments, end to end in a real browser (issue #403): the "Shrink
images" box of the upload area, the line on the row (sizes, Download original, Undo, Shrink), a
pasted image following the box, and the setting on the settings page.

The server is `receipts_server` (the real site, To-do's bucket an in-memory one the browser can PUT
to and GET from, tasks run inline). Accounts start with "Shrink new images" off on this server, so
each test turns it on the way a person would.
"""

import re

from playwright.sync_api import Page, expect

from apps.todo.tests.shrink_images import big_png
from tests_e2e.conftest import ReceiptsServer

# Dispatches a paste of one real PNG file (not a bitmap: the script keeps a copied file's bytes and
# type) whose pixels are noise, so the server has something to shrink. Answers whether it was taken.
PASTE_BIG_PNG_JS = """
async (base64) => {
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    const dt = new DataTransfer();
    dt.items.add(new File([bytes], 'board.png', { type: 'image/png' }));
    const event = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
    document.body.dispatchEvent(event);
    return event.defaultPrevented;
}
"""


def _open_new_task(page: Page, server: ReceiptsServer, title: str) -> None:
    server.login(page)
    page.goto(f'{server.url}/todo/all/')
    page.fill('#quick-title', title)
    page.click('#quick-add-form button[type="submit"]')
    page.locator('#task-list').get_by_text(title).first.click()
    expect(page.locator('h1')).to_contain_text(title)


def test_a_big_image_is_shrunk_downloaded_in_its_original_and_undone(
    page: Page, receipts_server: ReceiptsServer
):
    original = big_png()
    _open_new_task(page, receipts_server, 'Shrink task')
    box = page.locator('#attachment-shrink')
    expect(box).not_to_be_checked()  # this server's accounts start with it off
    box.check()

    page.locator('#attachment-file-input').set_input_files(
        {'name': 'whiteboard.png', 'mimeType': 'image/png', 'buffer': original}
    )

    row = page.locator('#attachment-list li').first
    expect(row).to_contain_text('whiteboard.webp')
    expect(row).to_contain_text('Shrunk from')
    expect(row).to_contain_text('The original is kept until')
    # The WebP has a thumbnail, and it really loads.
    thumbnail = row.locator('img')
    expect(thumbnail).to_be_visible()
    page.wait_for_function(
        'document.querySelector("#attachment-list img").naturalWidth > 0', timeout=10_000
    )

    # The original is still there to download, byte for byte.
    href = row.get_by_role('link', name='Download original').get_attribute('href')
    assert href is not None
    response = page.request.get(f'{receipts_server.url}{href}')
    assert response.status == 200
    assert response.body() == original
    # And the shrunk file is a smaller WebP.
    shrunk = page.request.get(
        f'{receipts_server.url}{row.get_by_role("link", name="Download", exact=True).get_attribute("href")}'
    )
    assert shrunk.body()[8:12] == b'WEBP' and len(shrunk.body()) < len(original) * 0.9

    # Undo puts the original (and its name) back; the Shrink button is offered again.
    row.get_by_role('button', name=re.compile('^Undo the shrink')).click()
    row = page.locator('#attachment-list li').first
    expect(row).to_contain_text('whiteboard.png')
    expect(row).not_to_contain_text('Shrunk from')
    expect(row.get_by_role('button', name=re.compile('^Shrink whiteboard'))).to_be_visible()

    row.get_by_role('button', name=re.compile('^Shrink whiteboard')).click()
    expect(page.locator('#attachment-list li').first).to_contain_text('whiteboard.webp')
    expect(page.locator('#attachment-list li').first).to_contain_text('Shrunk from')


def test_an_unticked_box_leaves_the_image_and_a_pasted_image_follows_the_box(
    page: Page, receipts_server: ReceiptsServer
):
    import base64

    pasted = base64.b64encode(big_png()).decode()
    _open_new_task(page, receipts_server, 'Paste shrink task')
    box = page.locator('#attachment-shrink')
    expect(box).not_to_be_checked()

    # Unticked: the pasted image is uploaded as it is, and can still be shrunk by hand.
    assert page.evaluate(PASTE_BIG_PNG_JS, pasted) is True
    row = page.locator('#attachment-list li').first
    expect(row).to_contain_text('.png')
    expect(row).not_to_contain_text('Shrunk from')
    expect(row.get_by_role('button', name=re.compile('^Shrink '))).to_be_visible()

    # Ticked: the same paste is shrunk once it has uploaded.
    box.check()
    assert page.evaluate(PASTE_BIG_PNG_JS, pasted) is True
    expect(page.locator('#attachment-list li')).to_have_count(2)
    expect(page.locator('#attachment-list li', has_text='Shrunk from')).to_have_count(1)
    expect(page.locator('#attachment-list li', has_text='.webp')).to_have_count(1)


def test_a_comment_file_follows_its_own_box_and_the_settings_page_sets_the_default(
    page: Page, receipts_server: ReceiptsServer
):
    _open_new_task(page, receipts_server, 'Comment shrink task')
    task_url = page.url

    # Turn the account's default on in the settings: the boxes then start ticked.
    page.goto(f'{receipts_server.url}/todo/settings/')
    setting = page.locator('#id_shrink_new_images')
    expect(setting).not_to_be_checked()
    setting.check()
    expect(page.locator('#shrink-settings')).to_contain_text('Saved')
    page.reload()
    expect(page.locator('#id_shrink_new_images')).to_be_checked()
    expect(page.locator('#retention-note')).to_contain_text('kept for 30 days')

    page.goto(task_url)
    expect(page.locator('#attachment-shrink')).to_be_checked()
    form = page.locator('#task-comments form[action*="/comments/"]').last
    comment_box = form.locator('[data-files-shrink]')
    expect(comment_box).to_be_checked()
    expect(form.locator('[data-comment-files]')).to_have_attribute('data-files-ready', '1')

    form.locator('[data-files-input]').set_input_files(
        {'name': 'comment photo.png', 'mimeType': 'image/png', 'buffer': big_png()}
    )
    chip = form.locator('[data-files-attached] li')
    expect(chip).to_have_count(1)
    form.locator('textarea[name="body"]').fill('A big photo')
    form.locator('button[type="submit"]').click()

    comment = page.locator('#task-comments ul > li').first
    expect(comment).to_contain_text('A big photo')
    expect(comment).to_contain_text('comment photo.webp')
    expect(comment).to_contain_text('Shrunk from')
    comment.get_by_role('button', name=re.compile('^Undo the shrink')).click()
    expect(page.locator('#task-comments ul > li').first).to_contain_text('comment photo.png')
