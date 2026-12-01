"""Merging receipts and splitting them (issue #383), end to end in a real browser.

Runs on `receipts_server` (fake S3 and AI: every file is read as the same Staples receipt, so the
automatic merge is off in its seed and the test switches it on where it needs it). Two receipts of
one session are made, ticked on the dashboard, merged in the dialog, looked at page by page, split
again, and merged by themselves.
"""

import uuid

from PIL import Image, ImageDraw
from playwright.sync_api import Page, expect

from tests_e2e.conftest import ReceiptsServer


def _photo(path, label: str, width: int) -> str:
    """A receipt photo whose bytes are its own (a different width), so two are never "the same file"."""
    image = Image.new('RGB', (width, 320), (245, 245, 245))
    ImageDraw.Draw(image).text((20, 20), label, fill=(0, 0, 0))
    image.save(path, format='JPEG')
    return str(path)


def _upload(page: Page, url: str, path) -> None:
    page.goto(f'{url}/receipts/upload/')
    page.set_input_files('#file-input', path)
    expect(page.locator('#upload-list')).to_contain_text('Uploaded')


def _latest_ids(server: ReceiptsServer, count: int) -> list[str]:
    out = server.shell(
        'from apps.receipts.models import Receipt\n'
        f"print(','.join(str(pk) for pk in Receipt.objects.order_by('-created_at')"
        f".values_list('pk', flat=True)[:{count}]))"
    )
    return out.strip().splitlines()[-1].split(',')


def _age_existing_receipts(server: ReceiptsServer) -> None:
    """The server is shared by the other Receipts tests, whose receipts are the same Staples receipt:
    push them back a day, out of the automatic merge's window."""
    server.shell(
        'from datetime import timedelta\n'
        'from django.utils import timezone\n'
        'from apps.receipts.models import Receipt\n'
        'Receipt.objects.update(created_at=timezone.now() - timedelta(days=1))'
    )


def _auto_merge(server: ReceiptsServer, on: bool) -> None:
    server.shell(
        'from apps.receipts.models import ReceiptsSettings\n'
        'ReceiptsSettings.load()\n'
        f'ReceiptsSettings.objects.filter(pk=1).update(auto_merge_enabled={on})'
    )


def test_merge_by_hand_look_at_the_pages_and_split(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    url = receipts_server.url
    receipts_server.login(page)
    token = uuid.uuid4().hex[:6]
    _upload(page, url, _photo(tmp_path / f'top-{token}.jpg', 'TOP', 240))
    _upload(page, url, _photo(tmp_path / f'bottom-{token}.jpg', 'BOTTOM', 260))
    newest, oldest = _latest_ids(receipts_server, 2)

    # Tick both rows: the bar appears and counts them.
    page.goto(f'{url}/receipts/?date_range=any')
    merge = page.locator('#merge-selected')
    expect(
        page.locator('[role=region][aria-label="Actions for the selected receipts"]')
    ).to_be_hidden()
    page.locator(f'input[data-merge-select][value="{oldest}"]').check()
    expect(page.locator('body')).to_contain_text('1 selected')
    expect(merge).to_be_disabled()
    page.locator(f'input[data-merge-select][value="{newest}"]').check()
    expect(page.locator('body')).to_contain_text('2 selected')
    expect(merge).to_be_enabled()

    # The dialog: the pages, oldest first, and what the merged receipt will read.
    merge.click()
    dialog = page.locator('#merge-modal [role=dialog]')
    expect(dialog).to_contain_text('Merge 2 receipts into one')
    expect(dialog.locator('#merge-pages li').first.locator('input[name=ids]')).to_have_attribute(
        'value', oldest
    )
    expect(dialog.locator('#merge-preview')).to_contain_text('The merged receipt will read')
    expect(dialog.locator('#merge-pages li').first.locator('[data-move-up]')).to_be_disabled()

    # Reordering renumbers and keeps the focus on the moved row's button.
    dialog.locator('#merge-pages li').first.locator('[data-move-down]').click()
    expect(dialog.locator('#merge-pages li').first.locator('input[name=ids]')).to_have_attribute(
        'value', newest
    )
    expect(dialog.locator('#merge-pages li').nth(1).locator('[data-page-number]')).to_have_text('2')
    dialog.locator('#merge-pages li').nth(1).locator('[data-move-up]').click()
    expect(dialog.locator('#merge-pages li').first.locator('input[name=ids]')).to_have_attribute(
        'value', oldest
    )

    # Escape closes it and the selection is still there.
    page.keyboard.press('Escape')
    expect(page.locator('#merge-modal [role=dialog]')).to_have_count(0)
    expect(page.locator('body')).to_contain_text('2 selected')

    merge.click()
    page.locator('#merge-form button[type=submit]').click()
    expect(page.locator('body')).to_contain_text('Merged 2 receipts into one with 2 pages.')
    expect(page).to_have_url(f'{url}/receipts/{oldest}/')
    expect(page.locator('#merge-banner')).to_contain_text('Merged from 2 receipts.')
    expect(page.locator('[data-pages]')).to_contain_text('Page 1 of 2')
    first_preview = page.locator('#receipt-preview img').get_attribute('src')

    # Page 2 shows the other photo.
    page.locator('[data-pages] a', has_text='2').click()
    expect(page).to_have_url(f'{url}/receipts/{oldest}/?page=2')
    expect(page.locator('[data-pages]')).to_contain_text('Page 2 of 2')
    assert page.locator('#receipt-preview img').get_attribute('src') != first_preview
    assert page.locator('#receipt-preview img').evaluate(
        'img => img.complete && img.naturalWidth > 0'
    )
    expect(page.locator('#receipt-file-name-input')).to_have_count(0)  # rename is page 1's only
    second_preview = page.locator('#receipt-preview img').get_attribute('src')

    # The thumbnails can be put in another order: the arrow key on page 2's handle moves it to the
    # front, the page reloads on the same file at its new number, and the same again moves it back.
    page.locator('[data-page-order] li').nth(1).locator('.drag-handle').focus()
    page.keyboard.press('ArrowLeft')
    expect(page).to_have_url(f'{url}/receipts/{oldest}/')
    expect(page.locator('[data-pages]')).to_contain_text('Page 1 of 2')
    assert page.locator('#receipt-preview img').get_attribute('src') == second_preview
    page.locator('[data-page-order] li').first.locator('.drag-handle').focus()
    page.keyboard.press('ArrowRight')
    expect(page).to_have_url(f'{url}/receipts/{oldest}/?page=2')
    assert page.locator('#receipt-preview img').get_attribute('src') == second_preview
    page.goto(f'{url}/receipts/{oldest}/')
    assert page.locator('#receipt-preview img').get_attribute('src') == first_preview

    # On the dashboard it is one row, with the chip, and the folded receipt is gone.
    page.goto(f'{url}/receipts/?date_range=any')
    expect(page.locator(f'#receipt-{oldest}')).to_contain_text('2 pages')
    expect(page.locator(f'#receipt-{newest}')).to_have_count(0)

    # Split page 2 off: two receipts again, the one that left has its old id.
    page.goto(f'{url}/receipts/{oldest}/')
    page.click('#split-button')
    expect(page.locator('#split-form')).to_contain_text('Page 1 stays in this receipt')
    expect(page.locator('#split-form input[value="1"]')).to_be_disabled()
    page.locator('#split-form button[type=submit]').click()
    expect(page.locator('#split-msg')).to_contain_text('at least one page')
    page.locator('#split-form input[value="2"]').check()
    page.locator('#split-form button[type=submit]').click()
    expect(page.locator('body')).to_contain_text('Split 1 page into a receipt of its own.')
    expect(page.locator('#merge-banner')).to_have_count(0)
    page.goto(f'{url}/receipts/?date_range=any')
    expect(page.locator(f'#receipt-{newest}')).to_be_visible()
    expect(page.locator(f'#receipt-{oldest}')).not_to_contain_text('pages')


def test_two_receipts_that_look_like_one_are_merged_by_themselves(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    url = receipts_server.url
    receipts_server.login(page)
    token = uuid.uuid4().hex[:6]
    _age_existing_receipts(receipts_server)
    _auto_merge(receipts_server, True)
    try:
        _upload(page, url, _photo(tmp_path / f'one-{token}.jpg', 'ONE', 270))
        _upload(page, url, _photo(tmp_path / f'two-{token}.jpg', 'TWO', 280))

        page.goto(f'{url}/receipts/?date_range=any')
        notice = page.locator('[id^=merge-notice-]').first
        expect(notice).to_contain_text('came in 2 parts that looked like one receipt')
        notice.get_by_role('button', name='Dismiss').click()
        expect(page.locator('[id^=merge-notice-]')).to_have_count(0)

        # The merged receipt opens on its banner, with Split.
        page.locator('#receipt-list li', has_text='2 pages').first.click()
        expect(page.locator('#merge-banner')).to_contain_text('Merged automatically')
        expect(page.locator('#split-button')).to_be_visible()
    finally:
        _auto_merge(receipts_server, False)
