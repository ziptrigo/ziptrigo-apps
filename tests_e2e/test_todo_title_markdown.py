"""To-do: Markdown task titles in a real browser (issue #402), for what HTML assertions can't see.

A long title with a code span is still cut to one line in its row on a phone; a link in the task
page's heading opens while the pencil next to it still edits the source. Run on the shared e2e
server (`receipts_server`); tasks are made straight in the database (numbers from 94001, so no
credits are spent) and removed after.
"""

from playwright.sync_api import Page, expect

from tests_e2e.conftest import ReceiptsServer

LONG = 'Tm Set up `ntfy` on the **server** ' + 'and then tell everyone about it ' * 6
LINKED = 'Tm Read [the docs](https://example.com/docs)'
SETUP = (
    'import os\n'
    'from apps.accounts.models import User\n'
    'from apps.todo.models import Task\n'
    "user = User.objects.get(email=os.environ['E2E_EMAIL'])\n"
    "Task.objects.filter(user=user, title__startswith='Tm ').delete()\n"
    f'for number, title in ((94001, {LONG.strip()!r}), (94002, {LINKED!r})):\n'
    '    Task.objects.create(user=user, number=number, title=title)\n'
)
CLEANUP = (
    'import os\n'
    'from apps.todo.models import Task\n'
    "Task.objects.filter(user__email=os.environ['E2E_EMAIL'], title__startswith='Tm ').delete()\n"
)


def test_a_long_formatted_title_is_cut_to_one_line_in_its_row(
    page: Page, receipts_server: ReceiptsServer
):
    receipts_server.shell(SETUP)
    try:
        page.set_viewport_size({'width': 390, 'height': 844})
        receipts_server.login(page)
        page.goto(f'{receipts_server.url}/todo/all/')
        long = page.locator('#task-94001 a.task-title')
        expect(long.locator('code')).to_have_text('ntfy')
        expect(long.locator('strong')).to_have_text('server')

        shape = """el => ({
            cut: el.scrollWidth > el.clientWidth,
            ellipsis: getComputedStyle(el).textOverflow,
            height: el.getBoundingClientRect().height,
        })"""
        measured = long.evaluate(shape)
        assert measured['cut']
        assert measured['ellipsis'] == 'ellipsis'
        one_line = page.locator('#task-94002 a.task-title').evaluate(shape)['height']
        assert measured['height'] < one_line * 1.5
        # the number after the title is not pushed off the screen, and nothing scrolls sideways
        number = page.locator('#task-94001').get_by_text('#94001')
        number.scroll_into_view_if_needed()  # the row is below the fold on a phone
        expect(number).to_be_in_viewport(ratio=1)
        assert page.evaluate(
            'document.documentElement.scrollWidth <= document.documentElement.clientWidth'
        )
    finally:
        receipts_server.shell(CLEANUP)


def test_the_headings_link_opens_and_the_pencil_still_edits(
    page: Page, receipts_server: ReceiptsServer
):
    receipts_server.shell(SETUP)
    try:
        # No request leaves the machine.
        page.context.route(
            'https://example.com/**',
            lambda route: route.fulfill(content_type='text/html', body='<p>The docs</p>'),
        )
        receipts_server.login(page)
        task_url = f'{receipts_server.url}/todo/94002/'
        page.goto(task_url)
        heading = page.get_by_role('heading', level=1)

        with page.expect_popup() as popup:
            heading.get_by_role('link', name='the docs').click()
        expect(popup.value).to_have_url('https://example.com/docs')
        popup.value.close()
        expect(page).to_have_url(task_url)
        box = page.locator('#task-title')
        expect(box).to_be_hidden()  # the click on the link did not open the editor

        page.get_by_role('button', name='Edit the title').click()
        expect(box).to_be_focused()
        expect(box).to_have_value(LINKED)
        box.fill('Tm Read **all** of [the docs](https://example.com/docs)')
        box.press('Enter')
        expect(heading.locator('strong')).to_have_text('all')
        expect(heading.get_by_role('link', name='the docs')).to_be_visible()
        expect(page).to_have_title('Tm Read all of the docs - To-do - ZipTrigo')
    finally:
        receipts_server.shell(CLEANUP)
