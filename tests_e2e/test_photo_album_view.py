"""The photo album page (issue #491) in a real browser: browsing by keyboard, the address following
the photo, a link to one photo through a password, zoom and swipe (mouse and touch), photo info, the
slideshow, the visitor's own order, copies that fail, and a photo that finishes while the page is open. Runs on the server of
`receipts_server`, where tasks run inline, so a sent album's photos are ready.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image
from playwright.sync_api import Browser, Locator, Page, expect

from tests_e2e.conftest import ReceiptsServer

_SWITCH = (
    'from apps.file_transfer.models import FileTransferSettings\n'
    'row = FileTransferSettings.load()\n'
    'row.albums_enabled = {on}\n'
    'row.save()\n'
)
#: Name, colour, size and the camera's date. By date: c, a, b.
_PHOTOS = (
    ('a.jpg', (200, 40, 40), (640, 480), '2026:06:15 09:00:00'),
    ('b.jpg', (40, 160, 60), (480, 640), '2026:06:16 09:00:00'),
    ('c.jpg', (30, 60, 160), (640, 480), '2026:06:14 21:05:00'),
)


@pytest.fixture(scope='module')
def albums_on(receipts_server: ReceiptsServer) -> Iterator[None]:
    receipts_server.shell(_SWITCH.format(on=True))
    yield
    receipts_server.shell(_SWITCH.format(on=False))


def _send_album(page: Page, server: ReceiptsServer, folder: Path, password: str = '') -> str:
    """Send the three photos and a text file as an album; returns its link."""
    paths = []
    for name, color, size, taken in _PHOTOS:
        exif = Image.Exif()
        exif[0x0110] = 'Test Camera'
        exif.get_ifd(0x8769)[0x9003] = taken
        Image.new('RGB', size, color).save(folder / name, exif=exif)
        paths.append(str(folder / name))
    (folder / 'notes.txt').write_text('not a photo')
    server.login(page)
    page.goto(f'{server.url}/transfer/send/')
    page.set_input_files('#file-input', [*paths, str(folder / 'notes.txt')])
    expect(page.locator('#file-list .fa-check')).to_have_count(4)
    page.locator('#album-on').check()
    expect(page.locator('#album-grid img')).to_have_count(3)
    page.fill('[name="title"]', 'Algarve')
    if password:
        page.fill('[name="password"]', password)
    page.locator('#send-submit-btn').click()
    page.wait_for_url('**/transfer/sent/**')
    return page.locator('#download-url-input').input_value()


@pytest.fixture
def visitor(browser: Browser) -> Iterator[Page]:
    context = browser.new_context()
    page = context.new_page()
    problems = []
    page.on('pageerror', lambda error: problems.append(str(error)))
    page.on('console', lambda m: problems.append(m.text) if 'Alpine' in m.text else None)
    yield page
    context.close()
    assert problems == []


def _viewer(page: Page) -> Locator:
    return page.get_by_role('dialog', name='Photo viewer')


def _expect_photo(page: Page, name: str, position: str) -> None:
    expect(_viewer(page).locator('[data-photo-position]')).to_have_text(position)
    photo = _viewer(page).locator('[data-viewer-photo]')
    expect(photo).to_have_attribute('alt', name)
    expect(photo).to_have_attribute('src', re.compile(r'/low/$'))


def test_browsing_by_keyboard(
    page: Page, receipts_server: ReceiptsServer, albums_on, visitor: Page, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path)
    visitor.goto(link)
    expect(visitor.get_by_role('heading', name='Algarve')).to_be_visible()
    expect(visitor.locator('body')).to_contain_text('3 photos')
    expect(visitor.locator('body')).not_to_contain_text('notes.txt')
    expect(visitor.locator('[data-album-cover]')).to_be_visible()
    tiles = visitor.locator('#album-grid button')
    expect(tiles).to_have_count(3)
    expect(tiles.first).to_have_accessible_name('Open c.jpg')

    # The address follows the photo; previous and next go round.
    tiles.first.focus()
    visitor.keyboard.press('Enter')
    _expect_photo(visitor, 'c.jpg', '1 of 3')
    expect(_viewer(visitor).get_by_role('button', name='Close')).to_be_focused()
    first = visitor.url
    assert '?photo=' in first
    visitor.keyboard.press('ArrowRight')
    _expect_photo(visitor, 'a.jpg', '2 of 3')
    expect(visitor).not_to_have_url(first)
    visitor.keyboard.press('ArrowLeft')
    visitor.keyboard.press('ArrowLeft')
    _expect_photo(visitor, 'b.jpg', '3 of 3')

    # Tab stays inside.
    for _ in range(12):
        visitor.keyboard.press('Tab')
        assert visitor.evaluate(
            'document.querySelector(\'[aria-label="Photo viewer"]\').contains(document.activeElement)'
        )

    # Escape goes back to the grid, on the photo that was open, with the plain address.
    visitor.keyboard.press('Escape')
    expect(_viewer(visitor)).to_be_hidden()
    expect(visitor.get_by_role('button', name='Open b.jpg')).to_be_focused()
    expect(visitor).to_have_url(link)

    # The browser's Back closes the viewer too, and Forward opens it again.
    visitor.get_by_role('button', name='Open a.jpg').click()
    _expect_photo(visitor, 'a.jpg', '2 of 3')
    visitor.go_back()
    expect(_viewer(visitor)).to_be_hidden()
    expect(visitor).to_have_url(link)
    visitor.go_forward()
    _expect_photo(visitor, 'a.jpg', '2 of 3')
    visitor.keyboard.press('Escape')

    # The visitor's own order.
    visitor.get_by_label('Sort').click()
    visitor.get_by_role('option', name='File name').click()
    expect(tiles.first).to_have_accessible_name('Open a.jpg')


def test_the_viewer_controls(
    page: Page, receipts_server: ReceiptsServer, albums_on, visitor: Page, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path)
    visitor.context.grant_permissions(['clipboard-read', 'clipboard-write'])
    # Slides change after 5 seconds: after half a second here.
    visitor.add_init_script(
        'const later = window.setTimeout;'
        'window.setTimeout = (f, ms, ...a) => later(f, ms === 5000 ? 500 : ms, ...a);'
    )
    visitor.goto(link)
    visitor.get_by_role('button', name='Open c.jpg').click()
    _expect_photo(visitor, 'c.jpg', '1 of 3')

    viewer = _viewer(visitor)
    viewer.get_by_role('button', name='Photo info').click()
    info = visitor.locator('#photo-info')
    expect(info).to_contain_text('Jun 14, 2026, 9:05 PM')
    expect(info).to_contain_text('Test Camera')
    expect(info).to_contain_text('640 × 480')
    expect(info).not_to_contain_text('Lens')

    viewer.get_by_role('button', name='Copy link').click()
    expect(viewer.get_by_text('Link to this photo copied')).to_be_visible()
    assert visitor.evaluate('navigator.clipboard.readText()') == visitor.url

    # Double-click zooms in and out; a drag moves the zoomed photo and doesn't change it.
    photo = viewer.locator('[data-viewer-photo]')
    stage = viewer.locator('.photo-stage')
    box = stage.bounding_box()
    assert box
    x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
    visitor.mouse.dblclick(x, y)
    expect(photo).to_have_attribute('style', re.compile(r'scale\(2\.5\)'))

    def drag(by: int) -> None:
        visitor.mouse.move(x, y)
        visitor.mouse.down()
        visitor.mouse.move(x + by, y, steps=4)
        visitor.mouse.up()

    drag(-120)
    expect(photo).to_have_attribute('style', re.compile(r'translate\(-120px'))
    _expect_photo(visitor, 'c.jpg', '1 of 3')
    visitor.wait_for_timeout(350)
    visitor.mouse.dblclick(x, y)
    expect(photo).to_have_attribute('style', re.compile(r'scale\(1\)'))
    drag(-120)  # A swipe.
    _expect_photo(visitor, 'a.jpg', '2 of 3')

    viewer.get_by_role('button', name='Play slideshow').click()
    _expect_photo(visitor, 'b.jpg', '3 of 3')
    _expect_photo(visitor, 'c.jpg', '1 of 3')
    viewer.get_by_role('button', name='Pause slideshow').click()
    visitor.wait_for_timeout(900)
    _expect_photo(visitor, 'c.jpg', '1 of 3')

    # Zooming in stops it, and a click on the photo keeps the focus in the viewer.
    viewer.get_by_role('button', name='Play slideshow').click()
    visitor.mouse.dblclick(x, y)
    expect(viewer.get_by_role('button', name='Play slideshow')).to_be_visible()
    assert visitor.evaluate("document.activeElement.closest('[role=dialog]') !== null")


def test_a_photo_link_opens_after_the_password(
    page: Page, receipts_server: ReceiptsServer, albums_on, visitor: Page, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path, password='sesame')
    # The sender isn't asked for it.
    page.goto(link)
    page.get_by_role('button', name='Open a.jpg').click()
    _expect_photo(page, 'a.jpg', '2 of 3')
    photo_link = page.url

    images = []
    visitor.on('request', lambda r: images.append(r.url) if '/album/' in r.url else None)
    visitor.goto(photo_link)
    expect(visitor.get_by_role('heading', name='Algarve')).to_be_visible()
    expect(visitor.locator('body')).not_to_contain_text('3 photos')
    assert 'a.jpg' not in visitor.content()
    assert images == []
    visitor.fill('[name="password"]', 'wrong')
    visitor.get_by_role('button', name='Open album').click()
    expect(visitor.get_by_role('alert')).to_have_text('Incorrect password.')
    visitor.fill('[name="password"]', 'sesame')
    visitor.get_by_role('button', name='Open album').click()
    _expect_photo(visitor, 'a.jpg', '2 of 3')
    # Not opened from the grid, so closing doesn't leave the page.
    visitor.keyboard.press('Escape')
    expect(visitor.locator('#album-grid button')).to_have_count(3)
    expect(visitor).to_have_url(link)

    visitor.goto(f'{link}?photo=00000000-0000-0000-0000-000000000000')
    expect(visitor.locator('#album-grid button')).to_have_count(3)
    expect(_viewer(visitor)).to_be_hidden()
    expect(visitor).to_have_url(link)


def test_a_photo_that_finishes_meanwhile_and_one_with_no_preview(
    page: Page, receipts_server: ReceiptsServer, albums_on, visitor: Page, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path)
    slug = link.rstrip('/').split('/')[-1]
    status = (
        'from apps.file_transfer.models import AlbumPhoto\n'
        f"AlbumPhoto.objects.filter(file__transfer__slug='{slug}', file__name='{{name}}')"
        ".update(status='{status}')\n"
    )
    receipts_server.shell(status.format(name='a.jpg', status='pending'))
    receipts_server.shell(status.format(name='b.jpg', status='unavailable'))
    visitor.goto(link)
    grid = visitor.locator('#album-grid')
    expect(grid).to_contain_text('Preparing')
    expect(grid).to_contain_text('b.jpgNo preview')
    expect(grid.locator('button')).to_have_count(1)
    receipts_server.shell(status.format(name='a.jpg', status='ready'))
    expect(grid.locator('button')).to_have_count(2, timeout=15_000)
    grid.get_by_role('button', name='Open c.jpg').click()
    _expect_photo(visitor, 'c.jpg', '1 of 2')


def test_a_held_arrow_key_loads_and_names_only_where_it_stops(
    page: Page, receipts_server: ReceiptsServer, albums_on, visitor: Page, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path)
    visitor.add_init_script(
        'window.changes = 0; const set = history.replaceState.bind(history);'
        'history.replaceState = (...a) => { window.changes += 1; set(...a); };'
    )
    visitor.goto(link)
    visitor.get_by_role('button', name='Open c.jpg').click()
    _expect_photo(visitor, 'c.jpg', '1 of 3')
    visitor.evaluate(
        'for (let i = 0; i < 31; i++) window.dispatchEvent('
        "new KeyboardEvent('keydown', {key: 'ArrowRight', repeat: true}))"
    )
    _expect_photo(visitor, 'a.jpg', '2 of 3')
    visitor.wait_for_timeout(500)
    assert visitor.evaluate('window.changes') == 1
    visitor.reload()
    _expect_photo(visitor, 'a.jpg', '2 of 3')


def test_copies_that_fail(
    page: Page, receipts_server: ReceiptsServer, albums_on, visitor: Page, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path)
    # Every wait of the page's own passes at once.
    visitor.add_init_script(
        'const later = window.setTimeout;'
        'window.setTimeout = (f, ms, ...a) => later(f, ms === 15000 || ms === 3000 ? 50 : ms, ...a);'
    )
    visitor.route('**/album/*/thumb/**', lambda route: route.abort())
    visitor.goto(link)
    grid = visitor.locator('#album-grid')
    expect(grid.locator('img')).to_have_count(0)
    expect(grid).to_contain_text('a.jpg')
    # Opening a photo, or the connection coming back, brings its thumbnail back.
    visitor.unroute('**/album/*/thumb/**')
    visitor.evaluate("window.dispatchEvent(new Event('online'))")
    expect(grid.locator('img')).to_have_count(3)

    visitor.get_by_role('button', name='Open c.jpg').click()
    _expect_photo(visitor, 'c.jpg', '1 of 3')
    photo = _viewer(visitor).locator('[data-viewer-photo]')
    photo.dispatch_event('error')  # What a copy that is gone by now does.
    expect(photo).to_have_attribute('src', re.compile(r'/thumb/$'))
    visitor.route('**/album/*/low/**', lambda route: route.abort())
    visitor.keyboard.press('ArrowRight')
    visitor.keyboard.press('ArrowLeft')
    message = "The full-size view of this photo couldn't be loaded."
    expect(_viewer(visitor).get_by_text(message)).to_be_visible()


def test_a_wrong_password_after_the_right_one_in_another_tab(
    page: Page, receipts_server: ReceiptsServer, albums_on, visitor: Page, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path, password='sesame')
    second = visitor.context.new_page()
    for tab in (visitor, second):
        tab.goto(link)
    visitor.fill('[name="password"]', 'sesame')
    visitor.get_by_role('button', name='Open album').click()
    expect(visitor.locator('#album-grid button')).to_have_count(3)
    second.fill('[name="password"]', 'wrong')
    second.get_by_role('button', name='Open album').click()
    expect(second).to_have_url(link)
    second.get_by_role('button', name='Open c.jpg').click()
    _expect_photo(second, 'c.jpg', '1 of 3')


def test_coming_back_to_a_tab_left_for_long(
    page: Page, receipts_server: ReceiptsServer, albums_on, visitor: Page, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path)
    slug = link.rstrip('/').split('/')[-1]
    status = (
        'from apps.file_transfer.models import AlbumPhoto\n'
        f"AlbumPhoto.objects.filter(file__transfer__slug='{slug}', file__name='a.jpg')"
        ".update(status='{status}')\n"
    )
    hide = (
        "Object.defineProperty(document, 'hidden', {{value: {hidden}, configurable: true}});"
        "document.dispatchEvent(new Event('visibilitychange'))"
    )
    receipts_server.shell(status.format(status='pending'))
    visitor.clock.install()
    visitor.goto(link)
    visitor.clock.run_for(1000)
    expect(visitor.locator('#album-grid button')).to_have_count(2)
    visitor.evaluate(hide.format(hidden='true'))
    visitor.clock.fast_forward('40:00')
    receipts_server.shell(status.format(status='ready'))
    visitor.evaluate(hide.format(hidden='false'))
    visitor.clock.run_for(4000)
    expect(visitor.locator('#album-grid button')).to_have_count(3)


def test_touch(page: Page, receipts_server: ReceiptsServer, albums_on, browser: Browser, tmp_path):
    link = _send_album(page, receipts_server, tmp_path)
    context = browser.new_context(
        viewport={'width': 390, 'height': 780}, has_touch=True, is_mobile=True
    )
    phone = context.new_page()
    phone.goto(link)
    assert phone.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    phone.get_by_role('button', name='Open c.jpg').tap()
    _expect_photo(phone, 'c.jpg', '1 of 3')
    photo = _viewer(phone).locator('[data-viewer-photo]')
    session = context.new_cdp_session(phone)

    def touch(*steps: list[tuple[int, int]]) -> None:
        """Fingers down at the first step, moved through the others, then lifted."""
        for number, fingers in enumerate(steps):
            session.send(
                'Input.dispatchTouchEvent',
                {
                    'type': 'touchMove' if number else 'touchStart',
                    'touchPoints': [{'x': x, 'y': y, 'id': i} for i, (x, y) in enumerate(fingers)],
                },
            )
        session.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})

    touch([(300, 420)], [(200, 420)], [(100, 420)])
    _expect_photo(phone, 'a.jpg', '2 of 3')
    touch([(100, 420)], [(200, 420)], [(300, 420)])
    _expect_photo(phone, 'c.jpg', '1 of 3')

    # Two fingers zoom, and lifting them changes nothing else.
    touch([(170, 420), (220, 420)], [(145, 420), (245, 420)], [(120, 420), (270, 420)])
    expect(photo).to_have_attribute('style', re.compile(r'scale\(3\)'))
    _expect_photo(phone, 'c.jpg', '1 of 3')
    # A zoomed photo moves only as far as its edges: a landscape one that still fits in height,
    # not up or down at all.
    touch([(200, 300)], [(200, 500)], [(200, 700)])
    phone.wait_for_timeout(350)
    box, stage = photo.bounding_box(), _viewer(phone).locator('.photo-stage').bounding_box()
    assert box and stage
    drawn = 390 * 480 / 640 * 3
    moved = abs((box['y'] + box['height'] / 2) - (stage['y'] + stage['height'] / 2))
    assert moved <= max(0, (drawn - stage['height']) / 2) + 1
    context.close()
