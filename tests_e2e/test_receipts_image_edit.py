"""Cutting and turning a receipt's image (issue #385), end to end in a real browser.

Runs on `receipts_server` (fake S3 and AI; the fake bucket is served by the site itself, so the
preview image is same-origin and the canvas the script draws on can be read back here, which the
real site never does). A photo of four coloured quadrants is uploaded, turned right and cut in the
dialog, saved, and looked at: the preview, the toggle, the page after a reload, Reset.
"""

from PIL import Image, ImageDraw
from playwright.sync_api import Page, expect

from tests_e2e.conftest import ReceiptsServer

RED, GREEN, BLUE, YELLOW = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)


def _quadrant_photo(path) -> str:
    """240 x 320: red top left, green top right, blue bottom left, yellow bottom right."""
    image = Image.new('RGB', (240, 320), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 119, 159), fill=RED)
    draw.rectangle((120, 0, 239, 159), fill=GREEN)
    draw.rectangle((0, 160, 119, 319), fill=BLUE)
    draw.rectangle((120, 160, 239, 319), fill=YELLOW)
    image.save(path, format='PNG')
    return str(path)


_CORNERS = """
(canvas) => {
    const g = canvas.getContext('2d');
    const w = canvas.width, h = canvas.height;
    const at = (x, y) => Array.from(g.getImageData(x, y, 1, 1).data.slice(0, 3));
    return { size: [w, h], corners: [at(6, 6), at(w - 7, 6), at(6, h - 7), at(w - 7, h - 7)] };
}
"""


def _near(pixel, colour) -> bool:
    return all(abs(a - b) <= 40 for a, b in zip(pixel, colour))


def _bar_photo(path) -> str:
    """200 x 200, white with a black bar across the middle."""
    image = Image.new('RGB', (200, 200), (255, 255, 255))
    ImageDraw.Draw(image).rectangle((0, 90, 199, 110), fill=(0, 0, 0))
    image.save(path, format='PNG')
    return str(path)


def _open_the_receipt(page: Page, server: ReceiptsServer, tmp_path, photo=_quadrant_photo) -> None:
    server.login(page)
    page.goto(f'{server.url}/receipts/upload/')
    page.set_input_files('#file-input', photo(tmp_path / 'photo.png'))
    expect(page.locator('#upload-list')).to_contain_text('Uploaded')
    page.goto(f'{server.url}/receipts/?date_range=any')
    page.locator('#receipt-list li', has_text='Staples').first.click()
    expect(page.locator('h1')).to_contain_text('Staples')


def test_turn_cut_save_toggle_and_reset(page: Page, receipts_server: ReceiptsServer, tmp_path):
    _open_the_receipt(page, receipts_server, tmp_path)
    open_button = page.locator('[data-image-edit-open]')
    expect(open_button).to_contain_text('Crop & rotate')
    expect(page.locator('[data-edit-line]')).to_have_count(0)  # no edit yet
    download_link = page.locator('a:has-text("Download original")').get_attribute('href')

    # Open the dialog: the whole image, nothing changed.
    open_button.click()
    dialog = page.locator('#image-edit-dialog')
    expect(dialog).to_be_visible()
    expect(page.locator('#image-edit-summary')).to_have_text('No changes yet.')
    expect(page.locator('#image-edit-crop')).to_be_focused()

    # Turn it right: the box and the picture turn together, the summary says so.
    page.click('#image-edit-turn-right')
    expect(page.locator('#image-edit-summary')).to_have_text('The image will be turned 90° right.')
    work = page.locator('#image-edit-work').evaluate(_CORNERS)
    assert work['size'][0] > work['size'][1]  # 320 x 240: wider than tall now
    assert all(_near(p, c) for p, c in zip(work['corners'], (BLUE, RED, YELLOW, GREEN)))

    # Cut the right end of the box by keyboard: Shift + Left narrows it by 1% a press.
    page.locator('#image-edit-crop').focus()
    for _ in range(10):
        page.keyboard.press('Shift+ArrowLeft')
    expect(page.locator('#image-edit-summary')).to_contain_text('cropped to 90% × 100%')

    # Straighten a little, then put it back (the value is shown).
    page.locator('#image-edit-straighten').evaluate(
        "el => { el.value = '2.5'; el.dispatchEvent(new Event('input', { bubbles: true })); }"
    )
    expect(page.locator('#image-edit-straighten-out')).to_have_text('+2.5°')
    page.locator('#image-edit-straighten').evaluate(
        "el => { el.value = '0'; el.dispatchEvent(new Event('input', { bubbles: true })); }"
    )
    expect(page.locator('#image-edit-summary')).to_have_text(
        'The image will be turned 90° right, cropped to 90% × 100%.'
    )

    # Escape closes it without saving and gives the focus back to the button.
    page.keyboard.press('Escape')
    expect(dialog).to_be_hidden()
    expect(open_button).to_be_focused()
    page.reload()
    expect(page.locator('[data-edit-line]')).to_have_count(0)

    # Do it again and save.
    open_button.click()
    page.click('#image-edit-turn-right')
    page.locator('#image-edit-crop').focus()
    for _ in range(10):
        page.keyboard.press('Shift+ArrowLeft')
    page.click('#image-edit-save')

    # The page reloads with a message; the preview is drawn turned and cut, and says so.
    expect(page.locator('body')).to_contain_text('Crop and rotation saved.')
    expect(open_button).to_contain_text('Edit crop & rotation')
    line = page.locator('[data-edit-line]')
    expect(line).to_be_visible()
    expect(line).to_contain_text('Shown cropped and rotated. The original file is unchanged.')
    canvas = page.locator('#receipt-preview canvas')
    expect(canvas).to_be_visible()
    shown = canvas.evaluate(_CORNERS)
    assert shown['size'] == [288, 240]  # 320 x 240 turned, 90% of the width kept
    assert all(_near(p, c) for p, c in zip(shown['corners'], (BLUE, RED, YELLOW, GREEN)))
    expect(page.locator('#receipt-preview img[data-edit-source]')).to_be_hidden()

    # "Show original" brings the file back as it is; "Show edited" returns to the edit.
    toggle = page.locator('[data-edit-toggle]')
    toggle.click()
    expect(toggle).to_have_attribute('aria-pressed', 'true')
    expect(toggle).to_have_text('Show edited')
    expect(line).to_contain_text('Showing the original file.')
    expect(page.locator('#receipt-preview img[data-edit-source]')).to_be_visible()
    expect(canvas).to_be_hidden()
    toggle.click()
    expect(canvas).to_be_visible()
    expect(toggle).to_have_text('Show original')

    # The download and "Open full size" are the original file, whatever the edit.
    assert page.locator('a:has-text("Download original")').get_attribute('href') == download_link
    note = page.locator('p:has-text("always the original file")')
    expect(note).to_be_visible()

    # It is kept: a fresh load shows the same edit, and the dialog opens on it.
    page.reload()
    expect(page.locator('#receipt-preview canvas')).to_be_visible()
    expect(page.locator('#receipt-preview canvas')).to_have_js_property('width', 288)
    open_button.click()
    expect(page.locator('#image-edit-summary')).to_have_text(
        'The image will be turned 90° right, cropped to 90% × 100%.'
    )

    # Reset removes everything, and saving that removes the edit.
    page.click('#image-edit-reset')
    expect(page.locator('#image-edit-summary')).to_have_text('No changes yet.')
    page.click('#image-edit-save')
    expect(page.locator('body')).to_contain_text('Crop and rotation removed.')
    expect(page.locator('[data-edit-line]')).to_have_count(0)
    expect(page.locator('#receipt-preview canvas')).to_have_count(0)
    expect(open_button).to_contain_text('Crop & rotate')


def test_a_refused_edit_shows_its_message_in_the_dialog(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    _open_the_receipt(page, receipts_server, tmp_path)
    page.locator('[data-image-edit-open]').click()
    # A hand-made value the dialog never sends: the server refuses it and says so in the dialog.
    page.locator('#image-edit-dialog [name="fine"]').evaluate("el => { el.value = '80'; }")
    page.locator('#image-edit-dialog form').evaluate('form => { form.requestSubmit(); }')

    expect(page.locator('#image-edit-msg')).to_contain_text('Straighten must be between -45 and 45')
    expect(page.locator('#image-edit-dialog')).to_be_visible()


def test_a_clockwise_straighten_lowers_the_right_end_as_the_server_reads_it(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    """The browser's drawing and the server's (Pillow, which turns the other way round) must agree:
    this is the picture the user approved, and the one the AI is sent."""
    _open_the_receipt(page, receipts_server, tmp_path, _bar_photo)
    page.locator('[data-image-edit-open]').click()
    page.locator('#image-edit-straighten').evaluate(
        "el => { el.value = '10'; el.dispatchEvent(new Event('input', { bubbles: true })); }"
    )
    page.click('#image-edit-save')
    expect(page.locator('body')).to_contain_text('Crop and rotation saved.')

    canvas = page.locator('#receipt-preview canvas')
    expect(canvas).to_be_visible()
    dark = canvas.evaluate(
        """(canvas) => {
            const g = canvas.getContext('2d'), w = canvas.width, h = canvas.height, c = h >> 1;
            const red = (x, y) => g.getImageData(x, y, 1, 1).data[0];
            return [red(w - 25, c + 16), red(w - 25, c - 16), red(25, c - 16), red(25, c + 16)];
        }"""
    )
    assert dark[0] < 80 and dark[1] > 200 and dark[2] < 80 and dark[3] > 200


# -- Auto-crop (issue #388) -------------------------------------------------------------------


def _wide_photo(path) -> str:
    """320 x 240: the photo the e2e fake AI finds a receipt in (`receipts_fakes.AUTOCROP_PHOTO_SIZE`):
    the middle half of it, which is drawn in blue (a red table all around)."""
    image = Image.new('RGB', (320, 240), RED)
    ImageDraw.Draw(image).rectangle((80, 24, 239, 215), fill=BLUE)
    image.save(path, format='PNG')
    return str(path)


def test_auto_crop_at_upload_crops_the_photo_and_reset_undoes_it(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    _open_the_receipt(page, receipts_server, tmp_path, _wide_photo)

    # The photo was cropped to the receipt before it was read: the page says so and the preview is
    # the paper (blue) with very little of the table (red) around it.
    line = page.locator('[data-edit-line]')
    expect(line).to_be_visible()
    expect(line).to_contain_text('Cropped automatically. The original file is unchanged.')
    canvas = page.locator('#receipt-preview canvas')
    expect(canvas).to_be_visible()
    shown = canvas.evaluate(_CORNERS)
    assert 160 <= shown['size'][0] <= 170 and 192 <= shown['size'][1] <= 202
    assert all(_near(p, BLUE) for p in shown['corners'])
    expect(page.locator('[data-image-edit-open]')).to_contain_text('Edit crop & rotation')

    # "Show original" says what it is and brings the whole photo back.
    toggle = page.locator('[data-edit-toggle]')
    toggle.click()
    expect(line).to_contain_text('Showing the original file.')
    toggle.click()
    expect(line).to_contain_text('Cropped automatically.')

    # The dialog opens on the automatic crop; Reset and Save remove it.
    page.locator('[data-image-edit-open]').click()
    expect(page.locator('#image-edit-summary')).to_contain_text('cropped to')
    assert page.locator('#image-edit-dialog [name="auto"]').input_value() == '1'
    page.click('#image-edit-reset')
    expect(page.locator('#image-edit-summary')).to_have_text('No changes yet.')
    page.click('#image-edit-save')
    expect(page.locator('body')).to_contain_text('Crop and rotation removed.')
    expect(page.locator('[data-edit-line]')).to_have_count(0)


def test_the_auto_crop_button_fills_the_controls_and_saves_nothing_until_save(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/receipts/upload/')
    # Untick the upload page's box: this photo is uploaded as it is.
    checkbox = page.locator('#auto-crop-input')
    expect(checkbox).to_be_checked()
    checkbox.uncheck()
    page.set_input_files('#file-input', _wide_photo(tmp_path / 'photo.png'))
    expect(page.locator('#upload-list')).to_contain_text('Uploaded')
    page.goto(f'{receipts_server.url}/receipts/?date_range=any')
    page.locator('#receipt-list li', has_text='Staples').first.click()
    expect(page.locator('[data-edit-line]')).to_have_count(0)  # not cropped

    page.locator('[data-image-edit-open]').click()
    button = page.locator('#image-edit-auto')
    expect(button).to_contain_text('Auto-crop (1 credit)')
    expect(page.locator('#image-edit-auto-hint')).to_contain_text(
        'Uses 1 credit when a crop is found, even if you then cancel. You can adjust the result before saving.'
    )
    assert page.locator('#image-edit-dialog [name="auto"]').input_value() == ''

    button.click()
    expect(page.locator('#image-edit-summary')).to_contain_text('cropped to 52%')
    expect(page.locator('#image-edit-msg')).to_contain_text('Found the receipt (1 credit used)')
    assert page.locator('#image-edit-dialog [name="auto"]').input_value() == '1'

    # Cancelling saves nothing: the credit is spent, the page is as it was.
    page.keyboard.press('Escape')
    page.reload()
    expect(page.locator('[data-edit-line]')).to_have_count(0)

    # Ask again, change the crop by hand: it is the person's own edit now, and says so.
    page.locator('[data-image-edit-open]').click()
    page.click('#image-edit-auto')
    expect(page.locator('#image-edit-summary')).to_contain_text('cropped to 52%')
    page.locator('#image-edit-crop').focus()
    page.keyboard.press('Shift+ArrowLeft')
    assert page.locator('#image-edit-dialog [name="auto"]').input_value() == ''
    page.click('#image-edit-save')
    expect(page.locator('body')).to_contain_text('Crop and rotation saved.')
    expect(page.locator('[data-edit-line]')).to_contain_text('Shown cropped and rotated.')

    # And an untouched suggestion that is saved stays automatic.
    page.locator('[data-image-edit-open]').click()
    page.click('#image-edit-reset')
    page.click('#image-edit-auto')
    expect(page.locator('#image-edit-summary')).to_contain_text('cropped to 52%')
    page.click('#image-edit-save')
    expect(page.locator('[data-edit-line]')).to_contain_text('Cropped automatically.')


def test_the_button_says_so_when_it_finds_no_receipt(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    _open_the_receipt(
        page, receipts_server, tmp_path
    )  # the quadrant photo: no receipt for the fake
    page.locator('[data-image-edit-open]').click()

    page.click('#image-edit-auto')

    expect(page.locator('#image-edit-msg')).to_contain_text(
        "Couldn't find the edges of the receipt. Adjust the crop by hand."
    )
    expect(page.locator('#image-edit-summary')).to_have_text('No changes yet.')
    expect(page.locator('#image-edit-auto')).to_be_enabled()
