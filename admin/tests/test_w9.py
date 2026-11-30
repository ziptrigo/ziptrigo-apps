"""Unit tests for `admin/w9.py` (the W-9 Tracker JWT API CLI, issue #360 phase 5d): argument
parsing, the request each command sends, the cost questions (and the `expected_cost` they send),
the guard that a whole taxpayer ID never leaves the machine, the upload's three steps, the `.part`
renames of the downloads and the export's wait, with every network call mocked. Like
`test_notes.py` and `test_todo.py`, this module never touches Django or a database -- the CLI is a
plain HTTP client over `/api/w9/`. The shared plumbing (`api_request`, the token files) is tested in
`test_cli_utils.py`.
"""

import hashlib
import json

import pytest
from typer.testing import CliRunner

from admin import w9

pytestmark = pytest.mark.unit

runner = CliRunner()

BASE = 'http://localhost:8000/api'
FORM_ID = '11111111-1111-1111-1111-111111111111'
FORM2_ID = '11111111-1111-1111-1111-222222222222'
SHARE_ID = '22222222-2222-2222-2222-222222222222'
REQUEST_ID = '33333333-3333-3333-3333-333333333333'
CONTACT_ID = '44444444-4444-4444-4444-444444444444'
EXPORT_ID = '55555555-5555-5555-5555-555555555555'
STORAGE_URL = 'https://storage.example.test/put/abc?sig=1'
ZIP_BYTES = b'PK\x03\x04 pretend zip'

VENDOR = {'id': 12, 'name': 'Northwind', 'vetted': True}
FORM: dict = {
    'id': FORM_ID,
    'status': 'ready',
    'failure_reason': '',
    'source': 'upload',
    'original_filename': 'north.pdf',
    'content_type': 'application/pdf',
    'size_bytes': 2048,
    'vendor': VENDOR,
    'legal_name': 'Northwind Studio LLC',
    'business_name': 'Northwind',
    'tax_classification': 'llc',
    'llc_tax_class': 's',
    'other_classification': '',
    'exempt_payee_code': '',
    'fatca_code': '',
    'address': '12 Oak Street\nAustin, TX 78701',
    'tin_type': 'ein',
    'tin_last4': '4417',
    'signed_on': '2026-03-04',
    'form_revision': 'March 2024',
    'notes': 'asked twice',
    'user_edited_fields': [],
    'missing_fields': [],
    'email_from': '',
    'email_from_authenticated': False,
    'sent_at': None,
    'sent_note': '',
    'reading': {'credits_charged': 1, 'refunded': False, 'never_read': False},
    'created_at': '2026-11-01T09:00:00Z',
    'updated_at': '2026-11-10T09:00:00Z',
    'deleted_at': None,
}
SETTINGS = {
    'reading_enabled': True,
    'price_per_file': 2,
    'export_price_per_file': 3,
    'export_retention_days': 30,
    'export_part_bytes': 100 * 1024 * 1024,
    'share_days': 14,
    'request_days': 30,
    'trash_days': 30,
    'max_file_bytes': 15 * 1024 * 1024,
    'allowed_types': ['application/pdf'],
    'max_files_per_user_per_day': 50,
    'max_forms_per_share': 200,
    'max_recipients_per_share': 20,
    'max_contacts': 20,
    'max_open_requests': 100,
    'storage_configured': True,
    'frozen': False,
    'stored_bytes': 4096,
    'form_count': 2,
    'trashed_count': 1,
    'credits_balance': 100,
    'tax_year': 2026,
}
CONTACT = {'id': CONTACT_ID, 'name': 'Pat Ledger', 'email': 'pat@harbor-cpa.com', 'position': 0}
SHARE = {
    'id': SHARE_ID,
    'url': 'https://app.example.com/w9s/abc',
    'state': 'active',
    'message': '',
    'expires_at': '2026-12-01T00:00:00Z',
    'revoked_at': None,
    'created_at': '2026-11-17T09:00:00Z',
    'recipients': ['pat@harbor-cpa.com'],
    'recipient_count': 1,
    'form_count': 1,
    'download_count': 0,
}
SHARE_DETAIL = {
    **{k: v for k, v in SHARE.items() if k not in ('recipients', 'recipient_count')},
    'recipients': [{'id': CONTACT_ID, 'email': 'pat@harbor-cpa.com', 'last_sent_at': None}],
    'forms': [{'id': FORM_ID, 'label': 'Northwind (Northwind Studio LLC)', 'vendor_id': 12}],
    'downloads': [
        {
            'id': FORM2_ID,
            'email': 'pat@harbor-cpa.com',
            'label': 'Northwind',
            'is_zip': False,
            'created_at': '2026-11-18T10:00:00Z',
        }
    ],
}
REQUEST = {
    'id': REQUEST_ID,
    'state': 'open',
    'vendor': {'id': 12, 'name': 'Northwind'},
    'vendor_name': 'Northwind',
    'email': 'billing@northwind.example',
    'message': '',
    'url': 'https://app.example.com/w9r/xyz',
    'expires_at': '2026-12-17T00:00:00Z',
    'revoked_at': None,
    'fulfilled_at': None,
    'form_id': None,
    'last_sent_at': None,
    'created_at': '2026-11-17T09:00:00Z',
}


def page(*items, count=None, limit=50, offset=0) -> dict:
    return {
        'count': len(items) if count is None else count,
        'limit': limit,
        'offset': offset,
        'results': list(items),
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


@pytest.fixture(autouse=True)
def wide_terminal(monkeypatch):
    """Rich wraps a long log line (a path, a message) at the terminal's width; keep it on one."""
    monkeypatch.setenv('COLUMNS', '400')


@pytest.fixture
def token_file(token_dir):
    path = token_dir / '.w9_token.local'
    path.write_text('tok')
    return path


@pytest.fixture
def logged_out(token_file):
    token_file.unlink()
    return token_file


class Api:
    """Records every request and answers from a table of `(method, path) -> response`. A path is
    relative to `/api` (`/w9/forms`); an absolute URL (storage) is matched whole. A route is a
    response, a list of responses (served in order, the last one repeated) or a function of the
    call's keyword arguments."""

    def __init__(self, monkeypatch):
        self.calls: list[dict] = []
        self.routes: dict[tuple[str, str], object] = {}
        for method in ('get', 'post', 'patch', 'delete', 'put'):
            monkeypatch.setattr(f'requests.{method}', self._handler(method))

    def _handler(self, method):
        def handle(url, **kwargs):
            self.calls.append({'method': method, 'url': url, **kwargs})
            path = url.removeprefix(BASE)
            try:
                route = self.routes[(method, path)]
            except KeyError:
                raise AssertionError(f'unexpected {method.upper()} {path}') from None
            if callable(route):
                return route(**kwargs)
            if isinstance(route, list):
                return route.pop(0) if len(route) > 1 else route[0]
            return route

        return handle

    def on(self, method, path, response):
        self.routes[(method, path)] = response
        return self

    def made(self, method, path=None) -> list[dict]:
        return [
            c
            for c in self.calls
            if c['method'] == method and (path is None or c['url'].removeprefix(BASE) == path)
        ]

    def writes(self) -> list[dict]:
        """Every call that changes something."""
        return [c for c in self.calls if c['method'] != 'get' and '/auth/' not in c['url']]


@pytest.fixture
def api(monkeypatch, token_file):
    return Api(monkeypatch)


def ok(body, **kwargs):
    return FakeResponse(200, body, **kwargs)


def error(status, detail, **extra):
    return FakeResponse(status, {'detail': detail, **extra})


def flat(result) -> str:
    """The output with the logger's line wrapping undone."""
    return ' '.join(result.output.split())


def invoke(*args, input=None):
    return runner.invoke(w9.app, [*args], input=input)


FORMS = '/w9/forms'
ONE = f'/w9/forms/{FORM_ID}'
VENDORS = '/vendors/'


# -- login ---------------------------------------------------------------------------------------


def test_login_stores_the_token_for_the_environment(logged_out, api, token_dir, monkeypatch):
    api.on('post', '/auth/login', ok({'access_token': 'tok123'}))
    monkeypatch.setenv('W9_PASSWORD', 'pw')

    result = invoke('login', 'local', 'me@example.com')

    assert result.exit_code == 0
    assert (token_dir / '.w9_token.local').read_text() == 'tok123'
    assert api.calls[0]['json'] == {'email': 'me@example.com', 'password': 'pw'}


def test_login_takes_no_password_argument(logged_out, api, monkeypatch):
    monkeypatch.delenv('W9_PASSWORD', raising=False)

    assert invoke('login', 'local', 'me@example.com', 'secret').exit_code == 2
    assert api.calls == []


def test_login_prompts_with_the_echo_hidden_and_a_wrong_password_exits_1(
    logged_out, api, monkeypatch
):
    api.on('post', '/auth/login', error(401, 'Invalid credentials'))
    monkeypatch.delenv('W9_PASSWORD', raising=False)

    result = invoke('login', 'local', 'me@example.com', input='nope\n')

    assert result.exit_code == 1 and 'Invalid credentials' in result.output
    assert not logged_out.exists()


def test_a_command_without_a_token_says_to_log_in(logged_out, api):
    result = invoke('list', 'local')

    assert result.exit_code == 1 and 'login' in result.output.lower()
    assert api.calls == []


# -- list and get --------------------------------------------------------------------------------


class TestList:
    def test_shows_the_w9s_with_only_the_last_four_digits(self, api):
        api.on(
            'get',
            FORMS,
            ok(
                page(
                    FORM,
                    {
                        **FORM,
                        'id': FORM2_ID,
                        'tin_last4': '',
                        'vendor': None,
                        'sent_at': '2026-11-12T00:00:00Z',
                    },
                )
            ),
        )

        result = invoke('list', 'local')

        assert result.exit_code == 0
        assert FORM_ID in result.output and FORM2_ID in result.output
        assert 'Northwind Studio LLC' in result.output and 'EIN ••4417' in result.output
        assert '2026-11-12' in result.output
        assert api.made('get', FORMS)[0]['params'] == {'limit': 50, 'offset': 0, 'q': ''}

    def test_the_filters_become_query_parameters(self, api):
        api.on('get', FORMS, ok(page()))
        api.on('get', VENDORS, ok(page({'id': 12, 'name': 'Northwind', 'aliases': []})))

        invoke(
            'list', 'local', '--tab', 'sent', '--status', 'in_progress', '--vendor', 'northwind',
            '--q', 'llc', '--limit', '5', '--offset', '10',
        )  # fmt: skip
        invoke('list', 'local', '--trashed')
        invoke('list', 'local', '--vendor', 'none')

        first, second, third = (c['params'] for c in api.made('get', FORMS))
        assert first == {
            'limit': 5, 'offset': 10, 'q': 'llc', 'tab': 'sent', 'status': 'in_progress', 'vendor': 12,
        }  # fmt: skip
        assert second['trashed'] == 'true' and third['vendor'] == 'none'

    def test_an_empty_list_and_the_paging_line(self, api):
        api.on('get', FORMS, [ok(page()), ok(page(FORM, count=120))])

        assert 'No W-9s.' in invoke('list', 'local').output
        paged = flat(invoke('list', 'local'))
        assert 'Showing 1-1 of 120 W-9s. Use --offset 1 to see more.' in paged

    def test_markup_in_a_name_is_shown_as_typed(self, api):
        api.on('get', FORMS, ok(page({**FORM, 'legal_name': '[bold]Evil[/bold] LLC'})))

        assert '[bold]Evil[/bold] LLC' in invoke('list', 'local').output

    def test_a_trashed_w9_says_so(self, api):
        api.on('get', FORMS, ok(page({**FORM, 'deleted_at': '2026-11-11T00:00:00Z'})))

        assert 'In the trash' in invoke('list', 'local', '--trashed').output


class TestGet:
    def test_prints_everything_without_a_full_taxpayer_id(self, api):
        api.on('get', ONE, ok(FORM))

        result = invoke('get', 'local', FORM_ID)

        text = flat(result)
        assert result.exit_code == 0
        for expected in (
            'Northwind Studio LLC', 'Northwind (id 12, vetted)', 'LLC (S corp)', 'EIN ••4417',
            '12 Oak Street, Austin, TX 78701', '2026-03-04', 'March 2024', 'asked twice',
            'north.pdf (application/pdf, 2.0 KB)', '1 credit',
        ):  # fmt: skip
            assert expected in text, expected

    def test_an_emailed_w9_says_whether_the_sender_is_verified(self, api):
        api.on(
            'get',
            ONE,
            ok({**FORM, 'source': 'email', 'email_from': 'vendor@acme.com', 'sent_at': '2026-11-12T00:00:00Z',
                'sent_note': 'Shared with a@x.org'}),
        )  # fmt: skip

        text = flat(invoke('get', 'local', FORM_ID))

        assert 'email from vendor@acme.com (not verified)' in text
        assert '2026-11-12: Shared with a@x.org' in text

    def test_an_error_is_the_apis_message(self, api):
        api.on('get', ONE, error(404, 'Not Found'))

        result = invoke('get', 'local', FORM_ID)

        assert result.exit_code == 1 and '404: Not Found' in result.output


# -- upload --------------------------------------------------------------------------------------


def storage_put_ok(**kwargs):
    return FakeResponse(200)


class TestUpload:
    def routes(self, api, **overrides):
        api.on(
            'post',
            '/w9/uploads',
            ok(
                {
                    'form_id': FORM_ID,
                    'url': STORAGE_URL,
                    'headers': {'x-amz-checksum-sha256': 'abc='},
                    'expires_in': 3600,
                }
            ),
        )
        api.on('put', STORAGE_URL, storage_put_ok)
        api.on('post', f'/w9/uploads/{FORM_ID}/complete', ok({**FORM, 'status': 'needs_review'}))
        for (method, path), response in (overrides or {}).items():
            api.on(method, path, response)

    def test_start_put_complete_with_the_exact_headers_and_a_hash(self, api, tmp_path):
        self.routes(api)
        data = b'%PDF-1.4 hello'
        path = tmp_path / 'north.pdf'
        path.write_bytes(data)

        result = invoke('upload', 'local', str(path))

        assert result.exit_code == 0
        start = api.made('post', '/w9/uploads')[0]
        digest = hashlib.sha256(data).digest()
        import base64

        assert start['json'] == {
            'filename': 'north.pdf',
            'size': len(data),
            'content_type': 'application/pdf',
            'checksum_sha256': base64.b64encode(digest).decode(),
        }
        put = api.made('put', STORAGE_URL)[0]
        assert put['data'] == data and put['headers'] == {'x-amz-checksum-sha256': 'abc='}
        assert 'Authorization' not in put['headers']  # the token never goes to storage
        assert api.made('post', f'/w9/uploads/{FORM_ID}/complete')
        assert f'north.pdf: uploaded as {FORM_ID} (Needs review)' in result.output
        assert '1 of 1 uploaded.' in result.output

    def test_a_vendor_by_name_or_id_is_sent_as_vendor_id(self, api, tmp_path):
        self.routes(api)
        api.on(
            'get',
            VENDORS,
            ok(
                page({'id': 12, 'name': 'Northwind', 'aliases': [{'name': 'NW', 'source': 'user'}]})
            ),
        )
        path = tmp_path / 'a.pdf'
        path.write_bytes(b'%PDF')

        invoke('upload', 'local', str(path), '--vendor', 'nw')
        invoke('upload', 'local', str(path), '--vendor', '7')

        assert [c['json']['vendor_id'] for c in api.made('post', '/w9/uploads')] == [12, 7]
        assert api.made('get', VENDORS)[0]['params'] == {'q': 'nw', 'limit': 100, 'offset': 0}

    def test_an_unknown_or_ambiguous_vendor_stops_before_any_upload(self, api, tmp_path):
        self.routes(api)
        api.on('get', VENDORS, [ok(page()), ok(page(
            {'id': 1, 'name': 'Acme', 'aliases': []}, {'id': 2, 'name': 'ACME', 'aliases': []}))])  # fmt: skip
        path = tmp_path / 'a.pdf'
        path.write_bytes(b'%PDF')

        unknown = invoke('upload', 'local', str(path), '--vendor', 'Nobody')
        ambiguous = invoke('upload', 'local', str(path), '--vendor', 'acme')

        assert unknown.exit_code == 1 and 'No vendor called "Nobody"' in unknown.output
        assert ambiguous.exit_code == 1 and 'More than one vendor' in ambiguous.output
        assert api.writes() == []

    def test_unsupported_and_empty_files_are_skipped_with_a_warning_and_folders_expand(
        self, api, tmp_path
    ):
        self.routes(api)
        folder = tmp_path / 'scans'
        (folder / 'sub').mkdir(parents=True)
        (folder / 'sub' / 'a.pdf').write_bytes(b'%PDF-1')
        (folder / 'b.JPG').write_bytes(b'\xff\xd8\xff')
        (folder / 'notes.txt').write_bytes(b'hi')
        (folder / 'empty.pdf').write_bytes(b'')

        result = invoke('upload', 'local', str(folder))

        assert result.exit_code == 0
        assert [c['json']['filename'] for c in api.made('post', '/w9/uploads')] == [
            'b.JPG',
            'a.pdf',
        ]
        assert api.made('post', '/w9/uploads')[0]['json']['content_type'] == 'image/jpeg'
        assert 'Skipping unsupported file type' in result.output and 'notes.txt' in result.output
        assert 'Skipping empty file' in result.output

    def test_a_failure_does_not_stop_the_rest_and_the_exit_code_says_so(self, api, tmp_path):
        self.routes(api)
        api.on(
            'post',
            '/w9/uploads',
            [
                error(400, 'The file is too large (the limit is 10 bytes).'),
                ok({'form_id': FORM_ID, 'url': STORAGE_URL, 'headers': {}, 'expires_in': 1}),
            ],
        )
        first, second = tmp_path / 'a.pdf', tmp_path / 'b.pdf'
        first.write_bytes(b'%PDF-a')
        second.write_bytes(b'%PDF-b')

        result = invoke('upload', 'local', str(first), str(second))

        assert result.exit_code == 1
        assert 'a.pdf: 400: The file is too large' in result.output
        assert 'b.pdf: uploaded as' in result.output and '1 of 2 uploaded.' in result.output

    def test_a_failed_put_and_a_rejected_complete_are_reported(self, api, tmp_path):
        self.routes(api)
        api.on('put', STORAGE_URL, FakeResponse(403))
        path = tmp_path / 'a.pdf'
        path.write_bytes(b'%PDF-a')

        failed_put = invoke('upload', 'local', str(path))
        api.on('put', STORAGE_URL, storage_put_ok)
        api.on(
            'post', f'/w9/uploads/{FORM_ID}/complete', error(400, 'The uploaded file is corrupted.')
        )
        failed_complete = invoke('upload', 'local', str(path))

        assert (
            failed_put.exit_code == 1 and 'the upload to storage failed (403)' in failed_put.output
        )
        assert (
            failed_complete.exit_code == 1
            and 'The uploaded file is corrupted.' in failed_complete.output
        )

    def test_nothing_to_upload_and_a_missing_path_exit_1(self, api, tmp_path):
        text = tmp_path / 'a.txt'
        text.write_text('x')

        assert invoke('upload', 'local', str(text)).exit_code == 1
        missing = invoke('upload', 'local', str(tmp_path / 'nope.pdf'))
        assert missing.exit_code == 1 and 'Not found' in missing.output
        assert api.calls == []


# -- edit ----------------------------------------------------------------------------------------


class TestEdit:
    def test_sends_only_what_is_passed_and_an_empty_value_clears(self, api):
        api.on('patch', ONE, ok(FORM))

        result = invoke(
            'edit', 'local', FORM_ID, '--legal-name', 'Northwind Studio LLC', '--notes', '',
            '--tin-type', 'ein', '--tin-last4', '4417', '--signed-on', '2026-03-04',
            '--classification', 'llc', '--llc-class', 's', '--exempt-code', 'A',
            '--fatca-code', 'B', '--address', '12 Oak Street', '--form-revision', 'March 2024',
            '--business-name', 'NW', '--other-classification', 'x',
        )  # fmt: skip

        assert result.exit_code == 0
        assert api.made('patch', ONE)[0]['json'] == {
            'legal_name': 'Northwind Studio LLC', 'notes': None, 'tin_type': 'ein',
            'tin_last4': '4417', 'signed_on': '2026-03-04', 'tax_classification': 'llc',
            'llc_tax_class': 's', 'exempt_payee_code': 'A', 'fatca_code': 'B',
            'address': '12 Oak Street', 'form_revision': 'March 2024', 'business_name': 'NW',
            'other_classification': 'x',
        }  # fmt: skip
        assert 'Saved: Northwind Studio LLC (Ready).' in result.output

    def test_a_whole_taxpayer_id_never_leaves_the_machine_or_the_screen(self, api):
        for value in ('123456789', '12-3456789', '123-45-6789'):
            result = invoke('edit', 'local', FORM_ID, '--tin-last4', value)

            assert result.exit_code == 1
            assert 'Only the last 4 digits are kept' in result.output
            assert '3456789' not in result.output
        assert api.calls == []

    def test_a_mask_of_the_last_four_is_fine(self, api):
        api.on('patch', ONE, ok(FORM))

        invoke('edit', 'local', FORM_ID, '--tin-last4', '••4417')

        assert api.made('patch', ONE)[0]['json'] == {'tin_last4': '••4417'}

    def test_the_vendor_is_an_id_a_name_a_new_name_on_purpose_or_none(self, api):
        api.on('patch', ONE, ok(FORM))
        api.on(
            'get',
            VENDORS,
            ok(
                page({'id': 12, 'name': 'Northwind', 'aliases': [{'name': 'NW', 'source': 'user'}]})
            ),
        )

        invoke('edit', 'local', FORM_ID, '--vendor', '12')
        invoke('edit', 'local', FORM_ID, '--vendor', 'northwind')
        invoke('edit', 'local', FORM_ID, '--new-vendor', 'New Vendor Co')
        invoke('edit', 'local', FORM_ID, '--no-vendor')

        assert [c['json'] for c in api.made('patch', ONE)] == [
            {'vendor_id': 12},
            {'vendor_id': 12},
            {'vendor': 'New Vendor Co'},
            {'vendor': None},
        ]

    def test_a_typo_in_a_vendor_name_is_an_error_never_a_new_vendor(self, api):
        api.on('patch', ONE, ok(FORM))
        api.on('get', VENDORS, ok(page({'id': 12, 'name': 'Northwind', 'aliases': []})))

        result = invoke('edit', 'local', FORM_ID, '--vendor', 'Northwnd')

        assert result.exit_code == 1
        assert 'No vendor called "Northwnd"' in flat(result) and '--new-vendor' in flat(result)
        assert api.made('patch') == []

    def test_clear_signed_on(self, api):
        api.on('patch', ONE, ok(FORM))

        invoke('edit', 'local', FORM_ID, '--clear-signed-on')

        assert api.made('patch', ONE)[0]['json'] == {'signed_on': None}

    @pytest.mark.parametrize(
        'args',
        [
            [],
            ['--vendor', 'X', '--no-vendor'],
            ['--vendor', 'X', '--new-vendor', 'Y'],
            ['--new-vendor', 'Y', '--no-vendor'],
            ['--signed-on', '2026-03-04', '--clear-signed-on'],
            ['--signed-on', '04/03/2026'],
        ],
    )
    def test_usage_errors_send_nothing(self, api, args):
        result = invoke('edit', 'local', FORM_ID, *args)

        assert result.exit_code == 2 and api.calls == []

    def test_a_refusal_is_the_apis_message(self, api):
        api.on('patch', ONE, error(400, 'tax_classification: Choose one of the classifications.'))

        result = invoke('edit', 'local', FORM_ID, '--classification', 'x')

        assert result.exit_code == 1 and 'Choose one of the classifications.' in result.output


# -- sent, unsent, trash, restore, fill-in ---------------------------------------------------------


class TestStates:
    def test_sent_sends_the_note_for_each_id_and_carries_on_past_a_failure(self, api):
        api.on(
            'post',
            f'/w9/forms/{FORM_ID}/sent',
            error(400, 'Finish the W-9 (vendor and legal name) before marking it as sent.'),
        )
        api.on('post', f'/w9/forms/{FORM2_ID}/sent', ok(FORM))

        result = invoke('sent', 'local', FORM_ID, FORM2_ID, '--note', 'Sent by post')

        assert result.exit_code == 1
        assert [c['json'] for c in api.made('post')] == [{'note': 'Sent by post'}] * 2
        assert f'{FORM_ID}: 400: Finish the W-9' in result.output
        assert f'{FORM2_ID}: marked as sent.' in result.output

    def test_unsent_trash_and_restore(self, api):
        api.on('post', f'/w9/forms/{FORM_ID}/unsent', ok(FORM))
        api.on('delete', ONE, FakeResponse(204))
        api.on('post', f'/w9/forms/{FORM_ID}/restore', ok(FORM))

        assert invoke('unsent', 'local', FORM_ID).exit_code == 0
        trashed = invoke('trash', 'local', FORM_ID)
        assert trashed.exit_code == 0 and 'moved to the trash' in trashed.output
        assert invoke('restore', 'local', FORM_ID).exit_code == 0

    def test_a_dropped_connection_is_a_failure_not_a_traceback(self, api, monkeypatch):
        import requests

        def boom(url, **kwargs):
            raise requests.exceptions.ConnectionError('refused')

        monkeypatch.setattr('requests.delete', boom)

        result = invoke('trash', 'local', FORM_ID)

        assert result.exit_code == 1 and 'Traceback' not in result.output

    def test_fill_in(self, api):
        api.on('post', f'/w9/forms/{FORM_ID}/fill-in', ok({**FORM, 'status': 'needs_review'}))

        result = invoke('fill-in', 'local', FORM_ID)

        assert result.exit_code == 0 and 'Needs review. Nothing was charged.' in result.output

    def test_fill_in_when_it_is_no_longer_waiting_is_the_apis_409(self, api):
        api.on(
            'post',
            f'/w9/forms/{FORM_ID}/fill-in',
            error(409, 'This W-9 is no longer waiting for credits.'),
        )

        result = invoke('fill-in', 'local', FORM_ID)

        assert result.exit_code == 1 and 'no longer waiting for credits' in result.output


# -- read ----------------------------------------------------------------------------------------


class TestRead:
    REPROCESS = f'/w9/forms/{FORM_ID}/reprocess'

    def test_asks_and_sends_the_confirmed_cost(self, api):
        api.on('get', '/w9/settings', ok(SETTINGS))
        api.on('post', self.REPROCESS, ok({**FORM, 'status': 'received'}))

        result = invoke('read', 'local', FORM_ID, input='y\n')

        assert result.exit_code == 0
        assert 'Reading this W-9 costs 2 credits. Continue?' in result.output
        assert api.made('post', self.REPROCESS)[0]['params'] == {'expected_cost': 2}
        assert 'Reading ' + FORM_ID in flat(result)

    def test_declining_charges_and_sends_nothing(self, api):
        api.on('get', '/w9/settings', ok(SETTINGS))

        result = invoke('read', 'local', FORM_ID, input='n\n')

        assert result.exit_code == 1 and 'nothing was charged' in result.output
        assert api.writes() == []

    def test_yes_accepts_any_cost_and_sends_no_expected_cost(self, api):
        api.on('get', '/w9/settings', ok(SETTINGS))
        api.on('post', self.REPROCESS, ok(FORM))

        result = invoke('read', 'local', FORM_ID, '--yes')

        assert result.exit_code == 0 and 'Continue?' not in result.output
        assert api.made('post', self.REPROCESS)[0]['params'] is None

    def test_a_free_reading_is_not_asked_about_but_still_guarded(self, api):
        api.on('get', '/w9/settings', ok({**SETTINGS, 'price_per_file': 0}))
        api.on('post', self.REPROCESS, ok(FORM))

        result = invoke('read', 'local', FORM_ID)

        assert result.exit_code == 0 and 'Continue?' not in result.output
        assert api.made('post', self.REPROCESS)[0]['params'] == {'expected_cost': 0}

    def test_reading_switched_off_stops_before_the_request(self, api):
        api.on('get', '/w9/settings', ok({**SETTINGS, 'reading_enabled': False}))

        result = invoke('read', 'local', FORM_ID, '--yes')

        assert result.exit_code == 1 and 'switched off' in result.output
        assert api.writes() == []

    def test_a_changed_cost_is_put_in_the_clis_own_words(self, api):
        api.on('get', '/w9/settings', ok(SETTINGS))
        api.on(
            'post',
            self.REPROCESS,
            error(
                409,
                'The cost changed: reading this W-9 is now 4 credits. Send expected_cost=4 to confirm it.',
                cost=4,
            ),
        )

        result = invoke('read', 'local', FORM_ID, input='y\n')

        assert result.exit_code == 1
        assert 'The cost changed since it was shown, so nothing was charged.' in flat(result)
        assert 'expected_cost' not in result.output.split('Continue?')[-1]

    def test_it_keys_on_the_cost_field_not_on_the_wording(self, api):
        api.on('get', '/w9/settings', ok(SETTINGS))
        # The same words but no `cost`: not a cost conflict, so the API's own message is shown.
        api.on('post', self.REPROCESS, error(409, 'The cost changed, says some other 409.'))

        result = invoke('read', 'local', FORM_ID, '--yes')

        assert result.exit_code == 1
        assert 'nothing was charged' not in result.output
        assert 'The cost changed, says some other 409.' in flat(result)

    def test_a_409_because_it_is_being_read_is_the_apis_message(self, api):
        api.on('get', '/w9/settings', ok(SETTINGS))
        api.on('post', self.REPROCESS, error(409, 'This W-9 is already being read.'))

        result = invoke('read', 'local', FORM_ID, '--yes')

        assert result.exit_code == 1 and 'This W-9 is already being read.' in flat(result)

    def test_other_refusals_are_the_apis_message(self, api):
        api.on('get', '/w9/settings', ok(SETTINGS))
        api.on('post', self.REPROCESS, error(402, 'Insufficient credits'))

        result = invoke('read', 'local', FORM_ID, '--yes')

        assert result.exit_code == 1 and 'Insufficient credits' in result.output


# -- download ------------------------------------------------------------------------------------


class TestDownload:
    FILE = f'/w9/forms/{FORM_ID}/file'

    def routes(self, api, content=b'%PDF-1.4 original'):
        api.on(
            'get',
            self.FILE,
            ok(
                {
                    'url': STORAGE_URL,
                    'filename': 'north.pdf',
                    'disposition': 'attachment',
                    'expires_in': 900,
                }
            ),
        )
        api.on('get', STORAGE_URL, lambda **kw: FakeResponse(200, content=content))

    def test_streams_to_part_then_renames_and_never_sends_the_token_to_storage(self, api, tmp_path):
        self.routes(api)
        out = tmp_path / 'saved.pdf'

        result = invoke('download', 'local', FORM_ID, '--out', str(out))

        assert result.exit_code == 0
        assert out.read_bytes() == b'%PDF-1.4 original'
        assert not (tmp_path / '.saved.pdf.part').exists()
        assert api.made('get', self.FILE)[0]['params'] == {'disposition': 'attachment'}
        assert 'Authorization' not in (api.made('get', STORAGE_URL)[0].get('headers') or {})
        assert 'Wrote' in result.output

    def test_into_a_folder_it_uses_the_files_own_name(self, api, tmp_path):
        self.routes(api)

        invoke('download', 'local', FORM_ID, '--out', str(tmp_path))

        assert (tmp_path / 'north.pdf').exists()

    def test_it_will_not_overwrite_without_force(self, api, tmp_path):
        self.routes(api)
        target = tmp_path / 'north.pdf'
        target.write_bytes(b'old')

        refused = invoke('download', 'local', FORM_ID, '--out', str(target))
        assert refused.exit_code == 1 and 'already exists' in refused.output
        assert target.read_bytes() == b'old'
        assert invoke('download', 'local', FORM_ID, '--out', str(target), '--force').exit_code == 0
        assert target.read_bytes() == b'%PDF-1.4 original'

    def test_a_dropped_connection_leaves_nothing_behind(self, api, tmp_path):
        import requests

        broken = FakeResponse(200, content=b'x' * 200_000)
        broken.fail_mid_stream = requests.exceptions.ChunkedEncodingError('cut')
        api.on(
            'get',
            self.FILE,
            ok(
                {
                    'url': STORAGE_URL,
                    'filename': 'north.pdf',
                    'disposition': 'attachment',
                    'expires_in': 9,
                }
            ),
        )
        api.on('get', STORAGE_URL, broken)
        target = tmp_path / 'north.pdf'

        result = invoke('download', 'local', FORM_ID, '--out', str(target))

        assert result.exit_code == 1 and 'Download failed' in result.output
        assert [p.name for p in tmp_path.iterdir() if 'token' not in p.name] == []

    def test_a_refusal_from_the_api(self, api, tmp_path):
        api.on('get', self.FILE, error(402, 'Your W-9s are paused until you add credits.'))

        result = invoke('download', 'local', FORM_ID, '--out', str(tmp_path))

        assert result.exit_code == 1 and 'paused' in result.output


# -- decisions and the Missing list --------------------------------------------------------------


class TestVendorLookup:
    """`_vendor_id` reads the vendor list page by page: the exact name may be past the first."""

    @staticmethod
    def pages(api, names_by_offset, count):
        def route(**kwargs):
            offset = kwargs['params']['offset']
            items = [
                {'id': i, 'name': n, 'aliases': []} for i, n in names_by_offset.get(offset, [])
            ]
            return ok({'count': count, 'limit': 100, 'offset': offset, 'results': items})

        api.on('get', VENDORS, route)

    def test_the_exact_name_past_the_first_hundred_is_found(self, api, tmp_path):
        first = [(i, f'Bar {i}') for i in range(100)]  # all contain "bar", none is exactly "bar"
        second = [(200, 'Barber'), (201, 'Bar')]
        self.pages(api, {0: first, 100: second}, count=102)
        api.on('patch', ONE, ok(FORM))

        result = invoke('edit', 'local', FORM_ID, '--vendor', 'bar')

        assert result.exit_code == 0
        assert [c['params']['offset'] for c in api.made('get', VENDORS)] == [0, 100]
        assert api.made('patch', ONE)[0]['json'] == {'vendor_id': 201}

    def test_it_stops_at_the_end_of_the_results_and_says_so_when_none_is_exact(self, api):
        self.pages(api, {0: [(1, 'Bar 1')] * 100, 100: [(2, 'Bar 2')] * 50}, count=150)

        result = invoke('edit', 'local', FORM_ID, '--vendor', 'bar')

        assert result.exit_code == 1 and 'No vendor called "bar"' in flat(result)
        assert [c['params']['offset'] for c in api.made('get', VENDORS)] == [0, 100]

    def test_two_matches_are_ambiguous_without_reading_on(self, api):
        self.pages(
            api, {0: [(1, 'Acme'), (2, 'ACME')] + [(i, f'x{i}') for i in range(98)]}, count=500
        )

        result = invoke('edit', 'local', FORM_ID, '--vendor', 'acme')

        assert result.exit_code == 1 and 'More than one vendor' in flat(result)
        assert len(api.made('get', VENDORS)) == 1

    def test_an_empty_page_ends_the_loop_whatever_count_says(self, api):
        self.pages(api, {0: [(1, 'Other')]}, count=1000)

        result = invoke('edit', 'local', FORM_ID, '--vendor', 'nobody')

        assert result.exit_code == 1 and len(api.made('get', VENDORS)) == 2


class TestNotNeeded:
    def test_marks_a_vendor_by_name(self, api):
        api.on('get', VENDORS, ok(page({'id': 12, 'name': 'Northwind', 'aliases': []})))
        api.on(
            'put',
            '/w9/not-needed',
            ok({'vendor_id': 12, 'vendor_name': 'Northwind', 'not_needed': True}),
        )

        result = invoke('not-needed', 'local', 'Northwind')

        assert result.exit_code == 0, result.output
        assert 'Northwind: W-9 not needed.' in flat(result)
        assert api.made('put', '/w9/not-needed')[0]['json'] == {
            'vendor_id': 12,
            'not_needed': True,
        }

    def test_undo_by_id(self, api):
        api.on(
            'put',
            '/w9/not-needed',
            ok({'vendor_id': 12, 'vendor_name': 'Northwind', 'not_needed': False}),
        )

        result = invoke('not-needed', 'local', '12', '--undo')

        assert result.exit_code == 0 and 'Northwind needs a W-9 again.' in flat(result)
        assert api.made('put', '/w9/not-needed')[0]['json'] == {
            'vendor_id': 12,
            'not_needed': False,
        }

    def test_a_refusal_is_shown(self, api):
        api.on('put', '/w9/not-needed', error(400, 'vendor_id: Unknown vendor.'))

        result = invoke('not-needed', 'local', '99')

        assert result.exit_code == 1 and 'Unknown vendor.' in flat(result)

    def test_the_list(self, api):
        api.on(
            'get',
            '/w9/not-needed',
            ok(page({'vendor_id': 12, 'vendor_name': 'Ross', 'marked_at': '2026-11-02T10:00:00Z'})),
        )

        result = invoke('not-needed-list', 'local')

        assert result.exit_code == 0, result.output
        assert 'Ross' in result.output and '2026-11-02' in result.output

    def test_an_empty_list(self, api):
        api.on('get', '/w9/not-needed', ok(page()))

        assert 'No vendor is marked' in flat(invoke('not-needed-list', 'local'))


class TestDecisions:
    def test_decide_by_vendor_name_with_the_apis_decision_names(self, api):
        api.on('get', VENDORS, ok(page({'id': 12, 'name': 'Northwind', 'aliases': []})))
        api.on(
            'put',
            '/w9/decisions',
            ok(
                {
                    'vendor_id': 12,
                    'vendor_name': 'Northwind',
                    'tax_year': 2026,
                    'decision': 'not_needed',
                    'note': '',
                    'decided_at': None,
                }
            ),
        )

        result = invoke(
            'decide', 'local', 'Northwind', '2026', 'not-needed', '--note', 'Paid by card'
        )

        assert result.exit_code == 0 and 'Northwind 2026: No 1099.' in result.output
        assert api.made('put', '/w9/decisions')[0]['json'] == {
            'vendor_id': 12, 'tax_year': 2026, 'decision': 'not_needed', 'note': 'Paid by card',
        }  # fmt: skip

    def test_decide_by_id_and_a_bad_decision_is_a_usage_error(self, api):
        api.on(
            'put',
            '/w9/decisions',
            ok(
                {
                    'vendor_id': 12,
                    'vendor_name': 'N',
                    'tax_year': 2025,
                    'decision': 'needed',
                    'note': '',
                    'decided_at': 'x',
                }
            ),
        )

        assert invoke('decide', 'local', '12', '2025', 'needed').exit_code == 0
        assert api.made('put', '/w9/decisions')[0]['json']['vendor_id'] == 12
        bad = invoke('decide', 'local', '12', '2025', 'maybe')
        assert bad.exit_code == 2 and len(api.made('put')) == 1

    def test_the_apis_year_refusal_is_shown(self, api):
        api.on('put', '/w9/decisions', error(400, 'tax_year: Choose one of the last five years.'))

        result = invoke('decide', 'local', '12', '2019', 'needed')

        assert result.exit_code == 1 and 'Choose one of the last five years.' in result.output

    def test_decisions_lists_with_filters(self, api):
        row = {
            'vendor_id': 12,
            'vendor_name': 'Northwind',
            'tax_year': 2026,
            'decision': 'needed',
            'note': 'Paid 2,000',
            'decided_at': 'x',
        }
        api.on('get', '/w9/decisions', ok(page(row)))

        result = invoke('decisions', 'local', '--vendor', '12', '--year', '2026')

        assert 'Northwind' in result.output and '1099 needed' in result.output
        assert 'Paid 2,000' in result.output
        assert api.made('get', '/w9/decisions')[0]['params'] == {
            'limit': 50,
            'offset': 0,
            'vendor': 12,
            'year': 2026,
        }

    def test_missing_shows_totals_per_currency_and_the_options(self, api):
        body = {
            'year': 2026, 'vetted_only': True, 'count': 1,
            'results': [{
                'vendor_id': 12, 'vendor_name': 'Northwind', 'vetted': True, 'receipt_count': 3,
                'totals': [{'currency': 'EUR', 'total': '20.00'}, {'currency': 'USD', 'total': '150.50'}],
                'last_date': '2026-05-09', 'open_request_id': REQUEST_ID,
            }],
        }  # fmt: skip
        api.on('get', '/w9/missing', ok(body))

        result = invoke('missing', 'local', '--year', '2026', '--all-vendors')

        text = flat(result)
        assert '20.00 EUR, 150.50 USD' in text and '2026-05-09' in text and 'open' in text
        assert api.made('get', '/w9/missing')[0]['params'] == {'vetted_only': 'false', 'year': 2026}

    def test_nothing_missing(self, api):
        api.on(
            'get', '/w9/missing', ok({'year': 2026, 'vetted_only': True, 'count': 0, 'results': []})
        )

        result = invoke('missing', 'local')

        assert 'No vendor is missing a W-9 for 2026.' in result.output
        assert api.made('get', '/w9/missing')[0]['params'] == {'vetted_only': 'true'}


# -- contacts ------------------------------------------------------------------------------------


class TestContacts:
    def test_list(self, api):
        api.on('get', '/w9/contacts', ok([CONTACT]))

        result = invoke('contacts', 'local')

        assert 'Pat Ledger' in result.output and 'pat@harbor-cpa.com' in result.output
        assert CONTACT_ID in result.output

    def test_add_takes_the_name_as_words(self, api):
        api.on('post', '/w9/contacts', FakeResponse(201, CONTACT))

        result = invoke('contact-add', 'local', 'Pat', 'Ledger', '--email', 'pat@harbor-cpa.com')

        assert result.exit_code == 0
        assert api.made('post', '/w9/contacts')[0]['json'] == {
            'name': 'Pat Ledger', 'email': 'pat@harbor-cpa.com',
        }  # fmt: skip

    def test_edit_finds_the_contact_by_email_name_or_id(self, api):
        api.on('get', '/w9/contacts', ok([CONTACT]))
        api.on('patch', f'/w9/contacts/{CONTACT_ID}', ok({**CONTACT, 'email': 'pat@new.org'}))

        for ref in ('PAT@harbor-cpa.com', 'pat ledger', CONTACT_ID):
            assert invoke('contact-edit', 'local', ref, '--email', 'pat@new.org').exit_code == 0

        assert len(api.made('patch')) == 3
        assert api.made('patch')[0]['json'] == {'email': 'pat@new.org'}

    def test_edit_needs_something_and_an_unknown_or_ambiguous_contact_stops(self, api):
        twin = {**CONTACT, 'id': FORM_ID, 'email': 'other@x.org'}
        api.on('get', '/w9/contacts', ok([CONTACT, twin]))

        nothing = invoke('contact-edit', 'local', 'Pat Ledger')
        unknown = invoke('contact-edit', 'local', 'Nobody', '--name', 'x')
        ambiguous = invoke('contact-edit', 'local', 'Pat Ledger', '--name', 'x')

        assert nothing.exit_code == 2
        assert unknown.exit_code == 1 and 'No contact called "Nobody"' in unknown.output
        assert ambiguous.exit_code == 1 and 'More than one contact matches' in ambiguous.output
        assert api.writes() == []

    def test_delete_asks_first(self, api):
        api.on('get', '/w9/contacts', ok([CONTACT]))
        api.on('delete', f'/w9/contacts/{CONTACT_ID}', FakeResponse(204))

        declined = invoke('contact-delete', 'local', 'pat@harbor-cpa.com', input='n\n')
        assert declined.exit_code == 1 and api.made('delete') == []
        assert invoke('contact-delete', 'local', 'pat@harbor-cpa.com', input='y\n').exit_code == 0
        assert len(api.made('delete')) == 1
        assert invoke('contact-delete', 'local', 'pat@harbor-cpa.com', '--yes').exit_code == 0


# -- sending to accounting -----------------------------------------------------------------------


class TestSend:
    def test_resolves_contacts_and_addresses_asks_and_sends(self, api):
        api.on('get', '/w9/contacts', ok([CONTACT]))
        api.on('post', '/w9/shares', FakeResponse(201, SHARE_DETAIL))

        result = invoke(
            'send', 'local', FORM_ID, FORM2_ID, '--to', 'Pat Ledger', '--to', 'books@x.org',
            '--message', 'Q4', input='y\n',
        )  # fmt: skip

        assert result.exit_code == 0
        assert 'Email 2 W-9s to books@x.org, Pat Ledger <pat@harbor-cpa.com>?' in flat(result)
        assert CONTACT_ID not in flat(result).split('They get')[0]  # a name, not an id
        assert 'They get a link, not the files.' in result.output
        assert api.made('post', '/w9/shares')[0]['json'] == {
            'form_ids': [FORM_ID, FORM2_ID], 'contact_ids': [CONTACT_ID], 'emails': ['books@x.org'],
            'message': 'Q4',
        }  # fmt: skip
        assert 'https://app.example.com/w9s/abc' in result.output

    def test_declining_sends_nothing_and_yes_skips_the_question(self, api):
        api.on('post', '/w9/shares', FakeResponse(201, SHARE_DETAIL))

        declined = invoke('send', 'local', FORM_ID, '--to', 'a@x.org', input='n\n')
        assert declined.exit_code == 1 and api.made('post') == []
        assert invoke('send', 'local', FORM_ID, '--to', 'a@x.org', '--yes').exit_code == 0
        assert len(api.made('post')) == 1

    def test_a_refusal_is_the_apis_message(self, api):
        api.on(
            'post', '/w9/shares', error(400, 'form_ids: Only W-9s that are filled in can be sent.')
        )

        result = invoke('send', 'local', FORM_ID, '--to', 'a@x.org', '--yes')

        assert (
            result.exit_code == 1 and 'Only W-9s that are filled in can be sent.' in result.output
        )

    def test_an_unknown_contact_stops_before_anything_is_sent(self, api):
        api.on('get', '/w9/contacts', ok([CONTACT]))

        result = invoke('send', 'local', FORM_ID, '--to', 'Nobody', '--yes')

        assert result.exit_code == 1 and api.writes() == []

    def test_a_missing_to_is_a_usage_error(self, api):
        assert invoke('send', 'local', FORM_ID).exit_code == 2


class TestShares:
    def test_list_and_detail(self, api):
        api.on('get', '/w9/shares', ok(page(SHARE)))
        api.on('get', f'/w9/shares/{SHARE_ID}', ok(SHARE_DETAIL))

        listed = invoke('shares', 'local')
        detail = invoke('share-get', 'local', SHARE_ID)

        assert SHARE_ID in listed.output and 'pat@harbor-cpa.com' in listed.output
        text = flat(detail)
        assert 'https://app.example.com/w9s/abc' in text
        assert 'Northwind (Northwind Studio LLC)' in text and 'Northwind' in text
        assert '2026-11-18 10:00' in text

    def test_nothing_sent_yet(self, api):
        api.on('get', '/w9/shares', ok(page()))

        assert 'Nothing sent to accounting yet.' in invoke('shares', 'local').output

    def test_unshare_asks_first(self, api):
        api.on('post', f'/w9/shares/{SHARE_ID}/revoke', ok(SHARE_DETAIL))

        assert invoke('unshare', 'local', SHARE_ID, input='n\n').exit_code == 1
        assert api.made('post') == []
        assert invoke('unshare', 'local', SHARE_ID, input='y\n').exit_code == 0
        assert len(api.made('post')) == 1


# -- asking a vendor ------------------------------------------------------------------------------


class TestRequest:
    def test_a_name_is_sent_as_the_vendor_and_an_id_as_vendor_id(self, api):
        api.on('post', '/w9/requests', FakeResponse(201, REQUEST))

        by_name = invoke(
            'request',
            'local',
            'Northwind',
            '--email',
            'billing@northwind.example',
            '--message',
            'Please',
        )
        by_id = invoke('request', 'local', '12')

        assert by_name.exit_code == 0 and by_id.exit_code == 0
        first, second = (c['json'] for c in api.made('post', '/w9/requests'))
        assert first == {
            'email': 'billing@northwind.example',
            'message': 'Please',
            'confirm_new': False,
            'vendor': 'Northwind',
        }
        assert second == {'email': '', 'message': '', 'confirm_new': False, 'vendor_id': 12}
        assert 'and emailed billing@northwind.example' in by_name.output
        assert 'https://app.example.com/w9r/xyz' in by_name.output

    def test_new_vendor_confirms_a_near_name(self, api):
        api.on('post', '/w9/requests', FakeResponse(201, REQUEST))

        invoke('request', 'local', 'Northwind Studios', '--new-vendor')

        assert api.made('post', '/w9/requests')[0]['json']['confirm_new'] is True

    def test_an_open_request_conflict_names_it(self, api):
        api.on(
            'post',
            '/w9/requests',
            error(
                409,
                'A W-9 was already requested from Northwind and is still open.',
                existing_request_id=REQUEST_ID,
            ),
        )

        result = invoke('request', 'local', 'Northwind')

        assert result.exit_code == 1
        text = flat(result)
        assert f'Request {REQUEST_ID} is still open' in text and 'request-revoke' in text

    def test_a_similar_vendor_conflict_says_what_to_do(self, api):
        api.on(
            'post',
            '/w9/requests',
            error(
                409,
                '"Northwind Studios" looks like your vendor "Northwind Studio".',
                similar_vendor_id=12,
                similar_vendor_name='Northwind Studio',
            ),
        )

        result = invoke('request', 'local', 'Northwind Studios')

        text = flat(result)
        assert result.exit_code == 1 and "Use the vendor's id (12), or pass --new-vendor" in text

    def test_list_and_revoke(self, api):
        api.on(
            'get', '/w9/requests', ok(page(REQUEST, {**REQUEST, 'id': FORM_ID, 'state': 'revoked'}))
        )
        api.on('post', f'/w9/requests/{REQUEST_ID}/revoke', ok({**REQUEST, 'state': 'revoked'}))

        listed = invoke('requests', 'local')
        assert REQUEST_ID in listed.output and 'https://app.example.com/w9r/xyz' in listed.output
        assert invoke('request-revoke', 'local', REQUEST_ID, input='n\n').exit_code == 1
        assert api.made('post') == []
        assert invoke('request-revoke', 'local', REQUEST_ID, '--yes').exit_code == 0
        assert len(api.made('post')) == 1


# -- exports ---------------------------------------------------------------------------------------


def make_export(status='ready', *, parts=1, built=True, **fields) -> dict:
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
                'filename': f'w9s-2026-11-17-part-{n}.zip',
                'size_bytes': len(ZIP_BYTES) if built else 0,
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
        'file_count': 3, 'total_bytes': 70, 'part_count': 1, 'price_per_file': 3, 'cost': 9,
        'balance': 100, 'affordable': True, 'frozen': False, 'retention_days': 30,
        'part_bytes': 100 * 1024 * 1024,
    }  # fmt: skip
    quote.update(fields)
    return quote


def ready_export_site(api, overrides: dict | None = None):
    api.on('post', '/w9/exports/quote', ok(make_quote()))
    api.on('post', '/w9/exports', FakeResponse(201, make_export('building', built=False)))
    api.on(
        'get',
        f'/w9/exports/{EXPORT_ID}',
        [ok(make_export('building', built=False)), ok(make_export())],
    )
    api.on(
        'get',
        f'/w9/exports/{EXPORT_ID}/parts/1/url',
        ok(
            {
                'url': STORAGE_URL,
                'filename': 'w9s-2026-11-17-part-1.zip',
                'size_bytes': len(ZIP_BYTES),
                'expires_in': 900,
            }
        ),
    )
    api.on('get', STORAGE_URL, lambda **kw: FakeResponse(200, content=ZIP_BYTES))
    for (method, path), response in (overrides or {}).items():
        api.on(method, path, response)
    return api


class TestExportFiles:
    def run(self, tmp_path, *args, input=None):
        return invoke('export-files', 'local', '--out', str(tmp_path), *args, input=input)

    def test_quotes_asks_creates_waits_and_downloads(self, api, tmp_path):
        ready_export_site(api)
        out = tmp_path / 'zips'

        result = invoke(
            'export-files', 'local', '--out', str(out), '--range', 'custom', '--from', '2026-01-01',
            '--to', '2026-12-31', input='y\n',
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        selection = {'date_range': 'custom', 'date_from': '2026-01-01', 'date_to': '2026-12-31'}
        assert api.made('post', '/w9/exports/quote')[0]['json'] == selection
        assert api.made('post', '/w9/exports')[0]['json'] == {**selection, 'expected_cost': 9}
        assert 'This costs 9 credits. Continue?' in result.output
        assert '3 files (70 B) in 1 zip file of about 100.0 MB each' in result.output
        assert 'Charged 9 credits.' in result.output
        assert (out / 'w9s-2026-11-17-part-1.zip').read_bytes() == ZIP_BYTES
        assert 'Downloaded 1 zip file' in result.output

    def test_yes_accepts_whatever_it_costs_and_sends_no_expected_cost(self, api, tmp_path):
        ready_export_site(api)

        assert self.run(tmp_path, '--yes').exit_code == 0

        assert api.made('post', '/w9/exports/quote')[0]['json'] == {}
        assert api.made('post', '/w9/exports')[0]['json'] == {}

    def test_declining_charges_nothing(self, api, tmp_path):
        ready_export_site(api)

        result = self.run(tmp_path, input='n\n')

        assert result.exit_code == 1 and 'nothing was charged' in result.output
        assert api.made('post', '/w9/exports') == []

    @pytest.mark.parametrize(
        ('typed', 'sent'),
        [
            ('this-month', 'this_month'),
            ('This_Year', 'this_year'),
            ('last-15-days', 'last_15_days'),
            ('ANY', 'any'),
        ],
    )
    def test_the_range_is_sent_as_the_api_names_it(self, api, tmp_path, typed, sent):
        ready_export_site(api)

        self.run(tmp_path, '--yes', '--range', typed)

        assert api.made('post', '/w9/exports/quote')[0]['json'] == {'date_range': sent}

    @pytest.mark.parametrize(
        ('args', 'message'),
        [
            (['--range', 'next-decade'], 'Choose --range any, last-15-days'),
            (['--range', 'this-month', '--from', '2026-01-01'], 'go with --range custom'),
        ],
    )
    def test_a_bad_range_fails_before_any_request(self, api, tmp_path, args, message):
        result = self.run(tmp_path, *args)

        assert result.exit_code == 1 and message in result.output
        assert api.calls == []

    def test_the_api_token_goes_to_the_site_and_never_to_storage(self, api, tmp_path):
        ready_export_site(api)

        self.run(tmp_path, '--yes')

        for call in api.made('get', STORAGE_URL):
            assert 'Authorization' not in (call.get('headers') or {})
        assert all('Authorization' in c['headers'] for c in api.made('post', '/w9/exports'))

    def test_a_folder_that_already_holds_zips_is_refused_before_quoting(self, api, tmp_path):
        ready_export_site(api)
        (tmp_path / 'w9s-2026-11-17-part-1.zip').write_bytes(b'old')

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 1 and 'already holds' in result.output
        assert 'Nothing was charged' in result.output and api.calls == []

    def test_nothing_to_download_frozen_and_too_poor(self, api, tmp_path):
        ready_export_site(
            api, {('post', '/w9/exports/quote'): ok(make_quote(file_count=0, cost=0))}
        )
        empty = self.run(tmp_path, '--yes')
        api.on('post', '/w9/exports/quote', ok(make_quote(frozen=True)))
        frozen = self.run(tmp_path, '--yes')
        api.on('post', '/w9/exports/quote', ok(make_quote(affordable=False, balance=2)))
        poor = self.run(tmp_path, '--yes')

        assert empty.exit_code == 1 and 'export-csv' in empty.output
        assert frozen.exit_code == 1 and 'paused' in frozen.output
        assert poor.exit_code == 1 and 'balance is 2' in poor.output
        assert api.made('post', '/w9/exports') == []

    def test_a_cost_that_changed_is_put_in_the_clis_words(self, api, tmp_path):
        ready_export_site(
            api,
            {
                ('post', '/w9/exports'): error(
                    409,
                    'The cost changed: the export is now 12 credits. Send expected_cost=12 to confirm it.',
                )
            },
        )

        result = self.run(tmp_path, input='y\n')

        assert result.exit_code == 1
        assert 'The cost changed since it was quoted, so nothing was charged.' in flat(result)

    def test_another_export_being_prepared_points_at_exports(self, api, tmp_path):
        ready_export_site(
            api, {('post', '/w9/exports'): error(409, 'Another export is being prepared.')}
        )

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 1 and 'Check `w9 exports local`' in flat(result)

    def test_a_failed_export_reports_the_refund(self, api, tmp_path):
        ready_export_site(
            api,
            {
                ('get', f'/w9/exports/{EXPORT_ID}'): ok(
                    make_export('failed', refunded_credits=9, parts=0)
                )
            },
        )

        result = self.run(tmp_path, '--yes')

        assert (
            result.exit_code == 1
            and 'The export failed and 9 credits were refunded.' in result.output
        )

    def test_ctrl_c_while_waiting_leaves_the_export_building_and_says_how_to_fetch_it(
        self, api, tmp_path
    ):
        def interrupt(**kwargs):
            raise KeyboardInterrupt

        ready_export_site(api, {('get', f'/w9/exports/{EXPORT_ID}'): interrupt})

        result = self.run(tmp_path, '--yes')

        assert result.exit_code == 130
        assert f'w9 export-download local {EXPORT_ID} --out' in flat(result)


class TestExportCompanions:
    def test_list_get_and_delete(self, api):
        api.on('get', '/w9/exports', ok(page(make_export())))
        api.on(
            'get', f'/w9/exports/{EXPORT_ID}', ok(make_export(skipped_count=1, refunded_credits=3))
        )
        api.on('delete', f'/w9/exports/{EXPORT_ID}', FakeResponse(204))

        assert EXPORT_ID in invoke('exports', 'local').output
        shown = flat(invoke('export-get', 'local', EXPORT_ID))
        assert '3 (1 left out: gone when zipped)' in shown and 'Refunded: 3 credits' in shown
        assert invoke('export-delete', 'local', EXPORT_ID, input='n\n').exit_code == 1
        assert api.made('delete') == []
        assert invoke('export-delete', 'local', EXPORT_ID, '--yes').exit_code == 0

    def test_download_skips_a_complete_file_and_refuses_one_of_another_size(self, api, tmp_path):
        ready_export_site(api, {('get', f'/w9/exports/{EXPORT_ID}'): ok(make_export())})
        target = tmp_path / 'w9s-2026-11-17-part-1.zip'
        target.write_bytes(ZIP_BYTES)

        done = invoke('export-download', 'local', EXPORT_ID, '--out', str(tmp_path))
        target.write_bytes(b'short')
        clash = invoke('export-download', 'local', EXPORT_ID, '--out', str(tmp_path))
        forced = invoke('export-download', 'local', EXPORT_ID, '--out', str(tmp_path), '--force')

        assert done.exit_code == 0 and 'already downloaded, skipped' in done.output
        assert clash.exit_code == 1 and 'already exists' in clash.output
        assert forced.exit_code == 0 and target.read_bytes() == ZIP_BYTES

    def test_download_of_an_expired_export_says_so(self, api, tmp_path):
        api.on('get', f'/w9/exports/{EXPORT_ID}', ok(make_export('expired', parts=0)))

        result = invoke('export-download', 'local', EXPORT_ID, '--out', str(tmp_path))

        assert result.exit_code == 1 and 'This export is expired' in result.output


class TestExportCsv:
    CSV = b'legal_name,tin_last4\r\nNorthwind Studio LLC,="4417"\r\n'

    def site(self, api):
        api.on(
            'get',
            '/w9/export.csv',
            lambda **kw: FakeResponse(
                200,
                content=self.CSV,
                headers={'Content-Disposition': 'attachment; filename="w9s-2026-11-30.csv"'},
            ),
        )

    def test_streams_to_a_part_file_then_renames_it(self, api, tmp_path):
        self.site(api)
        out = tmp_path / 'w9s.csv'

        result = invoke('export-csv', 'local', '--out', str(out), '--range', 'this-year')

        assert result.exit_code == 0
        assert out.read_bytes() == self.CSV and not (tmp_path / '.w9s.csv.part').exists()
        assert api.made('get', '/w9/export.csv')[0]['params'] == {'date_range': 'this_year'}

    def test_into_a_folder_it_uses_the_sites_name_and_will_not_overwrite(self, api, tmp_path):
        self.site(api)

        assert invoke('export-csv', 'local', '--out', str(tmp_path)).exit_code == 0
        assert (tmp_path / 'w9s-2026-11-30.csv').read_bytes() == self.CSV
        again = invoke('export-csv', 'local', '--out', str(tmp_path))
        assert again.exit_code == 1 and 'already exists' in again.output
        assert invoke('export-csv', 'local', '--out', str(tmp_path), '--force').exit_code == 0

    def test_an_existing_file_is_refused_before_the_request(self, api, tmp_path):
        out = tmp_path / 'w9s.csv'
        out.write_text('old')

        result = invoke('export-csv', 'local', '--out', str(out))

        assert result.exit_code == 1 and api.calls == []

    def test_a_dropped_connection_leaves_nothing_behind(self, api, tmp_path):
        import requests

        broken = FakeResponse(200, content=b'x' * 200_000)
        broken.fail_mid_stream = requests.exceptions.ChunkedEncodingError('cut')
        api.on('get', '/w9/export.csv', broken)

        result = invoke('export-csv', 'local', '--out', str(tmp_path / 'w9s.csv'))

        assert result.exit_code == 1
        assert [p.name for p in tmp_path.iterdir() if 'token' not in p.name] == []

    def test_a_bad_range_is_refused_locally(self, api, tmp_path):
        result = invoke('export-csv', 'local', '--out', str(tmp_path / 'x.csv'), '--range', 'nope')

        assert result.exit_code == 1 and api.calls == []


def test_the_range_names_match_the_apis_date_ranges():
    """`EXPORT_RANGES` is a copy of `apps.core.date_ranges.DATE_RANGES` (this module never imports
    Django): this fails when the two drift apart."""
    from apps.core.date_ranges import DATE_RANGES

    assert set(w9.EXPORT_RANGES.values()) == {key for key, _label in DATE_RANGES}


def test_the_export_zip_glob_matches_the_sites_part_names():
    from apps.w9.services.export_plan import DOWNLOAD_PREFIX

    assert w9.EXPORT_ZIP_GLOB == f'{DOWNLOAD_PREFIX}-*.zip'


# -- inbox and settings ----------------------------------------------------------------------------


class TestInboxAndSettings:
    def test_inbox(self, api):
        api.on(
            'get',
            '/w9/inbox',
            ok(
                {
                    'address': 'w9+abc12345@ziptrigo.com',
                    'sender_allowlist': ['billing@acme.com'],
                    'recent_emails': [
                        {
                            'id': FORM_ID,
                            'from_address': 'vendor@acme.com',
                            'sender_authenticated': False,
                            'subject': 'My W-9',
                            'received_at': '2026-11-12T10:00:00Z',
                            'status': 'accepted',
                            'outcome': '',
                            'note': '',
                            'form_ids': [FORM2_ID],
                        },
                        {
                            'id': FORM2_ID,
                            'from_address': 'spam@x.org',
                            'sender_authenticated': True,
                            'subject': '[b]Hi[/b]',
                            'received_at': None,
                            'status': 'rejected_sender',
                            'outcome': 'sender not allowed',
                            'note': '',
                            'form_ids': [],
                        },
                    ],
                }
            ),
        )

        text = flat(invoke('inbox', 'local'))

        assert 'w9+abc12345@ziptrigo.com' in text and 'billing@acme.com' in text
        assert 'vendor@acme.com (not verified)' in text and '1 W-9(s)' in text
        assert 'sender not allowed' in text and '[b]Hi[/b]' in text

    def test_regenerate_asks_first(self, api):
        api.on(
            'post',
            '/w9/inbox/regenerate',
            ok({'address': 'w9+new@ziptrigo.com', 'sender_allowlist': [], 'recent_emails': []}),
        )

        assert invoke('regenerate', 'local', input='n\n').exit_code == 1
        assert api.made('post') == []
        result = invoke('regenerate', 'local', '--yes')
        assert result.exit_code == 0 and 'Your new address: w9+new@ziptrigo.com' in result.output

    def test_settings(self, api):
        api.on('get', '/w9/settings', ok(SETTINGS))

        text = flat(invoke('settings', 'local'))

        assert 'Reading W-9s: on, 2 credits per W-9' in text
        assert 'Download files: 3 credits per W-9, kept 30 days' in text
        assert 'Your W-9s: 2 (and 1 in the trash), 4.0 KB stored' in text
        assert 'Storage: ok' in text and 'Credits: 100' in text and 'Tax year: 2026' in text

    def test_settings_when_storage_is_off_or_paused(self, api):
        api.on(
            'get',
            '/w9/settings',
            [ok({**SETTINGS, 'storage_configured': False}), ok({**SETTINGS, 'frozen': True})],
        )

        assert 'not set up on this site' in invoke('settings', 'local').output
        assert 'paused until you add credits' in flat(invoke('settings', 'local'))
