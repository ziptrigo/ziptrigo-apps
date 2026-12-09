"""Unit tests for `admin/todo.py` (the To-do JWT API CLI, issue #187): argument parsing, the request
each command sends, the upload loop and the download's `.part` rename, with every network call
mocked. Like `test_receipts.py` and `test_shorturl.py`, this module never touches Django or a
database -- the CLI is a plain HTTP client over `/api/todo/`. The shared plumbing (`api_request`,
the token files) is tested in `test_cli_utils.py`.
"""

import base64
import hashlib
import json

import pytest
import requests
from typer.testing import CliRunner

from admin import todo

pytestmark = pytest.mark.unit

runner = CliRunner()

BASE = 'http://localhost:8000/api/todo'
HOME_ID = '11111111-1111-1111-1111-111111111111'
WORK_ID = '22222222-2222-2222-2222-222222222222'
REMINDER_ID = '33333333-3333-3333-3333-333333333333'
ATTACHMENT_ID = '44444444-4444-4444-4444-444444444444'
COMMENT_ID = '55555555-5555-5555-5555-555555555555'
FILTER_ID = '66666666-6666-6666-6666-666666666666'

HOME = {
    'id': HOME_ID,
    'name': 'Home',
    'color': '#336699',
    'description': 'Around the house',
    'position': 0,
    'task_count': 3,
}
WORK = {**HOME, 'id': WORK_ID, 'name': 'Work', 'color': '#993333', 'task_count': 0}

TASK: dict = {
    'id': '77777777-7777-7777-7777-777777777777',
    'number': 1234,
    'title': 'Pay rent',
    'description': 'Send **it** to #1250',
    'description_html': '<p>Send <strong>it</strong></p>',
    'priority': 1,
    'due_date': '2026-11-01',
    'due_time': '09:30:00',
    'due_at': '2026-11-01T09:30:00Z',
    'closed_at': None,
    'state': 'todo',
    'resolution': None,
    'has_open_blocker': False,
    'deleted_at': None,
    'position': 0,
    'source': 'api',
    'parent': None,
    'labels': [{'id': HOME_ID, 'name': 'Home', 'color': '#336699'}],
    'recurrence': {
        'rrule': 'FREQ=MONTHLY;BYMONTHDAY=1',
        'rrule_text': 'Every month on the 1st',
        'mode': 'fixed',
        'anchor_date': '2026-11-01',
        'ended_at': None,
    },
    'blocked_by': [],
    'blocks': [],
    'reminders': [
        {
            'id': REMINDER_ID,
            'minutes_before': 5,
            'channel': 'in_app',
            'fire_at': '2026-11-01T09:25:00Z',
            'sent_at': None,
        }
    ],
    'subtask_count': 2,
    'open_subtask_count': 1,
    'comment_count': 1,
    'attachment_count': 1,
    'charged_credits': 0,
    'unpaid': False,
    'created_at': '2026-10-10T09:00:00Z',
    'updated_at': '2026-10-10T09:00:00Z',
}
DETAIL = {
    **TASK,
    'attachments': [
        {
            'id': ATTACHMENT_ID,
            'task': 1234,
            'filename': 'contract.pdf',
            'size_bytes': 2048,
            'declared_type': 'application/pdf',
            'inline_type': 'application/pdf',
            'created_at': '2026-10-10T09:00:00Z',
        }
    ],
    'referenced_by': [
        {'number': 1300, 'title': 'Budget', 'comment': None},
        {'number': 1301, 'title': 'Taxes', 'comment': COMMENT_ID},
    ],
}
COMMENT = {
    'id': COMMENT_ID,
    'task': 1234,
    'body': 'asked the landlord',
    'body_html': '<p>asked the landlord</p>',
    'created_at': '2026-10-11T09:00:00Z',
    'edited_at': None,
    'deleted_at': None,
    'revision_count': 0,
}


def page(*tasks, count=None, limit=50, offset=0) -> dict:
    return {
        'count': len(tasks) if count is None else count,
        'limit': limit,
        'offset': offset,
        'results': list(tasks),
    }


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, headers=None, text=None, content=b''):
        self.status_code = status_code
        self._json = {} if json_data is None else json_data
        self.headers = headers or {}
        self.ok = 200 <= status_code < 400
        self.text = text if text is not None else json.dumps(self._json)
        self._content = content
        self.closed = False
        # Raised from `iter_content` after the first chunk: a connection dropped mid-download.
        self.fail_mid_stream: BaseException | None = None

    def close(self):
        self.closed = True

    def json(self):
        return self._json

    def iter_content(self, chunk_size=1):
        for start in range(0, len(self._content), chunk_size):
            yield self._content[start : start + chunk_size]
            if self.fail_mid_stream:
                raise self.fail_mid_stream


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr('time.sleep', lambda *args, **kwargs: None)


@pytest.fixture
def token_file(token_dir):
    path = token_dir / '.todo_token.local'
    path.write_text('tok')
    return path


@pytest.fixture
def logged_out(token_file):
    token_file.unlink()
    return token_file


class Api:
    """Records every request and answers from a table of `(method, path) -> response`. A path is
    relative to `/api` (`/todo/tasks`), or the whole URL for a call to somewhere else (storage)."""

    def __init__(self, monkeypatch):
        self.calls: list[dict] = []
        self.routes: dict[tuple[str, str], FakeResponse | list[FakeResponse]] = {}
        for method in ('get', 'post', 'patch', 'delete', 'put'):
            monkeypatch.setattr(f'requests.{method}', self._handler(method))

    def _handler(self, method):
        def handle(url, **kwargs):
            self.calls.append({'method': method, 'url': url, **kwargs})
            path = url.removeprefix('http://localhost:8000/api')
            try:
                response = self.routes[(method, path)]
            except KeyError:
                raise AssertionError(f'unexpected {method.upper()} {path}') from None
            if isinstance(response, list):
                return response.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        return handle

    def on(self, method, path, response):
        self.routes[(method, path)] = response
        return self

    def requests(self, method, path=None):
        return [
            c
            for c in self.calls
            if c['method'] == method and (path is None or c['url'].endswith(path))
        ]


@pytest.fixture
def api(monkeypatch, token_file):
    return Api(monkeypatch)


def flat(result) -> str:
    """The output with the logger's line wrapping undone."""
    return ' '.join(result.output.split())


def invoke(*args, input=None):
    return runner.invoke(todo.app, [*args], input=input)


# -- login --


def test_login_stores_the_token_for_the_environment(logged_out, api, token_dir, monkeypatch):
    api.on('post', '/auth/login', FakeResponse(200, {'access_token': 'tok123'}))
    monkeypatch.setenv('TODO_PASSWORD', 'pw')

    result = invoke('login', 'local', 'me@example.com')

    assert result.exit_code == 0
    assert (token_dir / '.todo_token.local').read_text() == 'tok123'
    assert api.calls[0]['json'] == {'email': 'me@example.com', 'password': 'pw'}


def test_login_reads_the_password_from_the_environment(logged_out, api, monkeypatch):
    api.on('post', '/auth/login', FakeResponse(200, {'access_token': 't'}))
    monkeypatch.setenv('TODO_PASSWORD', 'env-pw')

    assert invoke('login', 'local', 'me@example.com').exit_code == 0
    assert api.calls[0]['json']['password'] == 'env-pw'


def test_login_takes_no_password_argument(logged_out, api, monkeypatch):
    """No CLI takes a password on the command line (shell history): a third argument is refused."""
    monkeypatch.delenv('TODO_PASSWORD', raising=False)

    result = invoke('login', 'local', 'me@example.com', 'secret')

    assert result.exit_code == 2 and api.calls == []


def test_login_prompts_when_there_is_no_password(logged_out, api, monkeypatch):
    api.on('post', '/auth/login', FakeResponse(200, {'access_token': 't'}))
    monkeypatch.delenv('TODO_PASSWORD', raising=False)
    prompts: list[dict] = []
    monkeypatch.setattr('typer.prompt', lambda *a, **k: prompts.append(k) or 'typed-pw')

    assert invoke('login', 'local', 'me@example.com').exit_code == 0
    assert api.calls[0]['json']['password'] == 'typed-pw'
    assert prompts == [{'hide_input': True}]


def test_a_failed_login_says_why_and_writes_no_token(logged_out, api, monkeypatch):
    api.on('post', '/auth/login', FakeResponse(401, {'detail': 'Invalid credentials'}))
    monkeypatch.setenv('TODO_PASSWORD', 'bad')

    result = invoke('login', 'local', 'me@example.com')

    assert result.exit_code == 1
    assert 'Invalid credentials' in result.output
    assert 'run `login` again' not in result.output
    assert not logged_out.exists()


def test_every_command_but_login_needs_a_token(logged_out, api):
    for args in (['list', 'local'], ['get', 'local', '1234'], ['add', 'local', 'x']):
        assert invoke(*args).exit_code == 1
    assert api.calls == []


def test_a_token_is_per_cli_and_environment(token_file, token_dir, api):
    (token_dir / '.todo_token.prod').write_text('prod-token')
    api.on('get', '/todo/tasks', FakeResponse(200, page()))

    assert invoke('list', 'local').exit_code == 0
    assert api.calls[-1]['headers'] == {'Authorization': 'Bearer tok'}
    assert invoke('list', 'prod').exit_code == 0
    assert api.calls[-1]['headers'] == {'Authorization': 'Bearer prod-token'}


# -- list --


def test_list_shows_a_table(api):
    done = {
        **TASK,
        'number': 1235,
        'title': 'Old [bold]one[/bold]',
        'closed_at': 'x',
        'resolution': 'wont_do',
    }
    done.update(priority=0, due_date=None, due_time=None, recurrence=None, reminders=[], labels=[])
    api.on('get', '/todo/tasks', FakeResponse(200, page(TASK, done)))

    result = invoke('list', 'local')

    assert result.exit_code == 0
    assert api.calls[0]['params'] == {'view': 'all', 'limit': 50, 'offset': 0}
    lines = result.output.splitlines()
    first = next(line for line in lines if 'Pay rent' in line)
    assert '1234' in first and '2026-11-01 09:30' in first and '!1' in first and 'Home' in first
    assert todo.REPEAT in first and todo.BELL in first
    second = next(line for line in lines if 'Old' in line)
    assert '1235' in second and 'Old [bold]one[/bold]' in second  # no markup is interpreted
    assert todo.REPEAT not in second and todo.BELL not in second
    assert "Won't do" in second and "Won't do" not in first  # the resolution; To do is blank


def test_list_shows_the_state_of_open_tasks(api):
    held = {**TASK, 'number': 1236, 'title': 'Later', 'state': 'on_hold'}
    blocked = {**TASK, 'number': 1237, 'title': 'Waiting', 'state': 'blocked'}
    done = {**TASK, 'number': 1238, 'title': 'Finished', 'closed_at': 'x', 'resolution': 'done'}
    api.on('get', '/todo/tasks', FakeResponse(200, page(held, blocked, done)))

    out = invoke('list', 'local').output

    row = {
        name: next(line for line in out.splitlines() if name in line)
        for name in ('Later', 'Waiting', 'Finished')
    }
    assert 'On hold' in row['Later'] and 'Blocked' in row['Waiting'] and 'Done' in row['Finished']


def test_list_with_nothing_found(api):
    api.on('get', '/todo/tasks', FakeResponse(200, page()))

    result = invoke('list', 'local', '--view', 'today')

    assert 'No tasks found.' in result.output
    assert api.calls[0]['params']['view'] == 'today'


def test_list_sends_every_filter(api):
    api.on('get', '/todo/labels', FakeResponse(200, [HOME, WORK]))
    api.on('get', '/todo/tasks', FakeResponse(200, page()))

    result = invoke(
        'list',
        'local',
        '--view',
        'upcoming',
        '--q',
        'rent*',
        '--regex',
        '--include-closed',
        '--resolution',
        'wont-do',
        '--state',
        'in-progress',
        '--state',
        'blocked',
        '--priority',
        '1,2',
        '--label',
        'home',
        '--label',
        'none',
        '--from',
        '2026-11-01',
        '--to',
        '2026-11-30',
        '--sort',
        'priority',
        '--limit',
        '10',
        '--offset',
        '20',
    )

    assert result.exit_code == 0
    assert api.requests('get', '/tasks')[-1]['params'] == {
        'view': 'upcoming',
        'q': 'rent*',
        'mode': 'regex',
        'include_closed': 'true',
        'resolution': 'wont_do',
        'state': 'in_progress,blocked',
        'label': f'{HOME_ID},none',
        'priority': '1,2',
        'date_from': '2026-11-01',
        'date_to': '2026-11-30',
        'sort': 'priority',
        'limit': 10,
        'offset': 20,
    }


def test_list_sends_the_direction(api):
    api.on('get', '/todo/tasks', FakeResponse(200, page()))

    result = invoke('list', 'local', '--sort', 'title', '--dir', 'DESC')

    assert result.exit_code == 0
    assert api.requests('get', '/tasks')[-1]['params']['dir'] == 'desc'
    assert invoke('list', 'local', '--dir', 'sideways').exit_code == 2
    assert len(api.requests('get', '/tasks')) == 1  # refused before calling


def test_list_shows_where_a_search_matched(api):
    hit = {
        **TASK,
        'search_field': 'description',
        'search_snippet': '…send it to the landlord today',
        'match_start': 17,
        'match_end': 25,
    }
    plain = {**TASK, 'number': 1235, 'search_field': '', 'search_snippet': None}
    api.on('get', '/todo/tasks', FakeResponse(200, page(hit, plain)))

    result = invoke('list', 'local', '--q', 'landlord')

    assert result.exit_code == 0
    assert '#1234 description: …send it to the landlord today' in result.output
    assert '1235' in result.output
    assert result.output.count('description:') == 1  # no line for the one with no snippet


def test_list_closed_view_and_the_old_names(api):
    api.on('get', '/todo/tasks', FakeResponse(200, page()))

    invoke('list', 'local', '--view', 'completed', '--include-completed')

    assert api.calls[0]['params'] == {
        'view': 'closed',
        'include_closed': 'true',
        'limit': 50,
        'offset': 0,
    }


@pytest.mark.parametrize('args', [['--resolution', 'maybe'], ['--state', 'sleeping']])
def test_list_refuses_an_unknown_state_or_resolution_before_calling(api, args):
    result = invoke('list', 'local', *args)

    assert result.exit_code == 2 and api.calls == []


def test_list_says_how_to_see_more(api):
    api.on('get', '/todo/tasks', FakeResponse(200, page(TASK, count=120)))

    result = invoke('list', 'local')

    assert 'Showing 1-1 of 120 tasks. Use --offset 1 to see more.' in result.output


def test_list_with_an_unknown_label_stops(api):
    api.on('get', '/todo/labels', FakeResponse(200, [HOME]))

    result = invoke('list', 'local', '--label', 'nope')

    assert result.exit_code == 1 and 'No label called "nope"' in result.output
    assert api.requests('get', '/tasks') == []


def test_a_search_the_server_refuses_is_shown(api):
    api.on('get', '/todo/tasks', FakeResponse(400, {'detail': 'Invalid regular expression.'}))

    result = invoke('list', 'local', '--q', '/(/')

    assert result.exit_code == 1 and '400: Invalid regular expression.' in result.output


# -- add --


def test_add_reads_the_title_by_default(api):
    created = {**TASK, 'parsed': {'applied': True, 'label': 'Sun 1 Nov, 09:30', 'reason': ''}}
    api.on('post', '/todo/tasks', FakeResponse(201, created))

    result = invoke('add', 'local', 'pay rent every month on the 1st')

    assert result.exit_code == 0
    assert api.calls[0]['json'] == {
        'title': 'pay rent every month on the 1st',
        'parse_title': True,
    }
    assert '#1234 "Pay rent" due 2026-11-01 09:30 !1' in result.output
    assert 'Every month on the 1st' in flat(result)
    assert 'Read from the title: Sun 1 Nov, 09:30' in result.output
    assert 'Charged' not in result.output


def test_add_joins_the_words_of_the_title(api):
    api.on('post', '/todo/tasks', FakeResponse(201, {**TASK, 'parsed': None}))

    assert invoke('add', 'local', 'call', 'the', 'dentist').exit_code == 0
    assert api.calls[0]['json']['title'] == 'call the dentist'


def test_add_keeps_the_title_with_no_parse(api):
    api.on('post', '/todo/tasks', FakeResponse(201, {**TASK, 'parsed': None}))

    invoke('add', 'local', 'on the 1st of Never', '--no-parse')

    assert api.calls[0]['json']['parse_title'] is False


def test_add_sends_every_option(api, tmp_path):
    notes = tmp_path / 'notes.md'
    notes.write_text('# Notes\n- [ ] one\n')
    api.on('get', '/todo/labels', FakeResponse(200, [HOME, WORK]))
    api.on(
        'post', '/todo/tasks', FakeResponse(201, {**TASK, 'parsed': None, 'charged_credits': 10})
    )

    result = invoke(
        'add',
        'local',
        'Report',
        '--due',
        '2026-11-05T15:00',
        '--priority',
        '2',
        '--label',
        'HOME',
        '--label',
        WORK_ID,
        '--parent',
        '1200',
        '--state',
        'on-hold',
        '--blocked-by',
        '1100',
        '--blocked-by',
        '1101',
        '--blocked-by',
        '1100',
        '--repeat',
        'FREQ=WEEKLY;BYDAY=MO',
        '--mode',
        'from_completion',
        '--description-file',
        str(notes),
        '--no-parse',
    )

    assert result.exit_code == 0
    assert api.requests('post', '/tasks')[-1]['json'] == {
        'title': 'Report',
        'parse_title': False,
        'description': '# Notes\n- [ ] one\n',
        'due_date': '2026-11-05',
        'due_time': '15:00',
        'priority': 2,
        'labels': [HOME_ID, WORK_ID],
        'parent': 1200,
        'state': 'on_hold',
        'blocked_by': [1100, 1101],
        'rrule': 'FREQ=WEEKLY;BYDAY=MO',
        'recurrence_mode': 'from_completion',
    }
    assert 'Charged 10 credits.' in result.output


def test_add_refuses_an_unknown_or_blocked_state_before_calling(api):
    for state in ('sleeping', 'blocked'):
        result = invoke('add', 'local', 'x', '--state', state)

        assert result.exit_code == 2 and api.calls == []


def test_add_says_when_the_task_starts_blocked(api):
    blocked = {**TASK, 'state': 'blocked', 'parsed': None}
    api.on('post', '/todo/tasks', FakeResponse(201, blocked))

    result = invoke('add', 'local', 'x', '--blocked-by', '1100')

    assert result.exit_code == 0 and '[Blocked]' in result.output


@pytest.mark.parametrize(
    ('due', 'date_', 'time_'),
    [
        ('2026-11-05', '2026-11-05', None),
        ('2026-11-05T09:00', '2026-11-05', '09:00'),
        ('2026-11-05 18:45', '2026-11-05', '18:45'),
    ],
)
def test_add_reads_a_date_with_or_without_a_time(api, due, date_, time_):
    api.on('post', '/todo/tasks', FakeResponse(201, {**TASK, 'parsed': None}))

    assert invoke('add', 'local', 'x', '--due', due).exit_code == 0
    body = api.calls[0]['json']
    assert body['due_date'] == date_ and body.get('due_time') == time_


def test_add_refuses_a_bad_date_before_calling(api):
    result = invoke('add', 'local', 'x', '--due', 'tomorrow')

    assert result.exit_code == 2 and api.calls == []


def test_add_description_and_description_file_conflict(api, tmp_path):
    notes = tmp_path / 'n.md'
    notes.write_text('x')

    result = invoke('add', 'local', 'x', '--description', 'a', '--description-file', str(notes))

    assert result.exit_code == 2 and api.calls == []


def test_add_description_file_that_is_missing(api, tmp_path):
    result = invoke('add', 'local', 'x', '--description-file', str(tmp_path / 'nope.md'))

    assert result.exit_code != 0 and api.calls == []


def test_add_blocked_by_an_unpaid_task_names_it(api):
    api.on(
        'post',
        '/todo/tasks',
        FakeResponse(
            409,
            {
                'detail': 'Top up your credits to add tasks: a repeating task is waiting to be paid.',
                'unpaid_task_numbers': [1301, 1302],
            },
        ),
    )

    result = invoke('add', 'local', 'x')

    assert result.exit_code == 1
    assert '#1301, #1302 are paid for' in flat(result)
    assert 'Top up your credits on the website' in flat(result)


def test_add_without_enough_credits_says_to_top_up(api):
    api.on('post', '/todo/tasks', FakeResponse(402, {'detail': 'Insufficient credits'}))

    result = invoke('add', 'local', 'x')

    assert result.exit_code == 1
    assert '402: Insufficient credits' in result.output and 'top up your credits' in result.output


def test_a_422_list_is_flattened(api):
    api.on(
        'post',
        '/todo/tasks',
        FakeResponse(
            422, {'detail': [{'loc': ['body', 'payload', 'labels', 0], 'msg': 'not a UUID'}]}
        ),
    )

    result = invoke('add', 'local', 'x')

    assert result.exit_code == 1 and '422: labels.0: not a UUID' in result.output


# -- get --


def test_get_shows_everything(api):
    api.on('get', '/todo/tasks/1234', FakeResponse(200, DETAIL))
    api.on(
        'get',
        '/todo/tasks/1234/comments',
        FakeResponse(
            200,
            [
                COMMENT,
                {**COMMENT, 'id': 'gone', 'body': None, 'deleted_at': '2026-10-12T00:00:00Z'},
                {**COMMENT, 'id': 'edited', 'body': 'second thoughts', 'edited_at': 'x'},
            ],
        ),
    )

    result = invoke('get', 'local', '1234')

    assert result.exit_code == 0
    out = result.output
    assert '#1234 Pay rent' in out
    assert 'Status: open' in out and 'Priority: !1' in out and 'Due: 2026-11-01 09:30' in out
    assert 'Repeats: Every month on the 1st, fixed' in out
    assert 'Labels: Home' in out and 'Subtasks: 1 open of 2' in out
    assert 'Send **it** to #1250' in out  # the Markdown, as written
    assert f'{REMINDER_ID}  5 minutes before (in_app)' in out
    assert f'{ATTACHMENT_ID}  contract.pdf (2,048 bytes)' in out
    assert 'asked the landlord' in out and '(deleted)' in out
    assert 'second thoughts' in out and '(edited)' in out
    assert '#1300 Budget' in out and '#1301 Taxes (in a comment)' in out
    assert 'State: To do' in out
    assert 'Blocked by' not in out and 'History' not in out  # nothing to show, nothing asked


SHRINK_PENDING = {
    'state': 'pending',
    'reason': None,
    'from_bytes': None,
    'to_bytes': None,
    'at': '2026-12-09T10:00:00Z',
    'original_kept_until': None,
    'original_size_bytes': None,
}
SHRUNK = {
    'state': 'shrunk',
    'reason': None,
    'from_bytes': 4404019,
    'to_bytes': 389120,
    'at': '2026-12-09T10:00:05Z',
    'original_kept_until': '2027-01-08T10:00:05Z',
    'original_size_bytes': 4404019,
}


@pytest.mark.parametrize(
    ('shrink', 'expected'),
    [
        (SHRUNK, 'shrunk from 4.2 MB to 380.0 KB; original kept until 2027-01-08'),
        (
            {**SHRUNK, 'original_kept_until': None, 'original_size_bytes': None},
            'the original is no longer kept',
        ),
        ({**SHRUNK, 'from_bytes': None, 'original_kept_until': None}, 'shrunk; the original'),
        (SHRINK_PENDING, 'waiting to be shrunk'),
        ({**SHRINK_PENDING, 'state': 'kept'}, 'left as it was'),
        ({**SHRINK_PENDING, 'state': 'failed'}, 'could not be shrunk'),
        ({**SHRINK_PENDING, 'state': 'undone'}, 'shrink undone'),
        ({**SHRINK_PENDING, 'state': 'refused', 'reason': 'animated'}, 'it is animated'),
    ],
)
def test_get_shows_each_files_shrink_line(api, shrink, expected):
    attachment = {**DETAIL['attachments'][0], 'filename': '[bold]x[/bold].webp', 'shrink': shrink}
    api.on('get', '/todo/tasks/1234', FakeResponse(200, {**DETAIL, 'attachments': [attachment]}))
    api.on('get', '/todo/tasks/1234/comments', FakeResponse(200, []))

    result = invoke('get', 'local', '1234')

    assert result.exit_code == 0
    assert '[bold]x[/bold].webp' in result.output  # a name is printed as typed
    assert expected in flat(result)


def test_get_shows_a_comment_files_shrink_line(api):
    comment_file = {
        'id': 'cf1',
        'filename': 'pic.webp',
        'size_bytes': 100,
        'inline_type': 'image/webp',
        'inline': True,
        'shrink': SHRUNK,
    }
    api.on('get', '/todo/tasks/1234', FakeResponse(200, DETAIL))
    api.on(
        'get',
        '/todo/tasks/1234/comments',
        FakeResponse(200, [{**COMMENT, 'attachments': [comment_file]}]),
    )

    result = invoke('get', 'local', '1234')

    assert 'file cf1 pic.webp (100 bytes)' in flat(result)
    assert 'shrunk from 4.2 MB to 380.0 KB' in flat(result)


LINKS = {
    **DETAIL,
    'state': 'blocked',
    'blocked_by': [
        {'number': 1200, 'title': 'Open one', 'open': True, 'trashed': False},
        {'number': 1201, 'title': 'Finished', 'open': False, 'trashed': False},
        {'number': 1202, 'title': 'Gone', 'open': False, 'trashed': True},
    ],
    'blocks': [{'number': 1300, 'title': '[bold]Waiting[/bold]', 'open': True, 'trashed': False}],
}


def test_get_shows_the_state_and_both_lists_of_links(api):
    api.on('get', '/todo/tasks/1234', FakeResponse(200, LINKS))
    api.on('get', '/todo/tasks/1234/comments', FakeResponse(200, []))

    out = invoke('get', 'local', '1234').output

    assert 'Status: open' in out and 'State: Blocked' in out
    assert '#1200 Open one' in out and '#1201 Finished (closed)' in out
    assert '#1202 Gone (in the trash)' in out
    assert 'Blocks' in out and '#1300 [bold]Waiting[/bold]' in out  # markup is not interpreted


@pytest.mark.parametrize(
    ('resolution', 'status'), [('done', 'Status: done'), ('wont_do', "Status: won't do")]
)
def test_get_of_a_closed_task_says_how_it_was_closed(api, resolution, status):
    closed = {**DETAIL, 'closed_at': '2026-10-12T09:00:00Z', 'resolution': resolution}
    api.on('get', '/todo/tasks/1234', FakeResponse(200, closed))
    api.on('get', '/todo/tasks/1234/comments', FakeResponse(200, []))

    out = invoke('get', 'local', '1234').output

    assert status in out and 'Closed: 2026-10-12T09:00:00Z' in out and 'State:' not in out


ACTIVITY = {
    'results': [
        {
            'id': 'a',
            'kind': 'unblocked',
            'text': 'Unblocked: #1200 Open one was closed',
            'data': {},
            'automatic': True,
            'channel': 'api',
            'created_at': '2026-10-12T09:00:00Z',
        },
        {
            'id': 'b',
            'kind': 'created',
            'text': 'Created',
            'data': {},
            'automatic': False,
            'channel': 'web',
            'created_at': '2026-10-10T09:00:00Z',
        },
    ],
    'next': 'CURSOR-1',
}


def test_get_with_history_prints_the_log(api):
    api.on('get', '/todo/tasks/1234', FakeResponse(200, DETAIL))
    api.on('get', '/todo/tasks/1234/comments', FakeResponse(200, []))
    api.on('get', '/todo/tasks/1234/activity', FakeResponse(200, ACTIVITY))

    result = invoke('get', 'local', '1234', '--history')

    assert result.exit_code == 0
    out = flat(result)
    assert 'History' in out
    assert '2026-10-12T09:00:00Z Unblocked: #1200 Open one was closed (automatic) [api]' in out
    assert '2026-10-10T09:00:00Z Created [web]' in out
    assert api.requests('get', '/activity')[0]['params'] == {'limit': 20}
    assert '--before CURSOR-1' in out  # how to get the older page


def test_history_pages_with_limit_and_before(api):
    api.on('get', '/todo/tasks/1234/activity', FakeResponse(200, {**ACTIVITY, 'next': None}))

    result = invoke('history', 'local', '1234', '--limit', '100', '--before', 'CURSOR-0')

    assert result.exit_code == 0 and 'More:' not in result.output
    assert api.calls[0]['params'] == {'limit': 100, 'before': 'CURSOR-0'}


def test_history_of_nothing(api):
    api.on('get', '/todo/tasks/1234/activity', FakeResponse(200, {'results': [], 'next': None}))

    assert 'Nothing recorded.' in invoke('history', 'local', '1234').output


def test_history_of_a_task_that_is_not_there(api):
    api.on('get', '/todo/tasks/9999/activity', FakeResponse(404, {'detail': 'Not Found'}))

    result = invoke('history', 'local', '9999')

    assert result.exit_code == 1 and '404: Not Found' in result.output


def test_get_of_a_task_that_is_not_there(api):
    api.on('get', '/todo/tasks/9999', FakeResponse(404, {'detail': 'Not Found'}))

    result = invoke('get', 'local', '9999')

    assert result.exit_code == 1 and '404: Not Found' in result.output


# -- edit --


def test_edit_sends_only_what_is_given(api):
    api.on('patch', '/todo/tasks/1234', FakeResponse(200, TASK))

    result = invoke(
        'edit',
        'local',
        '1234',
        '--title',
        'New',
        '--description',
        '',
        '--priority',
        '0',
        '--due',
        '2026-12-01T08:00',
    )

    assert result.exit_code == 0
    assert api.calls[0]['json'] == {
        'title': 'New',
        'description': '',
        'priority': 0,
        'due_date': '2026-12-01',
        'due_time': '08:00',
    }
    assert 'Updated #1234' in result.output


def test_edit_clear_due(api):
    api.on('patch', '/todo/tasks/1234', FakeResponse(200, TASK))

    assert invoke('edit', 'local', '1234', '--clear-due').exit_code == 0
    assert api.calls[0]['json'] == {'due_date': None}


def test_edit_a_date_alone_keeps_the_time(api):
    api.on('patch', '/todo/tasks/1234', FakeResponse(200, TASK))

    assert invoke('edit', 'local', '1234', '--due', '2026-12-01').exit_code == 0

    assert api.calls[0]['json'] == {'due_date': '2026-12-01'}  # no due_time: the API keeps it


def test_edit_clear_time_keeps_the_date(api):
    api.on('patch', '/todo/tasks/1234', FakeResponse(200, TASK))

    assert invoke('edit', 'local', '1234', '--clear-time').exit_code == 0
    assert invoke('edit', 'local', '1234', '--due', '2026-12-01', '--clear-time').exit_code == 0

    assert [c['json'] for c in api.calls] == [
        {'due_time': None},
        {'due_date': '2026-12-01', 'due_time': None},
    ]


def test_edit_clear_time_conflicts_with_a_time_and_with_clear_due(api):
    with_time = invoke('edit', 'local', '1234', '--due', '2026-12-01T08:00', '--clear-time')
    with_clear_due = invoke('edit', 'local', '1234', '--clear-due', '--clear-time')

    assert with_time.exit_code == 2 and with_clear_due.exit_code == 2 and api.calls == []


def test_edit_help_says_a_date_keeps_the_time(api):
    result = invoke('edit', '--help')

    assert 'KEEPS' in ' '.join(result.output.split()) or 'keeps' in ' '.join(result.output.split())
    assert '--clear-time' in result.output


def test_edit_adds_and_removes_labels_against_the_current_ones(api):
    current = {**TASK, 'labels': [{'id': HOME_ID, 'name': 'Home', 'color': '#336699'}]}
    api.on('get', '/todo/tasks/1234', FakeResponse(200, current))
    api.on('get', '/todo/labels', FakeResponse(200, [HOME, WORK]))
    api.on('patch', '/todo/tasks/1234', FakeResponse(200, TASK))

    result = invoke('edit', 'local', '1234', '--label', 'work')
    removed = invoke('edit', 'local', '1234', '--remove-label', 'home', '--label', 'work')

    assert result.exit_code == 0 and removed.exit_code == 0
    assert [c['json'] for c in api.requests('patch')] == [
        {'labels': [HOME_ID, WORK_ID]},
        {'labels': [WORK_ID]},
    ]


def test_edit_with_nothing_to_change(api):
    result = invoke('edit', 'local', '1234')

    assert result.exit_code == 1 and 'Nothing to change' in result.output and api.calls == []


def test_edit_due_and_clear_due_conflict(api):
    result = invoke('edit', 'local', '1234', '--due', '2026-12-01', '--clear-due')

    assert result.exit_code == 2 and api.calls == []


def test_edit_state_and_blockers(api):
    api.on('patch', '/todo/tasks/1234', FakeResponse(200, TASK))

    invoke('edit', 'local', '1234', '--state', 'in-progress')
    invoke('edit', 'local', '1234', '--blocked-by', '1200', '--blocked-by', '1201')
    invoke('edit', 'local', '1234', '--clear-blocked-by', '--state', 'on_hold')

    assert [c['json'] for c in api.requests('patch')] == [
        {'state': 'in_progress'},
        {'blocked_by': [1200, 1201]},
        {'state': 'on_hold', 'blocked_by': []},
    ]


@pytest.mark.parametrize(
    'args',
    [
        ['--state', 'blocked'],  # only blockers set it
        ['--state', 'sleeping'],
        ['--blocked-by', '1200', '--clear-blocked-by'],
    ],
)
def test_edit_refuses_a_bad_state_or_conflicting_blockers_before_calling(api, args):
    result = invoke('edit', 'local', '1234', *args)

    assert result.exit_code == 2 and api.calls == []


# -- done, close, reopen, resolution, state, block, unblock, postpone, trash, restore --


def test_done_closes_each_task_as_done_and_fails_if_any_does(api):
    api.on('post', '/todo/tasks/1234/close', FakeResponse(200, TASK))
    api.on('post', '/todo/tasks/1235/close', FakeResponse(404, {'detail': 'Not Found'}))
    api.on('post', '/todo/tasks/1236/close', FakeResponse(200, {**TASK, 'title': 'Other'}))

    result = invoke('done', 'local', '1234', '1235', '1236')

    assert result.exit_code == 1
    assert 'Completed #1234 "Pay rent"' in result.output
    assert '#1235: 404: Not Found' in result.output
    assert 'Completed #1236 "Other"' in result.output  # the rest are not skipped
    assert all(call['json'] == {} for call in api.requests('post'))  # the API's defaults


def test_close_as_done_by_default(api):
    api.on('post', '/todo/tasks/1234/close', FakeResponse(200, TASK))

    result = invoke('close', 'local', '1234')

    assert result.exit_code == 0 and 'Closed as done #1234 "Pay rent"' in result.output
    assert api.calls[0]['json'] == {'resolution': 'done', 'subtasks': 'done'}


def test_close_as_wont_do_with_a_note_and_the_subtasks_left_open(api):
    api.on('post', '/todo/tasks/1234/close', FakeResponse(200, TASK))
    api.on('post', '/todo/tasks/1235/close', FakeResponse(200, {**TASK, 'number': 1235}))

    result = invoke(
        'close', 'local', '1234', '1235', '--wont-do', '--note', 'not needed', '--subtasks', 'leave'
    )

    assert result.exit_code == 0 and "Closed as won't do #1234" in result.output
    assert [call['json'] for call in api.requests('post')] == [
        {'resolution': 'wont_do', 'subtasks': 'leave', 'note': 'not needed'}
    ] * 2


def test_close_with_the_subtasks_as_wont_do(api):
    api.on('post', '/todo/tasks/1234/close', FakeResponse(200, TASK))

    invoke('close', 'local', '1234', '--subtasks', 'wont-do')

    assert api.calls[0]['json']['subtasks'] == 'wont_do'


@pytest.mark.parametrize('args', [['--note', 'why'], ['--subtasks', 'maybe']])
def test_close_refuses_a_note_without_wont_do_and_a_bad_choice_before_calling(api, args):
    result = invoke('close', 'local', '1234', *args)

    assert result.exit_code == 2 and api.calls == []


def test_close_carries_on_past_a_failure(api):
    api.on(
        'post',
        '/todo/tasks/1234/close',
        FakeResponse(400, {'detail': 'Restore the task before completing it.'}),
    )
    api.on('post', '/todo/tasks/1235/close', FakeResponse(200, {**TASK, 'number': 1235}))

    result = invoke('close', 'local', '1234', '1235')

    assert result.exit_code == 1
    assert (
        '#1234: 400: Restore the task' in flat(result) and 'Closed as done #1235' in result.output
    )


@pytest.mark.parametrize('command', [['done'], ['close', '--wont-do', '--note', 'late']])
def test_closing_an_already_closed_task_says_so_and_carries_on(api, command):
    api.on(
        'post',
        '/todo/tasks/1234/close',
        FakeResponse(409, {'detail': "This task is already closed as Won't do."}),
    )
    api.on('post', '/todo/tasks/1235/close', FakeResponse(200, {**TASK, 'number': 1235}))

    result = invoke(*command[:1], 'local', '1234', '1235', *command[1:])

    assert result.exit_code == 1  # one of them failed, as for any failure
    assert "#1234 was already closed as Won't do; use `inv todo resolution` to change it" in flat(
        result
    )
    output = flat(result)
    assert '#1235 "Pay rent"' in output  # the next one was still closed
    assert "Closed as won't do #1234" not in output and 'Completed #1234' not in output


def test_a_closed_task_without_a_state_lists_and_prints(api):
    closed = {**TASK, 'state': None, 'closed_at': '2026-11-02T10:00:00Z', 'resolution': 'wont_do'}
    api.on('get', '/todo/tasks', FakeResponse(200, page(closed)))

    result = invoke('list', 'local', '--view', 'closed')

    assert result.exit_code == 0 and "Won't do" in flat(result)


def test_reopen_and_its_old_name(api):
    api.on('post', '/todo/tasks/1234/reopen', FakeResponse(200, TASK))

    reopen = invoke('reopen', 'local', '1234')
    undone = invoke('undone', 'local', '1234')

    assert reopen.exit_code == 0 and 'Reopened #1234' in reopen.output
    assert undone.exit_code == 0 and 'Reopened #1234' in undone.output
    assert 'undone' not in invoke('--help').output  # hidden


def test_resolution(api):
    api.on('post', '/todo/tasks/1234/resolution', FakeResponse(200, TASK))

    result = invoke('resolution', 'local', '1234', 'wont-do')

    assert result.exit_code == 0 and "closed as won't do" in result.output
    assert api.calls[0]['json'] == {'resolution': 'wont_do'}


def test_resolution_of_an_open_task_is_refused_by_the_api(api):
    api.on(
        'post',
        '/todo/tasks/1234/resolution',
        FakeResponse(400, {'detail': 'Only a closed task has a resolution to change.'}),
    )

    result = invoke('resolution', 'local', '1234', 'done')

    assert result.exit_code == 1 and 'Only a closed task' in flat(result)


def test_resolution_refuses_an_unknown_value_before_calling(api):
    assert invoke('resolution', 'local', '1234', 'maybe').exit_code == 2
    assert api.calls == []


@pytest.mark.parametrize(
    ('typed', 'sent', 'label'),
    [
        ('todo', 'todo', 'To do'),
        ('in-progress', 'in_progress', 'In progress'),
        ('on_hold', 'on_hold', 'On hold'),
        ('ON-HOLD', 'on_hold', 'On hold'),
    ],
)
def test_state(api, typed, sent, label):
    api.on('post', '/todo/tasks/1234/state', FakeResponse(200, {**TASK, 'state': sent}))

    result = invoke('state', 'local', '1234', typed)

    assert result.exit_code == 0 and f'is now {label}.' in result.output
    assert api.calls[0]['json'] == {'state': sent}


def test_state_refuses_blocked_and_unknown_before_calling(api):
    assert invoke('state', 'local', '1234', 'blocked').exit_code == 2
    assert invoke('state', 'local', '1234', 'sleeping').exit_code == 2
    assert api.calls == []


def test_block_adds_each_blocker_and_fails_if_any_is_refused(api):
    api.on(
        'post',
        '/todo/tasks/1234/blockers',
        [
            FakeResponse(200, {**TASK, 'state': 'blocked'}),
            FakeResponse(
                400,
                {'detail': '#1100 is already blocked by #1234, directly or through other tasks.'},
            ),
            FakeResponse(200, {**TASK, 'state': 'blocked'}),
        ],
    )

    result = invoke('block', 'local', '1234', '1200', '1100', '1201')

    out = flat(result)
    assert result.exit_code == 1
    assert [call['json'] for call in api.requests('post')] == [
        {'number': 1200},
        {'number': 1100},
        {'number': 1201},
    ]
    assert '#1200 blocks #1234 "Pay rent"' in out and '[Blocked]' in out
    assert '#1100: 400: #1100 is already blocked by #1234' in out
    assert '#1201 blocks #1234' in out  # the rest are not skipped


def test_unblock_removes_each(api):
    api.on('delete', '/todo/tasks/1234/blockers/1200', FakeResponse(204))
    api.on('delete', '/todo/tasks/1234/blockers/1201', FakeResponse(204))

    result = invoke('unblock', 'local', '1234', '1200', '1201')

    assert result.exit_code == 0
    assert '#1200 no longer blocks #1234.' in result.output
    assert '#1201 no longer blocks #1234.' in result.output


def test_unblock_a_task_in_the_trash_fails(api):
    api.on(
        'delete',
        '/todo/tasks/1234/blockers/1200',
        FakeResponse(400, {'detail': 'Restore the task before changing it.'}),
    )

    result = invoke('unblock', 'local', '1234', '1200')

    assert result.exit_code == 1 and 'Restore the task' in flat(result)


@pytest.mark.parametrize(
    ('when', 'body'),
    [
        ('tomorrow', {'preset': 'tomorrow'}),
        ('next-week', {'preset': 'next_week'}),
        ('next-weekend', {'preset': 'next_weekend'}),
        ('2026-12-24', {'preset': 'date', 'date': '2026-12-24'}),
    ],
)
def test_postpone(api, when, body):
    api.on('post', '/todo/tasks/1234/postpone', FakeResponse(200, TASK))

    result = invoke('postpone', 'local', '1234', when)

    assert result.exit_code == 0 and api.calls[0]['json'] == body
    assert 'Postponed #1234' in result.output


def test_postpone_refuses_an_unknown_when_before_calling(api):
    result = invoke('postpone', 'local', '1234', 'someday')

    assert result.exit_code == 2 and api.calls == []


def test_overdue_to_today(api):
    api.on('post', '/todo/tasks/reschedule-overdue', FakeResponse(200, {'count': 3}))

    result = invoke('overdue-to-today', 'local')

    assert result.exit_code == 0 and '3 overdue tasks moved to today.' in result.output


def test_trash_and_restore(api):
    api.on('delete', '/todo/tasks/1234', FakeResponse(204))
    api.on('post', '/todo/tasks/1234/restore', FakeResponse(200, TASK))

    trashed = invoke('trash', 'local', '1234')
    restored = invoke('restore', 'local', '1234')

    assert trashed.exit_code == 0 and '#1234 is in the trash.' in trashed.output
    assert restored.exit_code == 0 and 'Restored #1234' in restored.output


def test_restore_refused_under_a_trashed_parent(api):
    api.on(
        'post',
        '/todo/tasks/1234/restore',
        FakeResponse(400, {'detail': 'Restore the parent task first.'}),
    )

    result = invoke('restore', 'local', '1234')

    assert result.exit_code == 1 and 'Restore the parent task first.' in result.output


# -- comments --


def test_comment_joins_the_words(api):
    api.on('post', '/todo/tasks/1234/comments', FakeResponse(201, COMMENT))

    result = invoke('comment', 'local', '1234', 'asked', 'the', 'landlord')

    assert result.exit_code == 0
    assert api.calls[0]['json'] == {'body': 'asked the landlord'}
    assert COMMENT_ID in result.output


def test_comment_with_files_uploads_them_as_drafts_first(api, tmp_path):
    first, second = tmp_path / 'a.pdf', tmp_path / 'b.png'
    first.write_bytes(b'%PDF-1.4 a')
    second.write_bytes(b'png-bytes')
    second_id = '99999999-9999-9999-9999-999999999999'
    api.on(
        'post',
        '/todo/tasks/1234/attachments',
        [ticket(), ticket(second_id, 'key2')],
    )
    api.on('put', 'https://fake-s3.test/key?put', FakeResponse(200))
    api.on('put', 'https://fake-s3.test/key2?put', FakeResponse(200))
    api.on(
        'post',
        f'/todo/tasks/1234/attachments/{ATTACHMENT_ID}/complete',
        FakeResponse(200, {**DETAIL['attachments'][0], 'id': ATTACHMENT_ID}),
    )
    api.on(
        'post',
        f'/todo/tasks/1234/attachments/{second_id}/complete',
        FakeResponse(200, {**DETAIL['attachments'][0], 'id': second_id}),
    )
    api.on('post', '/todo/tasks/1234/comments', FakeResponse(201, COMMENT))

    result = invoke(
        'comment', 'local', '1234', 'signed', 'copy', '--file', str(first), '--file', str(second)
    )

    assert result.exit_code == 0 and 'with 2 files' in result.output
    starts = api.requests('post', '/todo/tasks/1234/attachments')
    assert [call['json']['for_comment'] for call in starts] == [True, True]
    comment = api.requests('post', '/todo/tasks/1234/comments')[0]
    assert comment['json'] == {
        'body': 'signed copy',
        'attachment_ids': [ATTACHMENT_ID, second_id],
    }


def test_comment_with_a_failing_file_comments_nothing_and_discards_the_rest(api, tmp_path):
    first, second = tmp_path / 'a.pdf', tmp_path / 'b.png'
    first.write_bytes(b'%PDF-1.4 a')
    second.write_bytes(b'png-bytes')
    api.on(
        'post',
        '/todo/tasks/1234/attachments',
        [ticket(), FakeResponse(400, {'detail': 'The file is too large (max 50 MB).'})],
    )
    api.on('put', 'https://fake-s3.test/key?put', FakeResponse(200))
    api.on(
        'post',
        f'/todo/tasks/1234/attachments/{ATTACHMENT_ID}/complete',
        FakeResponse(200, DETAIL['attachments'][0]),
    )
    api.on('post', f'/todo/attachments/{ATTACHMENT_ID}/discard', FakeResponse(204))

    result = invoke('comment', 'local', '1234', 'text', '--file', str(first), '--file', str(second))

    assert result.exit_code == 1
    assert 'too large' in flat(result) and 'Nothing was commented' in flat(result)
    assert api.requests('post', '/todo/tasks/1234/comments') == []
    assert len(api.requests('post', f'/todo/attachments/{ATTACHMENT_ID}/discard')) == 1


def test_comment_refused_by_the_server_discards_the_uploaded_files(api, tmp_path):
    path = tmp_path / 'a.pdf'
    path.write_bytes(b'%PDF-1.4 a')
    api.on('post', '/todo/tasks/1234/attachments', ticket())
    api.on('put', 'https://fake-s3.test/key?put', FakeResponse(200))
    api.on(
        'post',
        f'/todo/tasks/1234/attachments/{ATTACHMENT_ID}/complete',
        FakeResponse(200, DETAIL['attachments'][0]),
    )
    api.on(
        'post',
        '/todo/tasks/1234/comments',
        FakeResponse(400, {'detail': 'Restore the task before commenting on it.'}),
    )
    api.on('post', f'/todo/attachments/{ATTACHMENT_ID}/discard', FakeResponse(204))

    result = invoke('comment', 'local', '1234', 'text', '--file', str(path))

    assert result.exit_code == 1 and 'Restore the task' in flat(result)
    assert len(api.requests('post', f'/todo/attachments/{ATTACHMENT_ID}/discard')) == 1


def test_comment_network_error_after_the_uploads_discards_the_drafts(api, tmp_path):
    path = tmp_path / 'a.pdf'
    path.write_bytes(b'%PDF-1.4 a')
    api.on('post', '/todo/tasks/1234/attachments', ticket())
    api.on('put', 'https://fake-s3.test/key?put', FakeResponse(200))
    api.on(
        'post',
        f'/todo/tasks/1234/attachments/{ATTACHMENT_ID}/complete',
        FakeResponse(200, DETAIL['attachments'][0]),
    )
    api.on('post', '/todo/tasks/1234/comments', requests.exceptions.ConnectionError('reset'))
    api.on('post', f'/todo/attachments/{ATTACHMENT_ID}/discard', FakeResponse(204))

    result = invoke('comment', 'local', '1234', 'text', '--file', str(path))

    assert result.exit_code == 1 and 'reset' in flat(result)
    assert len(api.requests('post', f'/todo/attachments/{ATTACHMENT_ID}/discard')) == 1


def test_comment_files_are_checked_before_anything_is_uploaded(api, tmp_path):
    empty = tmp_path / 'empty.txt'
    empty.write_bytes(b'')

    missing = invoke('comment', 'local', '1234', 'text', '--file', str(tmp_path / 'nope'))
    blank = invoke('comment', 'local', '1234', 'text', '--file', str(empty))

    assert missing.exit_code == 1 and 'Not found' in missing.output
    assert blank.exit_code == 1 and 'Empty file' in blank.output
    assert api.calls == []


def test_comments_lists_their_files(api):
    api.on(
        'get',
        '/todo/tasks/1234/comments',
        FakeResponse(
            200,
            [
                {
                    **COMMENT,
                    'attachments': [
                        {
                            'id': ATTACHMENT_ID,
                            'filename': 'contract.pdf',
                            'size_bytes': 2048,
                            'inline_type': 'application/pdf',
                            'inline': True,
                        }
                    ],
                }
            ],
        ),
    )

    out = invoke('comments', 'local', '1234').output

    assert f'file {ATTACHMENT_ID}' in out and 'contract.pdf (2,048 bytes)' in out


def test_block_suggest(api):
    api.on(
        'get',
        '/todo/tasks/1234/blockers/suggest',
        FakeResponse(200, [{'number': 1250, 'title': 'Pay rent'}]),
    )

    result = invoke('block-suggest', 'local', '1234', '--q', 'rent')

    assert result.exit_code == 0 and '#1250 Pay rent' in result.output
    assert api.calls[0]['params'] == {'q': 'rent'}


def test_block_suggest_with_nothing(api):
    api.on('get', '/todo/tasks/1234/blockers/suggest', FakeResponse(200, []))

    assert 'No tasks to suggest.' in invoke('block-suggest', 'local', '1234').output


def test_comments_lists_them(api):
    api.on(
        'get',
        '/todo/tasks/1234/comments',
        FakeResponse(200, [COMMENT, {**COMMENT, 'id': 'gone', 'body': None, 'deleted_at': 'x'}]),
    )

    result = invoke('comments', 'local', '1234')

    assert 'asked the landlord' in result.output and '(deleted)' in result.output


def test_comments_when_there_are_none(api):
    api.on('get', '/todo/tasks/1234/comments', FakeResponse(200, []))

    assert 'No comments.' in invoke('comments', 'local', '1234').output


# -- labels --


def test_labels_table(api):
    api.on('get', '/todo/labels', FakeResponse(200, [HOME, WORK]))

    result = invoke('labels', 'local')

    assert result.exit_code == 0
    home = next(line for line in result.output.splitlines() if 'Home' in line)
    assert '#336699' in home and '3' in home and 'Around the house' in home and HOME_ID in home


def test_label_add(api):
    api.on('post', '/todo/labels', FakeResponse(201, HOME))

    result = invoke(
        'label-add', 'local', 'Home', '--color', '#336699', '--description', 'Around the house'
    )

    assert result.exit_code == 0
    assert api.calls[0]['json'] == {
        'name': 'Home',
        'color': '#336699',
        'description': 'Around the house',
    }


def test_label_edit_by_name_or_id(api):
    api.on('get', '/todo/labels', FakeResponse(200, [HOME, WORK]))
    api.on('patch', f'/todo/labels/{HOME_ID}', FakeResponse(200, {**HOME, 'name': 'House'}))

    by_name = invoke('label-edit', 'local', 'home', '--name', 'House')
    by_id = invoke('label-edit', 'local', HOME_ID, '--color', '#000000', '--description', '')

    assert by_name.exit_code == 0 and by_id.exit_code == 0
    assert [c['json'] for c in api.requests('patch')] == [
        {'name': 'House'},
        {'color': '#000000', 'description': ''},
    ]


def test_label_edit_with_nothing_to_change(api):
    result = invoke('label-edit', 'local', 'home')

    assert result.exit_code == 1 and 'Nothing to change' in result.output and api.calls == []


def test_label_delete_asks_first(api):
    api.on('get', '/todo/labels', FakeResponse(200, [HOME]))
    api.on('delete', f'/todo/labels/{HOME_ID}', FakeResponse(204))

    declined = invoke('label-delete', 'local', 'home', input='n\n')
    accepted = invoke('label-delete', 'local', 'home', input='y\n')
    forced = invoke('label-delete', 'local', 'home', '--yes')

    assert declined.exit_code == 1 and 'Cancelled.' in declined.output
    assert 'Delete the label Home (3 tasks)?' in accepted.output
    assert accepted.exit_code == 0 and forced.exit_code == 0
    assert len(api.requests('delete')) == 2


# -- reminders --


def test_remind(api):
    api.on(
        'post',
        '/todo/tasks/1234/reminders',
        FakeResponse(201, TASK['reminders'][0]),
    )

    result = invoke('remind', 'local', '1234', '60', '--channel', 'email')

    assert result.exit_code == 0
    assert api.calls[0]['json'] == {'minutes_before': 60, 'channel': 'email'}
    assert REMINDER_ID in result.output


def test_remind_defaults_the_channel_on_the_server(api):
    api.on('post', '/todo/tasks/1234/reminders', FakeResponse(201, TASK['reminders'][0]))

    assert invoke('remind', 'local', '1234', '5').exit_code == 0
    assert api.calls[0]['json'] == {'minutes_before': 5}


def test_remind_refuses_an_unknown_channel_before_calling(api):
    result = invoke('remind', 'local', '1234', '5', '--channel', 'sms')

    assert result.exit_code == 2 and api.calls == []


def test_remind_a_task_without_a_date(api):
    api.on(
        'post',
        '/todo/tasks/1234/reminders',
        FakeResponse(400, {'detail': 'Set a due date first.'}),
    )

    result = invoke('remind', 'local', '1234', '5')

    assert result.exit_code == 1 and 'Set a due date first.' in result.output


def test_unremind(api):
    api.on('delete', f'/todo/tasks/1234/reminders/{REMINDER_ID}', FakeResponse(204))

    result = invoke('unremind', 'local', '1234', REMINDER_ID)

    assert result.exit_code == 0 and 'Reminder removed.' in result.output


# -- upload --


def ticket(attachment_id=ATTACHMENT_ID, name='key'):
    return FakeResponse(
        201,
        {
            'attachment_id': attachment_id,
            'url': f'https://fake-s3.test/{name}?put',
            'headers': {'x-amz-checksum-sha256': 'sum'},
            'expires_in': 3600,
        },
    )


def checksum(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode()


def test_sha256_base64_file_matches_hashlib_and_streams(tmp_path, monkeypatch):
    data = b'abc' * 1000
    path = tmp_path / 'f.bin'
    path.write_bytes(data)
    monkeypatch.setattr(todo, 'HASH_CHUNK_BYTES', 7)

    assert todo._sha256_base64_file(path) == checksum(data)


def test_upload_sends_the_whole_flow(api, tmp_path):
    path = tmp_path / 'contract.pdf'
    path.write_bytes(b'%PDF-1.4 hello')
    api.on('post', '/todo/tasks/1234/attachments', ticket())
    api.on('put', 'https://fake-s3.test/key?put', FakeResponse(200))
    api.on(
        'post',
        f'/todo/tasks/1234/attachments/{ATTACHMENT_ID}/complete',
        FakeResponse(200, DETAIL['attachments'][0]),
    )

    result = invoke('upload', 'local', '1234', str(path))

    assert result.exit_code == 0
    start, put, complete = api.calls
    assert start['json'] == {
        'filename': 'contract.pdf',
        'size': 14,
        'content_type': 'application/pdf',
        'checksum_sha256': checksum(b'%PDF-1.4 hello'),
    }
    assert put['data'] == b'%PDF-1.4 hello'
    assert put['headers'] == {'x-amz-checksum-sha256': 'sum'}  # exactly what the API returned
    assert complete['headers'] == {'Authorization': 'Bearer tok'}
    assert put['timeout'] == todo.FILE_UPLOAD_TIMEOUT_SECONDS
    assert 'contract.pdf: attached as' in result.output and '1 of 1 attached.' in result.output


def _upload_routes(api, complete_body):
    api.on('post', '/todo/tasks/1234/attachments', ticket())
    api.on('put', 'https://fake-s3.test/key?put', FakeResponse(200))
    api.on(
        'post',
        f'/todo/tasks/1234/attachments/{ATTACHMENT_ID}/complete',
        FakeResponse(200, complete_body),
    )


def test_upload_sends_no_shrink_by_default_and_says_when_it_will_be_shrunk(api, tmp_path):
    path = tmp_path / 'photo.png'
    path.write_bytes(b'\x89PNG data')
    _upload_routes(api, {**DETAIL['attachments'][0], 'shrink': SHRINK_PENDING})

    result = invoke('upload', 'local', '1234', str(path))

    assert result.exit_code == 0
    assert 'shrink' not in api.calls[0]['json']  # the account setting decides
    assert 'attached as' in result.output and 'waiting to be shrunk' in flat(result)


def test_upload_no_shrink_sends_false(api, tmp_path):
    path = tmp_path / 'photo.png'
    path.write_bytes(b'\x89PNG data')
    _upload_routes(api, DETAIL['attachments'][0])

    result = invoke('upload', 'local', '1234', '--no-shrink', str(path))

    assert result.exit_code == 0
    assert api.calls[0]['json']['shrink'] is False
    assert 'shrink' not in result.output.replace('--no-shrink', '')


def test_upload_skips_an_empty_file_and_a_folder_with_a_warning(api, tmp_path):
    good = tmp_path / 'good.txt'
    good.write_bytes(b'data')
    empty = tmp_path / 'empty.txt'
    empty.write_bytes(b'')
    folder = tmp_path / 'folder'
    folder.mkdir()
    api.on('post', '/todo/tasks/1234/attachments', ticket())
    api.on('put', 'https://fake-s3.test/key?put', FakeResponse(200))
    api.on(
        'post',
        f'/todo/tasks/1234/attachments/{ATTACHMENT_ID}/complete',
        FakeResponse(200, DETAIL['attachments'][0]),
    )

    result = invoke('upload', 'local', '1234', str(empty), str(good), str(folder))

    assert result.exit_code == 0
    assert 'Skipping empty file' in result.output and 'Skipping a folder' in result.output
    assert len(api.requests('put')) == 1 and '1 of 1 attached.' in result.output


def test_upload_with_only_empty_files_uploads_nothing(api, tmp_path):
    empty = tmp_path / 'empty.txt'
    empty.write_bytes(b'')

    result = invoke('upload', 'local', '1234', str(empty))

    assert result.exit_code == 1 and 'No files to upload.' in result.output and api.calls == []


def test_upload_of_a_missing_file_stops_before_anything(api, tmp_path):
    result = invoke('upload', 'local', '1234', str(tmp_path / 'nope.txt'))

    assert result.exit_code == 1 and 'Not found' in result.output and api.calls == []


def test_one_failing_upload_does_not_stop_the_rest(api, tmp_path):
    first = tmp_path / 'a.txt'
    first.write_bytes(b'aaa')
    second = tmp_path / 'b.txt'
    second.write_bytes(b'bbb')
    third = tmp_path / 'c.txt'
    third.write_bytes(b'ccc')
    api.on(
        'post',
        '/todo/tasks/1234/attachments',
        [
            ticket('a-id', 'a'),
            FakeResponse(402, {'detail': 'Storage is paused: top up your credits to upload.'}),
            ticket('c-id', 'c'),
        ],
    )
    api.on('put', 'https://fake-s3.test/a?put', FakeResponse(200))
    api.on('put', 'https://fake-s3.test/c?put', FakeResponse(200))
    api.on(
        'post',
        '/todo/tasks/1234/attachments/a-id/complete',
        FakeResponse(200, {**DETAIL['attachments'][0], 'id': 'a-id'}),
    )
    api.on(
        'post',
        '/todo/tasks/1234/attachments/c-id/complete',
        FakeResponse(200, {**DETAIL['attachments'][0], 'id': 'c-id'}),
    )

    result = invoke('upload', 'local', '1234', str(first), str(second), str(third))

    assert result.exit_code == 1
    assert 'b.txt: 402: Storage is paused' in result.output
    assert 'a.txt: attached as a-id' in result.output and 'c.txt: attached as c-id' in result.output
    assert '2 of 3 attached.' in result.output


def test_a_failed_put_is_reported_and_not_completed(api, tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'aaa')
    api.on('post', '/todo/tasks/1234/attachments', ticket())
    api.on('put', 'https://fake-s3.test/key?put', FakeResponse(403))
    api.on('post', f'/todo/attachments/{ATTACHMENT_ID}/cancel', FakeResponse(204))

    result = invoke('upload', 'local', '1234', str(path))

    assert result.exit_code == 1
    assert 'the upload to storage failed (403)' in result.output
    assert api.requests('post', '/complete') == []
    cancel = api.requests('post', f'/attachments/{ATTACHMENT_ID}/cancel')
    assert len(cancel) == 1 and cancel[0]['headers'] == {'Authorization': 'Bearer tok'}


def test_a_connection_error_during_the_put_is_a_failure_not_a_crash(api, tmp_path, monkeypatch):
    import requests

    path = tmp_path / 'a.txt'
    path.write_bytes(b'aaa')
    api.on('post', '/todo/tasks/1234/attachments', ticket())
    api.on('post', f'/todo/attachments/{ATTACHMENT_ID}/cancel', FakeResponse(204))

    def refuse(url, **kwargs):
        raise requests.exceptions.ConnectionError('reset')

    monkeypatch.setattr('requests.put', refuse)

    result = invoke('upload', 'local', '1234', str(path))

    assert result.exit_code == 1 and 'upload failed: reset' in result.output
    assert len(api.requests('post', f'/attachments/{ATTACHMENT_ID}/cancel')) == 1


def test_a_rejected_complete_is_reported(api, tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'aaa')
    api.on('post', '/todo/tasks/1234/attachments', ticket())
    api.on('put', 'https://fake-s3.test/key?put', FakeResponse(200))
    api.on(
        'post',
        f'/todo/tasks/1234/attachments/{ATTACHMENT_ID}/complete',
        FakeResponse(400, {'detail': 'The upload did not complete correctly.'}),
    )
    api.on('post', f'/todo/attachments/{ATTACHMENT_ID}/cancel', FakeResponse(204))

    result = invoke('upload', 'local', '1234', str(path))

    assert result.exit_code == 1 and 'The upload did not complete correctly.' in result.output
    assert len(api.requests('post', f'/attachments/{ATTACHMENT_ID}/cancel')) == 1


def test_a_refused_start_has_nothing_to_cancel(api, tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'aaa')
    api.on('post', '/todo/tasks/1234/attachments', FakeResponse(402, {'detail': 'Storage paused'}))

    result = invoke('upload', 'local', '1234', str(path))

    assert result.exit_code == 1 and len(api.calls) == 1


def test_a_failed_cancel_is_only_a_warning(api, tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'aaa')
    api.on('post', '/todo/tasks/1234/attachments', ticket())
    api.on('put', 'https://fake-s3.test/key?put', FakeResponse(403))
    api.on(
        'post',
        f'/todo/attachments/{ATTACHMENT_ID}/cancel',
        FakeResponse(429, {'detail': 'Too many requests'}),
    )

    result = invoke('upload', 'local', '1234', str(path))

    assert result.exit_code == 1
    assert 'the upload to storage failed (403)' in result.output
    assert 'Could not cancel the upload' in result.output


# -- download --


def link(url='https://fake-s3.test/key?get', filename='contract.pdf'):
    return FakeResponse(
        200, {'url': url, 'disposition': 'attachment', 'filename': filename, 'expires_in': 300}
    )


def test_download_streams_to_a_part_file_then_renames(api, tmp_path):
    api.on('get', f'/todo/attachments/{ATTACHMENT_ID}/url', link())
    storage = FakeResponse(200, content=b'%PDF contents')
    api.on('get', 'https://fake-s3.test/key?get', storage)
    out = tmp_path / 'saved.pdf'

    result = invoke('download', 'local', ATTACHMENT_ID, '--out', str(out))

    assert result.exit_code == 0
    assert out.read_bytes() == b'%PDF contents'
    assert sorted(p.name for p in tmp_path.iterdir()) == ['.todo_token.local', 'saved.pdf']
    assert storage.closed
    asked, fetched = api.calls
    assert asked['params'] == {'disposition': 'attachment'}
    assert fetched['stream'] is True
    assert 'headers' not in fetched  # the API token is never sent to storage
    assert 'Wrote' in result.output


def test_download_defaults_to_the_files_name_in_a_folder(api, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    api.on(
        'get', f'/todo/attachments/{ATTACHMENT_ID}/url', link(filename='../../evil/contract.pdf')
    )
    api.on('get', 'https://fake-s3.test/key?get', FakeResponse(200, content=b'x'))
    folder = tmp_path / 'downloads'
    folder.mkdir()

    here = invoke('download', 'local', ATTACHMENT_ID)
    inside = invoke('download', 'local', ATTACHMENT_ID, '--out', str(folder), '--force')

    assert here.exit_code == 0 and inside.exit_code == 0
    assert (tmp_path / 'contract.pdf').read_bytes() == b'x'  # a path in the name is only a name
    assert (folder / 'contract.pdf').read_bytes() == b'x'


def test_download_original_asks_for_the_original_and_streams_it(api, tmp_path):
    api.on(
        'get',
        f'/todo/attachments/{ATTACHMENT_ID}/url',
        link(url='https://fake-s3.test/orig?get', filename='photo.png'),
    )
    storage = FakeResponse(200, content=b'original bytes')
    api.on('get', 'https://fake-s3.test/orig?get', storage)
    out = tmp_path / 'photo.png'

    result = invoke('download', 'local', ATTACHMENT_ID, '--original', '--out', str(out))

    assert result.exit_code == 0 and out.read_bytes() == b'original bytes'
    asked, fetched = api.calls
    assert asked['params'] == {'disposition': 'attachment', 'original': 'true'}
    assert 'headers' not in fetched  # the API token is never sent to storage
    assert sorted(p.name for p in tmp_path.iterdir()) == ['.todo_token.local', 'photo.png']


def test_download_original_refuses_to_overwrite_without_force(api, tmp_path):
    api.on(
        'get',
        f'/todo/attachments/{ATTACHMENT_ID}/url',
        link(url='https://fake-s3.test/orig?get', filename='photo.png'),
    )
    out = tmp_path / 'photo.png'
    out.write_bytes(b'mine')

    result = invoke('download', 'local', ATTACHMENT_ID, '--original', '--out', str(out))

    assert result.exit_code == 1 and 'already exists' in result.output
    assert out.read_bytes() == b'mine' and len(api.calls) == 1


def test_download_original_when_it_is_gone_says_why(api, tmp_path):
    api.on(
        'get',
        f'/todo/attachments/{ATTACHMENT_ID}/url',
        FakeResponse(400, {'detail': 'The original of this file is no longer kept.'}),
    )

    result = invoke('download', 'local', ATTACHMENT_ID, '--original', '--out', str(tmp_path / 'x'))

    assert result.exit_code == 1 and 'no longer kept' in flat(result)


def test_shrink_queues_it_and_says_how_to_look(api):
    api.on(
        'post',
        f'/todo/attachments/{ATTACHMENT_ID}/shrink',
        FakeResponse(200, {**DETAIL['attachments'][0], 'task': 1234, 'shrink': SHRINK_PENDING}),
    )

    result = invoke('shrink', 'local', ATTACHMENT_ID)

    assert result.exit_code == 0
    assert 'is being shrunk' in result.output and 'todo get local 1234' in flat(result)
    assert api.calls[0]['method'] == 'post'


def test_shrink_shows_the_refusal(api):
    api.on(
        'post',
        f'/todo/attachments/{ATTACHMENT_ID}/shrink',
        FakeResponse(400, {'detail': 'This file is already as small as it gets.'}),
    )

    result = invoke('shrink', 'local', ATTACHMENT_ID)

    assert result.exit_code == 1 and 'as small as it gets' in flat(result)


def test_shrink_undo_says_the_original_is_back(api):
    api.on(
        'post',
        f'/todo/attachments/{ATTACHMENT_ID}/shrink/undo',
        FakeResponse(
            200,
            {
                **DETAIL['attachments'][0],
                'filename': 'photo.png',
                'size_bytes': 4404019,
                'shrink': {**SHRUNK, 'state': 'undone', 'original_kept_until': None},
            },
        ),
    )

    result = invoke('shrink-undo', 'local', ATTACHMENT_ID)

    assert result.exit_code == 0
    assert 'The original is back: photo.png (4.2 MB).' in flat(result)


def test_shrink_undo_without_an_original(api):
    api.on(
        'post',
        f'/todo/attachments/{ATTACHMENT_ID}/shrink/undo',
        FakeResponse(400, {'detail': 'The original of this file is no longer kept.'}),
    )

    result = invoke('shrink-undo', 'local', ATTACHMENT_ID)

    assert result.exit_code == 1 and 'no longer kept' in flat(result)


def test_download_refuses_to_overwrite_without_force(api, tmp_path):
    out = tmp_path / 'saved.pdf'
    out.write_bytes(b'mine')
    api.on('get', f'/todo/attachments/{ATTACHMENT_ID}/url', link())
    api.on('get', 'https://fake-s3.test/key?get', FakeResponse(200, content=b'theirs'))

    refused = invoke('download', 'local', ATTACHMENT_ID, '--out', str(out))
    forced = invoke('download', 'local', ATTACHMENT_ID, '--out', str(out), '--force')

    assert refused.exit_code == 1 and 'already exists' in refused.output
    assert forced.exit_code == 0 and out.read_bytes() == b'theirs'


def test_a_dropped_connection_leaves_no_partial_file_and_keeps_the_old_one(api, tmp_path):
    import requests

    out = tmp_path / 'saved.pdf'
    out.write_bytes(b'old')
    storage = FakeResponse(200, content=b'abcdef')
    storage.fail_mid_stream = requests.exceptions.ChunkedEncodingError('reset by peer')
    api.on('get', f'/todo/attachments/{ATTACHMENT_ID}/url', link())
    api.on('get', 'https://fake-s3.test/key?get', storage)

    result = invoke('download', 'local', ATTACHMENT_ID, '--out', str(out), '--force')

    assert result.exit_code == 1 and 'reset by peer' in result.output
    assert out.read_bytes() == b'old'
    assert sorted(p.name for p in tmp_path.iterdir()) == ['.todo_token.local', 'saved.pdf']
    assert storage.closed


def test_download_when_storage_is_paused(api, tmp_path):
    api.on(
        'get',
        f'/todo/attachments/{ATTACHMENT_ID}/url',
        FakeResponse(402, {'detail': 'Storage is paused: top up your credits.'}),
    )

    result = invoke('download', 'local', ATTACHMENT_ID, '--out', str(tmp_path / 'x'))

    assert result.exit_code == 1 and '402: Storage is paused' in result.output


def test_download_when_storage_refuses(api, tmp_path):
    api.on('get', f'/todo/attachments/{ATTACHMENT_ID}/url', link())
    api.on('get', 'https://fake-s3.test/key?get', FakeResponse(403))

    result = invoke('download', 'local', ATTACHMENT_ID, '--out', str(tmp_path / 'x'))

    assert result.exit_code == 1 and 'The download failed (403)' in result.output
    assert not (tmp_path / 'x').exists()


def test_download_into_a_folder_that_does_not_exist(api, tmp_path):
    api.on('get', f'/todo/attachments/{ATTACHMENT_ID}/url', link())

    result = invoke('download', 'local', ATTACHMENT_ID, '--out', str(tmp_path / 'no' / 'x.pdf'))

    assert result.exit_code == 1 and 'Not a folder' in result.output
    assert len(api.calls) == 1  # nothing was fetched


def test_rename_file_sends_the_name_without_the_extension(api):
    api.on(
        'patch',
        f'/todo/attachments/{ATTACHMENT_ID}',
        FakeResponse(200, {'id': ATTACHMENT_ID, 'filename': 'Whiteboard notes.webp'}),
    )

    result = invoke('rename-file', 'local', ATTACHMENT_ID, 'Whiteboard', 'notes')

    assert result.exit_code == 0
    assert api.calls[0]['json'] == {'filename': 'Whiteboard notes'}
    assert 'Renamed to Whiteboard notes.webp.' in flat(result)


def test_rename_file_shows_a_refusal(api):
    api.on(
        'patch',
        f'/todo/attachments/{ATTACHMENT_ID}',
        FakeResponse(400, {'detail': 'filename: Give the file a name.'}),
    )

    result = invoke('rename-file', 'local', ATTACHMENT_ID, ' ')

    assert result.exit_code == 1 and 'Give the file a name.' in flat(result)


# -- saved filters --


SAVED = {
    'id': FILTER_ID,
    'name': 'Urgent home',
    'position': 1,
    'params': {},
    'summary': 'priority 1 · @Home',
    'created_at': '2026-10-01T09:00:00Z',
}


def test_filters_table(api):
    api.on(
        'get',
        '/todo/filters',
        FakeResponse(200, [SAVED, {**SAVED, 'id': 'b', 'name': 'All', 'summary': ''}]),
    )
    api.on('get', '/todo/filters/counts', FakeResponse(200, {FILTER_ID: 7, 'b': None}))

    result = invoke('filters', 'local')

    assert result.exit_code == 0
    assert 'Urgent home' in result.output and 'priority 1' in result.output
    assert FILTER_ID in result.output and 'all open tasks' in result.output
    rows = [line for line in result.output.splitlines() if 'Urgent home' in line or 'All' in line]
    assert any(' 7 ' in line for line in rows)  # the count, and a dash where it can't be told
    assert any(' - ' in line for line in rows)


def test_filters_without_counts_still_lists_them(api):
    api.on('get', '/todo/filters', FakeResponse(200, [SAVED]))
    api.on('get', '/todo/filters/counts', FakeResponse(405, {'detail': 'Method not allowed'}))

    result = invoke('filters', 'local')

    assert result.exit_code == 0 and 'Urgent home' in result.output


def test_filters_when_there_are_none(api):
    api.on('get', '/todo/filters', FakeResponse(200, []))

    assert 'No saved filters.' in invoke('filters', 'local').output


def test_filter_run_by_id_or_name(api):
    api.on('get', '/todo/filters', FakeResponse(200, [SAVED]))
    api.on('get', f'/todo/filters/{FILTER_ID}/tasks', FakeResponse(200, page(TASK)))

    by_id = invoke('filter-run', 'local', FILTER_ID, '--limit', '10')
    by_name = invoke('filter-run', 'local', 'URGENT   home', '--offset', '5')

    assert by_id.exit_code == 0 and by_name.exit_code == 0
    assert 'Pay rent' in by_id.output
    runs = api.requests('get', '/tasks')
    assert runs[0]['params'] == {'limit': 10, 'offset': 0}
    assert runs[1]['params'] == {'limit': 50, 'offset': 5}


def test_filter_run_of_an_unknown_filter(api):
    api.on('get', '/todo/filters', FakeResponse(200, [SAVED]))

    result = invoke('filter-run', 'local', 'nope')

    assert result.exit_code == 1 and 'No saved filter called "nope"' in result.output


# -- settings, inbox --


SETTINGS = {
    'default_due_time': '09:00:00',
    'default_reminder_minutes': 5,
    'default_reminder_channel': 'in_app',
    'snooze_minutes': 15,
    'muted_overdue': 'dimmed',
    'default_view': 'today',
    'sender_allowlist': ['me@example.com'],
    'shrink_new_images': True,
    'original_retention_days': 30,
    'tasks_created_this_month': 4,
    'free_tasks_per_month': 10,
    'task_price': 10,
    'creation_blocked': False,
    'stored_bytes': 2048,
    'storage_credits_per_day': '0.0001',
    'storage_frozen': False,
    'credits_balance': 1250,
    'max_attachment_bytes': 52428800,
    'max_attachments_per_task': 20,
}


def test_settings_shows_them(api):
    api.on('get', '/todo/settings', FakeResponse(200, SETTINGS))

    result = invoke('settings', 'local')

    assert result.exit_code == 0
    out = result.output
    assert 'Default due time' in out and '09:00' in out
    assert '5 minutes before (in_app)' in out and 'me@example.com' in out
    assert '4 (10 free, then 10 credits each)' in out and '2,048 bytes' in out
    assert 'Credits' in out and '1,250' in out
    assert '52,428,800 bytes' in out and 'Files per task' in out


def test_settings_shows_the_shrink_setting_and_how_long_originals_are_kept(api):
    api.on('get', '/todo/settings', FakeResponse(200, SETTINGS))

    out = flat(invoke('settings', 'local'))

    assert 'Shrink new images yes' in out and 'Originals kept (days) 30' in out

    api.on(
        'get',
        '/todo/settings',
        FakeResponse(200, {**SETTINGS, 'shrink_new_images': False, 'original_retention_days': 0}),
    )
    out = flat(invoke('settings', 'local'))

    assert 'Shrink new images no' in out and 'Originals kept (days) 0 (no undo)' in out


@pytest.mark.parametrize(
    ('flag', 'value'), [('--shrink-new-images', True), ('--no-shrink-new-images', False)]
)
def test_settings_sends_shrink_new_images(api, flag, value):
    api.on('patch', '/todo/settings', FakeResponse(200, {**SETTINGS, 'shrink_new_images': value}))

    result = invoke('settings', 'local', flag)

    assert result.exit_code == 0 and 'Saved.' in result.output
    assert api.calls[0]['json'] == {'shrink_new_images': value}


def test_settings_warns_about_a_block_and_a_frozen_storage(api):
    api.on(
        'get',
        '/todo/settings',
        FakeResponse(200, {**SETTINGS, 'creation_blocked': True, 'storage_frozen': True}),
    )

    out = invoke('settings', 'local').output

    assert 'blocked until a repeating task is paid for' in out and 'paused' in out


def test_settings_changes_are_sent_together(api):
    api.on('patch', '/todo/settings', FakeResponse(200, SETTINGS))

    result = invoke(
        'settings',
        'local',
        '--default-due-time',
        '8:30',
        '--default-reminder',
        '15',
        '--default-channel',
        'both',
    )

    assert result.exit_code == 0 and 'Saved.' in result.output
    assert api.calls[0]['json'] == {
        'default_due_time': '08:30',
        'default_reminder_minutes': 15,
        'default_reminder_channel': 'both',
    }


def test_settings_default_reminder_none(api):
    api.on(
        'patch', '/todo/settings', FakeResponse(200, {**SETTINGS, 'default_reminder_minutes': None})
    )

    result = invoke('settings', 'local', '--default-reminder', 'None')

    assert result.exit_code == 0
    assert api.calls[0]['json'] == {'default_reminder_minutes': None}
    assert 'none' in result.output


@pytest.mark.parametrize(
    'args',
    [
        ['--default-due-time', 'noon'],
        ['--default-reminder', 'soon'],
        ['--default-channel', 'sms'],
        ['--snooze', '30'],
        ['--muted-overdue', 'gone'],
        ['--default-view', 'closed'],
    ],
)
def test_settings_refuses_bad_values_before_calling(api, args):
    result = invoke('settings', 'local', *args)

    assert result.exit_code == 2 and api.calls == []


def test_settings_snooze(api):
    api.on('patch', '/todo/settings', FakeResponse(200, {**SETTINGS, 'snooze_minutes': 60}))

    result = invoke('settings', 'local', '--snooze', '60')

    assert result.exit_code == 0
    assert api.calls[0]['json'] == {'snooze_minutes': 60}
    assert 'Snooze for' in result.output and '1 hour' in result.output


def test_settings_muted_overdue(api):
    api.on('patch', '/todo/settings', FakeResponse(200, {**SETTINGS, 'muted_overdue': 'section'}))

    result = invoke('settings', 'local', '--muted-overdue', 'section')

    assert result.exit_code == 0
    assert api.calls[0]['json'] == {'muted_overdue': 'section'}
    assert 'Muted overdue on Today' in result.output and 'section' in result.output


def test_settings_default_view(api):
    api.on('patch', '/todo/settings', FakeResponse(200, {**SETTINGS, 'default_view': 'upcoming'}))

    result = invoke('settings', 'local', '--default-view', 'Upcoming')

    assert result.exit_code == 0
    assert api.calls[0]['json'] == {'default_view': 'upcoming'}
    assert 'Open To-do on' in result.output and 'Upcoming' in result.output


def test_settings_shows_muted_overdue(api):
    api.on('get', '/todo/settings', FakeResponse(200, SETTINGS))

    result = invoke('settings', 'local')

    assert result.exit_code == 0 and 'dimmed' in result.output


def test_inbox(api):
    api.on(
        'get',
        '/todo/inbox',
        FakeResponse(200, {'address': 'todo+abc12345@ziptrigo.com', 'sender_allowlist': []}),
    )

    result = invoke('inbox', 'local')

    assert 'Email tasks to: todo+abc12345@ziptrigo.com' in result.output
    assert 'Accepted senders: anyone' in result.output


def test_inbox_lists_the_recent_emails(api):
    api.on(
        'get',
        '/todo/inbox',
        FakeResponse(
            200,
            {
                'address': 'todo+abc12345@ziptrigo.com',
                'sender_allowlist': [],
                'recent_emails': [
                    {
                        'id': 'a',
                        'from_address': 'boss@work.test',
                        'sender_authenticated': True,
                        'subject': 'Pay rent',
                        'received_at': '2026-11-01T09:00:00Z',
                        'status': 'accepted',
                        'note': '1 of 2 files skipped: too large',
                        'task': 1500,
                    },
                    {
                        'id': 'b',
                        'from_address': 'spam@x.test',
                        'sender_authenticated': False,
                        'subject': 'Win [bold]now[/bold]',
                        'received_at': None,
                        'status': 'rejected_sender',
                        'note': '',
                        'task': None,
                    },
                ],
            },
        ),
    )

    out = invoke('inbox', 'local').output

    assert 'Recent emails' in out and 'boss@work.test' in out and '#1500' in out
    assert 'accepted' in out and 'rejected sender' in out
    assert 'Win [bold]now[/bold]' in out  # markup in a subject is shown as typed


def test_regenerate_asks_first(api):
    api.on(
        'post',
        '/todo/inbox/regenerate',
        FakeResponse(200, {'address': 'todo+new00000@ziptrigo.com', 'sender_allowlist': []}),
    )

    declined = invoke('regenerate', 'local', input='n\n')
    assert declined.exit_code == 1 and api.calls == []

    accepted = invoke('regenerate', 'local', input='y\n')
    forced = invoke('regenerate', 'local', '--yes')

    assert accepted.exit_code == 0 and forced.exit_code == 0
    assert 'Your new address: todo+new00000@ziptrigo.com' in accepted.output
    assert len(api.requests('post')) == 2


def test_regenerate_hourly_limit_says_when_to_retry(api):
    api.on(
        'post',
        '/todo/inbox/regenerate',
        FakeResponse(429, {'detail': 'Too many requests'}, headers={'Retry-After': '1800'}),
    )

    result = invoke('regenerate', 'local', '--yes')

    assert result.exit_code == 1 and 'try again in 30 minutes' in result.output
    assert len(api.calls) == 1  # an hourly rule is not slept on


def test_a_short_rate_limit_is_retried(api):
    api.on(
        'get',
        '/todo/tasks',
        [
            FakeResponse(429, {'detail': 'Slow down'}, headers={'Retry-After': '2'}),
            FakeResponse(200, page(TASK)),
        ],
    )

    result = invoke('list', 'local')

    assert result.exit_code == 0 and 'Pay rent' in result.output
    assert len(api.calls) == 2


def test_the_site_is_announced_on_stderr(api):
    api.on('get', '/todo/tasks', FakeResponse(200, page()))

    result = runner.invoke(todo.app, ['list', 'local'])

    assert 'Site: http://localhost:8000 (local)' in result.output


# -- projects and sections (issue #314) --

PROJECT_ID = '88888888-8888-8888-8888-888888888888'
SECTION_ID = '99999999-9999-9999-9999-999999999999'
PROJECT = {
    'id': PROJECT_ID,
    'name': 'Website relaunch',
    'color': '#5b8def',
    'description': '',
    'description_html': '',
    'position': 0,
    'archived_at': None,
    'open_count': 4,
    'closed_count': 1,
    'sections': [{'id': SECTION_ID, 'name': 'Design', 'position': 0}],
    'created_at': '2026-11-15T10:00:00Z',
}
FILED = {
    **TASK,
    'project': {
        'id': PROJECT_ID,
        'name': 'Website relaunch',
        'color': '#5b8def',
        'archived': False,
    },
    'section': {'id': SECTION_ID, 'name': 'Design'},
}


def test_projects_table(api):
    api.on('get', '/todo/projects', FakeResponse(200, [PROJECT]))

    result = invoke('projects', 'local')

    assert result.exit_code == 0
    assert api.calls[0]['params'] == {'archived': 'false'}
    row = next(line for line in result.output.splitlines() if 'Website relaunch' in line)
    assert 'Design' in row and PROJECT_ID in row and '4' in row


def test_projects_archived_and_all(api):
    api.on('get', '/todo/projects', FakeResponse(200, []))

    invoke('projects', 'local', '--archived')
    result = invoke('projects', 'local', '--all')

    assert [c['params'] for c in api.calls] == [{'archived': 'true'}, {'archived': 'all'}]
    assert 'No projects' in result.output


def test_project_add_joins_the_name(api):
    api.on('post', '/todo/projects', FakeResponse(201, PROJECT))

    result = invoke('project-add', 'local', 'Website', 'relaunch', '--color', '#5b8def')

    assert result.exit_code == 0
    assert api.calls[0]['json'] == {
        'name': 'Website relaunch',
        'color': '#5b8def',
        'description': '',
    }


def test_project_edit_by_name(api):
    api.on('get', '/todo/projects', FakeResponse(200, [PROJECT]))
    api.on('patch', f'/todo/projects/{PROJECT_ID}', FakeResponse(200, {**PROJECT, 'name': 'Site'}))

    result = invoke('project-edit', 'local', 'website RELAUNCH', '--name', 'Site')

    assert result.exit_code == 0
    assert api.requests('patch')[0]['json'] == {'name': 'Site'}
    assert invoke('project-edit', 'local', 'x').exit_code == 1


def test_an_unknown_project_stops_before_anything_is_sent(api):
    api.on('get', '/todo/projects', FakeResponse(200, [PROJECT]))

    result = invoke('add', 'local', 'New', '--project', 'Nope')

    assert result.exit_code == 1 and 'No project called "Nope"' in flat(result)
    assert api.requests('post') == []


def test_project_archive_asks_first_and_skips_an_archived_one(api):
    api.on('get', '/todo/projects', FakeResponse(200, [PROJECT]))
    api.on('post', f'/todo/projects/{PROJECT_ID}/archive', FakeResponse(200, PROJECT))

    declined = invoke('project-archive', 'local', PROJECT_ID, input='n\n')
    assert declined.exit_code != 0 and api.requests('post') == []

    assert invoke('project-archive', 'local', PROJECT_ID, '--yes').exit_code == 0
    assert len(api.requests('post')) == 1

    api.on('get', '/todo/projects', FakeResponse(200, [{**PROJECT, 'archived_at': '2026-11-15'}]))
    again = invoke('project-archive', 'local', PROJECT_ID, '--yes')
    assert 'already archived' in again.output and len(api.requests('post')) == 1


def test_project_unarchive_and_delete(api):
    archived = {**PROJECT, 'archived_at': '2026-11-15T10:00:00Z'}
    api.on('get', '/todo/projects', FakeResponse(200, [archived]))
    api.on('post', f'/todo/projects/{PROJECT_ID}/unarchive', FakeResponse(200, PROJECT))
    api.on('delete', f'/todo/projects/{PROJECT_ID}', FakeResponse(204))

    assert invoke('project-unarchive', 'local', 'website relaunch').exit_code == 0
    deleted = invoke('project-delete', 'local', 'website relaunch', '--yes')

    assert deleted.exit_code == 0 and len(api.requests('delete')) == 1


def test_section_commands(api):
    api.on('get', '/todo/projects', FakeResponse(200, [PROJECT]))
    base = f'/todo/projects/{PROJECT_ID}/sections'
    api.on('post', base, FakeResponse(201, PROJECT))
    api.on('patch', f'{base}/{SECTION_ID}', FakeResponse(200, PROJECT))
    api.on('delete', f'{base}/{SECTION_ID}', FakeResponse(204))

    assert invoke('section-add', 'local', PROJECT_ID, 'This', 'week').exit_code == 0
    assert invoke('section-rename', 'local', PROJECT_ID, 'design', 'Visuals').exit_code == 0
    assert invoke('section-delete', 'local', PROJECT_ID, 'Design', '--yes').exit_code == 0
    missing = invoke('section-delete', 'local', PROJECT_ID, 'Nope', '--yes')

    assert api.requests('post')[0]['json'] == {'name': 'This week'}
    assert api.requests('patch')[0]['json'] == {'name': 'Visuals'}
    assert missing.exit_code == 1 and 'has no section called "Nope"' in flat(missing)
    assert len(api.requests('delete')) == 1


def test_add_into_a_project_and_section(api):
    api.on('get', '/todo/projects', FakeResponse(200, [PROJECT]))
    api.on('post', '/todo/tasks', FakeResponse(201, {**FILED, 'parsed': None}))

    result = invoke(
        'add', 'local', 'Mockups', '--project', 'website relaunch', '--section', 'design'
    )

    assert result.exit_code == 0
    sent = api.requests('post')[0]['json']
    assert (sent['project'], sent['section']) == (PROJECT_ID, SECTION_ID)
    assert invoke('add', 'local', 'X', '--section', 'Design').exit_code != 0  # needs --project


def test_edit_project_and_section(api):
    api.on('get', '/todo/projects', FakeResponse(200, [PROJECT]))
    api.on('get', f'/todo/projects/{PROJECT_ID}', FakeResponse(200, PROJECT))
    api.on('get', '/todo/tasks/1234', FakeResponse(200, FILED))
    api.on('patch', '/todo/tasks/1234', FakeResponse(200, FILED))

    invoke('edit', 'local', '1234', '--project', PROJECT_ID, '--section', 'Design')
    invoke('edit', 'local', '1234', '--section', 'design')  # of the project it is in
    invoke('edit', 'local', '1234', '--no-section')
    invoke('edit', 'local', '1234', '--no-project')

    assert [c['json'] for c in api.requests('patch')] == [
        {'project': PROJECT_ID, 'section': SECTION_ID},
        {'section': SECTION_ID},
        {'section': None},
        {'project': None},
    ]
    assert invoke('edit', 'local', '1234', '--project', 'x', '--no-project').exit_code != 0


def test_edit_section_of_a_task_in_no_project(api):
    api.on('get', '/todo/tasks/1234', FakeResponse(200, {**TASK, 'project': None}))

    result = invoke('edit', 'local', '1234', '--section', 'Design')

    assert result.exit_code == 1 and 'is in no project' in flat(result)


def test_list_by_project_and_the_project_column(api):
    api.on('get', '/todo/projects', FakeResponse(200, [PROJECT]))
    page = {'count': 1, 'limit': 50, 'offset': 0, 'results': [FILED]}
    api.on('get', '/todo/tasks', FakeResponse(200, page))

    result = invoke(
        'list', 'local', '--project', 'Website relaunch', '--project', 'none', '--sort', 'manual'
    )

    assert result.exit_code == 0
    params = api.requests('get', '/todo/tasks')[0]['params']
    assert params['project'] == f'{PROJECT_ID},none' and params['sort'] == 'manual'
    assert 'Design' in flat(result) and 'Website' in flat(result)


def test_get_shows_the_project(api):
    api.on(
        'get',
        '/todo/tasks/1234',
        FakeResponse(200, {**FILED, 'attachments': [], 'referenced_by': []}),
    )
    api.on('get', '/todo/tasks/1234/comments', FakeResponse(200, []))

    result = invoke('get', 'local', '1234')

    assert 'Project: Website relaunch / Design' in flat(result)


# -- Exports: all the files of a range as zip files, and the quick workbook (issue #326) ---------

EXPORT_ID = '88888888-8888-8888-8888-888888888888'
STORAGE_URL = 'https://storage.test/part-1.zip?signed'
ZIP_BYTES = b'PK-the-first-zip-file'
XLSX_BYTES = b'PK-a-workbook'


def make_export(status='ready', parts=1, built=True, **fields) -> dict:
    export = {
        'id': EXPORT_ID,
        'status': status,
        'filters': {'summary': [], 'params': {}},
        'file_count': 3,
        'skipped_count': 0,
        'total_bytes': 70,
        'part_count': parts,
        'price_per_file': 3,
        'charged_credits': 9,
        'refunded_credits': 0,
        'parts': [
            {
                'number': n,
                'filename': f'task-files-2026-11-17-part-{n}.zip',
                'size_bytes': len(ZIP_BYTES),
                'file_count': 3,
                'built': built,
            }
            for n in range(1, parts + 1)
        ],
        'created_at': '2026-11-17T09:00:00Z',
        'ready_at': '2026-11-17T09:00:30Z' if status == 'ready' else None,
        'expires_at': '2026-12-17T09:00:30Z' if status == 'ready' else None,
    }
    export.update(fields)
    return export


def make_quote(**fields) -> dict:
    quote = {
        'file_count': 3,
        'total_bytes': 70,
        'part_count': 1,
        'price_per_file': 3,
        'cost': 9,
        'balance': 100,
        'affordable': True,
        'frozen': False,
        'retention_days': 30,
        'part_bytes': 100 * 1024 * 1024,
    }
    quote.update(fields)
    return quote


class FakeSite:
    """The export endpoints and the storage URL, as `requests.<method>` replacements. A route is a
    response, a list of responses (served in order, the last one repeated) or a function of the
    call's keyword arguments."""

    def __init__(self, monkeypatch, routes: dict):
        self.routes = routes
        self.calls: list[tuple[str, str, dict]] = []
        for method in ('get', 'post', 'delete'):
            monkeypatch.setattr(f'requests.{method}', self._handler(method))

    def _handler(self, method):
        def handle(url, **kwargs):
            key = (method, url.removeprefix(BASE) if url.startswith(BASE) else url)
            self.calls.append((method, key[1], kwargs))
            route = self.routes[key]
            if callable(route):
                return route(**kwargs)
            if isinstance(route, list):
                return route.pop(0) if len(route) > 1 else route[0]
            return route

        return handle

    def made(self, method, path) -> list[dict]:
        return [kw for m, p, kw in self.calls if (m, p) == (method, path)]


def ok(body, **kwargs):
    return FakeResponse(200, body, **kwargs)


def site_for_a_ready_export(monkeypatch, overrides: dict | None = None) -> FakeSite:
    routes = {
        ('post', '/exports/quote'): ok(make_quote()),
        ('post', '/exports'): FakeResponse(201, make_export('building', built=False)),
        ('get', f'/exports/{EXPORT_ID}'): [
            ok(make_export('building', built=False)),
            ok(make_export()),
        ],
        ('get', f'/exports/{EXPORT_ID}/parts/1/url'): ok(
            {
                'url': STORAGE_URL,
                'filename': 'task-files-2026-11-17-part-1.zip',
                'size_bytes': len(ZIP_BYTES),
                'expires_in': 900,
            }
        ),
        ('get', STORAGE_URL): lambda **kw: FakeResponse(200, content=ZIP_BYTES),
    }
    routes.update(overrides or {})
    return FakeSite(monkeypatch, routes)


@pytest.fixture
def wide_terminal(monkeypatch):
    """Rich wraps a long log line (a path, a message) at the terminal's width; keep it on one."""
    monkeypatch.setenv('COLUMNS', '400')


@pytest.mark.usefixtures('wide_terminal')
class TestExportFiles:
    def run(self, tmp_path, *args, input=None):
        return invoke('export-files', 'local', '--out', str(tmp_path), *args, input=input)

    def test_quotes_asks_creates_waits_and_downloads(self, token_file, tmp_path, monkeypatch):
        site = site_for_a_ready_export(monkeypatch)
        out = tmp_path / 'zips'

        result = invoke(
            'export-files',
            'local',
            '--out',
            str(out),
            '--range',
            'custom',
            '--from',
            '2026-01-01',
            '--to',
            '2026-12-31',
            input='y\n',
        )

        assert result.exit_code == 0, result.output
        selection = {'date_range': 'custom', 'date_from': '2026-01-01', 'date_to': '2026-12-31'}
        assert site.made('post', '/exports/quote')[0]['json'] == selection
        assert site.made('post', '/exports')[0]['json'] == {**selection, 'expected_cost': 9}
        assert 'This costs 9 credits. Continue?' in result.output
        assert '3 files (70 B) in 1 zip file of about 100.0 MB each' in result.output
        assert 'Cost: 9 credits (3 per file). Your balance is 100.' in result.output
        assert 'Charged 9 credits.' in result.output
        assert (out / 'task-files-2026-11-17-part-1.zip').read_bytes() == ZIP_BYTES
        assert sorted(p.name for p in out.iterdir()) == ['task-files-2026-11-17-part-1.zip']
        assert 'Downloaded 1 zip file' in result.output

    def test_it_waits_with_no_range_for_every_task(self, token_file, tmp_path, monkeypatch):
        site = site_for_a_ready_export(monkeypatch)

        assert self.run(tmp_path, '--yes').exit_code == 0

        assert site.made('post', '/exports/quote')[0]['json'] == {}
        assert site.made('post', '/exports')[0]['json'] == {}

    @pytest.mark.parametrize(
        ('typed', 'sent'),
        [
            ('this-month', 'this_month'),
            ('This_Year', 'this_year'),
            ('last-15-days', 'last_15_days'),
            ('LAST-30-DAYS', 'last_30_days'),
            ('this-quarter', 'this_quarter'),
            ('any', 'any'),
        ],
    )
    def test_the_range_is_sent_as_the_api_names_it(
        self, token_file, tmp_path, monkeypatch, typed, sent
    ):
        site = site_for_a_ready_export(monkeypatch)
        self.run(tmp_path, '--yes', '--range', typed)
        assert site.made('post', '/exports/quote')[0]['json'] == {'date_range': sent}

    def test_dates_alone_are_sent_without_a_range(self, token_file, tmp_path, monkeypatch):
        site = site_for_a_ready_export(monkeypatch)
        self.run(tmp_path, '--yes', '--from', '2026-01-01')
        assert site.made('post', '/exports/quote')[0]['json'] == {'date_from': '2026-01-01'}

    @pytest.mark.parametrize(
        ('args', 'message'),
        [
            (['--range', 'next-decade'], 'Choose --range any, last-15-days'),
            (['--range', 'this-month', '--from', '2026-01-01'], 'go with --range custom'),
            (['--range', 'any', '--to', '2026-01-01'], 'go with --range custom'),
        ],
    )
    def test_a_bad_range_fails_before_any_request(
        self, token_file, tmp_path, monkeypatch, args, message
    ):
        site = site_for_a_ready_export(monkeypatch)

        result = self.run(tmp_path, *args)

        assert result.exit_code == 1 and message in result.output
        assert site.calls == []

    def test_the_api_token_goes_to_the_site_and_never_to_storage(
        self, token_file, tmp_path, monkeypatch
    ):
        site = site_for_a_ready_export(monkeypatch)

        self.run(tmp_path, '--yes')

        for kwargs in site.made('post', '/exports') + site.made('get', f'/exports/{EXPORT_ID}'):
            assert kwargs['headers'] == {'Authorization': 'Bearer tok'}
        (storage_call,) = site.made('get', STORAGE_URL)
        assert 'headers' not in storage_call
        assert storage_call['stream'] is True

    def test_yes_skips_the_question_and_sends_no_expected_cost(
        self, token_file, tmp_path, monkeypatch
    ):
        site = site_for_a_ready_export(monkeypatch)

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 0, result.output
        assert 'Continue?' not in result.output
        assert 'expected_cost' not in site.made('post', '/exports')[0]['json']

    def test_declining_creates_nothing(self, token_file, tmp_path, monkeypatch):
        site = site_for_a_ready_export(monkeypatch)

        result = self.run(tmp_path, input='n\n')

        assert result.exit_code == 1
        assert 'nothing was charged' in result.output
        assert site.made('post', '/exports') == []

    def test_a_free_export_asks_nothing_and_confirms_zero(self, token_file, tmp_path, monkeypatch):
        site = site_for_a_ready_export(
            monkeypatch, {('post', '/exports/quote'): ok(make_quote(cost=0, price_per_file=0))}
        )

        result = self.run(tmp_path)

        assert result.exit_code == 0, result.output
        assert 'Continue?' not in result.output
        assert site.made('post', '/exports')[0]['json']['expected_cost'] == 0

    @pytest.mark.parametrize(
        ('quote', 'message'),
        [
            (make_quote(file_count=0, cost=0), 'There are no files to download in this range'),
            (make_quote(frozen=True), 'Storage is paused until you add credits'),
            (make_quote(affordable=False, balance=5), 'balance is 5'),
        ],
    )
    def test_a_quote_that_cannot_go_ahead_stops_before_asking(
        self, token_file, tmp_path, monkeypatch, quote, message
    ):
        site = site_for_a_ready_export(monkeypatch, {('post', '/exports/quote'): ok(quote)})

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 1 and message in result.output
        assert site.made('post', '/exports') == []

    def test_nothing_to_download_points_at_the_xlsx(self, token_file, tmp_path, monkeypatch):
        site_for_a_ready_export(
            monkeypatch, {('post', '/exports/quote'): ok(make_quote(file_count=0, cost=0))}
        )
        result = self.run(tmp_path, '--yes')
        assert 'todo export-xlsx local --out tasks.xlsx' in result.output

    def test_a_file_as_the_folder_fails_before_any_request(self, token_file, tmp_path, monkeypatch):
        site = site_for_a_ready_export(monkeypatch)
        a_file = tmp_path / 'file'
        a_file.write_text('x')

        result = invoke('export-files', 'local', '--out', str(a_file))

        assert result.exit_code == 1 and 'Not a folder' in result.output
        assert site.calls == []

    @pytest.mark.parametrize(
        ('response', 'message'),
        [
            (
                FakeResponse(409, {'detail': 'An export is already being prepared.'}),
                'An export is already being prepared',
            ),
            (
                FakeResponse(409, {'detail': 'The cost changed: it is now 12 credits.'}),
                'The cost changed since it was quoted',
            ),
            (FakeResponse(402, {'detail': 'Insufficient credits'}), 'top up your credits'),
            (FakeResponse(429, {'detail': 'Slow down'}, headers={'Retry-After': '3000'}), '50 min'),
            (FakeResponse(400, {'detail': 'No files in this range'}), 'No files in this range'),
        ],
    )
    def test_a_refusal_when_creating_is_shown_and_nothing_is_downloaded(
        self, token_file, tmp_path, monkeypatch, response, message
    ):
        site = site_for_a_ready_export(monkeypatch, {('post', '/exports'): response})

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 1 and message in result.output
        assert site.made('get', STORAGE_URL) == []

    def test_a_409_points_at_the_exports_list(self, token_file, tmp_path, monkeypatch):
        site_for_a_ready_export(
            monkeypatch, {('post', '/exports'): FakeResponse(409, {'detail': 'Busy.'})}
        )
        output = self.run(tmp_path, '--yes').output
        # The API's own full stop is not doubled before the CLI's advice.
        assert '409: Busy. Check `todo exports local`, then try again.' in output
        assert '..' not in output

    def test_a_changed_cost_says_to_run_it_again_in_the_clis_words(
        self, token_file, tmp_path, monkeypatch
    ):
        changed = FakeResponse(
            409,
            {
                'detail': 'The cost changed: it is now 12 credits. Send expected_cost=12 to confirm it.'
            },
        )
        site = site_for_a_ready_export(monkeypatch, {('post', '/exports'): changed})

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 1
        assert 'The cost changed since it was quoted, so nothing was charged.' in result.output
        assert 'Run the command again to see the new quote.' in result.output
        assert 'expected_cost' not in result.output and '..' not in result.output
        assert 'todo exports' not in result.output
        assert site.made('get', STORAGE_URL) == []

    def test_ctrl_c_while_downloading_says_how_to_fetch_it_later(
        self, token_file, tmp_path, monkeypatch
    ):
        interrupted = FakeResponse(200, content=ZIP_BYTES)
        interrupted.fail_mid_stream = KeyboardInterrupt()
        site_for_a_ready_export(monkeypatch, {('get', STORAGE_URL): interrupted})
        out = tmp_path / 'my zips'

        result = invoke('export-files', 'local', '--out', str(out), '--yes')

        assert result.exit_code == 130
        assert 'Stopped downloading' in result.output and 'paid for' in result.output
        assert f"todo export-download local {EXPORT_ID} --out '" in result.output
        assert list(out.iterdir()) == []  # no cut-off file left behind

    def test_it_reports_the_progress_while_waiting(self, token_file, tmp_path, monkeypatch):
        building = make_export('building', parts=3, built=False)
        halfway = make_export('building', parts=3, built=False)
        halfway['parts'][1]['built'] = True
        site_for_a_ready_export(
            monkeypatch,
            {
                ('get', f'/exports/{EXPORT_ID}'): [
                    ok(building),
                    ok(halfway),
                    ok(make_export(parts=1)),
                ]
            },
        )

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 0, result.output
        assert 'Written so far: 0 of 3 zip files' in result.output
        assert 'Written so far: 1 of 3 zip files' in result.output

    def test_a_failed_export_is_reported_with_its_refund(self, token_file, tmp_path, monkeypatch):
        failed = make_export('failed', built=False, refunded_credits=9, parts=1)
        failed['parts'] = []
        site = site_for_a_ready_export(monkeypatch, {('get', f'/exports/{EXPORT_ID}'): ok(failed)})

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 1
        assert 'failed and 9 credits were refunded' in result.output
        assert site.made('get', STORAGE_URL) == []

    def test_ctrl_c_stops_waiting_and_says_how_to_fetch_it_later(
        self, token_file, tmp_path, monkeypatch
    ):
        site_for_a_ready_export(
            monkeypatch,
            {('get', f'/exports/{EXPORT_ID}'): ok(make_export('building', built=False))},
        )

        def interrupt(seconds):
            raise KeyboardInterrupt

        monkeypatch.setattr(todo.time, 'sleep', interrupt)

        result = invoke('export-files', 'local', '--out', str(tmp_path / 'my zips'), '--yes')

        assert result.exit_code == 130
        assert 'Stopped waiting' in result.output
        assert f"todo export-download local {EXPORT_ID} --out '" in result.output

    def test_it_gives_up_waiting_after_the_time_it_was_given(
        self, token_file, tmp_path, monkeypatch
    ):
        site = site_for_a_ready_export(
            monkeypatch,
            {('get', f'/exports/{EXPORT_ID}'): ok(make_export('building', built=False))},
        )

        result = self.run(tmp_path, '--yes', '--wait', '0.05')

        assert result.exit_code == 1
        assert 'Still not ready after 3 seconds' in result.output
        assert f'todo export-download local {EXPORT_ID}' in result.output
        assert site.made('get', STORAGE_URL) == []

    def test_a_dropped_poll_is_tried_again(self, token_file, tmp_path, monkeypatch):
        calls = {'n': 0}

        def poll(**kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                raise requests.exceptions.ConnectionError('network down')
            return ok(make_export())

        site_for_a_ready_export(monkeypatch, {('get', f'/exports/{EXPORT_ID}'): poll})

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 0, result.output
        assert 'trying again' in result.output

    @pytest.mark.parametrize('status', [502, 503, 429])
    def test_a_transient_answer_while_waiting_is_tried_again(
        self, token_file, tmp_path, monkeypatch, status
    ):
        answers = [
            FakeResponse(status, {'detail': 'busy'}, headers={'Retry-After': '3600'}),
            ok(make_export()),
        ]
        site_for_a_ready_export(monkeypatch, {('get', f'/exports/{EXPORT_ID}'): answers})

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 0, result.output
        assert f'The site answered {status}' in result.output and 'trying again' in result.output

    def test_a_site_that_keeps_failing_ends_with_the_fetch_hint(
        self, token_file, tmp_path, monkeypatch
    ):
        site_for_a_ready_export(
            monkeypatch,
            {('get', f'/exports/{EXPORT_ID}'): FakeResponse(503, {'detail': 'down'})},
        )

        result = self.run(tmp_path, '--yes', '--wait', '0.05')

        assert result.exit_code == 1
        assert f'todo export-download local {EXPORT_ID}' in result.output

    def test_another_error_while_waiting_prints_the_fetch_hint(
        self, token_file, tmp_path, monkeypatch
    ):
        site_for_a_ready_export(
            monkeypatch,
            {('get', f'/exports/{EXPORT_ID}'): FakeResponse(401, {'detail': 'Invalid token'})},
        )

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 1
        assert f'todo export-download local {EXPORT_ID}' in result.output

    def test_the_wait_backs_off(self, token_file, tmp_path, monkeypatch):
        slept: list[float] = []
        monkeypatch.setattr(todo.time, 'sleep', lambda s: slept.append(s))
        building = ok(make_export('building', built=False))
        site_for_a_ready_export(
            monkeypatch,
            {('get', f'/exports/{EXPORT_ID}'): [building] * 12 + [ok(make_export())]},
        )

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 0, result.output
        assert slept[0] == 3 and slept == sorted(slept) and max(slept) == 15

    def test_a_folder_with_zip_files_is_refused_before_anything_is_quoted_or_charged(
        self, token_file, tmp_path, monkeypatch
    ):
        site = site_for_a_ready_export(monkeypatch)
        existing = tmp_path / 'task-files-2026-11-17-part-1.zip'
        existing.write_bytes(ZIP_BYTES)

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 1
        assert 'Nothing was charged' in result.output and '--force' in result.output
        assert site.made('post', '/exports/quote') == [] and site.made('post', '/exports') == []
        assert existing.read_bytes() == ZIP_BYTES

    def test_receipts_zip_files_in_the_folder_are_not_a_clash(
        self, token_file, tmp_path, monkeypatch
    ):
        site_for_a_ready_export(monkeypatch)
        (tmp_path / 'receipts-2026-11-17.zip').write_bytes(b'not ours')
        assert self.run(tmp_path, '--yes').exit_code == 0

    def test_a_clash_that_appears_after_creation_says_the_export_is_paid_for(
        self, token_file, tmp_path, monkeypatch
    ):
        existing = tmp_path / 'task-files-2026-11-17-part-1.zip'

        def poll(**kwargs):
            existing.write_bytes(b'something else entirely')  # made while waiting
            return ok(make_export())

        site = site_for_a_ready_export(monkeypatch, {('get', f'/exports/{EXPORT_ID}'): poll})

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 1
        assert 'paid for and ready' in result.output
        assert f'export-download local {EXPORT_ID}' in result.output
        assert existing.read_bytes() == b'something else entirely'
        assert site.made('get', STORAGE_URL) == []

    def test_force_replaces_it(self, token_file, tmp_path, monkeypatch):
        site_for_a_ready_export(monkeypatch)
        existing = tmp_path / 'task-files-2026-11-17-part-1.zip'
        existing.write_bytes(b'something else entirely')

        result = self.run(tmp_path, '--yes', '--force')

        assert result.exit_code == 0, result.output
        assert existing.read_bytes() == ZIP_BYTES

    def test_files_that_vanished_are_mentioned(self, token_file, tmp_path, monkeypatch):
        site_for_a_ready_export(
            monkeypatch,
            {
                ('get', f'/exports/{EXPORT_ID}'): ok(
                    make_export(skipped_count=1, refunded_credits=3)
                )
            },
        )
        result = self.run(tmp_path, '--yes')
        assert result.exit_code == 0
        assert '1 file(s) had vanished' in result.output and '3 credits refunded' in result.output

    def test_it_needs_a_login(self, logged_out):
        assert invoke('export-files', 'local').exit_code != 0


@pytest.mark.usefixtures('wide_terminal')
class TestExportDownload:
    def run(self, tmp_path, *args):
        return invoke('export-download', 'local', EXPORT_ID, '--out', str(tmp_path), *args)

    def test_a_ready_export_is_downloaded(self, token_file, tmp_path, monkeypatch):
        site = site_for_a_ready_export(
            monkeypatch, {('get', f'/exports/{EXPORT_ID}'): ok(make_export())}
        )

        result = self.run(tmp_path / 'z')

        assert result.exit_code == 0, result.output
        assert (tmp_path / 'z' / 'task-files-2026-11-17-part-1.zip').read_bytes() == ZIP_BYTES
        assert site.made('post', '/exports') == []  # nothing is created or charged

    def test_ctrl_c_while_downloading_says_how_to_fetch_it_later(
        self, token_file, tmp_path, monkeypatch
    ):
        interrupted = FakeResponse(200, content=ZIP_BYTES)
        interrupted.fail_mid_stream = KeyboardInterrupt()
        site_for_a_ready_export(
            monkeypatch,
            {
                ('get', f'/exports/{EXPORT_ID}'): ok(make_export()),
                ('get', STORAGE_URL): interrupted,
            },
        )

        result = self.run(tmp_path / 'z')

        assert result.exit_code == 130
        assert 'Stopped downloading' in result.output
        assert f'todo export-download local {EXPORT_ID} --out' in result.output
        assert list((tmp_path / 'z').iterdir()) == []

    def test_it_waits_for_one_still_being_prepared(self, token_file, tmp_path, monkeypatch):
        site = site_for_a_ready_export(monkeypatch)

        result = self.run(tmp_path)

        assert result.exit_code == 0, result.output
        assert 'Preparing your zip files' in result.output
        assert len(site.made('get', f'/exports/{EXPORT_ID}')) == 2  # the first look, one poll
        assert (tmp_path / 'task-files-2026-11-17-part-1.zip').exists()

    def test_a_file_that_is_already_complete_is_skipped(self, token_file, tmp_path, monkeypatch):
        site = site_for_a_ready_export(
            monkeypatch, {('get', f'/exports/{EXPORT_ID}'): ok(make_export())}
        )
        (tmp_path / 'task-files-2026-11-17-part-1.zip').write_bytes(ZIP_BYTES)

        result = self.run(tmp_path)

        assert result.exit_code == 0, result.output
        assert 'already downloaded, skipped' in result.output
        assert site.made('get', STORAGE_URL) == []

    def test_a_file_of_another_size_is_refused_without_force(
        self, token_file, tmp_path, monkeypatch
    ):
        site = site_for_a_ready_export(
            monkeypatch, {('get', f'/exports/{EXPORT_ID}'): ok(make_export())}
        )
        existing = tmp_path / 'task-files-2026-11-17-part-1.zip'
        existing.write_bytes(b'other')

        result = self.run(tmp_path)

        assert result.exit_code == 1 and 'Use --force' in result.output
        assert existing.read_bytes() == b'other' and site.made('get', STORAGE_URL) == []

    def test_force_downloads_again_even_if_complete(self, token_file, tmp_path, monkeypatch):
        site = site_for_a_ready_export(
            monkeypatch, {('get', f'/exports/{EXPORT_ID}'): ok(make_export())}
        )
        (tmp_path / 'task-files-2026-11-17-part-1.zip').write_bytes(ZIP_BYTES)

        result = self.run(tmp_path, '--force')

        assert result.exit_code == 0 and len(site.made('get', STORAGE_URL)) == 1

    def test_an_interrupted_run_is_finished_by_running_it_again(
        self, token_file, tmp_path, monkeypatch
    ):
        export = make_export(parts=2)
        export['parts'][1]['filename'] = 'task-files-2026-11-17-part-2.zip'
        urls = {n: f'https://storage.test/part-{n}.zip' for n in (1, 2)}
        routes = {('get', f'/exports/{EXPORT_ID}'): ok(export)}
        for n in (1, 2):
            routes[('get', f'/exports/{EXPORT_ID}/parts/{n}/url')] = ok(
                {
                    'url': urls[n],
                    'filename': f'task-files-2026-11-17-part-{n}.zip',
                    'size_bytes': len(ZIP_BYTES),
                    'expires_in': 900,
                }
            )
        broken = FakeResponse(200, content=ZIP_BYTES)
        broken.fail_mid_stream = requests.exceptions.ChunkedEncodingError('reset by peer')
        routes[('get', urls[1])] = lambda **kw: FakeResponse(200, content=ZIP_BYTES)
        routes[('get', urls[2])] = lambda **kw: broken
        FakeSite(monkeypatch, routes)

        first = self.run(tmp_path)

        assert first.exit_code == 1
        assert '1 of 2 zip files failed' in first.output and 'reset by peer' in first.output
        assert (tmp_path / 'task-files-2026-11-17-part-1.zip').exists()
        assert not (tmp_path / 'task-files-2026-11-17-part-2.zip').exists()
        assert not list(tmp_path.glob('.task-files-*.part'))  # no cut-off file left behind

        routes[('get', urls[2])] = lambda **kw: FakeResponse(200, content=ZIP_BYTES)
        second = self.run(tmp_path)

        assert second.exit_code == 0, second.output
        assert (tmp_path / 'task-files-2026-11-17-part-2.zip').read_bytes() == ZIP_BYTES

    def test_a_download_of_the_wrong_size_is_not_kept(self, token_file, tmp_path, monkeypatch):
        site_for_a_ready_export(
            monkeypatch,
            {
                ('get', f'/exports/{EXPORT_ID}'): ok(make_export()),
                ('get', STORAGE_URL): lambda **kw: FakeResponse(200, content=b'PK-short'),
            },
        )

        result = self.run(tmp_path)

        assert result.exit_code == 1
        assert 'received 8 bytes, expected 21' in result.output
        assert sorted(p.name for p in tmp_path.iterdir()) == ['.todo_token.local']

    def test_a_storage_error_is_reported(self, token_file, tmp_path, monkeypatch):
        site_for_a_ready_export(
            monkeypatch,
            {
                ('get', f'/exports/{EXPORT_ID}'): ok(make_export()),
                ('get', STORAGE_URL): FakeResponse(403, text='expired'),
            },
        )
        result = self.run(tmp_path)
        assert result.exit_code == 1 and 'storage failed (403)' in result.output

    def test_a_refused_url_is_reported_with_the_apis_message(
        self, token_file, tmp_path, monkeypatch
    ):
        site_for_a_ready_export(
            monkeypatch,
            {
                ('get', f'/exports/{EXPORT_ID}'): ok(make_export()),
                ('get', f'/exports/{EXPORT_ID}/parts/1/url'): FakeResponse(
                    402, {'detail': 'Storage is paused: top up your credits.'}
                ),
            },
        )
        result = self.run(tmp_path)
        assert result.exit_code == 1 and 'Storage is paused' in result.output

    @pytest.mark.parametrize('status', ['failed', 'expired'])
    def test_an_ended_export_has_nothing_to_download(
        self, token_file, tmp_path, monkeypatch, status
    ):
        ended = make_export(status)
        ended['parts'] = []
        site_for_a_ready_export(monkeypatch, {('get', f'/exports/{EXPORT_ID}'): ok(ended)})

        result = self.run(tmp_path)

        assert result.exit_code == 1 and f'is {status}' in result.output

    def test_an_unknown_export_is_the_apis_404(self, token_file, tmp_path, monkeypatch):
        site_for_a_ready_export(
            monkeypatch,
            {('get', f'/exports/{EXPORT_ID}'): FakeResponse(404, {'detail': 'Not Found'})},
        )
        result = self.run(tmp_path)
        assert result.exit_code == 1 and '404' in result.output


@pytest.mark.usefixtures('wide_terminal')
class TestExportListGetDelete:
    def test_exports_lists_them(self, token_file, monkeypatch):
        site = FakeSite(
            monkeypatch,
            {
                ('get', '/exports'): ok(
                    {'count': 3, 'limit': 1, 'offset': 0, 'results': [make_export()]}
                )
            },
        )

        result = invoke('exports', 'local', '--limit', '1')

        assert result.exit_code == 0, result.output
        assert site.made('get', '/exports')[0]['params'] == {'limit': 1, 'offset': 0}
        assert EXPORT_ID in result.output and 'ready' in result.output
        assert 'Use --offset 1 to see more' in result.output

    def test_exports_with_none(self, token_file, monkeypatch):
        FakeSite(
            monkeypatch,
            {('get', '/exports'): ok({'count': 0, 'limit': 20, 'offset': 0, 'results': []})},
        )
        result = invoke('exports', 'local')
        assert result.exit_code == 0 and 'No exports' in result.output

    def test_export_get_shows_everything_and_the_parts(self, token_file, monkeypatch):
        export = make_export(skipped_count=1, refunded_credits=3)
        export['filters']['summary'] = ['Task created: from Jan 1, 2026 [red]x[/red]']
        FakeSite(monkeypatch, {('get', f'/exports/{EXPORT_ID}'): ok(export)})

        result = invoke('export-get', 'local', EXPORT_ID)

        assert result.exit_code == 0, result.output
        out = result.output
        assert 'Status: ready' in out and 'Charged: 9 credits' in out
        assert 'Refunded: 3 credits' in out and '1 left out' in out
        assert 'Task created: from Jan 1, 2026 [red]x[/red]' in out  # shown as typed
        assert 'task-files-2026-11-17-part-1.zip' in out
        assert 'Expires: 2026-12-17T09:00:30Z' in out

    def test_export_get_of_every_task(self, token_file, monkeypatch):
        FakeSite(monkeypatch, {('get', f'/exports/{EXPORT_ID}'): ok(make_export())})
        result = invoke('export-get', 'local', EXPORT_ID)
        assert 'Selection: every task' in result.output

    def test_export_get_of_another_users_is_a_404(self, token_file, monkeypatch):
        FakeSite(
            monkeypatch,
            {('get', f'/exports/{EXPORT_ID}'): FakeResponse(404, {'detail': 'Not Found'})},
        )
        result = invoke('export-get', 'local', EXPORT_ID)
        assert result.exit_code == 1 and '404' in result.output

    def test_export_delete_asks_first(self, token_file, monkeypatch):
        site = FakeSite(monkeypatch, {('delete', f'/exports/{EXPORT_ID}'): FakeResponse(204)})

        declined = invoke('export-delete', 'local', EXPORT_ID, input='n\n')
        assert declined.exit_code == 1 and site.made('delete', f'/exports/{EXPORT_ID}') == []

        accepted = invoke('export-delete', 'local', EXPORT_ID, input='y\n')
        assert accepted.exit_code == 0 and 'Deleted.' in accepted.output
        assert len(site.made('delete', f'/exports/{EXPORT_ID}')) == 1

    def test_export_delete_yes_skips_the_question(self, token_file, monkeypatch):
        site = FakeSite(monkeypatch, {('delete', f'/exports/{EXPORT_ID}'): FakeResponse(204)})
        result = invoke('export-delete', 'local', EXPORT_ID, '--yes')
        assert result.exit_code == 0 and len(site.calls) == 1

    def test_export_delete_while_building_shows_the_409(self, token_file, monkeypatch):
        FakeSite(
            monkeypatch,
            {
                ('delete', f'/exports/{EXPORT_ID}'): FakeResponse(
                    409, {'detail': 'This export is still being prepared.'}
                )
            },
        )
        result = invoke('export-delete', 'local', EXPORT_ID, '--yes')
        assert result.exit_code == 1 and 'still being prepared' in result.output

    def test_they_need_a_login(self, logged_out):
        for args in (['exports', 'local'], ['export-get', 'local', EXPORT_ID]):
            assert invoke(*args).exit_code == 1
        assert invoke('export-delete', 'local', EXPORT_ID, '--yes').exit_code == 1


@pytest.mark.usefixtures('wide_terminal')
class TestExportXlsx:
    HEADERS = {'Content-Disposition': 'attachment; filename="tasks-2026-11-17.xlsx"'}

    def site(self, monkeypatch, response=None) -> FakeSite:
        return FakeSite(
            monkeypatch,
            {
                ('get', '/export.xlsx'): response
                or FakeResponse(200, content=XLSX_BYTES, headers=self.HEADERS)
            },
        )

    def test_writes_the_workbook(self, token_file, tmp_path, monkeypatch):
        site = self.site(monkeypatch)
        out = tmp_path / 'tasks.xlsx'

        result = invoke('export-xlsx', 'local', '--out', str(out))

        assert result.exit_code == 0, result.output
        assert out.read_bytes() == XLSX_BYTES
        assert f'Wrote {out} ({len(XLSX_BYTES):,} bytes).' in result.output
        (call,) = site.made('get', '/export.xlsx')
        assert call['params'] == {} and call['stream'] is True
        assert call['headers'] == {'Authorization': 'Bearer tok'}
        assert not list(tmp_path.glob('.*.part'))

    def test_the_range_is_sent(self, token_file, tmp_path, monkeypatch):
        site = self.site(monkeypatch)

        result = invoke(
            'export-xlsx',
            'local',
            '--out',
            str(tmp_path / 't.xlsx'),
            '--range',
            'custom',
            '--from',
            '2026-07-01',
            '--to',
            '2026-09-30',
        )

        assert result.exit_code == 0, result.output
        assert site.made('get', '/export.xlsx')[0]['params'] == {
            'date_range': 'custom',
            'date_from': '2026-07-01',
            'date_to': '2026-09-30',
        }

    def test_a_preset_is_sent_as_the_api_names_it(self, token_file, tmp_path, monkeypatch):
        site = self.site(monkeypatch)
        invoke('export-xlsx', 'local', '--out', str(tmp_path / 't.xlsx'), '--range', 'this-year')
        assert site.made('get', '/export.xlsx')[0]['params'] == {'date_range': 'this_year'}

    def test_a_bad_range_fails_before_any_request(self, token_file, tmp_path, monkeypatch):
        site = self.site(monkeypatch)

        result = invoke(
            'export-xlsx', 'local', '--out', str(tmp_path / 't.xlsx'), '--range', 'sometime'
        )

        assert result.exit_code == 1 and 'Choose --range' in result.output
        assert site.calls == []

    def test_an_existing_file_is_refused_before_the_request(
        self, token_file, tmp_path, monkeypatch
    ):
        site = self.site(monkeypatch)
        out = tmp_path / 'tasks.xlsx'
        out.write_bytes(b'mine')

        result = invoke('export-xlsx', 'local', '--out', str(out))

        assert result.exit_code == 1 and 'Use --force' in result.output
        assert out.read_bytes() == b'mine' and site.calls == []

    def test_force_replaces_it(self, token_file, tmp_path, monkeypatch):
        self.site(monkeypatch)
        out = tmp_path / 'tasks.xlsx'
        out.write_bytes(b'mine')

        assert invoke('export-xlsx', 'local', '--out', str(out), '--force').exit_code == 0
        assert out.read_bytes() == XLSX_BYTES

    def test_a_folder_gets_the_file_name_the_site_gave(self, token_file, tmp_path, monkeypatch):
        self.site(monkeypatch)

        result = invoke('export-xlsx', 'local', '--out', str(tmp_path))

        assert result.exit_code == 0, result.output
        assert (tmp_path / 'tasks-2026-11-17.xlsx').read_bytes() == XLSX_BYTES

    def test_a_file_in_the_folder_is_refused_without_force(self, token_file, tmp_path, monkeypatch):
        self.site(monkeypatch)
        (tmp_path / 'tasks-2026-11-17.xlsx').write_bytes(b'mine')

        result = invoke('export-xlsx', 'local', '--out', str(tmp_path))

        assert result.exit_code == 1 and 'Use --force' in result.output
        assert (tmp_path / 'tasks-2026-11-17.xlsx').read_bytes() == b'mine'

    def test_a_missing_folder_fails_before_the_request(self, token_file, tmp_path, monkeypatch):
        site = self.site(monkeypatch)

        result = invoke('export-xlsx', 'local', '--out', str(tmp_path / 'nope' / 't.xlsx'))

        assert result.exit_code == 1 and 'Not a folder' in result.output
        assert site.calls == []

    @pytest.mark.parametrize(
        ('response', 'message'),
        [
            (FakeResponse(400, {'detail': 'date_from must be a date like 2026-10-09.'}), '400'),
            (FakeResponse(401, {'detail': 'Invalid token'}), 'login'),
            (FakeResponse(429, {'detail': 'Slow down'}, headers={'Retry-After': '3000'}), '50 min'),
        ],
    )
    def test_an_error_writes_no_file(self, token_file, tmp_path, monkeypatch, response, message):
        self.site(monkeypatch, response)
        out = tmp_path / 'tasks.xlsx'

        result = invoke('export-xlsx', 'local', '--out', str(out), '--from', 'x')

        assert result.exit_code == 1 and message in result.output
        assert sorted(p.name for p in tmp_path.iterdir()) == ['.todo_token.local']

    def test_a_mid_stream_failure_leaves_no_partial_file(self, token_file, tmp_path, monkeypatch):
        broken = FakeResponse(200, content=XLSX_BYTES, headers=self.HEADERS)
        broken.fail_mid_stream = requests.exceptions.ChunkedEncodingError('reset by peer')
        self.site(monkeypatch, broken)
        out = tmp_path / 'tasks.xlsx'

        result = invoke('export-xlsx', 'local', '--out', str(out))

        assert result.exit_code == 1 and 'nothing written' in result.output
        assert sorted(p.name for p in tmp_path.iterdir()) == ['.todo_token.local']

    def test_it_requires_out(self, token_file):
        assert invoke('export-xlsx', 'local').exit_code != 0

    def test_it_needs_a_login(self, logged_out, tmp_path):
        assert invoke('export-xlsx', 'local', '--out', str(tmp_path / 't.xlsx')).exit_code == 1


def test_the_export_ranges_are_the_backends():
    """`--range` offers exactly the `date_range` values the API accepts."""
    from apps.core.date_ranges import DATE_RANGES

    assert set(todo.EXPORT_RANGES.values()) == {key for key, _label in DATE_RANGES}
    assert all(typed == name.replace('_', '-') for typed, name in todo.EXPORT_RANGES.items())


def test_size_text():
    assert todo._size_text(884) == '884 B'
    assert todo._size_text(1536) == '1.5 KB'
    assert todo._size_text(100 * 1024 * 1024) == '100.0 MB'
    assert todo._size_text(3 * 1024**3) == '3.0 GB'
