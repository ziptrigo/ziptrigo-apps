#!python
"""
W-9 Tracker CLI

Command line interface for the W-9 Tracker JWT API (`/api/w9/`, issue #360 phase 5d), on the model
of `admin/receipts.py`, `admin/todo.py` and `admin/notes.py`: log in, upload W-9s (each goes
straight to storage), list and read them, fill in the details and file a W-9 under a vendor, mark
what accounting has, make the 1099 decisions, see which vendors are missing a W-9, keep your
accounting contacts, send W-9s to accounting (a link is emailed, never the files), ask a vendor for a
W-9, download your W-9 files as zip files or the list as a CSV, and see the inbox address and the
settings.

A W-9 is addressed by its id (shown by `list`). **Only the last 4 digits of a taxpayer ID are ever
kept or shown**: `edit --tin-last4` refuses a longer number before anything is sent. Commands that
can charge credits (reading a W-9, downloading the files) say so and ask first; `--yes` skips the
question and then accepts whatever it costs.

A vendor is given by its id or its name. A name is looked up through your shared vendor list
(`/api/vendors/`; the commands to rename, vet and merge vendors are `inv vendors`).
"""

import base64
import hashlib
import mimetypes
import re
import shlex
import time
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from .utils import (
    EnvironmentAnnotation,
    NetworkError,
    api_error_text,
    api_request,
    api_url,
    current_environment,
    format_wait,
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

# The token lives in `~/.w9_token.<environment>` (`admin.utils.token_file`).
CLI = 'w9'
PASSWORD_ENV = 'W9_PASSWORD'

# A file can be up to `W9Settings.max_file_bytes` (15 MB by default); a slow connection legitimately
# needs longer than an ordinary API call to finish PUTting one.
FILE_UPLOAD_TIMEOUT_SECONDS = 600
FILE_DOWNLOAD_TIMEOUT_SECONDS = 600
# Read a file for hashing in chunks rather than all at once.
HASH_CHUNK_BYTES = 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 64 * 1024
# Exports: how often to ask whether it is ready (3 s at first, backing off by half again each time
# to at most 15 s) and how long to wait for it by default (minutes). A zip file is about 100 MB.
EXPORT_POLL_SECONDS = 3
EXPORT_POLL_MAX_SECONDS = 15
EXPORT_WAIT_MINUTES = 30
#: What `--range` accepts (as typed, any case, `-` or `_`) -> what the API calls it. These are the
#: keys of `apps.core.date_ranges.DATE_RANGES`; a test fails when the two drift apart.
EXPORT_RANGES: dict[str, str] = {
    name.replace('_', '-'): name
    for name in (
        'any',
        'last_15_days',
        'last_30_days',
        'this_month',
        'this_quarter',
        'this_year',
        'custom',
    )
}
#: The start of every zip file's name (`w9s-2026-11-30-part-01-of-02.zip`).
EXPORT_ZIP_GLOB = 'w9s-*.zip'

#: The content type to claim for each extension the API accepts (the allowed types, by default).
CONTENT_TYPES = {
    '.pdf': 'application/pdf',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.png': 'image/png',
    '.webp': 'image/webp',
    '.heic': 'image/heic',
    '.heif': 'image/heic',
}

YesAnnotation = Annotated[bool, typer.Option('--yes', help='Do not ask before going ahead.')]
FormAnnotation = Annotated[str, typer.Argument(help='The W-9 id (shown by `list`).')]

TABS = ('all', 'to_send', 'sent')
STATUS_LABELS = {
    'received': 'Received',
    'processing': 'Being read',
    'waiting_for_credits': 'Waiting for credits',
    'ready': 'Ready',
    'needs_review': 'Needs review',
    'failed': 'Failed',
}
CLASSIFICATIONS = {
    'individual': 'Individual / sole proprietor',
    'c_corp': 'C corporation',
    's_corp': 'S corporation',
    'partnership': 'Partnership',
    'trust': 'Trust / estate',
    'llc': 'LLC',
    'other': 'Other',
}
LLC_CLASSES = {'c': 'C corp', 's': 'S corp', 'p': 'partnership'}
DECISIONS = {'needed': 'needed', 'not-needed': 'not_needed', 'undecided': 'undecided'}
DECISION_LABELS = {'needed': '1099 needed', 'not_needed': 'No 1099', 'undecided': 'Not decided'}

#: How many vendors one page of the name lookup asks for (the most the API gives).
VENDOR_PAGE = 100

#: Shown instead of what a person might type by mistake into `--tin-last4`.
TIN_TOO_LONG = 'Only the last 4 digits are kept. Enter just the last 4 digits of the number.'


# -- Plumbing ------------------------------------------------------------------------------------


def _say(message: str) -> None:
    """Log `message` as it is: the logger renders Rich markup, which a name may contain."""
    logger.info(escape(message))


def _fail(message: str) -> typer.Exit:
    logger.error(escape(message))
    return typer.Exit(1)


def _console() -> Console:
    """A console for tables: the terminal's own width, or a wide one when output is piped (rich
    would otherwise assume 80 columns and cut ids and names short)."""
    console = Console()
    return console if console.is_terminal else Console(width=200)


def _request(method: str, path: str, **kwargs):
    """`api_request` to `/api/w9<path>` with the stored token."""
    return api_request(method, api_url(f'/w9{path}'), headers=get_headers(CLI), **kwargs)


def _error_message(response) -> str:
    """The API's error as one line. A 409 from asking a vendor for a W-9 names the open request or
    the vendor the name looks like."""
    text = api_error_text(response)
    if response.status_code == 409:
        try:
            body = response.json()
        except ValueError:
            body = {}
        if isinstance(body, dict):
            if body.get('existing_request_id'):
                text += (
                    f' Request {body["existing_request_id"]} is still open: use it, or revoke it '
                    'with `request-revoke`.'
                )
            elif body.get('similar_vendor_id'):
                text += (
                    f" Use the vendor's id ({body['similar_vendor_id']}), or pass --new-vendor "
                    'to make a new one.'
                )
    return text


def _cost_of(response) -> int | None:
    """The real cost a 409 says reading has now (`cost` in its body), or `None` for any other
    response."""
    try:
        body = response.json()
    except ValueError:
        return None
    cost = body.get('cost') if isinstance(body, dict) else None
    return cost if isinstance(cost, int) else None


def _check(response) -> None:
    """Exit non-zero with the API's own error message unless the response is a success."""
    if not response.ok:
        raise _fail(_error_message(response))


def _call(method: str, path: str, **kwargs):
    """A request that must succeed; its JSON, or `None` for a 204."""
    response = _request(method, path, **kwargs)
    _check(response)
    return None if response.status_code == 204 else response.json()


def _confirm(question: str, yes: bool) -> None:
    if not yes and not typer.confirm(question):
        raise _fail('Cancelled; nothing was changed.')


def _credits(amount: int) -> str:
    return f'{amount} credit{"" if amount == 1 else "s"}'


def _norm(name: str) -> str:
    return ' '.join(name.casefold().split())


def _size_text(size: int) -> str:
    """`884 B`, `12.3 MB` (1,024-based, like the website)."""
    value = float(size)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if value < 1024 or unit == 'GB':
            return f'{int(value)} B' if unit == 'B' else f'{value:.1f} {unit}'
        value /= 1024
    return f'{size} B'  # pragma: no cover - the loop always returns


def _day(value: str | None) -> str:
    return (value or '')[:10]


def _show_page(body: dict, noun: str) -> None:
    """The "Showing 1-50 of 120" line under a page of results."""
    shown_through = body['offset'] + len(body['results'])
    if shown_through < body['count']:
        _say(
            f'Showing {body["offset"] + 1}-{shown_through} of {body["count"]} {noun}. '
            f'Use --offset {shown_through} to see more.'
        )


# -- Vendors and contacts ------------------------------------------------------------------------


def _vendor_id(ref: str) -> int:
    """The id of the vendor `ref` names: a number is the id itself; a name is looked up in your
    vendors (names and the other names they are known by, ignoring case). An unknown or ambiguous
    one exits 1 before anything is written."""
    text = ref.strip()
    if text.isdecimal():
        return int(text)
    # A short name can be a part of the name of many vendors, so the exact one may be past the
    # first page: read the pages (`count` says how many results there are) until the end, or until
    # two vendors already match (ambiguous: no need to read on).
    found: list[dict] = []
    offset = 0
    while True:
        response = api_request(
            'get',
            api_url('/vendors/'),
            params={'q': text, 'limit': VENDOR_PAGE, 'offset': offset},
            headers=get_headers(CLI),
        )
        _check(response)
        body = response.json()
        found.extend(
            vendor
            for vendor in body['results']
            if _norm(vendor['name']) == _norm(text)
            or any(_norm(alias['name']) == _norm(text) for alias in vendor.get('aliases', []))
        )
        offset += len(body['results'])
        if len(found) > 1 or not body['results'] or offset >= body['count']:
            break
    if not found:
        raise _fail(
            f'No vendor called "{ref}". Use its id, or make a new one on purpose with '
            '`edit --new-vendor NAME` or `request`.'
        )
    if len(found) > 1:
        listed = ', '.join(f'{vendor["name"]} ({vendor["id"]})' for vendor in found)
        raise _fail(f'More than one vendor is called "{ref}": {listed}. Use an id.')
    return found[0]['id']


def _match_contact(known: list[dict], ref: str) -> dict:
    """The contact `ref` names: its id, its email or its name, ignoring case."""
    wanted = _norm(ref)
    matches = [
        contact
        for contact in known
        if contact['id'] == ref.strip().lower()
        or _norm(contact['email']) == wanted
        or _norm(contact['name']) == wanted
    ]
    if not matches:
        raise _fail(f'No contact called "{ref}". See `contacts`.')
    if len(matches) > 1:
        raise _fail(f'More than one contact matches "{ref}". Use its id (see `contacts`).')
    return matches[0]


# -- Formatting ----------------------------------------------------------------------------------


def _tin_text(form: dict) -> str:
    """`EIN ••4417`, `SSN ••0921`, `••4417`, or empty. Never more than the last 4 digits."""
    if not form['tin_last4']:
        return ''
    kind = form['tin_type'].upper()
    return f'{kind} ••{form["tin_last4"]}'.strip()


def _status_text(form: dict) -> str:
    if form['deleted_at']:
        return 'In the trash'
    return STATUS_LABELS.get(form['status'], form['status'])


def _vendor_text(form: dict) -> str:
    vendor = form['vendor']
    return '' if vendor is None else vendor['name']


def _classification(form: dict) -> str:
    value = form['tax_classification']
    if not value:
        return ''
    text = CLASSIFICATIONS.get(value, value)
    if value == 'llc' and form['llc_tax_class']:
        text = f'LLC ({LLC_CLASSES.get(form["llc_tax_class"], form["llc_tax_class"])})'
    elif value == 'other' and form['other_classification']:
        text = f'Other: {form["other_classification"]}'
    return text


def _sha256_base64_file(path: Path) -> str:
    """Base64-encoded SHA-256 digest of the file at `path`, read in chunks. This is the value
    storage checks the upload against (`x-amz-checksum-sha256`) and the API binds into the
    presigned URL."""
    digest = hashlib.sha256()
    with path.open('rb') as fh:
        while chunk := fh.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return base64.b64encode(digest.digest()).decode()


# -- Commands: account ---------------------------------------------------------------------------


@app.command(name='login')
def w9_login(
    environment: EnvironmentAnnotation,
    email: str,
):
    """
    Authenticate with the API and store the token. The password is read from the W9_PASSWORD
    environment variable, else asked for with the echo hidden: it is never an argument (it would
    stay in the shell's history).

    Example:
        w9 login local me@example.com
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


@app.command(name='settings')
def w9_settings(environment: EnvironmentAnnotation):
    """
    Show what W-9 Tracker costs and allows, and where your account stands.

    Example:
        w9 settings local
    """
    select_environment(environment)
    body = _call('get', '/settings')
    console = _console()
    rows = [
        (
            'Reading W-9s',
            f'{"on" if body["reading_enabled"] else "off"}, '
            f'{_credits(body["price_per_file"])} per W-9',
        ),
        (
            'Download files',
            f'{_credits(body["export_price_per_file"])} per W-9, kept '
            f'{body["export_retention_days"]} days',
        ),
        ('Largest file', _size_text(body['max_file_bytes'])),
        ('W-9s per day', str(body['max_files_per_user_per_day'])),
        ('Trash', f'{body["trash_days"]} days'),
        ('Links to accounting last', f'{body["share_days"]} days'),
        ('Links to vendors last', f'{body["request_days"]} days'),
        (
            'Your W-9s',
            f'{body["form_count"]} (and {body["trashed_count"]} in the trash), '
            f'{_size_text(body["stored_bytes"])} stored',
        ),
        (
            'Storage',
            'not set up on this site'
            if not body['storage_configured']
            else 'paused until you add credits'
            if body['frozen']
            else 'ok',
        ),
        ('Credits', str(body['credits_balance'])),
        ('Tax year', str(body['tax_year'])),
    ]
    for label, value in rows:
        console.print(f'[cyan]{label}:[/cyan] {escape(value)}', highlight=False)


# -- Commands: W-9s ------------------------------------------------------------------------------


@app.command(name='list')
def w9_list(
    environment: EnvironmentAnnotation,
    tab: str = typer.Option('all', '--tab', help='all, to_send (ready, not sent) or sent.'),
    status: str | None = typer.Option(
        None,
        '--status',
        help='received, processing, waiting_for_credits, ready, needs_review or failed, '
        'comma-separated; in_progress stands for the first three.',
    ),
    vendor: str | None = typer.Option(
        None, '--vendor', help='Only this vendor (id or name), or "none" for W-9s with no vendor.'
    ),
    q: str = typer.Option('', '--q', help='Search the names, the vendor and the file name.'),
    trashed: bool = typer.Option(False, '--trashed', help='List the Trash instead.'),
    limit: int = typer.Option(50, '--limit', help='Max W-9s to show (1-100).'),
    offset: int = typer.Option(0, '--offset', help='Number of W-9s to skip.'),
):
    """
    List your W-9s, newest first.

    Example:
        w9 list local
        w9 list local --tab to_send
        w9 list local --vendor Northwind --q llc
        w9 list local --trashed
    """
    select_environment(environment)
    params: dict = {'limit': limit, 'offset': offset, 'q': q}
    if tab != 'all':
        params['tab'] = tab
    if status:
        params['status'] = status
    if vendor:
        params['vendor'] = 'none' if vendor.strip().lower() == 'none' else _vendor_id(vendor)
    if trashed:
        params['trashed'] = 'true'
    body = _call('get', '/forms', params=params)
    forms = body['results']
    if not forms:
        _say('No W-9s.')
        return

    table = Table(title='Your W-9s')
    table.add_column('ID', style='cyan', no_wrap=True)
    table.add_column('Vendor')
    table.add_column('Legal name')
    table.add_column('Taxpayer ID', no_wrap=True)
    table.add_column('Status', no_wrap=True)
    table.add_column('Sent', no_wrap=True)
    for form in forms:
        table.add_row(
            form['id'],
            Text(_vendor_text(form)),
            Text(form['legal_name'] or form['original_filename']),
            _tin_text(form),
            _status_text(form),
            _day(form['sent_at']),
        )
    _console().print(table)
    _show_page(body, 'W-9s')


@app.command(name='get')
def w9_get(environment: EnvironmentAnnotation, form_id: FormAnnotation):
    """
    Show one W-9: every field, where it came from, whether accounting has it and what reading it
    cost. Only the last 4 digits of the taxpayer ID exist.

    Example:
        w9 get local 1b6e2f4a-...
    """
    select_environment(environment)
    form = _call('get', f'/forms/{form_id}')
    console = _console()
    vendor = form['vendor']
    status = _status_text(form)
    if form['failure_reason']:
        status += f' ({form["failure_reason"].replace("_", " ")})'
    source = form['source']
    if source == 'email':
        proof = 'verified' if form['email_from_authenticated'] else 'not verified'
        source = f'email from {form["email_from"] or "an unknown sender"} ({proof})'
    reading = form['reading']
    if reading['never_read']:
        reading_text = 'not read automatically'
    else:
        reading_text = _credits(reading['credits_charged']) + (
            ', refunded' if reading['refunded'] else ''
        )
    rows = [
        ('ID', form['id']),
        ('Status', status),
        (
            'Vendor',
            ''
            if vendor is None
            else f'{vendor["name"]} (id {vendor["id"]}, {"vetted" if vendor["vetted"] else "not vetted"})',
        ),
        ('Legal name', form['legal_name']),
        ('Business name', form['business_name']),
        ('Classification', _classification(form)),
        ('Exempt payee code', form['exempt_payee_code']),
        ('FATCA code', form['fatca_code']),
        ('Address', form['address'].replace('\n', ', ')),
        ('Taxpayer ID', _tin_text(form)),
        ('Signed on', form['signed_on'] or ''),
        ('Form revision', form['form_revision']),
        (
            'File',
            f'{form["original_filename"]} ({form["content_type"]}, '
            f'{_size_text(form["size_bytes"])})',
        ),
        ('Source', source),
        (
            'Sent to accounting',
            (_day(form['sent_at']) + (f': {form["sent_note"]}' if form['sent_note'] else ''))
            if form['sent_at']
            else '',
        ),
        ('Reading', reading_text),
        ('Missing', ', '.join(form['missing_fields'])),
        ('Notes', form['notes']),
        ('Added', form['created_at']),
        ('Updated', form['updated_at']),
        ('Trashed', form['deleted_at'] or ''),
    ]
    for label, value in rows:
        if value:
            console.print(f'[cyan]{label}:[/cyan] {escape(str(value))}', highlight=False)


class UploadFailed(Exception):
    """One file's upload failed; the message says why. The batch carries on with the next file."""


def _collect_files(paths: list[Path]) -> list[Path]:
    """Expand files and folders (recursively, sorted for deterministic output) into the flat list
    of files to upload. A file of a type the API doesn't accept, or an empty one, is skipped with a
    warning rather than aborting the batch; a path that doesn't exist is an error."""
    found: list[Path] = []
    for path in paths:
        if path.is_dir():
            candidates = sorted(p for p in path.rglob('*') if p.is_file())
        elif path.is_file():
            candidates = [path]
        else:
            raise _fail(f'Not found: {path}')
        for candidate in candidates:
            if candidate.suffix.lower() not in CONTENT_TYPES:
                logger.warning(escape(f'Skipping unsupported file type: {candidate}'))
            elif candidate.stat().st_size == 0:
                logger.warning(escape(f'Skipping empty file: {candidate}'))
            else:
                found.append(candidate)
    return found


def _upload_file(path: Path, vendor_id: int | None) -> dict:
    """Upload one file: `POST /uploads` for a presigned URL, `PUT` the bytes to it with the headers
    the API returned, then `POST /uploads/{id}/complete`. Returns the W-9. (An upload that fails
    after it started is removed by the server within 24 hours.)

    Raises:
        UploadFailed: the API refused the file (with its message), or the `PUT` failed.
    """
    headers = get_headers(CLI)
    payload = {
        'filename': path.name,
        'size': path.stat().st_size,
        'content_type': CONTENT_TYPES.get(path.suffix.lower())
        or mimetypes.guess_type(path.name)[0]
        or '',
        'checksum_sha256': _sha256_base64_file(path),
    }
    if vendor_id is not None:
        payload['vendor_id'] = vendor_id
    start = api_request(
        'post', api_url('/w9/uploads'), json=payload, headers=headers, exit_on_error=False
    )
    if not start.ok:
        raise UploadFailed(_error_message(start))
    ticket = start.json()

    try:
        put = api_request(
            'put',
            ticket['url'],
            data=path.read_bytes(),
            headers=ticket['headers'],
            timeout=FILE_UPLOAD_TIMEOUT_SECONDS,
            exit_on_error=False,
        )
    except (NetworkError, OSError) as e:
        raise UploadFailed(f'upload failed: {e}') from e
    if not put.ok:
        raise UploadFailed(f'the upload to storage failed ({put.status_code})')

    complete = api_request(
        'post',
        api_url(f'/w9/uploads/{ticket["form_id"]}/complete'),
        headers=headers,
        exit_on_error=False,
    )
    if not complete.ok:
        raise UploadFailed(_error_message(complete))
    return complete.json()


@app.command(name='upload')
def w9_upload(
    environment: EnvironmentAnnotation,
    paths: list[Path] = typer.Argument(
        ..., help='W-9 files (PDF, JPG, PNG, HEIC, WebP) or folders of them.'
    ),
    vendor: str | None = typer.Option(
        None, '--vendor', help='File the W-9s under this vendor (id or name).'
    ),
):
    """
    Upload W-9s: each file goes straight to storage and is verified. Files of another type, empty
    files and folders' stray files are skipped with a warning; a file that fails doesn't stop the
    rest (the exit code is non-zero if any did). Reading them is automatic when the site has it
    switched on (see `settings`), which costs credits per W-9.

    Example:
        w9 upload local northwind-w9.pdf
        w9 upload local ./scans --vendor Northwind
    """
    select_environment(environment)
    get_headers(CLI)  # not logged in: say so before reading any file
    vendor_id = _vendor_id(vendor) if vendor else None

    files = _collect_files(list(paths))
    if not files:
        raise _fail('No files to upload.')

    failed = 0
    for path in files:
        try:
            form = _upload_file(path, vendor_id)
        except (UploadFailed, NetworkError) as e:
            failed += 1
            logger.error(escape(f'{path.name}: {e}'))
        else:
            _say(f'{path.name}: uploaded as {form["id"]} ({_status_text(form)})')

    _say(f'{len(files) - failed} of {len(files)} uploaded.')
    if failed:
        raise typer.Exit(1)


@app.command(name='edit')
def w9_edit(
    environment: EnvironmentAnnotation,
    form_id: FormAnnotation,
    legal_name: str | None = typer.Option(None, '--legal-name', help='Line 1 of the form.'),
    business_name: str | None = typer.Option(None, '--business-name', help='Line 2 of the form.'),
    vendor: str | None = typer.Option(
        None, '--vendor', help='File it under this vendor of yours (its id or name).'
    ),
    new_vendor: str | None = typer.Option(
        None, '--new-vendor', help='Make a new vendor with this name and file it under it.'
    ),
    no_vendor: bool = typer.Option(False, '--no-vendor', help='Take it off its vendor.'),
    classification: str | None = typer.Option(
        None,
        '--classification',
        help='individual, c_corp, s_corp, partnership, trust, llc, other (empty to clear).',
    ),
    llc_class: str | None = typer.Option(None, '--llc-class', help='c, s or p (with llc).'),
    other_classification: str | None = typer.Option(
        None, '--other-classification', help='What "other" is.'
    ),
    exempt_code: str | None = typer.Option(None, '--exempt-code', help='Exempt payee code.'),
    fatca_code: str | None = typer.Option(None, '--fatca-code', help='FATCA reporting code.'),
    address: str | None = typer.Option(None, '--address', help='Street, city, state and ZIP.'),
    tin_type: str | None = typer.Option(None, '--tin-type', help='ssn or ein.'),
    tin_last4: str | None = typer.Option(
        None, '--tin-last4', help='The last 4 digits of the taxpayer ID. Never the whole number.'
    ),
    signed_on: str | None = typer.Option(None, '--signed-on', help='YYYY-MM-DD.'),
    clear_signed_on: bool = typer.Option(False, '--clear-signed-on', help='Remove the date.'),
    form_revision: str | None = typer.Option(None, '--form-revision', help='E.g. "March 2024".'),
    notes: str | None = typer.Option(None, '--notes', help='Your own notes (empty to clear).'),
):
    """
    Change the details of a W-9 and/or file it under a vendor (only what you pass is changed; an
    empty value clears a field). A W-9 with a vendor and a legal name is ready to send. **Only the
    last 4 digits of the taxpayer ID are kept: a longer --tin-last4 is refused here, before
    anything is sent.**

    Example:
        w9 edit local 1b6e2f4a-... --legal-name "Northwind Studio LLC" --vendor Northwind
        w9 edit local 1b6e2f4a-... --tin-type ein --tin-last4 4417 --signed-on 2026-03-04
    """
    select_environment(environment)
    get_headers(CLI)
    if sum(bool(option) for option in (vendor, new_vendor, no_vendor)) > 1:
        raise typer.BadParameter('Use only one of --vendor, --new-vendor and --no-vendor.')
    if signed_on and clear_signed_on:
        raise typer.BadParameter('Use --signed-on or --clear-signed-on, not both.')
    if tin_last4 is not None and sum(ch.isdigit() for ch in tin_last4) > 4:
        raise _fail(TIN_TOO_LONG)  # the number is never sent, and never printed back
    if signed_on is not None and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', signed_on):
        raise typer.BadParameter('--signed-on: use YYYY-MM-DD.')

    changes: dict = {}
    for key, value in (
        ('legal_name', legal_name),
        ('business_name', business_name),
        ('tax_classification', classification),
        ('llc_tax_class', llc_class),
        ('other_classification', other_classification),
        ('exempt_payee_code', exempt_code),
        ('fatca_code', fatca_code),
        ('address', address),
        ('tin_type', tin_type),
        ('tin_last4', tin_last4),
        ('signed_on', signed_on),
        ('form_revision', form_revision),
        ('notes', notes),
    ):
        if value is not None:
            changes[key] = value or None
    if clear_signed_on:
        changes['signed_on'] = None
    if no_vendor:
        changes['vendor'] = None
    elif new_vendor:
        changes['vendor'] = new_vendor  # on purpose: a name no vendor has makes a new one
    elif vendor:
        # Strictly, like every other command: a typo is an error, never a new vendor.
        changes['vendor_id'] = _vendor_id(vendor)
    if not changes:
        raise typer.BadParameter('Nothing to change: pass at least one option.')

    form = _call('patch', f'/forms/{form_id}', json=changes)
    _say(f'Saved: {form["legal_name"] or form["original_filename"]} ({_status_text(form)}).')


def _each(form_ids: list[str], what: str, run) -> None:
    """Run `run(form_id)` for each id; one failing doesn't stop the rest (exit 1 if any did)."""
    failed = 0
    for form_id in form_ids:
        try:
            response = run(form_id)
        except NetworkError as e:
            failed += 1
            logger.error(escape(f'{form_id}: {e}'))
            continue
        if response.ok:
            _say(f'{form_id}: {what}.')
        else:
            failed += 1
            logger.error(escape(f'{form_id}: {_error_message(response)}'))
    if failed:
        raise typer.Exit(1)


@app.command(name='sent')
def w9_sent(
    environment: EnvironmentAnnotation,
    form_ids: list[str] = typer.Argument(..., help='The W-9 ids.'),
    note: str = typer.Option('', '--note', help='A note, e.g. "Sent by post".'),
):
    """
    Say accounting has these W-9s (they went another way). Only a ready W-9 (a vendor and a legal
    name) can be marked. One failing doesn't stop the rest.

    Example:
        w9 sent local 1b6e2f4a-... --note "Sent by post"
    """
    select_environment(environment)
    get_headers(CLI)
    _each(
        form_ids,
        'marked as sent',
        lambda form_id: _request(
            'post', f'/forms/{form_id}/sent', json={'note': note}, exit_on_error=False
        ),
    )


@app.command(name='unsent')
def w9_unsent(
    environment: EnvironmentAnnotation,
    form_ids: list[str] = typer.Argument(..., help='The W-9 ids.'),
):
    """
    Take the "sent" mark off W-9s (it was a mistake).

    Example:
        w9 unsent local 1b6e2f4a-...
    """
    select_environment(environment)
    get_headers(CLI)
    _each(
        form_ids,
        'marked as not sent',
        lambda form_id: _request('post', f'/forms/{form_id}/unsent', exit_on_error=False),
    )


@app.command(name='trash')
def w9_trash(
    environment: EnvironmentAnnotation,
    form_ids: list[str] = typer.Argument(..., help='The W-9 ids.'),
):
    """
    Move W-9s to the Trash. They keep counting toward storage until they are deleted for good (see
    `settings` for how long), and `restore` brings them back.

    Example:
        w9 trash local 1b6e2f4a-...
    """
    select_environment(environment)
    get_headers(CLI)
    _each(
        form_ids,
        'moved to the trash',
        lambda form_id: _request('delete', f'/forms/{form_id}', exit_on_error=False),
    )


@app.command(name='restore')
def w9_restore(
    environment: EnvironmentAnnotation,
    form_ids: list[str] = typer.Argument(..., help='The W-9 ids.'),
):
    """
    Take W-9s out of the Trash.

    Example:
        w9 restore local 1b6e2f4a-...
    """
    select_environment(environment)
    get_headers(CLI)
    _each(
        form_ids,
        'restored',
        lambda form_id: _request('post', f'/forms/{form_id}/restore', exit_on_error=False),
    )


@app.command(name='read')
def w9_read(
    environment: EnvironmentAnnotation,
    form_id: FormAnnotation,
    yes: bool = typer.Option(
        False, '--yes', '-y', help='Do not ask to confirm the cost (and accept whatever it is).'
    ),
):
    """
    Read a W-9 automatically (or read it again): the fields you typed and your notes are kept. It
    costs credits (nothing is asked for a free reading), so the cost is shown and you are asked to
    confirm it first; the confirmed amount is sent, so a price that changed meanwhile is refused,
    not charged. It is read in the background: check the result with `get`.

    Example:
        w9 read local 1b6e2f4a-...
    """
    select_environment(environment)
    get_headers(CLI)
    settings = _call('get', '/settings')
    if not settings['reading_enabled']:
        raise _fail('Reading W-9s is switched off on this site. Fill in the details yourself.')
    price = settings['price_per_file']
    params = None
    if not yes:
        if price > 0:
            _say(f'Your balance is {settings["credits_balance"]}.')
            if not typer.confirm(f'Reading this W-9 costs {_credits(price)}. Continue?'):
                raise _fail('Cancelled; nothing was charged.')
        params = {'expected_cost': price}

    response = _request('post', f'/forms/{form_id}/reprocess', params=params)
    if response.status_code == 409 and _cost_of(response) is not None:
        raise _fail(
            'The cost changed since it was shown, so nothing was charged. Run the command again '
            'to see the new price.'
        )
    _check(response)
    _say(
        f'Reading {form_id}. This usually takes a few seconds: see `get {current_environment()} '
        f'{form_id}`.'
    )


@app.command(name='fill-in')
def w9_fill_in(environment: EnvironmentAnnotation, form_id: FormAnnotation):
    """
    Fill a W-9 in yourself instead of waiting for credits: cancels the pending reading of a W-9
    that is waiting for credits (nothing was charged while it waited).

    Example:
        w9 fill-in local 1b6e2f4a-...
    """
    select_environment(environment)
    form = _call('post', f'/forms/{form_id}/fill-in')
    _say(f'{form["id"]}: {_status_text(form)}. Nothing was charged.')


@app.command(name='download')
def w9_download(
    environment: EnvironmentAnnotation,
    form_id: FormAnnotation,
    out: Path | None = typer.Option(
        None, '--out', '-o', help='Where to save it: a file, or a folder (default: here).'
    ),
    force: bool = typer.Option(False, '--force', help='Overwrite an existing file.'),
):
    """
    Download the original file of a W-9. It is written to a temporary file next to the target and
    renamed into place only when complete, so a dropped connection never leaves a cut-off file.

    Example:
        w9 download local 1b6e2f4a-... --out ./northwind-w9.pdf
    """
    select_environment(environment)
    link = _call('get', f'/forms/{form_id}/file', params={'disposition': 'attachment'})
    name = Path(link['filename'].replace('\\', '/')).name or 'w9'
    target = out if out is not None else Path(name)
    if target.is_dir():
        target = target / name
    if not target.parent.is_dir():
        raise _fail(f'Not a folder: {target.parent}')
    if target.exists() and not force:
        raise _fail(f'{target} already exists. Use --force to overwrite it.')
    size = _stream_to(link['url'], target)
    _say(f'Wrote {target} ({size:,} bytes).')


def _stream_to(url: str, target: Path) -> int:
    """Stream the storage URL to `.<name>.part` next to `target`, then rename it into place. The
    presigned URL carries its own authorisation: the API token is never sent to storage. Returns
    the size written."""
    import requests

    response = api_request('get', url, stream=True, timeout=FILE_DOWNLOAD_TIMEOUT_SECONDS)
    try:
        if not response.ok:
            raise _fail(f'The download failed ({response.status_code}).')
        partial = target.with_name(f'.{target.name}.part')
        size = 0
        try:
            with partial.open('wb') as fh:
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_BYTES):
                    fh.write(chunk)
                    size += len(chunk)
            partial.replace(target)
        except (requests.exceptions.RequestException, OSError) as e:
            partial.unlink(missing_ok=True)
            raise _fail(f'Download failed, nothing written to {target}: {e}') from e
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
    finally:
        response.close()
    return size


# -- Commands: 1099 decisions and the Missing W-9 list --------------------------------------------


@app.command(name='decide')
def w9_decide(
    environment: EnvironmentAnnotation,
    vendor: str = typer.Argument(..., help='The vendor (id or name).'),
    year: int = typer.Argument(..., help='The tax year (this year or one of the four before).'),
    decision: str = typer.Argument(..., help='needed, not-needed or undecided.'),
    note: str = typer.Option('', '--note', help='A note about the decision.'),
):
    """
    Record accounting's 1099 decision for a vendor and a tax year. `undecided` removes the decision
    unless a note is given.

    Example:
        w9 decide local Northwind 2026 needed --note "Paid 2,000"
        w9 decide local 12 2025 not-needed
    """
    select_environment(environment)
    key = decision.strip().lower().replace('_', '-')
    if key not in DECISIONS:
        raise typer.BadParameter(f'use one of {", ".join(DECISIONS)}.')
    get_headers(CLI)
    body = _call(
        'put',
        '/decisions',
        json={
            'vendor_id': _vendor_id(vendor),
            'tax_year': year,
            'decision': DECISIONS[key],
            'note': note,
        },
    )
    _say(f'{body["vendor_name"]} {body["tax_year"]}: {DECISION_LABELS[body["decision"]]}.')


@app.command(name='decisions')
def w9_decisions(
    environment: EnvironmentAnnotation,
    vendor: str | None = typer.Option(None, '--vendor', help='Only this vendor (id or name).'),
    year: int | None = typer.Option(None, '--year', help='Only this tax year.'),
    limit: int = typer.Option(50, '--limit', help='Max decisions to show (1-100).'),
    offset: int = typer.Option(0, '--offset', help='Number of decisions to skip.'),
):
    """
    List the 1099 decisions you have recorded (a year with none is "not decided").

    Example:
        w9 decisions local --year 2026
    """
    select_environment(environment)
    params: dict = {'limit': limit, 'offset': offset}
    if vendor:
        params['vendor'] = _vendor_id(vendor)
    if year is not None:
        params['year'] = year
    body = _call('get', '/decisions', params=params)
    if not body['results']:
        _say('No decisions recorded.')
        return
    table = Table(title='1099 decisions')
    table.add_column('Vendor')
    table.add_column('Year', no_wrap=True)
    table.add_column('Decision', no_wrap=True)
    table.add_column('Note')
    for row in body['results']:
        table.add_row(
            Text(row['vendor_name']),
            str(row['tax_year']),
            DECISION_LABELS.get(row['decision'], row['decision']),
            Text(row['note']),
        )
    _console().print(table)
    _show_page(body, 'decisions')


@app.command(name='missing')
def w9_missing(
    environment: EnvironmentAnnotation,
    year: int | None = typer.Option(
        None, '--year', help='The year to look at (default: this one).'
    ),
    all_vendors: bool = typer.Option(
        False, '--all-vendors', help='Include vendors you never confirmed.'
    ),
):
    """
    List the vendors with receipts in a year and no W-9 on file, with what you spent per currency
    (never added together).

    Example:
        w9 missing local
        w9 missing local --year 2025 --all-vendors
    """
    select_environment(environment)
    params: dict = {'vetted_only': 'false' if all_vendors else 'true'}
    if year is not None:
        params['year'] = year
    body = _call('get', '/missing', params=params)
    if not body['results']:
        _say(f'No vendor is missing a W-9 for {body["year"]}.')
        return
    table = Table(title=f'Missing a W-9 in {body["year"]}')
    table.add_column('Vendor ID', style='cyan', no_wrap=True, justify='right')
    table.add_column('Vendor')
    table.add_column('Receipts', justify='right', no_wrap=True)
    table.add_column('Spent')
    table.add_column('Last', no_wrap=True)
    table.add_column('Request', no_wrap=True)
    for row in body['results']:
        spent = ', '.join(
            f'{total["total"]} {total["currency"]}'.strip() for total in row['totals']
        )
        table.add_row(
            str(row['vendor_id']),
            Text(row['vendor_name']),
            str(row['receipt_count']),
            spent,
            row['last_date'] or '',
            'open' if row['open_request_id'] else '',
        )
    _console().print(table)


@app.command(name='not-needed')
def w9_not_needed(
    environment: EnvironmentAnnotation,
    vendor: str = typer.Argument(..., help='The vendor (id or name).'),
    undo: bool = typer.Option(
        False, '--undo', help='Remove the mark: the vendor needs a W-9 after all.'
    ),
):
    """
    Mark a vendor "W-9 not needed" (a corporation, a utility, a store): it then leaves the Missing
    W-9 list. Not per tax year: the mark stays until `--undo`. Free; saying what is already true
    changes nothing.

    Example:
        w9 not-needed local Ross
        w9 not-needed local 12 --undo
    """
    select_environment(environment)
    get_headers(CLI)
    body = _call(
        'put', '/not-needed', json={'vendor_id': _vendor_id(vendor), 'not_needed': not undo}
    )
    if body['not_needed']:
        _say(f'{body["vendor_name"]}: W-9 not needed.')
    else:
        _say(f'{body["vendor_name"]} needs a W-9 again.')


@app.command(name='not-needed-list')
def w9_not_needed_list(
    environment: EnvironmentAnnotation,
    limit: int = typer.Option(50, '--limit', help='Max vendors to show (1-100).'),
    offset: int = typer.Option(0, '--offset', help='Number of vendors to skip.'),
):
    """
    List the vendors marked "W-9 not needed".

    Example:
        w9 not-needed-list local
    """
    select_environment(environment)
    body = _call('get', '/not-needed', params={'limit': limit, 'offset': offset})
    if not body['results']:
        _say('No vendor is marked "W-9 not needed".')
        return
    table = Table(title='W-9 not needed')
    table.add_column('Vendor ID', style='cyan', no_wrap=True, justify='right')
    table.add_column('Vendor')
    table.add_column('Marked', no_wrap=True)
    for row in body['results']:
        table.add_row(str(row['vendor_id']), Text(row['vendor_name']), _day(row['marked_at']))
    _console().print(table)
    _show_page(body, 'vendors')


# -- Commands: accounting contacts ---------------------------------------------------------------


@app.command(name='contacts')
def w9_contacts(environment: EnvironmentAnnotation):
    """
    List your accounting contacts, in your order.

    Example:
        w9 contacts local
    """
    select_environment(environment)
    contacts = _call('get', '/contacts')
    if not contacts:
        _say('No contacts. Add one with `contact-add`.')
        return
    table = Table(title='Accounting contacts')
    table.add_column('Name')
    table.add_column('Email')
    table.add_column('ID', style='cyan', no_wrap=True)
    for contact in contacts:
        table.add_row(Text(contact['name']), Text(contact['email']), contact['id'])
    _console().print(table)


@app.command(name='contact-add')
def w9_contact_add(
    environment: EnvironmentAnnotation,
    name: list[str] = typer.Argument(..., help="The contact's name."),
    email: str = typer.Option(..., '--email', '-e', help='Their email address.'),
):
    """
    Add an accounting contact (someone you send W-9s to).

    Example:
        w9 contact-add local Pat Ledger --email pat@harbor-cpa.com
    """
    select_environment(environment)
    contact = _call('post', '/contacts', json={'name': ' '.join(name), 'email': email})
    _say(f'Added {contact["name"]} <{contact["email"]}> ({contact["id"]}).')


@app.command(name='contact-edit')
def w9_contact_edit(
    environment: EnvironmentAnnotation,
    contact: str = typer.Argument(..., help='The contact (id, name or email).'),
    name: str | None = typer.Option(None, '--name', help='The new name.'),
    email: str | None = typer.Option(None, '--email', help='The new address.'),
):
    """
    Change a contact's name and/or email. A link already sent to the old address keeps working.

    Example:
        w9 contact-edit local pat@harbor-cpa.com --email pat@new-firm.com
    """
    select_environment(environment)
    changes = {key: value for key, value in (('name', name), ('email', email)) if value is not None}
    if not changes:
        raise typer.BadParameter('Nothing to change: pass --name and/or --email.')
    found = _match_contact(_call('get', '/contacts'), contact)
    updated = _call('patch', f'/contacts/{found["id"]}', json=changes)
    _say(f'Saved: {updated["name"]} <{updated["email"]}>.')


@app.command(name='contact-delete')
def w9_contact_delete(
    environment: EnvironmentAnnotation,
    contact: str = typer.Argument(..., help='The contact (id, name or email).'),
    yes: YesAnnotation = False,
):
    """
    Delete a contact. W-9s already sent to them are unchanged.

    Example:
        w9 contact-delete local pat@harbor-cpa.com
    """
    select_environment(environment)
    found = _match_contact(_call('get', '/contacts'), contact)
    _confirm(f'Delete {found["name"]} <{found["email"]}>?', yes)
    _call('delete', f'/contacts/{found["id"]}')
    _say('Deleted.')


# -- Commands: sending W-9s to accounting --------------------------------------------------------


@app.command(name='send')
def w9_send(
    environment: EnvironmentAnnotation,
    form_ids: list[str] = typer.Argument(..., help='The W-9 ids to send (ready ones).'),
    to: list[str] = typer.Option(
        ..., '--to', help='A contact (id, name or email) or an address. Repeat for more people.'
    ),
    message: str = typer.Option('', '--message', help='A message for them (no taxpayer ID).'),
    yes: YesAnnotation = False,
):
    """
    Send W-9s to accounting: each person is emailed **a link, never the files** (the page behind
    it emails a code before it lists anything) and the W-9s are marked as sent. You are asked
    first, because it emails people.

    Example:
        w9 send local 1b6e2f4a-... --to pat@harbor-cpa.com --message "Q4 vendors"
        w9 send local 1b6e... 2c7f... --to "Pat Ledger" --to books@harbor-cpa.com --yes
    """
    select_environment(environment)
    get_headers(CLI)
    contact_ids: list[str] = []
    emails: list[str] = []
    named: list[str] = []
    known: list[dict] | None = None
    for ref in to:
        if '@' in ref:
            emails.append(ref.strip())
        else:
            if known is None:
                known = _call('get', '/contacts')
            found = _match_contact(known, ref)
            contact_ids.append(found['id'])
            named.append(f'{found["name"]} <{found["email"]}>')
    count = len(form_ids)
    people = ', '.join(emails + named)
    _confirm(
        f'Email {count} W-9{"" if count == 1 else "s"} to {people}? They get a link, not the files.',
        yes,
    )
    share = _call(
        'post',
        '/shares',
        json={
            'form_ids': form_ids,
            'contact_ids': contact_ids,
            'emails': emails,
            'message': message,
        },
    )
    sent_to = ', '.join(person['email'] for person in share['recipients'])
    _say(f'Sent {len(share["forms"])} W-9(s) to {sent_to}.')
    _say(f'Share {share["id"]}: {share["url"]}')


@app.command(name='shares')
def w9_shares(
    environment: EnvironmentAnnotation,
    limit: int = typer.Option(50, '--limit', help='Max shares to show (1-100).'),
    offset: int = typer.Option(0, '--offset', help='Number of shares to skip.'),
):
    """
    List what you sent to accounting, newest first.

    Example:
        w9 shares local
    """
    select_environment(environment)
    body = _call('get', '/shares', params={'limit': limit, 'offset': offset})
    if not body['results']:
        _say('Nothing sent to accounting yet.')
        return
    table = Table(title='Sent to accounting')
    table.add_column('ID', style='cyan', no_wrap=True)
    table.add_column('Created', no_wrap=True)
    table.add_column('State', no_wrap=True)
    table.add_column('W-9s', justify='right', no_wrap=True)
    table.add_column('Downloads', justify='right', no_wrap=True)
    table.add_column('Sent to')
    for share in body['results']:
        table.add_row(
            share['id'],
            _day(share['created_at']),
            share['state'],
            str(share['form_count']),
            str(share['download_count']),
            Text(', '.join(share['recipients'])),
        )
    _console().print(table)
    _show_page(body, 'shares')


@app.command(name='share-get')
def w9_share_get(
    environment: EnvironmentAnnotation,
    share_id: str = typer.Argument(..., help='The share id (shown by `shares`).'),
):
    """
    Show one share: the link, who it was emailed to, its W-9s and who downloaded what (never IP
    addresses).

    Example:
        w9 share-get local 1b6e2f4a-...
    """
    select_environment(environment)
    share = _call('get', f'/shares/{share_id}')
    console = _console()
    for label, value in (
        ('ID', share['id']),
        ('State', share['state']),
        ('Link', share['url']),
        ('Message', share['message']),
        ('Created', share['created_at']),
        ('Expires', share['expires_at']),
        ('Revoked', share['revoked_at'] or ''),
    ):
        if value:
            console.print(f'[cyan]{label}:[/cyan] {escape(str(value))}', highlight=False)
    people = Table(title='Emailed to')
    people.add_column('Email')
    people.add_column('Last sent', no_wrap=True)
    for person in share['recipients']:
        people.add_row(Text(person['email']), _day(person['last_sent_at']))
    console.print(people)
    forms = Table(title='W-9s')
    forms.add_column('ID', style='cyan', no_wrap=True)
    forms.add_column('W-9')
    for form in share['forms']:
        forms.add_row(form['id'], Text(form['label']))
    console.print(forms)
    if share['downloads']:
        log = Table(title='Downloads')
        log.add_column('When', no_wrap=True)
        log.add_column('Who')
        log.add_column('What')
        for row in share['downloads']:
            log.add_row(
                row['created_at'][:16].replace('T', ' '), Text(row['email']), Text(row['label'])
            )
        console.print(log)


@app.command(name='unshare')
def w9_unshare(
    environment: EnvironmentAnnotation,
    share_id: str = typer.Argument(..., help='The share id (shown by `shares`).'),
    yes: YesAnnotation = False,
):
    """
    Revoke the link of a share: it stops opening anything, for good (the W-9s stay marked as sent).

    Example:
        w9 unshare local 1b6e2f4a-...
    """
    select_environment(environment)
    get_headers(CLI)
    _confirm('Revoke this link? It stops working for good.', yes)
    _call('post', f'/shares/{share_id}/revoke')
    _say('Link revoked.')


# -- Commands: asking a vendor for a W-9 ---------------------------------------------------------


@app.command(name='request')
def w9_request(
    environment: EnvironmentAnnotation,
    vendor: str = typer.Argument(..., help='The vendor: its id, or a name.'),
    email: str = typer.Option(
        '', '--email', help='Email the link to the vendor here (else copy the link yourself).'
    ),
    message: str = typer.Option('', '--message', help='A message for the vendor.'),
    new_vendor: bool = typer.Option(
        False, '--new-vendor', help='The name is a new vendor, not one of your similar ones.'
    ),
):
    """
    Ask a vendor for a W-9: makes a link they open to upload their W-9 straight into your W-9
    Tracker, with no account. With --email it is emailed to them; either way the link is printed.
    A vendor with a request still open is refused (use that one).

    Example:
        w9 request local Northwind --email billing@northwind.example
        w9 request local 12 --message "Needed for 2026"
    """
    select_environment(environment)
    get_headers(CLI)
    payload: dict = {'email': email, 'message': message, 'confirm_new': new_vendor}
    if vendor.strip().isdecimal():
        payload['vendor_id'] = int(vendor.strip())
    else:
        payload['vendor'] = vendor
    found = _call('post', '/requests', json=payload)
    _say(
        f'Asked {found["vendor_name"]} for a W-9'
        + (f' and emailed {found["email"]}.' if found['email'] else '.')
    )
    _say(f'Request {found["id"]}: {found["url"]}')


@app.command(name='requests')
def w9_requests(
    environment: EnvironmentAnnotation,
    limit: int = typer.Option(50, '--limit', help='Max requests to show (1-100).'),
    offset: int = typer.Option(0, '--offset', help='Number of requests to skip.'),
):
    """
    List the W-9s you asked vendors for: the open ones first.

    Example:
        w9 requests local
    """
    select_environment(environment)
    body = _call('get', '/requests', params={'limit': limit, 'offset': offset})
    if not body['results']:
        _say('No requests.')
        return
    table = Table(title='W-9 requests')
    table.add_column('ID', style='cyan', no_wrap=True)
    table.add_column('Vendor')
    table.add_column('State', no_wrap=True)
    table.add_column('Emailed to')
    table.add_column('Expires', no_wrap=True)
    table.add_column('Link', overflow='fold')
    for found in body['results']:
        table.add_row(
            found['id'],
            Text(found['vendor_name']),
            found['state'],
            Text(found['email']),
            _day(found['expires_at']),
            found['url'] if found['state'] == 'open' else '',
        )
    _console().print(table)
    _show_page(body, 'requests')


@app.command(name='request-revoke')
def w9_request_revoke(
    environment: EnvironmentAnnotation,
    request_id: str = typer.Argument(..., help='The request id (shown by `requests`).'),
    yes: YesAnnotation = False,
):
    """
    Revoke a request: its link stops accepting a W-9, for good.

    Example:
        w9 request-revoke local 1b6e2f4a-...
    """
    select_environment(environment)
    get_headers(CLI)
    _confirm('Revoke this request? The vendor can no longer send a W-9 through it.', yes)
    _call('post', f'/requests/{request_id}/revoke')
    _say('Request revoked.')


# -- Commands: exports ---------------------------------------------------------------------------


def _range_body(range_: str | None, date_from: str | None, date_to: str | None) -> dict:
    """The "Date added" range as the export endpoints take it. Checked here, before any request:
    `--range` is one of `EXPORT_RANGES`, and the dates go with `--range custom` (or with no
    `--range`, which the API reads as Custom)."""
    body: dict = {}
    if range_:
        key = range_.strip().lower().replace('_', '-')
        if key not in EXPORT_RANGES:
            raise _fail(f'Choose --range {", ".join(EXPORT_RANGES)}.')
        body['date_range'] = EXPORT_RANGES[key]
        if EXPORT_RANGES[key] != 'custom' and (date_from or date_to):
            raise _fail('--from and --to go with --range custom, not with another range.')
    for name, value in (('date_from', date_from), ('date_to', date_to)):
        if value:
            body[name] = value
    return body


def _export_path(export_id: str, suffix: str = '') -> str:
    return f'/exports/{export_id}{suffix}'


def _describe_quote(quote: dict) -> None:
    files = quote['file_count']
    parts = quote['part_count']
    _say(
        f'{files} file{"" if files == 1 else "s"} ({_size_text(quote["total_bytes"])}) in '
        f'{parts} zip file{"" if parts == 1 else "s"} of about '
        f'{_size_text(quote["part_bytes"])} each, with a w9s.csv and a 1099_decisions.csv.'
    )
    _say(
        f'Cost: {_credits(quote["cost"])} ({quote["price_per_file"]} per file). '
        f'Your balance is {quote["balance"]}. They stay available for {quote["retention_days"]} '
        'days.'
    )


def _fetch_hint(export_id: str, out: Path) -> str:
    return (
        f'Fetch it later with: w9 export-download {current_environment()} {export_id} '
        f'--out {shlex.quote(str(out))}'
    )


def _refused_creating(response) -> str:
    """Why creating the export was refused with a 409 (nothing was charged): another export is
    being prepared, or the cost is no longer the one that was quoted. The API's cost message is for
    an API client (it says to send `expected_cost`), so a changed cost is put in the CLI's own
    words and says to run the command again for the new quote."""
    try:
        body = response.json()
    except ValueError:
        body = None
    detail = body.get('detail') if isinstance(body, dict) else None
    if isinstance(detail, str) and detail.startswith('The cost changed'):
        return (
            'The cost changed since it was quoted, so nothing was charged. Run the command again '
            'to see the new quote.'
        )
    return (
        f'{_error_message(response).rstrip(".")}. Check `w9 exports {current_environment()}`, then '
        'try again.'
    )


def _wait_for_export(export_id: str, minutes: float, hint: str) -> dict:
    """Poll the export until it is no longer being prepared; returns it. Ctrl-C, running out of
    time and an error that ends the wait all leave it building (it carries on in the background)
    and say how to fetch it later. A dropped connection, a 5xx and a 429 that `api_request` gave
    up on are not errors: they are tried again until the time is up."""
    limit = minutes * 60
    waited = 0.0
    delay = float(EXPORT_POLL_SECONDS)
    shown: int | None = None
    _say('Preparing your zip files (Ctrl-C stops waiting; the export carries on without you)...')
    try:
        while True:
            problem: str | None = None
            try:
                response = _request('get', _export_path(export_id), exit_on_error=False)
            except NetworkError as e:
                problem = f'Could not reach the site ({e})'
            else:
                if response.status_code >= 500 or response.status_code == 429:
                    problem = f'The site answered {response.status_code}'
                else:
                    try:
                        _check(response)
                    except typer.Exit:
                        _say(hint)
                        raise
                    export = response.json()
                    if export['status'] != 'building':
                        return export
                    built = sum(1 for part in export['parts'] if part['built'])
                    if built != shown:
                        shown = built
                        _say(f'Written so far: {built} of {export["part_count"]} zip files.')
            if problem:
                logger.warning(escape(f'{problem}; trying again...'))
            if waited >= limit:
                _say(f'Still not ready after {format_wait(limit)}. {hint}')
                raise typer.Exit(1)
            time.sleep(delay)
            waited += delay
            delay = min(delay * 1.5, float(EXPORT_POLL_MAX_SECONDS))
    except KeyboardInterrupt:
        _say(f'Stopped waiting. The export is still being prepared. {hint}')
        raise typer.Exit(130) from None


class DownloadFailed(Exception):
    """One zip file could not be downloaded; the message says why. The rest carry on."""


def _download_part(export_id: str, part: dict, target: Path) -> None:
    """Download one zip file: ask the API for a short-lived URL, then stream it **without the API
    token** (it is a presigned storage URL) to `.<name>.part` next to `target`, renamed into place
    only once complete and of the size the export says, so an interrupted download never leaves a
    cut-off zip behind.

    Raises:
        DownloadFailed: with the reason.
    """
    import requests

    try:
        info = _request(
            'get', _export_path(export_id, f'/parts/{part["number"]}/url'), exit_on_error=False
        )
    except NetworkError as e:
        raise DownloadFailed(str(e)) from e
    if not info.ok:
        raise DownloadFailed(_error_message(info))
    ticket = info.json()
    try:
        response = api_request(
            'get',
            ticket['url'],
            stream=True,
            exit_on_error=False,
            timeout=FILE_DOWNLOAD_TIMEOUT_SECONDS,
        )
    except NetworkError as e:
        raise DownloadFailed(f'download failed: {e}') from e
    try:
        if not response.ok:
            raise DownloadFailed(f'the download from storage failed ({response.status_code})')
        partial = target.with_name(f'.{target.name}.part')
        size = 0
        try:
            with partial.open('wb') as fh:
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_BYTES):
                    fh.write(chunk)
                    size += len(chunk)
            if size != ticket['size_bytes']:
                raise DownloadFailed(f'received {size} bytes, expected {ticket["size_bytes"]}')
            partial.replace(target)
        except (requests.exceptions.RequestException, OSError) as e:
            partial.unlink(missing_ok=True)
            raise DownloadFailed(f'download failed: {e}') from e
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
    finally:
        response.close()


def _download_export(
    export: dict, out: Path, *, force: bool, resume: bool = False, paid: bool = False
) -> None:
    """Download every zip file of a ready export into the folder `out` (created if needed).

    Before anything is downloaded, a file of the same name is refused unless `force` is set. With
    `resume` (`export-download`, for finishing an interrupted run) a file that is already complete
    (the size the export says) is skipped instead of refused, and only one of a different size is.
    `paid` says the export was just created and charged (a clash then points at `export-download`,
    not at making another). Exits 1 if any file failed (the others are still downloaded).

    Resuming compares sizes only (the API has no checksum per file), so use a folder per export.
    """
    parts = [part for part in export['parts'] if part['built']]
    if not parts:
        raise _fail('This export has no zip files to download.')
    targets: list[tuple[dict, Path]] = []
    for part in parts:
        name = Path(part['filename']).name
        if name in ('', '.', '..'):
            raise _fail(f'The site gave an unusable file name: {part["filename"]!r}.')
        targets.append((part, out / name))
    clashes = [
        target
        for part, target in targets
        if target.exists()
        and not force
        and not (resume and target.stat().st_size == part['size_bytes'])
    ]
    if clashes:
        listing = ', '.join(str(target) for target in clashes)
        if paid:
            raise _fail(
                f'{listing} already exists. The export is paid for and ready: run `w9 '
                f'export-download {current_environment()} {export["id"]} --out <a folder for this '
                'export>` (add --force to replace the existing file) rather than exporting '
                'again, which would charge a second time.'
            )
        raise _fail(f'{listing} already exists. Use --force to replace it.')
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise _fail(f'Could not create {out}: {e}') from e

    failed = 0
    try:
        for part, target in targets:
            if resume and not force and target.exists():
                _say(f'{target.name}: already downloaded, skipped.')
                continue
            _say(f'{target.name}: downloading {_size_text(part["size_bytes"])}...')
            try:
                _download_part(export['id'], part, target)
            except DownloadFailed as e:
                failed += 1
                logger.error(escape(f'{target.name}: {e}'))
            else:
                _say(f'Wrote {target}.')
    except KeyboardInterrupt:
        _say(
            f'Stopped downloading. The export is ready and paid for. {_fetch_hint(export["id"], out)}'
        )
        raise typer.Exit(130) from None
    if failed:
        raise _fail(
            f'{failed} of {len(targets)} zip files failed. Run `w9 export-download '
            f'{current_environment()} {export["id"]} --out {shlex.quote(str(out))}` to get the '
            'rest.'
        )
    _say(f'Downloaded {len(targets)} zip file{"" if len(targets) == 1 else "s"} to {out}.')


@app.command(name='export-files')
def w9_export_files(
    environment: EnvironmentAnnotation,
    date_range: str | None = typer.Option(
        None,
        '--range',
        help='W-9s added in: any, last-15-days, last-30-days, this-month, this-quarter, '
        'this-year or custom (default: any, or custom when --from/--to is given).',
    ),
    date_from: str | None = typer.Option(
        None, '--from', help='Earliest date added, YYYY-MM-DD (with --range custom).'
    ),
    date_to: str | None = typer.Option(
        None, '--to', help='Latest date added, YYYY-MM-DD, inclusive (with --range custom).'
    ),
    out: Path = typer.Option(
        Path('.'), '--out', '-o', help='The folder to save the zip files in (created if needed).'
    ),
    yes: bool = typer.Option(
        False, '--yes', '-y', help='Do not ask to confirm the cost (and accept whatever it is).'
    ),
    force: bool = typer.Option(False, '--force', help='Replace zip files that already exist.'),
    wait: float = typer.Option(
        EXPORT_WAIT_MINUTES, '--wait', help='Minutes to wait for the zip files to be prepared.'
    ),
):
    """
    Download the W-9 files added in a date range as zip files: each of about 100 MB, independent,
    the first with a w9s.csv and a 1099_decisions.csv. It costs credits per file (nothing is asked
    for a free export), so the cost is shown and you are asked to confirm it first. The zip files
    are prepared in the background; this command waits for them and downloads them. Ctrl-C stops
    waiting without cancelling the export. Use a folder of its own for each export: files are told
    apart by name and size only.

    Example:
        w9 export-files local --out ./my-w9s
        w9 export-files local --out ./2026 --from 2026-01-01 --to 2026-12-31
        w9 export-files prod --range this-year --yes
    """
    select_environment(environment)
    get_headers(CLI)
    body = _range_body(date_range, date_from, date_to)
    if out.exists() and not out.is_dir():
        raise _fail(f'Not a folder: {out}')
    # Before anything is quoted or charged: a folder that already holds zip files of an export
    # would clash with the new ones (their names are w9s-<date>[-part-NN-of-MM].zip).
    existing = sorted(out.glob(EXPORT_ZIP_GLOB)) if out.is_dir() else []
    if existing and not force:
        raise _fail(
            f'{out} already holds {", ".join(p.name for p in existing)}. Use an empty folder '
            '(--out), or --force to replace files of the same name. Nothing was charged.'
        )

    quote = _call('post', '/exports/quote', json=body)
    if quote['file_count'] == 0:
        raise _fail(
            'There are no W-9s to download in this range. Use `w9 export-csv '
            f'{current_environment()} --out w9s.csv` for the list.'
        )
    _describe_quote(quote)
    if quote['frozen']:
        raise _fail('Storage is paused until you add credits.')
    if not quote['affordable']:
        raise _fail(
            f'That costs {_credits(quote["cost"])} and your balance is {quote["balance"]}. '
            'Top up your credits on the website.'
        )

    # `--yes` accepts whatever it costs (no `expected_cost` is sent); otherwise the amount that was
    # shown and confirmed is sent, so a cost that changed meanwhile is refused, not charged. A free
    # export is not asked about.
    create_body = body
    if not yes:
        if quote['cost'] > 0 and not typer.confirm(
            f'This costs {_credits(quote["cost"])}. Continue?'
        ):
            raise _fail('Cancelled; nothing was charged.')
        create_body = {**body, 'expected_cost': quote['cost']}

    created = _request('post', '/exports', json=create_body)
    if created.status_code == 409:
        raise _fail(_refused_creating(created))
    _check(created)
    export = created.json()
    if export['charged_credits']:
        _say(f'Charged {_credits(export["charged_credits"])}.')
    _say(f'Export {export["id"]} started.')

    export = _wait_for_export(export['id'], wait, _fetch_hint(export['id'], out))
    if export['status'] != 'ready':
        refunded = export['refunded_credits']
        raise _fail(
            f'The export {export["status"]}'
            + (f' and {_credits(refunded)} were refunded.' if refunded else '.')
        )
    if export['skipped_count']:
        _say(
            f'{export["skipped_count"]} file(s) had vanished and were left out '
            f'({_credits(export["refunded_credits"])} refunded).'
        )
    _download_export(export, out, force=force, paid=True)


@app.command(name='exports')
def w9_exports(
    environment: EnvironmentAnnotation,
    limit: int = typer.Option(20, '--limit', help='Max exports to show (1-100).'),
    offset: int = typer.Option(0, '--offset', help='Number of exports to skip.'),
):
    """
    List your exports of files (see `export-files`), newest first.

    Example:
        w9 exports local
    """
    select_environment(environment)
    body = _call('get', '/exports', params={'limit': limit, 'offset': offset})
    exports = body['results']
    if not exports:
        _say('No exports.')
        return

    table = Table(title='Your Exports')
    table.add_column('ID', style='cyan', no_wrap=True)
    table.add_column('Created', style='white', no_wrap=True)
    table.add_column('Status', style='green', no_wrap=True)
    table.add_column('Files', style='white', justify='right')
    table.add_column('Charged', style='magenta', justify='right')
    table.add_column('Expires', style='white', no_wrap=True)
    for export in exports:
        table.add_row(
            export['id'],
            export['created_at'][:10],
            export['status'],
            str(export['file_count']),
            str(export['charged_credits']),
            (export['expires_at'] or '')[:10],
        )
    _console().print(table)
    _show_page(body, 'exports')


@app.command(name='export-get')
def w9_export_get(environment: EnvironmentAnnotation, export_id: str):
    """
    Show one export: its status, what it was made from, the cost and its zip files.

    Example:
        w9 export-get local 1b6e2f4a-...
    """
    select_environment(environment)
    export = _call('get', _export_path(export_id))

    console = _console()
    selection = '; '.join(export['filters']['summary']) or 'every W-9'
    files = f'{export["file_count"]}'
    if export['skipped_count']:
        files += f' ({export["skipped_count"]} left out: gone when zipped)'
    ready_parts = sum(1 for part in export['parts'] if part['built'])
    rows = [
        ('ID', export['id']),
        ('Status', export['status']),
        ('Selection', selection),
        ('Files', files),
        ('Size', _size_text(export['total_bytes'])),
        ('Zip files', f'{export["part_count"]} ({ready_parts} written)'),
        ('Charged', _credits(export['charged_credits'])),
        ('Refunded', _credits(export['refunded_credits']) if export['refunded_credits'] else ''),
        ('Created', export['created_at']),
        ('Ready', export['ready_at'] or ''),
        ('Expires', export['expires_at'] or ''),
    ]
    for label, value in rows:
        if value:
            console.print(f'[cyan]{label}:[/cyan] {escape(str(value))}', highlight=False)

    if export['parts']:
        table = Table(title='Zip files')
        table.add_column('#', style='cyan', justify='right', no_wrap=True)
        table.add_column('Name', style='white')
        table.add_column('Files', style='white', justify='right')
        table.add_column('Size', style='white', justify='right')
        table.add_column('Written', style='green', no_wrap=True)
        for part in export['parts']:
            table.add_row(
                str(part['number']),
                part['filename'],
                str(part['file_count']),
                _size_text(part['size_bytes']) if part['built'] else '',
                'yes' if part['built'] else 'no',
            )
        console.print(table)


@app.command(name='export-download')
def w9_export_download(
    environment: EnvironmentAnnotation,
    export_id: str,
    out: Path = typer.Option(
        Path('.'), '--out', '-o', help='The folder to save the zip files in (created if needed).'
    ),
    force: bool = typer.Option(False, '--force', help='Replace zip files that already exist.'),
    wait: float = typer.Option(
        EXPORT_WAIT_MINUTES, '--wait', help='Minutes to wait if it is still being prepared.'
    ),
):
    """
    Download the zip files of an export (waits for it if it is still being prepared). Each is
    written to a temporary file and renamed when complete. A file that is already there with the
    right size is skipped, so an interrupted download can be finished by running this again; one
    with a different size is refused unless you pass --force. Use a folder of its own for each
    export: files are told apart by name and size only (there is no checksum). No credits are
    charged.

    Example:
        w9 export-download local 1b6e2f4a-... --out ./my-w9s
    """
    select_environment(environment)
    get_headers(CLI)
    if out.exists() and not out.is_dir():
        raise _fail(f'Not a folder: {out}')
    export = _call('get', _export_path(export_id))
    if export['status'] == 'building':
        export = _wait_for_export(export_id, wait, _fetch_hint(export_id, out))
    if export['status'] != 'ready':
        raise _fail(
            f'This export is {export["status"]}, so there is nothing to download. '
            'Start a new one with `export-files`.'
        )
    _download_export(export, out, force=force, resume=True)


@app.command(name='export-delete')
def w9_export_delete(
    environment: EnvironmentAnnotation,
    export_id: str,
    yes: YesAnnotation = False,
):
    """
    Delete an export: its zip files are removed now. Nothing is refunded. An export that is still
    being prepared can't be deleted.

    Example:
        w9 export-delete local 1b6e2f4a-...
    """
    select_environment(environment)
    get_headers(CLI)
    _confirm('The zip files are deleted now and nothing is refunded. Delete?', yes)
    _call('delete', _export_path(export_id))
    _say('Deleted.')


def _content_disposition_name(response) -> str | None:
    """The file name of a `Content-Disposition: attachment; filename="..."` header, if any."""
    match = re.search(r'filename="?([^";]+)"?', response.headers.get('Content-Disposition', ''))
    return Path(match.group(1).replace('\\', '/')).name if match else None


@app.command(name='export-csv')
def w9_export_csv(
    environment: EnvironmentAnnotation,
    out: Path = typer.Option(
        ..., '--out', '-o', help='Where to write the CSV: a file, or an existing folder.'
    ),
    date_range: str | None = typer.Option(
        None, '--range', help='As for `export-files`: W-9s added in this range.'
    ),
    date_from: str | None = typer.Option(None, '--from', help='Earliest date added.'),
    date_to: str | None = typer.Option(None, '--to', help='Latest date added, inclusive.'),
    force: bool = typer.Option(False, '--force', help='Replace the file if it exists.'),
):
    """
    Export the list of W-9s added in a date range as a CSV (w9s.csv: one line per W-9, never more
    than the last 4 digits of a taxpayer ID). Free, and it works while storage is paused. It is
    written to a temporary file next to --out and renamed into place only when complete.

    Example:
        w9 export-csv local --out w9s.csv
        w9 export-csv local --out ./exports --range this-year
        w9 export-csv local --out q3.csv --from 2026-07-01 --to 2026-09-30 --force
    """
    select_environment(environment)
    get_headers(CLI)
    params = _range_body(date_range, date_from, date_to)
    # Checked before the request: it spends one of the few per-minute exports.
    into_folder = out.is_dir()
    if not into_folder and not out.parent.is_dir():
        raise _fail(f'Not a folder: {out.parent}')
    if not into_folder and out.exists() and not force:
        raise _fail(f'{out} already exists. Use --force to replace it.')

    import requests

    response = _request(
        'get',
        '/export.csv',
        params=params,
        stream=True,
        timeout=FILE_DOWNLOAD_TIMEOUT_SECONDS,
    )
    try:
        _check(response)
        target = out / (_content_disposition_name(response) or 'w9s.csv') if into_folder else out
        if into_folder and target.exists() and not force:
            raise _fail(f'{target} already exists. Use --force to replace it.')
        partial = target.with_name(f'.{target.name}.part')
        size = 0
        try:
            with partial.open('wb') as fh:
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_BYTES):
                    fh.write(chunk)
                    size += len(chunk)
            partial.replace(target)
        except (requests.exceptions.RequestException, OSError) as e:
            partial.unlink(missing_ok=True)
            raise _fail(f'Export failed, nothing written to {target}: {e}') from e
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
    finally:
        response.close()
    _say(f'Wrote {target} ({size:,} bytes).')


# -- Commands: the inbox -------------------------------------------------------------------------


@app.command(name='inbox')
def w9_inbox(environment: EnvironmentAnnotation):
    """
    Show the address W-9s can be emailed to, who may send to it and the latest emails it got.

    Example:
        w9 inbox local
    """
    select_environment(environment)
    inbox = _call('get', '/inbox')
    console = _console()
    console.print(f'[cyan]Address:[/cyan] {escape(inbox["address"])}', highlight=False)
    senders = ', '.join(inbox['sender_allowlist']) or 'anyone'
    console.print(f'[cyan]Accepted senders:[/cyan] {escape(senders)}', highlight=False)
    emails = inbox['recent_emails']
    if not emails:
        return
    table = Table(title='Recent emails')
    table.add_column('Received', no_wrap=True)
    table.add_column('From')
    table.add_column('Subject')
    table.add_column('Result')
    for email in emails:
        proof = '' if email['sender_authenticated'] else ' (not verified)'
        result = (
            f'{len(email["form_ids"])} W-9(s)'
            if email['status'] == 'accepted'
            else email['outcome'] or email['status']
        )
        table.add_row(
            _day(email['received_at']),
            Text(email['from_address'] + proof),
            Text(email['subject']),
            Text(result + (f': {email["note"]}' if email['note'] else '')),
        )
    console.print(table)


@app.command(name='regenerate')
def w9_regenerate(environment: EnvironmentAnnotation, yes: YesAnnotation = False):
    """
    Retire the current inbox address and issue a new one: mail still sent to the old address is
    dropped.

    Example:
        w9 regenerate local
    """
    select_environment(environment)
    get_headers(CLI)
    _confirm('The old address stops working at once. Issue a new one?', yes)
    inbox = _call('post', '/inbox/regenerate')
    _say(f'Your new address: {inbox["address"]}')


if __name__ == '__main__':
    app()
