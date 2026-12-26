"""File transfer's upload queue (issue #491): a few files upload at once, a rate limit is waited
out, a file that still fails is retried without being added twice, and Send asks before leaving any
unfinished file behind. Runs on the server of `receipts_server`.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Page, Route, expect

from tests_e2e.conftest import ReceiptsServer


def _files(folder: Path, count: int) -> list[str]:
    paths = []
    for number in range(count):
        path = folder / f'file{number}.txt'
        path.write_text(f'file number {number}')
        paths.append(str(path))
    return paths


def _rows_on_server(server: ReceiptsServer, page: Page) -> str:
    draft = page.url.split('resume=')[1]
    return server.shell(
        'from apps.file_transfer.models import TransferFile\n'
        f"rows = TransferFile.objects.filter(transfer_id='{draft}')\n"
        'print(sorted((f.name, f.uploaded) for f in rows))\n'
    )


def _too_many(route: Route) -> None:
    route.fulfill(status=429, headers={'Retry-After': '1'}, json={'error': 'Too many requests.'})


#: Whether the page may be left without the browser asking first.
_MAY_LEAVE = "window.dispatchEvent(new Event('beforeunload', {cancelable: true}))"


def test_three_files_upload_at_once_and_a_waiting_one_can_be_removed(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/transfer/send/')
    page.set_input_files('#file-input', _files(tmp_path, 1))
    rows = page.locator('#file-list li')
    expect(rows.locator('.fa-check')).to_have_count(1)

    puts = []
    page.route('**/__e2e__/ft-s3/**', puts.append)
    (tmp_path / 'more').mkdir()
    page.set_input_files('#file-input', _files(tmp_path / 'more', 6))
    expect(rows.filter(has_text='Waiting')).to_have_count(3)
    page.wait_for_timeout(300)
    assert len(puts) == 3
    assert page.evaluate(_MAY_LEAVE) is False
    page.get_by_role('button', name='Remove file5.txt').click()
    expect(rows).to_have_count(6)

    # Send asks while files are waiting or uploading.
    asked = []
    page.on('dialog', lambda dialog: (asked.append(dialog.message), dialog.dismiss()))
    page.locator('#send-submit-btn').click()
    page.wait_for_timeout(300)
    assert asked and "haven't finished uploading" in asked[0]
    assert '/sent/' not in page.url

    # Unrouting lets the held requests through.
    page.unroute('**/__e2e__/ft-s3/**')
    expect(rows.locator('.fa-check')).to_have_count(6)
    assert page.evaluate(_MAY_LEAVE) is True


@pytest.mark.parametrize('step', ['files/', 'parts/'])
def test_a_rate_limit_is_waited_out_and_a_failure_retried_without_a_duplicate(
    page: Page, receipts_server: ReceiptsServer, tmp_path, step
):
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/transfer/send/')
    page.set_input_files('#file-input', _files(tmp_path, 1))
    rows = page.locator('#file-list li')
    expect(rows.locator('.fa-check')).to_have_count(1)

    refused = []

    def refuse(route: Route) -> None:
        refused.append(route)
        _too_many(route)

    pattern = f'**/transfer/send/**/{step}'
    page.route(pattern, refuse)
    (tmp_path / 'second.txt').write_text('second')
    page.set_input_files('#file-input', str(tmp_path / 'second.txt'))
    row = rows.filter(has_text='second.txt')
    expect(row).to_contain_text('Waiting')
    expect(row.get_by_role('alert')).to_contain_text('Too many uploads at once', timeout=10_000)
    assert len(refused) == 4  # The first try and three more.

    page.unroute(pattern)
    row.get_by_role('button', name='Retry').click()
    expect(row.locator('.fa-check')).to_be_visible()
    expect(rows).to_have_count(2)
    assert "[('file0.txt', True), ('second.txt', True)]" in _rows_on_server(receipts_server, page)


def test_a_file_whose_last_answer_was_lost_is_marked_done(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/transfer/send/')

    def lose_the_answer(route: Route) -> None:
        assert route.fetch().ok
        route.abort()

    page.route('**/complete/', lose_the_answer)
    path = _files(tmp_path, 1)
    page.set_input_files('#file-input', path)
    row = page.locator('#file-list li')
    expect(row).to_contain_text('Paused')

    page.set_input_files('#file-input', path)
    expect(row.locator('.fa-check')).to_be_visible()
    expect(row.get_by_role('alert')).to_have_count(0)
    expect(page.locator('#send-submit-btn')).to_be_enabled()


def test_an_ended_session_is_not_called_a_network_error(
    page: Page, receipts_server: ReceiptsServer, tmp_path
):
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/transfer/send/')
    page.context.clear_cookies(name='sessionid')
    page.set_input_files('#file-input', _files(tmp_path, 1))
    row = page.locator('#file-list li')
    expect(row.get_by_role('alert')).to_contain_text('your session has ended')
    expect(row.get_by_role('button', name='Retry')).to_be_visible()


@pytest.fixture
def anonymous_on(receipts_server: ReceiptsServer) -> Iterator[None]:
    switch = (
        'from apps.file_transfer.models import FileTransferSettings\n'
        'row = FileTransferSettings.load()\n'
        'row.anonymous_enabled = {on}\n'
        'row.save()\n'
    )
    receipts_server.shell(switch.format(on=True))
    yield
    receipts_server.shell(switch.format(on=False))


def test_the_anonymous_send_asks_about_files_still_uploading(
    page: Page, receipts_server: ReceiptsServer, anonymous_on, tmp_path
):
    page.goto(f'{receipts_server.url}/transfer/send/anon/')
    page.set_input_files('#file-input', _files(tmp_path, 1))
    expect(page.locator('#file-list li .fa-check')).to_have_count(1)
    held = []
    page.route('**/__e2e__/ft-s3/**', held.append)
    (tmp_path / 'slow.txt').write_text('slow')
    page.set_input_files('#file-input', str(tmp_path / 'slow.txt'))
    expect(page.locator('#file-list li')).to_have_count(2)

    asked = []
    page.on('dialog', lambda dialog: (asked.append(dialog.message), dialog.dismiss()))
    page.fill('input[name="sender_email"]', 'someone@example.com')
    page.fill('[name="recipients"]', 'friend@example.com')
    page.locator('#send-submit-btn').click()
    page.wait_for_timeout(300)
    assert asked and "haven't finished uploading" in asked[0]
