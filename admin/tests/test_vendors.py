"""Unit tests for `admin/vendors.py` (the shared vendors JWT API CLI, issue #360 phase 5e):
argument parsing, the request each command sends, how a vendor is named (an id, or a name looked
up strictly), and the questions asked, with every network call mocked. Like the other CLI tests,
this module never touches Django or a database: the CLI is a plain HTTP client over
`/api/vendors/`."""

import json

import pytest
from typer.testing import CliRunner

from admin import vendors

pytestmark = pytest.mark.unit

runner = CliRunner()

BASE = 'http://localhost:8000/api'
LIST = '/vendors/'


def vendor(vendor_id, name, *, vetted=False, aliases=(), usage=(), deletable=None):
    """A vendor as the API returns it; `usage` is `[(app, noun, count)]`. `deletable` is the
    server's guard, which can be false with no usage shown (a W-9 in the Trash, a decision)."""
    items = [{'app': app, 'noun': noun, 'count': count} for app, noun, count in usage]
    text = ' and '.join(f'{count} {noun}' for _app, noun, count in usage)
    return {
        'id': vendor_id,
        'name': name,
        'vetted': vetted,
        'vetted_at': '2026-11-01T10:00:00Z' if vetted else None,
        'aliases': [{'name': alias, 'source': 'user'} for alias in aliases],
        'usage': items,
        'usage_text': text,
        'created_at': '2026-10-01T10:00:00Z',
        'deletable': not usage if deletable is None else deletable,
    }


ACME = vendor(
    12, 'ACME', vetted=True, aliases=('Acme Industrial',), usage=[('receipts', 'receipts', 3)]
)
NORTH = vendor(13, 'Northwind', usage=[('receipts', 'receipts', 2), ('w9', 'W-9 records', 1)])
IDLE = vendor(14, 'Idle Co')
DECIDED = vendor(15, 'Decided Co', deletable=False)  # only a 1099 decision, nothing shown


def page(*results, count=None, offset=0):
    return {
        'count': len(results) if count is None else count,
        'limit': 100,
        'offset': offset,
        'results': list(results),
    }


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, headers=None):
        self.status_code = status_code
        self._json = {} if json_data is None else json_data
        self.headers = headers or {}
        self.ok = 200 <= status_code < 400
        self.text = json.dumps(self._json)

    def close(self):
        pass

    def json(self):
        return self._json


class Api:
    """Records every request and answers from a table of `(method, path) -> response`, a path
    being relative to `/api`. A route is a response or a list of them (served in order, the last
    one repeated)."""

    def __init__(self, monkeypatch):
        self.calls: list[dict] = []
        self.routes: dict[tuple[str, str], object] = {}
        for method in ('get', 'post', 'patch', 'delete'):
            monkeypatch.setattr(f'requests.{method}', self._handler(method))

    def _handler(self, method):
        def handle(url, **kwargs):
            self.calls.append({'method': method, 'url': url, **kwargs})
            path = url.removeprefix(BASE)
            try:
                route = self.routes[(method, path)]
            except KeyError:
                raise AssertionError(f'unexpected {method.upper()} {path}') from None
            if isinstance(route, list):
                return route.pop(0) if len(route) > 1 else route[0]
            return route

        return handle

    def on(self, method, path, json_data=None, status=200):
        self.routes[(method, path)] = FakeResponse(status, json_data)
        return self

    def sent(self, method, path=None):
        return [
            c
            for c in self.calls
            if c['method'] == method and (path is None or c['url'].removeprefix(BASE) == path)
        ]

    def writes(self) -> list[dict]:
        return [c for c in self.calls if c['method'] != 'get' and '/auth/' not in c['url']]


@pytest.fixture
def token_file(token_dir):
    path = token_dir / '.vendors_token.local'
    path.write_text('tok')
    return path


@pytest.fixture
def api(monkeypatch, token_file):
    return Api(monkeypatch).on('get', '/vendors/12', ACME).on('get', '/vendors/13', NORTH)


def flat(result) -> str:
    """The output with the logger's line wrapping undone."""
    return ' '.join(result.output.split())


def invoke(*args, input=None):
    return runner.invoke(vendors.app, [*args], input=input)


class TestLogin:
    def test_it_stores_the_token_and_never_takes_a_password_argument(
        self, api, token_dir, monkeypatch
    ):
        monkeypatch.setenv('VENDORS_PASSWORD', 's3cret')
        api.on('post', '/auth/login', {'access_token': 'new-token'})

        result = invoke('login', 'local', 'me@example.com')

        assert result.exit_code == 0, result.output
        assert (token_dir / '.vendors_token.local').read_text() == 'new-token'
        assert api.sent('post', '/auth/login')[0]['json'] == {
            'email': 'me@example.com',
            'password': 's3cret',
        }
        assert invoke('login', 'local', 'me@example.com', 's3cret').exit_code == 2

    def test_a_refused_login(self, api, monkeypatch):
        monkeypatch.setenv('VENDORS_PASSWORD', 'nope')
        api.on('post', '/auth/login', {'detail': 'Invalid credentials'}, status=401)

        result = invoke('login', 'local', 'me@example.com')

        assert result.exit_code == 1 and 'Invalid credentials' in flat(result)

    def test_commands_need_a_login(self, api, token_file):
        token_file.unlink()

        result = invoke('list', 'local')

        assert result.exit_code != 0 and not api.calls


class TestList:
    def test_the_table(self, api):
        api.on('get', LIST, page(ACME, NORTH))

        result = invoke('list', 'local')

        assert result.exit_code == 0, result.output
        out = flat(result)
        assert 'ACME' in out and '3 receipts' in out
        assert 'Northwind' in out and '2 receipts and 1 W-9 records' in out
        assert api.sent('get', LIST)[0]['params'] == {'status': 'all', 'limit': 20, 'offset': 0}

    def test_filters_and_paging_are_sent(self, api):
        api.on('get', LIST, page(ACME, count=5, offset=2))

        result = invoke('list', 'local', '--vetted', '--q', 'ac', '--limit', '1', '--offset', '2')

        assert result.exit_code == 0, result.output
        assert api.sent('get', LIST)[0]['params'] == {
            'status': 'vetted',
            'limit': 1,
            'offset': 2,
            'q': 'ac',
        }
        assert 'Showing 3-3 of 5 vendors. Use --offset 3 to see more.' in flat(result)

    def test_to_vet(self, api):
        api.on('get', LIST, page(NORTH))

        invoke('list', 'local', '--to-vet')

        assert api.sent('get', LIST)[0]['params']['status'] == 'to_vet'

    def test_to_vet_and_vetted_together_is_refused(self, api):
        result = invoke('list', 'local', '--to-vet', '--vetted')

        assert result.exit_code == 1 and not api.calls

    def test_nothing_found(self, api):
        api.on('get', LIST, page())

        result = invoke('list', 'local')

        assert result.exit_code == 0 and 'No vendors found.' in flat(result)

    def test_a_name_with_markup_is_shown_as_typed(self, api):
        hostile = '[/]'  # a closing tag with nothing to close crashes Rich when read as markup
        api.on('get', LIST, page(vendor(1, hostile)))

        result = invoke('list', 'local')

        assert result.exit_code == 0, result.output
        assert hostile in result.output


class TestNaming:
    def test_a_number_is_the_id_and_costs_no_lookup(self, api):
        result = invoke('get', 'local', '12')

        assert result.exit_code == 0, result.output
        assert not api.sent('get', LIST)

    def test_a_name_is_looked_up_strictly_ignoring_case(self, api):
        api.on('get', LIST, page(ACME, vendor(15, 'ACME Industries Group')))

        result = invoke('get', 'local', 'acme')

        assert result.exit_code == 0, result.output
        assert api.sent('get', LIST)[0]['params'] == {'q': 'acme', 'limit': 100, 'offset': 0}
        assert [c['url'].removeprefix(BASE) for c in api.sent('get')] == [LIST, '/vendors/12']

    def test_an_other_name_it_is_known_by_counts(self, api):
        api.on('get', LIST, page(ACME))

        assert invoke('get', 'local', 'acme  INDUSTRIAL').exit_code == 0
        assert api.sent('get')[-1]['url'].endswith('/vendors/12')

    def test_an_unknown_name_exits_before_anything_is_written(self, api):
        api.on('get', LIST, page(vendor(15, 'ACME Industries Group')))

        result = invoke('rename', 'local', 'acme', 'New')

        assert result.exit_code == 1 and not api.writes()
        assert 'No vendor called "acme"' in flat(result)

    def test_an_ambiguous_name_names_them(self, api):
        api.on('get', LIST, page(vendor(1, 'Acme'), vendor(2, 'ACME', aliases=('acme',))))

        result = invoke('delete', 'local', 'acme', '--yes')

        assert result.exit_code == 1 and not api.writes()
        assert 'More than one vendor is called "acme"' in flat(result)

    def test_it_reads_the_next_page_when_the_exact_name_is_not_on_the_first(self, api):
        filler = [vendor(100 + n, f'Acme {n}') for n in range(100)]
        api.routes[('get', LIST)] = [
            FakeResponse(200, page(*filler, count=101)),
            FakeResponse(200, page(ACME, count=101, offset=100)),
        ]

        result = invoke('get', 'local', 'acme')

        assert result.exit_code == 0, result.output
        assert [c['params']['offset'] for c in api.sent('get', LIST)] == [0, 100]
        assert api.sent('get')[-1]['url'].endswith('/vendors/12')

    def test_it_stops_reading_once_two_vendors_match(self, api):
        api.routes[('get', LIST)] = [
            FakeResponse(200, page(vendor(1, 'Acme'), vendor(2, 'acme'), count=500)),
        ]

        result = invoke('get', 'local', 'acme')

        assert result.exit_code == 1 and len(api.sent('get', LIST)) == 1


class TestGet:
    def test_everything_about_one_vendor(self, api):
        result = invoke('get', 'local', '12')

        assert result.exit_code == 0, result.output
        out = flat(result)
        assert 'Acme Industrial (user)' in out
        assert '3 receipts (receipts)' in out

    def test_the_apis_refusal_is_shown(self, api):
        api.on('get', '/vendors/99', {'detail': 'Not Found'}, status=404)

        result = invoke('get', 'local', '99')

        assert result.exit_code == 1 and '404: Not Found' in flat(result)


class TestRename:
    def test_it_renames(self, api):
        api.on('patch', '/vendors/12', {**ACME, 'name': 'ACME, LTD'})

        result = invoke('rename', 'local', '12', 'ACME, LTD')

        assert result.exit_code == 0, result.output
        assert api.sent('patch')[0]['json'] == {'name': 'ACME, LTD'}
        assert 'Renamed: ACME, LTD (id 12' in flat(result)

    def test_not_vetted(self, api):
        api.on('patch', '/vendors/12', ACME)

        invoke('rename', 'local', '12', 'New', '--not-vetted')

        assert api.sent('patch')[0]['json'] == {'name': 'New', 'vetted': False}

    def test_a_clash_names_the_other_and_the_merge_command(self, api):
        api.on(
            'patch',
            '/vendors/13',
            {
                'detail': 'You already have a vendor called ACME.',
                'conflicting_vendor_id': 12,
                'conflicting_vendor_name': 'ACME',
            },
            status=409,
        )

        result = invoke('rename', 'local', '13', 'Acme Corp')

        assert result.exit_code == 1
        out = flat(result)
        assert 'you already have a vendor called "ACME" (id 12)' in out
        assert 'vendors merge local 12 13' in out
        assert "vendors rename local 12 'Acme Corp'" in out

    def test_another_refusal_is_shown(self, api):
        api.on('patch', '/vendors/12', {'detail': 'Give the vendor a name.'}, status=400)

        result = invoke('rename', 'local', '12', ' ')

        assert result.exit_code == 1 and '400: Give the vendor a name.' in flat(result)


class TestAliases:
    ROSS = {
        **vendor(20, 'Ross', vetted=True),
        'aliases': [
            {'id': 5, 'name': 'Ross, Inc', 'source': 'user'},
            {'id': 6, 'name': 'Ross Dress For Less', 'source': 'extracted'},
        ],
    }

    def test_get_shows_the_alias_ids(self, api):
        api.on('get', '/vendors/20', self.ROSS)

        result = invoke('get', 'local', '20')

        assert 'Ross, Inc (user, id 5)' in flat(result)

    def test_add_posts_the_name(self, api):
        api.on('post', '/vendors/20/aliases', self.ROSS)

        result = invoke('alias-add', 'local', '20', 'Ross, Inc')

        assert result.exit_code == 0, result.output
        assert api.sent('post')[0]['json'] == {'name': 'Ross, Inc'}
        assert 'Known as: Ross (id 20' in flat(result)

    def test_add_by_vendor_name(self, api):
        api.on('get', LIST, page(self.ROSS))
        api.on('post', '/vendors/20/aliases', self.ROSS)

        result = invoke('alias-add', 'local', 'Ross', 'Ross Dress')

        assert result.exit_code == 0, result.output
        assert api.sent('post')[0]['url'].endswith('/vendors/20/aliases')

    def test_a_clash_names_the_other_vendor_and_the_merge_command(self, api):
        api.on(
            'post',
            '/vendors/20/aliases',
            {
                'detail': '"Acme" already belongs to your vendor ACME.',
                'conflicting_vendor_id': 12,
                'conflicting_vendor_name': 'ACME',
            },
            status=409,
        )

        result = invoke('alias-add', 'local', '20', 'Acme')

        out = flat(result)
        assert result.exit_code == 1
        assert '"Acme" already belongs to your vendor "ACME" (id 12)' in out
        assert 'vendors merge local 12 20' in out

    def test_another_refusal_is_shown(self, api):
        api.on('post', '/vendors/20/aliases', {'detail': 'Enter a name.'}, status=400)

        result = invoke('alias-add', 'local', '20', ' ')

        assert result.exit_code == 1 and '400: Enter a name.' in flat(result)

    def test_remove_by_id_asks_first(self, api):
        api.on('delete', '/vendors/20/aliases/5', status=204)

        declined = invoke('alias-remove', 'local', '20', '5', input='n\n')
        assert declined.exit_code == 1 and api.writes() == []

        done = invoke('alias-remove', 'local', '20', '5', '--yes')

        assert done.exit_code == 0, done.output
        assert api.sent('delete')[0]['url'].endswith('/vendors/20/aliases/5')
        assert 'Removed name 5.' in flat(done)

    def test_remove_by_name_looks_the_id_up(self, api):
        api.on('get', '/vendors/20', self.ROSS)
        api.on('delete', '/vendors/20/aliases/6', status=204)

        result = invoke('alias-remove', 'local', '20', 'ross dress for less', '--yes')

        assert result.exit_code == 0, result.output
        assert 'Removed "Ross Dress For Less".' in flat(result)

    def test_remove_an_unknown_name_stops_before_deleting(self, api):
        api.on('get', '/vendors/20', self.ROSS)

        result = invoke('alias-remove', 'local', '20', 'Nope', '--yes')

        assert result.exit_code == 1 and 'has no other name called "Nope"' in flat(result)
        assert api.writes() == []

    def test_remove_the_vendors_own_name_is_refused_by_the_server(self, api):
        api.on(
            'delete',
            '/vendors/20/aliases/9',
            {'detail': "A vendor's own name can't be removed."},
            status=400,
        )

        result = invoke('alias-remove', 'local', '20', '9', '--yes')

        assert result.exit_code == 1 and "own name can't be removed" in flat(result)


class TestVet:
    def test_several_vendors(self, api):
        api.on('patch', '/vendors/12', ACME).on('patch', '/vendors/13', {**NORTH, 'vetted': True})

        result = invoke('vet', 'local', '12', '13', '12')

        assert result.exit_code == 0, result.output
        assert [c['url'].removeprefix(BASE) for c in api.sent('patch')] == [
            '/vendors/12',
            '/vendors/13',
        ]
        assert api.sent('patch')[0]['json'] == {'vetted': True}

    def test_unvet(self, api):
        api.on('patch', '/vendors/12', ACME)

        invoke('vet', 'local', '12', '--unvet')

        assert api.sent('patch')[0]['json'] == {'vetted': False}

    def test_one_failing_does_not_stop_the_rest(self, api):
        api.on('patch', '/vendors/12', {'detail': 'Not Found'}, status=404)
        api.on('patch', '/vendors/13', NORTH)

        result = invoke('vet', 'local', '12', '13')

        assert result.exit_code == 1
        assert len(api.sent('patch')) == 2 and 'Vendor 12: 404' in flat(result)


class TestMerge:
    def test_it_shows_which_is_kept_asks_and_merges(self, api):
        api.on('post', '/vendors/merge', {**ACME, 'usage_text': '5 receipts'})

        declined = invoke('merge', 'local', '12', '13', input='n\n')

        assert declined.exit_code == 1 and not api.writes()
        out = flat(declined)
        assert 'Keep: ACME (id 12' in out and 'Merge away: Northwind (id 13' in out
        assert 'Merge them?' in out

        result = invoke('merge', 'local', '12', '13', '--yes')

        assert result.exit_code == 0, result.output
        assert api.sent('post', '/vendors/merge')[0]['json'] == {'keep': 12, 'merge': [13]}
        assert 'Merged 1 into ACME' in flat(result)

    def test_the_kept_id_and_repeats_are_dropped(self, api):
        api.on('post', '/vendors/merge', ACME)

        invoke('merge', 'local', '12', '13', '12', '13', '--yes')

        assert api.sent('post', '/vendors/merge')[0]['json'] == {'keep': 12, 'merge': [13]}

    def test_nothing_besides_the_one_to_keep_is_refused(self, api):
        result = invoke('merge', 'local', '12', '12', '--yes')

        assert result.exit_code == 1 and not api.calls
        assert 'at least one vendor besides' in flat(result)

    def test_a_wrong_id_fails_before_the_question(self, api):
        api.on('get', '/vendors/99', {'detail': 'Not Found'}, status=404)

        result = invoke('merge', 'local', '12', '99', input='y\n')

        assert result.exit_code == 1 and not api.writes()
        assert 'Merge them?' not in flat(result)

    def test_the_apis_refusal_is_shown(self, api):
        api.on('post', '/vendors/merge', {'detail': 'Try again.'}, status=400)

        result = invoke('merge', 'local', '12', '13', '--yes')

        assert result.exit_code == 1 and '400: Try again.' in flat(result)


class TestDelete:
    def test_an_unused_vendor_asks_first(self, api):
        api.on('get', '/vendors/14', IDLE).on('delete', '/vendors/14', status=204)

        declined = invoke('delete', 'local', '14', input='n\n')

        assert declined.exit_code == 1 and not api.writes()
        assert 'Delete the vendor Idle Co?' in flat(declined)
        assert invoke('delete', 'local', '14', '--yes').exit_code == 0
        assert len(api.sent('delete')) == 1

    def test_a_used_vendor_is_refused_before_asking_and_points_at_merge(self, api):
        result = invoke('delete', 'local', '13', '--yes')

        assert result.exit_code == 1 and not api.writes()
        out = flat(result)
        assert 'Northwind still has 2 receipts and 1 W-9 records' in out
        assert 'vendors merge local <keep> 13' in out

    def test_a_vendor_the_guard_blocks_is_refused_before_asking_even_with_no_usage_shown(self, api):
        api.on('get', '/vendors/15', DECIDED)

        result = invoke('delete', 'local', '15')  # no --yes and no input: it must not ask

        assert result.exit_code == 1 and not api.writes()
        out = flat(result)
        assert 'Decided Co is still used by an app' in out
        assert 'a W-9 in the Trash or a 1099 decision' in out
        assert 'Delete the vendor' not in out
        assert 'vendors merge local <keep> 15' in out

    def test_the_servers_refusal_is_shown_too(self, api):
        api.on('get', '/vendors/14', IDLE)
        api.on('delete', '/vendors/14', {'detail': 'Idle Co still has W-9 records.'}, status=400)

        result = invoke('delete', 'local', '14', '--yes')

        assert result.exit_code == 1 and 'still has W-9 records' in flat(result)


class TestLookup:
    def test_a_match(self, api):
        api.on(
            'get',
            '/vendors/lookup',
            {'vendor': {'id': 12, 'name': 'ACME', 'vetted': True}, 'match': 'alias'},
        )

        result = invoke('lookup', 'local', 'Acme,', 'LLC')

        assert result.exit_code == 0, result.output
        assert api.sent('get', '/vendors/lookup')[0]['params'] == {'name': 'Acme, LLC'}
        out = flat(result)
        assert 'would be filed under ACME (id 12, vetted)' in out and 'ignored' in out

    def test_no_match(self, api):
        api.on('get', '/vendors/lookup', {'vendor': None, 'match': 'none'})

        result = invoke('lookup', 'local', 'Nobody')

        assert result.exit_code == 0 and 'No vendor matches "Nobody".' in flat(result)
