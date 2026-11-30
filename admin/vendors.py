#!python
"""
Vendors CLI

Command line interface for the shared vendors JWT API (`/api/vendors/`, issue #360 phase 5e), on
the model of `admin/notes.py` and `admin/w9.py`: log in, list your vendors with what each app
(Receipts, W-9 Tracker, ...) has filed under them, read one, rename it, mark vendors as vetted,
merge duplicates, add or remove the other names a vendor is known by (aliases, so a receipt read as
"Ross, Inc" is filed under "Ross"), delete one nothing uses and look up which vendor a name would be
filed under.

A vendor is given by its id or its name: **an argument made only of digits is always read as the
id** (even if a vendor is called "1800"); a name is looked up in your vendors (names and the other
names they are known by, ignoring case). An unknown or ambiguous name exits 1 before anything is
written. Nothing here costs credits.
"""

import shlex
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from .utils import (
    EnvironmentAnnotation,
    api_error_text,
    api_request,
    api_url,
    current_environment,
    get_headers,
    logger,
    password_from_prompt_or_env,
    save_token,
    select_environment,
    token_file,
)

app = typer.Typer(
    help=__doc__,
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode='markdown',
)

# The token lives in `~/.vendors_token.<environment>` (`admin.utils.token_file`). Every JWT API
# accepts any valid token of the user, so `login` here is only needed to use this CLI by itself.
CLI = 'vendors'
PASSWORD_ENV = 'VENDORS_PASSWORD'

#: How many vendors one page of the name lookup asks for (the most the API gives).
PAGE = 100

VendorArgument = Annotated[
    str,
    typer.Argument(help='The vendor: its id, or its name (digits only is always read as the id).'),
]
YesAnnotation = Annotated[bool, typer.Option('--yes', '-y', help='Do not ask before going ahead.')]


# -- Plumbing ------------------------------------------------------------------------------------


def _say(message: str) -> None:
    """Log `message` as it is: the logger renders Rich markup, which a name may contain."""
    logger.info(escape(message))


def _fail(message: str) -> typer.Exit:
    logger.error(escape(message))
    return typer.Exit(1)


def _console() -> Console:
    """A console for tables: the terminal's own width, or a wide one when output is piped."""
    console = Console()
    return console if console.is_terminal else Console(width=200)


def _request(method: str, path: str, **kwargs):
    """`api_request` to `/api/vendors<path>` with the stored token (`path` starts with `/`)."""
    return api_request(method, api_url(f'/vendors{path}'), headers=get_headers(CLI), **kwargs)


def _call(method: str, path: str, **kwargs):
    """A request that must succeed; its JSON, or `None` for a 204."""
    response = _request(method, path, **kwargs)
    if not response.ok:
        raise _fail(api_error_text(response))
    return None if response.status_code == 204 else response.json()


def _confirm(question: str, yes: bool) -> None:
    if not yes and not typer.confirm(question):
        raise _fail('Cancelled; nothing was changed.')


def _norm(name: str) -> str:
    return ' '.join(name.casefold().split())


def _summary(vendor: dict) -> str:
    """`ACME (id 12, vetted, 3 receipts)`: how a vendor is named in a message."""
    state = 'vetted' if vendor['vetted'] else 'not vetted'
    used = f', {vendor["usage_text"]}' if vendor['usage_text'] else ''
    return f'{vendor["name"]} (id {vendor["id"]}, {state}{used})'


def _vendor_id(ref: str) -> int:
    """The id of the vendor `ref` names: a number is the id itself; a name is looked up in your
    vendors (the name or one of the other names it is known by, ignoring case), strictly: an
    unknown or ambiguous one exits 1 before anything is written."""
    text = ref.strip()
    if text.isdecimal():
        return int(text)
    # A short name can be a part of the name of many vendors, so the exact one may be past the
    # first page: read the pages (`count` says how many results there are) until the end, or until
    # two vendors already match (ambiguous: no need to read on).
    found: list[dict] = []
    offset = 0
    while True:
        body = _call('get', '/', params={'q': text, 'limit': PAGE, 'offset': offset})
        found.extend(
            vendor
            for vendor in body['results']
            if _norm(vendor['name']) == _norm(text)
            or any(_norm(alias['name']) == _norm(text) for alias in vendor['aliases'])
        )
        offset += len(body['results'])
        if len(found) > 1 or not body['results'] or offset >= body['count']:
            break
    if not found:
        raise _fail(f'No vendor called "{ref}". Use its id (see `list`).')
    if len(found) > 1:
        listed = ', '.join(f'{vendor["name"]} ({vendor["id"]})' for vendor in found)
        raise _fail(f'More than one vendor is called "{ref}": {listed}. Use an id.')
    return found[0]['id']


def _show_page(body: dict, what: str) -> None:
    shown_through = body['offset'] + len(body['results'])
    if shown_through < body['count']:
        _say(
            f'Showing {body["offset"] + 1}-{shown_through} of {body["count"]} {what}. '
            f'Use --offset {shown_through} to see more.'
        )


# -- Commands ------------------------------------------------------------------------------------


@app.command(name='login')
def vendors_login(environment: EnvironmentAnnotation, email: str):
    """
    Authenticate with the API and store the token. The password is read from the
    VENDORS_PASSWORD environment variable, else asked for with the echo hidden: it is never an
    argument (it would stay in the shell's history).

    Example:
        vendors login local me@example.com
    """
    select_environment(environment)
    password = password_from_prompt_or_env(None, PASSWORD_ENV)

    response = api_request(
        'post', api_url('/auth/login'), json={'email': email, 'password': password}
    )
    if not response.ok:
        raise _fail(api_error_text(response, hints=False))
    try:
        save_token(CLI, response.json()['access_token'])
    except OSError as e:
        raise _fail(f'Could not save the token to {token_file(CLI)}: {e}') from e
    logger.info('Successfully authenticated!')


@app.command(name='list')
def vendors_list(
    environment: EnvironmentAnnotation,
    to_vet: bool = typer.Option(False, '--to-vet', help='Only vendors you have not vetted yet.'),
    vetted: bool = typer.Option(False, '--vetted', help='Only vendors you have vetted.'),
    q: str = typer.Option('', '--q', help="Search the vendors' names and the names they go by."),
    limit: int = typer.Option(20, '--limit', help='Max vendors to show (1-100).'),
    offset: int = typer.Option(0, '--offset', help='Number of vendors to skip.'),
):
    """
    List your vendors, with what each app has filed under them.

    Example:
        vendors list local
        vendors list local --to-vet
        vendors list local --q acme
    """
    select_environment(environment)
    if to_vet and vetted:
        raise _fail('Choose --to-vet or --vetted, not both.')
    params: dict = {
        'status': 'to_vet' if to_vet else 'vetted' if vetted else 'all',
        'limit': limit,
        'offset': offset,
    }
    if q:
        params['q'] = q
    body = _call('get', '/', params=params)
    if not body['results']:
        _say('No vendors found.')
        return

    table = Table(title='Your vendors')
    table.add_column('ID', style='cyan', no_wrap=True, justify='right')
    table.add_column('Name')
    table.add_column('Vetted', no_wrap=True)
    table.add_column('In use by')
    for vendor in body['results']:
        table.add_row(
            str(vendor['id']),
            Text(vendor['name']),
            'yes' if vendor['vetted'] else 'to vet',
            Text(vendor['usage_text']),
        )
    _console().print(table)
    _show_page(body, 'vendors')


@app.command(name='get')
def vendors_get(environment: EnvironmentAnnotation, vendor: VendorArgument):
    """
    Show one vendor: whether you vetted it, the other names it is known by and what each app has
    filed under it.

    Example:
        vendors get local 12
        vendors get local ACME
    """
    select_environment(environment)
    data = _call('get', f'/{_vendor_id(vendor)}')

    table = Table(show_header=False, title=Text(data['name']))
    table.add_column(style='bold')
    table.add_column()
    table.add_row('ID', str(data['id']))
    table.add_row('Vetted', data['vetted_at'] or 'no')
    table.add_row('Created', data['created_at'])
    table.add_row(
        'Also known as',
        Text(
            '\n'.join(
                f'{a["name"]} ({a["source"]}{", id " + str(a["id"]) if "id" in a else ""})'
                for a in data['aliases']
            )
            or '-'
        ),
    )
    table.add_row(
        'In use by',
        Text('\n'.join(f'{u["count"]} {u["noun"]} ({u["app"]})' for u in data['usage']) or '-'),
    )
    _console().print(table)


@app.command(name='rename')
def vendors_rename(
    environment: EnvironmentAnnotation,
    vendor: VendorArgument,
    name: Annotated[str, typer.Argument(help='The new name.')],
    not_vetted: bool = typer.Option(
        False, '--not-vetted', help='Leave the vendor unvetted (renaming vets it by default).'
    ),
):
    """
    Rename a vendor: everything filed under it shows the new name, and the old name still
    matches it. If another vendor already has that name, nothing changes and the command says
    which, so you can merge the two with `merge`.

    Example:
        vendors rename local 12 "ACME, LTD"
    """
    select_environment(environment)
    vendor_id = _vendor_id(vendor)
    body: dict = {'name': name}
    if not_vetted:
        body['vetted'] = False

    response = _request('patch', f'/{vendor_id}', json=body)
    if response.status_code == 409:
        try:
            clash = response.json()
        except ValueError:
            clash = None
        if isinstance(clash, dict) and 'conflicting_vendor_id' in clash:
            other_id = clash['conflicting_vendor_id']
            other_name = clash.get('conflicting_vendor_name') or name
            env = current_environment()
            logger.error(
                escape(
                    f'Not renamed: you already have a vendor called "{other_name}" (id {other_id}).'
                )
            )
            logger.error(
                escape(
                    f'To combine them, run: vendors merge {env} {other_id} {vendor_id} '
                    f'(keeps vendor {other_id}).'
                )
            )
            logger.error(
                escape(
                    f'Then, to use the new spelling: vendors rename {env} {other_id} '
                    f'{shlex.quote(name)}'
                )
            )
            raise typer.Exit(1)
    if not response.ok:
        raise _fail(api_error_text(response))
    _say(f'Renamed: {_summary(response.json())}.')


@app.command(name='alias-add')
def vendors_alias_add(
    environment: EnvironmentAnnotation,
    vendor: VendorArgument,
    name: Annotated[str, typer.Argument(help='A name the vendor is also known by.')],
):
    """
    Add a name a vendor is known by (an alias): anything read under it from now on, such as a
    receipt's vendor, is filed under this vendor. What is already filed doesn't move. Case,
    punctuation and endings like LLC or Inc. don't count. If another vendor already has the name,
    nothing changes and the command says which, so you can merge the two with `merge`.

    Example:
        vendors alias-add local Ross "Ross Dress For Less"
    """
    select_environment(environment)
    vendor_id = _vendor_id(vendor)
    response = _request('post', f'/{vendor_id}/aliases', json={'name': name})
    if response.status_code == 409:
        try:
            clash = response.json()
        except ValueError:
            clash = None
        if isinstance(clash, dict) and 'conflicting_vendor_id' in clash:
            other_id = clash['conflicting_vendor_id']
            other_name = clash.get('conflicting_vendor_name') or name
            logger.error(
                escape(
                    f'Not added: "{name}" already belongs to your vendor "{other_name}" '
                    f'(id {other_id}).'
                )
            )
            logger.error(
                escape(
                    f'To combine them, run: vendors merge {current_environment()} {other_id} '
                    f'{vendor_id} (keeps vendor {other_id}).'
                )
            )
            raise typer.Exit(1)
    if not response.ok:
        raise _fail(api_error_text(response))
    _say(f'Known as: {_summary(response.json())}.')


@app.command(name='alias-remove')
def vendors_alias_remove(
    environment: EnvironmentAnnotation,
    vendor: VendorArgument,
    alias: Annotated[
        str,
        typer.Argument(
            help='The name to remove: its id (shown by `get`; digits only are always the id) or '
            'the name itself.'
        ),
    ],
    yes: YesAnnotation = False,
):
    """
    Stop a vendor being known by one of its other names: what is read under it later is no longer
    filed under the vendor (what is already filed stays). The vendor's own name stays; rename the
    vendor to change it.

    Example:
        vendors alias-remove local Ross "Ross, Inc"
        vendors alias-remove local 12 345 --yes
    """
    select_environment(environment)
    vendor_id = _vendor_id(vendor)
    text = alias.strip()
    if text.isdecimal():
        alias_id, label = int(text), f'name {text}'
    else:
        data = _call('get', f'/{vendor_id}')
        found = [a for a in data['aliases'] if _norm(a['name']) == _norm(text)]
        if not found:
            raise _fail(f'"{data["name"]}" has no other name called "{alias}".')
        alias_id, label = found[0]['id'], f'"{found[0]["name"]}"'
    _confirm(f'Remove {label}? What is read under it later will no longer match the vendor.', yes)
    _call('delete', f'/{vendor_id}/aliases/{alias_id}')
    _say(f'Removed {label}.')


@app.command(name='vet')
def vendors_vet(
    environment: EnvironmentAnnotation,
    vendors: Annotated[list[str], typer.Argument(help='The vendors to mark as vetted.')],
    unvet: bool = typer.Option(False, '--unvet', help='Mark them as not vetted instead.'),
):
    """
    Mark vendors as vetted (confirmed by you), so what apps read is matched to them first. A
    vendor that can't be updated doesn't stop the rest (the exit code is non-zero if any failed).

    Example:
        vendors vet local 12 13 ACME
        vendors vet local 12 --unvet
    """
    select_environment(environment)
    failed = 0
    for ref in dict.fromkeys(vendors):
        try:
            vendor_id = _vendor_id(ref)
        except typer.Exit:
            failed += 1
            continue
        response = _request('patch', f'/{vendor_id}', json={'vetted': not unvet})
        if not response.ok:
            failed += 1
            logger.error(escape(f'Vendor {ref}: {api_error_text(response)}'))
            continue
        _say(f'{"Not vetted" if unvet else "Vetted"}: {_summary(response.json())}.')
    if failed:
        raise typer.Exit(1)


@app.command(name='merge')
def vendors_merge(
    environment: EnvironmentAnnotation,
    keep: Annotated[
        str,
        typer.Argument(
            help='The vendor to keep: its id, or its name (digits only is always read as the id).'
        ),
    ],
    vendors: Annotated[list[str], typer.Argument(help='The vendors to merge into it.')],
    yes: YesAnnotation = False,
):
    """
    Merge vendors into one: everything filed under them moves to the vendor you keep and shows its
    name, the names they were known by now match it too, and the merged vendors are deleted. This
    can't be undone.

    Example:
        vendors merge local 12 13 14
        vendors merge local ACME "Acme Industrial" --yes
    """
    select_environment(environment)
    keep_id = _vendor_id(keep)
    others = [i for i in dict.fromkeys(_vendor_id(ref) for ref in vendors) if i != keep_id]
    if not others:
        raise _fail('Give at least one vendor besides the one to keep.')

    # Show what the ids are before asking (and fail on a wrong one before the prompt).
    kept = _call('get', f'/{keep_id}')
    merged = [_call('get', f'/{vendor_id}') for vendor_id in others]
    _say(f'Keep: {_summary(kept)}')
    for vendor in merged:
        _say(f'Merge away: {_summary(vendor)}')
    _confirm('Merge them? This cannot be undone.', yes)

    result = _call('post', '/merge', json={'keep': keep_id, 'merge': others})
    _say(f'Merged {len(others)} into {_summary(result)}.')


@app.command(name='delete')
def vendors_delete(
    environment: EnvironmentAnnotation, vendor: VendorArgument, yes: YesAnnotation = False
):
    """
    Delete a vendor nothing uses. One that an app still has things filed under can't be deleted:
    merge it into another vendor instead.

    Example:
        vendors delete local 12
    """
    select_environment(environment)
    vendor_id = _vendor_id(vendor)
    data = _call('get', f'/{vendor_id}')
    # `deletable` is the server's guard (every row of every app, the Trash, unfinished uploads
    # and decisions included): `usage_text` is only what the apps show, which can be less.
    if not data.get('deletable', True):
        still = (
            f'still has {data["usage_text"]}'
            if data['usage_text']
            else 'is still used by an app (for example a W-9 in the Trash or a 1099 decision)'
        )
        raise _fail(
            f"{data['name']} {still}, so it can't be deleted. "
            f'Merge it into another vendor with `vendors merge {current_environment()} '
            f'<keep> {vendor_id}`.'
        )
    _confirm(f'Delete the vendor {data["name"]}? This cannot be undone.', yes)
    _call('delete', f'/{vendor_id}')
    _say(f'Deleted {data["name"]}.')


@app.command(name='lookup')
def vendors_lookup(
    environment: EnvironmentAnnotation,
    name: Annotated[list[str], typer.Argument(help='The name to look up.')],
):
    """
    Show which of your vendors a name would be filed under (the decision the apps make when they
    read a name), without creating or changing anything.

    Example:
        vendors lookup local "Acme Industries, LLC"
    """
    select_environment(environment)
    text = ' '.join(name)
    body = _call('get', '/lookup', params={'name': text})
    if body['vendor'] is None:
        _say(f'No vendor matches "{text}".')
        return
    vendor = body['vendor']
    how = {
        'exact': 'a vendor with that name',
        'alias': 'the same name once case, punctuation and endings like LLC are ignored',
        'near': 'a close spelling of the name of a vetted vendor',
    }[body['match']]
    state = 'vetted' if vendor['vetted'] else 'not vetted'
    _say(f'"{text}" would be filed under {vendor["name"]} (id {vendor["id"]}, {state}): {how}.')
