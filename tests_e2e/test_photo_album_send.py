"""File transfer's send page, photo albums (issue #491): the suggestion, the warning about files that
aren't photos, ordering by keyboard, the cover, "Low res only", a reload keeping the choices, and
sending. Runs on the server of `receipts_server`, where file transfer's S3 is an in-memory fake and
tasks run inline, so a photo's thumbnail exists as soon as its upload completes.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image
from playwright.sync_api import Locator, Page, expect

from tests_e2e.conftest import ReceiptsServer

_SWITCH = (
    'from apps.file_transfer.models import FileTransferSettings\n'
    'row = FileTransferSettings.load()\n'
    'row.albums_enabled = {on}\n'
    'row.save()\n'
)


@pytest.fixture
def albums_on(receipts_server: ReceiptsServer) -> Iterator[None]:
    receipts_server.shell(_SWITCH.format(on=True))
    yield
    receipts_server.shell(_SWITCH.format(on=False))


def _photos(folder: Path) -> list[str]:
    paths = []
    for name, color in (('b.jpg', (200, 40, 40)), ('a.jpg', (40, 160, 60)), ('c.jpg', 'navy')):
        Image.new('RGB', (320, 240), color).save(folder / name)
        paths.append(str(folder / name))
    return paths


def _names(grid: Locator) -> list[str]:
    return [img.get_attribute('alt') or '' for img in grid.locator('img').all()]


def _expect_names(grid: Locator, names: list[str]) -> None:
    expect(grid.locator('img')).to_have_count(len(names))
    for index, name in enumerate(names):
        expect(grid.locator('li').nth(index).locator('img')).to_have_attribute('alt', name)


def test_an_album_is_suggested_arranged_and_sent(
    page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/transfer/send/')

    box = page.get_by_role('checkbox', name='Photo album')
    expect(box).to_be_enabled()
    page.set_input_files('#file-input', _photos(tmp_path))
    expect(page.locator('#album-suggestion-text')).to_have_text(
        'All 3 files are photos. Send them as a photo album?'
    )
    expect(page.locator('#album-section')).to_be_hidden()
    page.get_by_role('button', name='Make it an album').click()

    expect(box).to_be_checked()
    expect(box).to_be_focused()
    expect(page.locator('#album-suggestion')).to_be_hidden()
    grid = page.locator('#album-grid')
    # Undated photos, so "Date taken" is by name.
    _expect_names(grid, ['a.jpg', 'b.jpg', 'c.jpg'])
    for img in grid.locator('img').all():
        expect(img).to_have_js_property('complete', True)
        expect(img).not_to_have_js_property('naturalWidth', 0)
    expect(page.locator('#send-label')).to_have_text('Send album')

    # A file that isn't a photo is warned about, and can be removed.
    notes = tmp_path / 'notes.txt'
    notes.write_text('not a photo')
    page.set_input_files('#file-input', str(notes))
    warning = page.locator('#album-others')
    expect(warning).to_contain_text("1 file is not a photo and won't be shown in the album.")
    expect(warning).to_contain_text('only included when someone downloads all the originals')
    expect(warning).to_contain_text('notes.txt')
    page.get_by_role('radio', name='Low res only').check()
    expect(warning).to_contain_text("With low res only, it won't be sent to recipients.")
    page.get_by_role('button', name='Remove these files').click()
    expect(warning).to_be_hidden()
    expect(page.locator('#file-list li')).to_have_count(3)
    expect(box).to_be_focused()

    # Moving a photo with the arrow keys makes the order Manual, and keeps the focus.
    handle = page.get_by_role('button', name='Move a.jpg. Use the arrow keys.')
    handle.focus()
    page.keyboard.press('ArrowRight')
    manual = page.get_by_role('button', name='Manual')
    expect(manual).to_have_attribute('aria-pressed', 'true')
    _expect_names(grid, ['b.jpg', 'a.jpg', 'c.jpg'])
    expect(handle).to_be_focused()
    expect(page.locator('#album-status')).to_contain_text('The order is now manual.')

    star = page.get_by_role('button', name='Use c.jpg as the cover')
    star.click()
    expect(star).to_have_attribute('aria-pressed', 'true')
    max_downloads = page.get_by_label('Max downloads')
    expect(max_downloads).to_be_disabled()

    # A reload keeps the choices (the draft is in the address since its first file).
    page.wait_for_load_state('networkidle')
    page.reload()
    expect(box).to_be_checked()
    _expect_names(grid, ['b.jpg', 'a.jpg', 'c.jpg'])
    expect(manual).to_have_attribute('aria-pressed', 'true')
    expect(star).to_have_attribute('aria-pressed', 'true')
    expect(page.get_by_role('radio', name='Low res only')).to_be_checked()
    expect(max_downloads).to_be_disabled()

    # Sending right after a move waits for it to be saved.
    page.get_by_role('button', name='Move c.jpg. Use the arrow keys.').focus()
    page.keyboard.press('ArrowLeft')
    page.get_by_role('button', name='Send album').click()
    page.wait_for_url('**/transfer/sent/**')
    summary = page.locator('[data-album-summary]')
    expect(summary).to_contain_text('3 photos')
    expect(summary).to_contain_text('Recipients can download low res only')

    output = receipts_server.shell(
        'from apps.file_transfer.models import Transfer\n'
        'from apps.file_transfer.services import album_choices\n'
        "t = Transfer.objects.filter(is_album=True).latest('created_at')\n"
        'photos = album_choices.ordered_photos(t)\n'
        'print(t.status, t.album_quality, t.album_sort, t.cover_file.name,'
        ' t.max_downloads, *[p.file.name for p in photos], t.derived_bytes > 0)\n'
    )
    assert 'active low manual c.jpg None b.jpg c.jpg a.jpg True' in output
    assert errors == []


def test_a_dismissed_suggestion_stays_away(
    page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/transfer/send/')
    box = page.get_by_role('checkbox', name='Photo album')
    expect(box).to_be_enabled()
    page.set_input_files('#file-input', _photos(tmp_path))
    page.get_by_role('button', name='No, thanks').click()
    expect(page.locator('#album-suggestion')).to_be_hidden()
    expect(box).to_be_focused()
    page.reload()
    expect(page.locator('#file-list li')).to_have_count(3)
    expect(box).to_be_enabled()
    expect(page.locator('#album-suggestion')).to_be_hidden()

    box.check()
    expect(page.locator('#album-grid img')).to_have_count(3)


def _album(page: Page, server: ReceiptsServer, tmp_path: Path) -> Locator:
    """A new send with three photos, ticked and ready; returns the grid."""
    server.login(page)
    page.goto(f'{server.url}/transfer/send/')
    expect(page.locator('#album-on')).to_be_enabled()
    page.set_input_files('#file-input', _photos(tmp_path))
    page.get_by_role('button', name='Make it an album').click()
    grid = page.locator('#album-grid')
    expect(grid.locator('img')).to_have_count(3)
    page.wait_for_load_state('networkidle')
    return grid


def _send(page: Page) -> None:
    page.locator('#send-submit-btn').click()


def _not_sent(page: Page) -> None:
    page.wait_for_timeout(300)
    assert '/sent/' not in page.url


def test_a_failed_quality_save_holds_the_send_until_chosen_again(
    page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    _album(page, receipts_server, tmp_path)
    both = page.get_by_role('radio', name='Low and high res')
    message = page.locator('#album-quality-error')

    # A save that fails while Send waits for it.
    held = []
    page.route('**/album/quality/', held.append)
    page.get_by_role('radio', name='Low res only').check()
    _send(page)
    expect(page.locator('#send-label')).to_have_text('Saving...')
    _not_sent(page)
    held[0].abort()
    expect(message).to_contain_text("wasn't saved. Choose again before sending.")
    expect(both).to_be_checked()
    expect(page.locator('#send-label')).to_have_text('Send album')

    # Another choice saving doesn't clear it, and pressing Send later is still refused.
    page.get_by_role('button', name='Use c.jpg as the cover').click()
    page.wait_for_load_state('networkidle')
    _send(page)
    _not_sent(page)
    expect(message).to_contain_text('Choose again')

    # Clicking the choice already shown is choosing again.
    page.unroute('**/album/quality/')
    both.click()
    expect(message).to_be_empty()
    _send(page)
    page.wait_for_url('**/transfer/sent/**')


def test_another_failed_choice_keeps_its_message_and_does_not_hold_the_send(
    page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    _album(page, receipts_server, tmp_path)
    page.route('**/album/sort/', lambda route: route.abort())
    page.get_by_role('button', name='File name').click()
    error = page.locator('#album-error')
    expect(error).to_contain_text("The order wasn't saved.")
    page.get_by_role('button', name='Use c.jpg as the cover').click()
    page.wait_for_load_state('networkidle')
    expect(error).to_contain_text("The order wasn't saved.")
    _send(page)
    page.wait_for_url('**/transfer/sent/**')


def test_a_hung_save_times_out_and_a_hung_read_holds_nothing(
    page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    # The album's calls give up after 15 seconds: after 1 here.
    page.add_init_script(
        'const after = AbortSignal.timeout.bind(AbortSignal);'
        'AbortSignal.timeout = (ms) => after(Math.min(ms, 1000));'
    )
    _album(page, receipts_server, tmp_path)
    held = []
    page.route('**/album/sort/', held.append)
    page.get_by_role('button', name='File name').click()
    _send(page)
    expect(page.locator('#send-label')).to_have_text('Saving...')
    expect(page.locator('#album-error')).to_contain_text('took too long to answer')
    expect(page.locator('#album-error')).to_contain_text('nothing was sent')
    _not_sent(page)

    # A read that never answers: the new photo is "preparing", its place still unchecked, and
    # Send doesn't wait for it.
    page.route('**/album/', held.append)
    Image.new('RGB', (32, 24), 'red').save(tmp_path / 'd.jpg')
    page.set_input_files('#file-input', str(tmp_path / 'd.jpg'))
    expect(page.locator('#album-location')).to_contain_text('still being checked')
    expect(page.locator('#album-busy')).to_contain_text('Preparing 1. You can send now.')
    _send(page)
    page.wait_for_url('**/transfer/sent/**')


def test_a_thumbnail_that_fails_is_asked_for_again_then_named(
    page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    # The first request fails; then, after the reload, the second one too.
    page.route('**/album/thumb/**', lambda route: route.abort())
    page.route('**/album/thumb/**again=1', lambda route: route.continue_())
    _album(page, receipts_server, tmp_path)
    grid = page.locator('#album-grid')
    page.wait_for_function(
        "Array.from(document.querySelectorAll('#album-grid img')).every((i) => i.naturalWidth)",
        timeout=10_000,
    )
    page.route('**/album/thumb/**again=1', lambda route: route.abort())
    page.reload()
    expect(grid.locator('img')).to_have_count(0, timeout=10_000)
    expect(grid).to_contain_text('a.jpgNot loaded')


def test_an_order_chosen_right_after_an_arrow_key_wins(
    page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    grid = _album(page, receipts_server, tmp_path)
    page.get_by_role('button', name='Move a.jpg. Use the arrow keys.').focus()
    page.keyboard.press('ArrowRight')
    page.get_by_role('button', name='File name').click()
    page.wait_for_timeout(800)
    page.wait_for_load_state('networkidle')
    expect(page.get_by_role('button', name='File name')).to_have_attribute('aria-pressed', 'true')
    _expect_names(grid, ['a.jpg', 'b.jpg', 'c.jpg'])


def test_removing_the_other_files_is_waited_for(
    page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    _album(page, receipts_server, tmp_path)
    for name in ('one.txt', 'two.txt'):
        (tmp_path / name).write_text(name)
    page.set_input_files('#file-input', [str(tmp_path / 'one.txt'), str(tmp_path / 'two.txt')])
    remove = page.get_by_role('button', name='Remove these files')
    expect(page.locator('#album-others li')).to_have_count(2)

    # A dropped connection: a message, the button comes back, and a Send waiting for it stops.
    held = []
    page.route('**/remove/', held.append)
    remove.click()
    _send(page)
    _not_sent(page)
    held[0].abort()
    expect(page.locator('#upload-error')).to_contain_text('nothing was sent')
    expect(remove).to_be_enabled()
    _not_sent(page)

    # Send waits for every one of them.
    held.clear()
    remove.click()
    _send(page)
    _not_sent(page)
    held[0].continue_()
    expect(page.locator('#album-others li')).to_have_count(1)
    _not_sent(page)
    held[1].continue_()
    page.wait_for_url('**/transfer/sent/**')
    expect(page.locator('[data-album-summary]')).not_to_contain_text('other file')


def test_nothing_can_be_removed_while_the_send_is_on_its_way(
    page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    _album(page, receipts_server, tmp_path)
    held = []
    page.route('**/submit/', held.append)
    _send(page)
    page.wait_for_timeout(300)
    page.locator('#file-list-box summary').click()
    page.get_by_role('button', name='Remove b.jpg').click()
    expect(page.locator('#upload-error')).to_contain_text('already being sent')
    expect(page.locator('#file-list li')).to_have_count(3)

    # A refused send leaves the files removable again.
    held[0].fulfill(status=422, content_type='text/html', body='<p>Refused.</p>')
    expect(page.locator('#send-errors')).to_contain_text('Refused.')
    page.get_by_role('button', name='Remove b.jpg').click()
    expect(page.locator('#file-list li')).to_have_count(2)
