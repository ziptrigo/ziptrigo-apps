import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

import pytest


@pytest.fixture(scope='session')
def site_server():
    """The site on port 8000, against the local environment's own database.

    It migrates that database first (a checkout that just pulled new migrations would otherwise
    serve 500s), and runs with rate limiting off: the signup rule allows 5 per hour per IP, so a
    sixth run within the hour would fail for no reason of its own.
    """
    env = os.environ.copy()
    env.setdefault('ENVIRONMENT', 'local')
    env['RATELIMIT_ENABLE'] = 'False'

    subprocess.run(
        [sys.executable, 'manage.py', 'migrate', '--noinput'],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    server_log = _server_log()
    process = subprocess.Popen(
        [sys.executable, 'manage.py', 'runserver', '8000', '--noreload'],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=server_log,
        text=True,
    )
    try:
        _wait_until_up(process, 'http://localhost:8000', server_log)
        yield 'http://localhost:8000'
    finally:
        process.terminate()
        process.wait()
        server_log.close()


def _server_log():
    """Where a test server writes its output. A file, not a pipe: runserver logs a line per request, and
    a pipe nobody reads fills up and blocks the server (the suite wedged once enough pages had loaded)."""
    return tempfile.TemporaryFile(mode='w+', encoding='utf-8')


def _wait_until_up(process: subprocess.Popen, url: str, server_log) -> None:
    for _ in range(60):
        if process.poll() is not None:
            server_log.seek(0)
            pytest.fail(f'Server failed to start:\n{server_log.read()}')
        try:
            urllib.request.urlopen(f'{url}/account/login/', timeout=1)
            return
        except OSError:
            time.sleep(0.5)
    pytest.fail('The server did not come up')


class ReceiptsServer:
    """A running site with fake S3 and a fake AI (see `receipts_e2e_settings.py`), and one
    ready-to-use account."""

    def __init__(self, url: str, email: str, password: str, env: dict[str, str]):
        self.url = url
        self.email = email
        self.password = password
        self._env = env

    def shell(self, code: str) -> str:
        """Run `code` in a Django shell against the same database as the server; what it prints."""
        result = subprocess.run(
            [sys.executable, 'manage.py', 'shell', '-c', code],
            env=self._env,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout

    def open_receipts(self, page) -> None:
        """The Receipts dashboard with **every** receipt date. The fake AI reads every receipt as
        dated 10/09/2026 (`apps/receipts/tests/fakes.sample_extraction`), and the dashboard opens
        on "Last 30 days" (issue #363), which hides it once that date is more than 30 days ago: a
        test looking for a receipt it just uploaded opens the list here, never on the default."""
        page.goto(f'{self.url}/receipts/?date_range=any')

    def login(self, page) -> None:
        page.goto(f'{self.url}/account/login/')
        page.fill('input[name="email"]', self.email)
        page.fill('input[name="password"]', self.password)
        page.click('button[type="submit"]')
        page.wait_for_url(lambda url: '/account/login' not in url)


def _vapid_env() -> dict[str, str]:
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid
    from py_vapid.utils import b64urlencode

    vapid = Vapid()
    vapid.generate_keys()
    private = vapid.private_key.private_numbers().private_value.to_bytes(32, 'big')
    public = vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return {
        'VAPID_PUBLIC_KEY': b64urlencode(public),
        'VAPID_PRIVATE_KEY': b64urlencode(private),
        'VAPID_SUBJECT': 'mailto:e2e@example.com',
    }


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@pytest.fixture(scope='session')
def receipts_server():
    """The site for the Receipts e2e tests.

    Unlike `site_server` it runs with `tests_e2e.receipts_e2e_settings`: its own SQLite file
    (`db.e2e.sqlite3`, recreated here), an in-memory S3 and AI, and tasks run inline -- see that
    module for how the fakes are wired. Needs `.env.local`, like `site_server`.
    """
    port = _free_port()
    url = f'http://localhost:{port}'
    email = f'receipts_{uuid.uuid4().hex[:8]}@example.com'
    password = secrets.token_urlsafe(16)
    env = os.environ.copy()
    env.setdefault('ENVIRONMENT', 'local')
    env.update(
        DJANGO_SETTINGS_MODULE='tests_e2e.receipts_e2e_settings',
        BASE_URL=url,
        E2E_EMAIL=email,
        E2E_PASSWORD=password,
        # Web Push on (issue #239), with a key pair made for this run: `test_push.py`.
        **_vapid_env(),
    )

    database = Path(__file__).resolve().parents[1] / 'db.e2e.sqlite3'
    database.unlink(missing_ok=True)
    subprocess.run(
        [sys.executable, 'manage.py', 'migrate', '--noinput'],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    server = ReceiptsServer(url, email, password, env)
    server.shell(
        'import os\n'
        'from apps.accounts.models import User\n'
        'from apps.billing.services import add_credits\n'
        'from apps.core.legal import TERMS_VERSION\n'
        "user = User.objects.create_user(email=os.environ['E2E_EMAIL'],"
        " password=os.environ['E2E_PASSWORD'], name='E2E')\n"
        'user.email_confirmed = True\n'
        # Past the terms acceptance gate (issue #96), like an account made on the register page.
        'user.terms_version = TERMS_VERSION\n'
        'user.save()\n'
        "add_credits(user, 50, description='e2e', source='e2e')\n"
        # The fake AI reads every file the same way: no automatic merge of receipts (issue #383),
        # which would fold every receipt a test adds into the last one.
        'from apps.receipts.models import ReceiptsSettings\n'
        'ReceiptsSettings.load()\n'
        'ReceiptsSettings.objects.filter(pk=1).update(auto_merge_enabled=False)\n'
    )

    server_log = _server_log()
    process = subprocess.Popen(
        [sys.executable, 'manage.py', 'runserver', str(port), '--noreload'],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=server_log,
        text=True,
    )
    try:
        _wait_until_up(process, url, server_log)
        yield server
    finally:
        process.terminate()
        process.wait()
        server_log.close()
        database.unlink(missing_ok=True)
