"""Task titles are Markdown on the pages (issue #402): formatted where a title is shown, plain
text where only text can go (the tab title, `aria-label`s, dialogs, notifications, push and
emails), and untouched where it is edited, stored or sent through the API."""

import json
from datetime import date, time
from html.parser import HTMLParser

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from apps.core.models import Notification

from ..models import Reminder, ReminderDelivery, TaskReference, TodoSettings
from ..services import add_blocker, complete_task, create_task, reminders, uncomplete_task
from .api_support import auth, get  # noqa: F401 -- `auth` is a fixture
from .factories import make_task, utc
from .test_push_reminders import configured, phone, webpush  # noqa: F401 -- fixtures

pytestmark = pytest.mark.django_db

HTMX = {'HTTP_HX_REQUEST': 'true'}
TITLE = 'Set up `ntfy` on the **server**'
HTML = 'Set up <code>ntfy</code> on the <strong>server</strong>'
PLAIN = 'Set up ntfy on the server'


class Anchors(HTMLParser):
    """Collects each `<a>`'s inner HTML by its `href`, and notes an `<a>` opened inside another."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.open: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.nested = False

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.nested = self.nested or bool(self.open)
            self.links.append((dict(attrs).get('href') or '', ''))
            self.open.append('a')
        elif self.open:
            self._add(self.get_starttag_text() or '')

    def handle_endtag(self, tag):
        if tag == 'a':
            self.open.pop()
        elif self.open:
            self._add(f'</{tag}>')

    def handle_data(self, data):
        if self.open:
            self._add(data)

    def handle_entityref(self, name):
        self.handle_data(f'&{name};')

    def handle_charref(self, name):
        self.handle_data(f'&#{name};')

    def _add(self, text):
        href, inner = self.links[-1]
        self.links[-1] = (href, inner + text)


def page(client, url_name: str, *args, query: str = '') -> str:
    response = client.get(reverse(url_name, args=args) + query)
    assert response.status_code == 200
    return response.content.decode()


def anchors(html: str) -> Anchors:
    parser = Anchors()
    parser.feed(html)
    assert not parser.nested, 'a link inside a link'
    return parser


def task_links(html: str, task) -> list[str]:
    """What is inside each link to the task's page."""
    url = reverse('todo:task', args=[task.number])
    return [inner.strip() for href, inner in anchors(html).links if href.split('#')[0] == url]


class TestLists:
    def test_a_row_formats_the_title_and_names_its_buttons_in_plain_text(self, web, funded_user):
        task = make_task(funded_user, title=TITLE)

        html = page(web, 'todo:all')

        assert HTML in task_links(html, task)
        for name in (
            f'aria-label="Complete {PLAIN}"',
            f'aria-label="Postpone {PLAIN}"',
            f'aria-label="State of {PLAIN}: To do. Change it"',
            f'aria-label="Move {PLAIN} to a project"',
            f'aria-label="Move {PLAIN} to the trash"',
            f'data-title="{PLAIN}"',
        ):
            assert name in html
        assert '`ntfy`' not in html

    def test_closed_and_trashed_rows(self, web, funded_user):
        closed = make_task(funded_user, title=TITLE, completed_at=timezone.now())
        trashed = make_task(funded_user, title='_Old_ plan', deleted_at=timezone.now())

        assert HTML in task_links(page(web, 'todo:closed'), closed)
        trash = page(web, 'todo:trash')
        assert '<em>Old</em> plan' in task_links(trash, trashed)
        assert 'aria-label="Delete Old plan forever"' in trash
        assert 'delete Old plan forever?' in trash

    def test_search_results(self, web, funded_user):
        task = make_task(funded_user, title=TITLE)

        html = page(web, 'todo:search', query='?q=ntfy')

        assert HTML in task_links(html, task)
        # The snippet is still made from the normalised text.
        assert '<mark>ntfy</mark>' in html

    @pytest.mark.parametrize(
        'title',
        ['Read [the docs](https://example.com/docs)', 'Read https://example.com/docs'],
    )
    def test_a_link_in_a_title_is_not_a_link_inside_the_rows_link(self, web, funded_user, title):
        task = make_task(funded_user, title=title)

        html = page(web, 'todo:all')

        shown = 'Read the docs' if '[' in title else 'Read https://example.com/docs'
        assert shown in task_links(html, task)
        assert 'href="https://example.com/docs"' not in html

    @pytest.mark.parametrize(
        'title', ['1. Buy milk', '# ideas', '- call Bob', '> quoted', '---', '[ ] pack']
    )
    def test_block_syntax_shows_as_typed(self, web, funded_user, title):
        task = make_task(funded_user, title=title)

        assert escape(title) in task_links(page(web, 'todo:all'), task)
        assert f'>{escape(title)}</h1>' in page(web, 'todo:task', task.number)

    def test_hostile_titles(self, web, funded_user):
        script = make_task(funded_user, title='<script>alert("x")</script> `<img src=x>`')
        link = make_task(funded_user, title='[click](javascript:alert(1)) **<b onclick=x>**')
        quote = make_task(funded_user, title='"><svg onload=alert(1)> *x*')

        pages = [page(web, 'todo:all')] + [
            page(web, 'todo:task', task.number) for task in (script, link, quote)
        ]

        for html in pages:
            assert '<script>alert' not in html
            assert '<img src=x>' not in html
            assert '<svg onload' not in html
            assert '<b onclick' not in html
            assert 'href="javascript:' not in html
        assert '<code>&lt;img src=x&gt;</code>' in pages[0]
        assert 'click <strong>&lt;b onclick=x&gt;</strong>' in pages[0]

    def test_titles_add_no_queries(self, web, funded_user):
        make_task(funded_user, title='plain')
        web.get(reverse('todo:all'))
        with CaptureQueriesContext(connection) as plain:
            web.get(reverse('todo:all'))
        make_task(funded_user, title='#1000 `code` [x](/todo/1000/) https://example.com')
        make_task(funded_user, title='**two** #1001')

        with CaptureQueriesContext(connection) as formatted:
            web.get(reverse('todo:all'))

        assert len(formatted) == len(plain)


class TestTaskPage:
    def test_heading_tab_title_and_the_edit_box(self, web, funded_user):
        task = make_task(funded_user, title=TITLE)

        html = page(web, 'todo:task', task.number)

        assert f'>{HTML}</h1>' in html
        assert f'<title>{PLAIN} - To-do - ZipTrigo</title>' in html
        assert f'data-document-title="{PLAIN} - To-do - ZipTrigo"' in html
        # Editing shows what was typed.
        assert f'value="{TITLE}"' in html

    @pytest.mark.parametrize('trashed', [False, True])
    def test_a_link_in_the_heading_can_be_followed(self, web, funded_user, trashed):
        task = make_task(
            funded_user,
            title='Read [the docs](https://example.com/docs)',
            deleted_at=timezone.now() if trashed else None,
        )

        html = page(web, 'todo:task', task.number)

        assert (
            '>Read <a href="https://example.com/docs" target="_blank" '
            'rel="noopener noreferrer nofollow ugc">the docs</a></h1>'
        ) in html
        assert 'Read the docs - To-do - ZipTrigo' in html

    def test_a_task_number_in_a_title_stays_text(self, web, funded_user):
        other = make_task(funded_user, title='Other')
        task = make_task(funded_user, title=f'After #{other.number}')

        assert f'>After #{other.number}</h1>' in page(web, 'todo:task', task.number)

    def test_renaming_answers_the_formatted_title(self, web, funded_user):
        task = make_task(funded_user, title='before')

        response = web.post(
            reverse('todo:edit', args=[task.number]),
            {'part': 'title', 'title': TITLE, 'ctx': 'page'},
            **HTMX,
        )

        assert response.status_code == 200
        assert f'>{HTML}</h1>' in response.content.decode()
        task.refresh_from_db()
        assert task.title == TITLE

    def test_parent_subtasks_blockers_and_mentions(self, web, funded_user):
        parent = make_task(funded_user, title='The `parent`')
        child = make_task(funded_user, title='The `child`', parent=parent)
        blocker = make_task(funded_user, title='A **blocker**')
        mention = make_task(funded_user, title='A *mention*')
        add_blocker(child, blocker)
        TaskReference.objects.create(from_task=mention, to_task=child)

        child_page = page(web, 'todo:task', child.number)
        parent_page = page(web, 'todo:task', parent.number)
        blocker_page = page(web, 'todo:task', blocker.number)

        assert 'The <code>parent</code>' in task_links(child_page, parent)
        assert f'#{blocker.number} A <strong>blocker</strong>' in task_links(child_page, blocker)
        assert f'aria-label="Remove blocker #{blocker.number} A blocker"' in child_page
        assert f'#{mention.number} A <em>mention</em>' in task_links(child_page, mention)
        assert 'The <code>child</code>' in task_links(parent_page, child)
        assert f'#{child.number} The <code>child</code>' in task_links(blocker_page, child)
        # The Blocked chip's tooltip is text.
        assert f'title="Blocked by #{blocker.number} A blocker"' in child_page
        # A row outside the parent's page names the parent.
        assert 'The <code>parent</code>' in task_links(page(web, 'todo:all'), parent)


class TestWhereOnlyTextGoes:
    def test_the_close_dialogs_blockers(self, web, funded_user):
        parent = make_task(funded_user, title='Parent')
        child = make_task(funded_user, title='The `child`', parent=parent)
        blocker = make_task(funded_user, title='A **blocker**')
        add_blocker(parent, blocker)
        add_blocker(child, blocker)

        response = web.get(reverse('todo:open-blockers', args=[parent.number]))

        named = {'number': blocker.number, 'title': 'A blocker'}
        assert json.loads(response.content) == {
            'blockers': [named],
            'subtasks': [{'number': child.number, 'title': 'The child', 'blockers': [named]}],
        }

    def test_the_refusal_to_close_a_blocked_task(self, web, funded_user):
        task = make_task(funded_user, title='Task')
        blocker = make_task(funded_user, title='A **blocker**')
        add_blocker(task, blocker)

        response = web.post(reverse('todo:complete', args=[task.number]), {'ctx': 'page'}, **HTMX)

        assert response.status_code == 422
        assert f'still blocked by #{blocker.number} A blocker.' in response.content.decode()

    def test_the_blocker_suggestions(self, web, funded_user):
        task = make_task(funded_user, title='Task')
        other = make_task(funded_user, title='A **blocker** <b>')

        html = web.get(reverse('todo:blocker-suggest', args=[task.number]), **HTMX).content.decode()

        assert (
            f'<option value="#{other.number}" label="A blocker &lt;b&gt;">'
            'A blocker &lt;b&gt;</option>'
        ) in html

    def test_the_api_gives_the_title_as_typed(self, client, funded_user, auth):  # noqa: F811
        task = make_task(funded_user, title=TITLE)

        assert get(client, f'/tasks/{task.number}', auth).json()['title'] == TITLE


class TestReminderHistory:
    def test_titles_are_formatted_with_and_without_their_task(self, web, funded_user):
        task = make_task(funded_user, title=TITLE)
        for linked, title in ((task, TITLE), (None, 'A [gone](https://example.com) `task`')):
            ReminderDelivery.objects.create(
                task=linked,
                user=funded_user,
                task_number=task.number,
                task_title=title,
                channel='in_app',
                sent_at=timezone.now(),
                fire_at=timezone.now(),
            )

        html = page(web, 'todo:reminder-history')

        assert HTML in task_links(html, task)
        assert 'A gone <code>task</code></span>' in html
        assert 'href="https://example.com"' not in html


class TestMessages:
    """Notifications, push and emails are plain text, so the title goes in without its marks."""

    FIRES = utc(2026, 10, 28, 14, 26)  # the default 5-minute reminder of a task due at 14:30

    @pytest.fixture
    def mails(self, monkeypatch) -> list[dict]:
        sent: list[dict] = []
        monkeypatch.setattr(reminders, 'send_email', lambda **kwargs: sent.append(kwargs) or (1, 0))
        return sent

    def remind(self, user, title, capture, channel='both'):
        task = create_task(user, title=title, due_date=date(2026, 10, 28), due_time=time(14, 30))
        Reminder.objects.filter(task=task).update(channel=channel)
        with capture(execute=True):
            reminders.deliver_due(self.FIRES)
        return task

    def test_the_reminder_notice_push_and_email(
        self, funded_user, wednesday, configured, phone, webpush, mails,  # noqa: F811
        django_capture_on_commit_callbacks,
    ):  # fmt: skip
        task = self.remind(funded_user, TITLE, django_capture_on_commit_callbacks)

        assert Notification.objects.get().title == PLAIN
        assert json.loads(webpush.call_args.kwargs['data'])['title'] == PLAIN
        [mail] = mails
        assert mail['subject'] == f'Reminder: {PLAIN}'
        assert f'Reminder: {PLAIN}\n' in mail['text_body']
        assert f'You set this reminder on "{PLAIN}".' in mail['text_body']
        assert mail['html_body'].count(PLAIN) == 2
        assert '`' not in mail['text_body'] + mail['html_body']
        # what is stored is as typed: the task and the history's copy of its title
        task.refresh_from_db()
        assert task.title == TITLE
        assert {row.task_title for row in ReminderDelivery.objects.all()} == {TITLE}

    def test_the_email_still_escapes_what_is_left(
        self, funded_user, wednesday, mails, django_capture_on_commit_callbacks
    ):
        self.remind(
            funded_user,
            '**Call** `<b>the</b>` bank & co',
            django_capture_on_commit_callbacks,
            channel='email',
        )

        [mail] = mails
        assert mail['subject'] == 'Reminder: Call <b>the</b> bank & co'
        assert 'Reminder: Call <b>the</b> bank & co\n' in mail['text_body']
        assert 'Call &lt;b&gt;the&lt;/b&gt; bank &amp; co' in mail['html_body']
        assert '<b>' not in mail['html_body']

    def test_a_title_is_cut_after_its_marks_are_gone(
        self, funded_user, wednesday, mails, django_capture_on_commit_callbacks
    ):
        words = 'w' * 70
        # Short once the destination is gone: cutting first would leave half a link behind.
        self.remind(
            funded_user,
            f'[{words}](https://example.com/{"p" * 200})',
            django_capture_on_commit_callbacks,
        )

        assert Notification.objects.get().title == words
        assert mails[0]['subject'] == f'Reminder: {words}'

    def test_a_long_title_is_still_cut(
        self, funded_user, wednesday, mails, django_capture_on_commit_callbacks
    ):
        self.remind(funded_user, f'**{"x" * 200}**', django_capture_on_commit_callbacks)

        assert Notification.objects.get().title == 'x' * (reminders.NOTICE_TITLE_MAX - 1) + '…'
        assert mails[0]['subject'] == 'Reminder: ' + 'x' * (reminders.SUBJECT_TITLE_MAX - 1) + '…'

    def test_the_blocker_notices(self, funded_user):
        task = create_task(funded_user, title=TITLE)
        blocker = create_task(funded_user, title=f'[{"b" * 40}](https://example.com/{"p" * 80})')
        add_blocker(task, blocker)

        complete_task(blocker)

        assert Notification.objects.get().title == f'#{task.number} {PLAIN} is no longer blocked'

        uncomplete_task(blocker)

        reopened = Notification.objects.get(key__startswith='todo_blocker_reopened:')
        assert reopened.body == (
            f'#{blocker.number} {"b" * 40} is open again. #{task.number} {PLAIN} keeps its state.'
        )

    @pytest.mark.parametrize(
        ('open_tasks', 'expected'),
        [
            (0, f'Couldn\u2019t create the next \u201c{PLAIN}\u201d'),
            (2, f'The next \u201c{PLAIN}\u201d has no subtasks'),
        ],
    )
    def test_the_repeat_notices(self, funded_user, wednesday, open_tasks, expected):
        task = create_task(funded_user, title=TITLE, due_date=wednesday, rrule='FREQ=DAILY')
        create_task(funded_user, title='Sub', parent=task)
        config = TodoSettings.load()
        config.max_open_tasks_per_user = open_tasks
        config.save()

        complete_task(task)

        assert Notification.objects.get().title == expected
