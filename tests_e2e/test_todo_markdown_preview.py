"""To-do: the Write / Preview switch of the description and comment boxes (issue #436), in a real
browser: choosing Preview posts only the text, the pane shows what the server renders (a task
reference linked, checklist boxes inert), Cancel puts the box back to Write with the saved text,
Ctrl+Enter sends a comment from the preview too, and a comment's edit form has the same switch.

Run on the shared e2e server (`receipts_server`); the tasks are made straight in the database
(numbers from 95001, so no credits are spent) and removed after.
"""

from urllib.parse import parse_qs

from playwright.sync_api import Page, expect

from tests_e2e.conftest import ReceiptsServer

SETUP = (
    'import os\n'
    'from apps.accounts.models import User\n'
    'from apps.todo.models import Task\n'
    "user = User.objects.get(email=os.environ['E2E_EMAIL'])\n"
    "Task.objects.filter(user=user, title__startswith='Tp ').delete()\n"
    "Task.objects.create(user=user, number=95001, title='Tp Main task', description='Saved *text*')\n"
    "Task.objects.create(user=user, number=95002, title='Tp Referenced task')\n"
)
CLEANUP = (
    'import os\n'
    'from apps.todo.models import Task\n'
    "Task.objects.filter(user__email=os.environ['E2E_EMAIL'], title__startswith='Tp ').delete()\n"
)

TEXT = '# Plan\n\nSome **bold** words, see #95002.\n\n- [ ] one box'


def _open(page: Page, server: ReceiptsServer) -> None:
    server.login(page)
    page.goto(f'{server.url}/todo/95001/')
    expect(page.locator('h1')).to_contain_text('Tp Main task')
    # The switches are wired once Alpine has started.
    expect(page.locator('#task-description [x-data="markdownField"]')).to_have_count(1)


def test_the_description_previews_what_will_be_saved(page: Page, receipts_server: ReceiptsServer):
    receipts_server.shell(SETUP)
    try:
        _open(page, receipts_server)
        section = page.locator('#task-description')
        section.get_by_role('button', name='Edit').click()
        form = section.locator('form')
        area = form.locator('textarea[name="description"]')
        # The plain textarea is the field; the switch sits above it, on Write.
        expect(area).to_be_focused()
        write = form.get_by_role('button', name='Write')
        preview = form.get_by_role('button', name='Preview')
        expect(write).to_have_attribute('aria-pressed', 'true')
        expect(preview).to_have_attribute('aria-pressed', 'false')
        area.fill(TEXT)

        with page.expect_request('**/todo/preview/description/') as sent:
            preview.click()

        # Only the text and the CSRF token go; not the part, the context or the description itself.
        fields = parse_qs(sent.value.post_data or '')
        assert sorted(fields) == ['csrfmiddlewaretoken', 'text']
        assert fields['text'] == [TEXT]
        expect(preview).to_have_attribute('aria-pressed', 'true')
        pane = form.locator('[data-markdown-pane]')
        expect(pane).to_be_visible()
        expect(area).to_be_hidden()
        expect(pane.locator('h1')).to_have_text('Plan')
        expect(pane.locator('strong')).to_have_text('bold')
        # The reference links the user's own task, and the checklist box is not clickable.
        expect(pane.locator('a.task-ref')).to_have_attribute('href', '/todo/95002/')
        expect(pane.locator('input[type="checkbox"]')).to_be_disabled()

        # Back to Write: the text is as it was typed, in the focused textarea.
        write.click()
        expect(pane).to_be_hidden()
        expect(area).to_have_value(TEXT)
        expect(area).to_be_focused()

        # Cancel while Preview shows: the saved text is back, on Write.
        preview.click()
        expect(pane.locator('strong')).to_have_text('bold')
        form.get_by_role('button', name='Cancel').click()
        expect(form).to_be_hidden()
        section.get_by_role('button', name='Edit').click()
        expect(area).to_have_value('Saved *text*')
        expect(write).to_have_attribute('aria-pressed', 'true')
        expect(pane).to_be_hidden()

        # Escape does the same, and Save from Write stores what was typed.
        area.fill(TEXT)
        preview.click()
        expect(pane.locator('strong')).to_have_text('bold')
        page.keyboard.press('Escape')
        expect(form).to_be_hidden()
        section.get_by_role('button', name='Edit').click()
        expect(area).to_have_value('Saved *text*')
        area.fill('Saved **again**')
        form.get_by_role('button', name='Save').click()
        expect(page.locator('#task-description strong')).to_have_text('again')
    finally:
        receipts_server.shell(CLEANUP)


def test_a_refused_save_goes_back_to_write_to_show_the_error(
    page: Page, receipts_server: ReceiptsServer
):
    receipts_server.shell(SETUP)
    try:
        _open(page, receipts_server)
        page.locator('#task-description').get_by_role('button', name='Edit').click()
        form = page.locator('#task-description form')
        area = form.locator('textarea[name="description"]')
        # The browser's own `maxlength` would stop typing, so the oversize text is set by script.
        area.evaluate("el => { el.removeAttribute('maxlength'); el.value = 'x'.repeat(20001); }")
        form.get_by_role('button', name='Preview').click()
        expect(form.locator('[data-markdown-pane]')).to_contain_text('Description is too long')

        form.get_by_role('button', name='Save').click()

        expect(form.get_by_role('button', name='Write')).to_have_attribute('aria-pressed', 'true')
        expect(area).to_be_visible()
        expect(area).to_have_attribute('aria-invalid', 'true')
    finally:
        receipts_server.shell(CLEANUP)


def test_comments_preview_and_send_from_the_preview(page: Page, receipts_server: ReceiptsServer):
    receipts_server.shell(SETUP)
    try:
        _open(page, receipts_server)
        form = page.locator('#task-comments form[action*="/comments/"]').last
        area = form.locator('textarea[name="body"]')
        area.fill('A **comment** about #95002')

        with page.expect_request('**/todo/preview/comment/'):
            form.get_by_role('button', name='Preview').click()

        pane = form.locator('[data-markdown-pane]')
        expect(pane.locator('strong')).to_have_text('comment')
        expect(pane.locator('a.task-ref')).to_have_attribute('href', '/todo/95002/')

        # Ctrl+Enter sends the comment from the preview too.
        pane.focus()
        page.keyboard.press('Control+Enter')

        comment = page.locator('#task-comments ul > li').first
        expect(comment.locator('strong')).to_have_text('comment')
        expect(comment.locator('a.task-ref')).to_have_attribute('href', '/todo/95002/')
        # The re-rendered add box is empty and on Write.
        add = page.locator('#task-comments form[action*="/comments/"]').last
        expect(add.locator('textarea[name="body"]')).to_have_value('')
        expect(add.get_by_role('button', name='Write')).to_have_attribute('aria-pressed', 'true')

        # The edit form of the comment has the same switch, and Cancel puts the text back.
        comment.get_by_role('button', name='Comment actions').click()
        comment.get_by_role('button', name='Edit').click()
        edit = comment.locator('form')
        edit_area = edit.locator('textarea[name="body"]')
        expect(edit_area).to_be_focused()
        edit_area.fill('Edited *text*')
        edit.get_by_role('button', name='Preview').click()
        expect(edit.locator('[data-markdown-pane] em')).to_have_text('text')
        edit.get_by_role('button', name='Cancel').click()
        comment.get_by_role('button', name='Comment actions').click()
        comment.get_by_role('button', name='Edit').click()
        expect(edit_area).to_have_value('A **comment** about #95002')
        expect(edit.get_by_role('button', name='Write')).to_have_attribute('aria-pressed', 'true')
    finally:
        receipts_server.shell(CLEANUP)
