"""Helpers of the tests of sending W-9s to accounting (issue #360, phase 4)."""

import re

import pytest

from apps.w9.models import W9Share
from apps.w9.services import shares


def make_share(user, forms, addresses=('books@harbor-cpa.com',), message='', *, callbacks=None):
    """A share of `forms` emailed to `addresses`, made through the service. The emails are only
    queued: pass `callbacks` (`django_capture_on_commit_callbacks`) to run them."""
    if callbacks is None:
        return shares.send_share(user, [f.pk for f in forms], list(addresses), message)
    with callbacks(execute=True):
        return shares.send_share(user, [f.pk for f in forms], list(addresses), message)


@pytest.fixture
def sent_mail(monkeypatch):
    """Every email the share's email task sends: the keyword arguments of `send_email`."""
    emails: list[dict] = []

    def _record(**kwargs):
        emails.append(kwargs)
        return 1, 0

    monkeypatch.setattr('apps.w9.services.shares.send_email', _record)
    return emails


@pytest.fixture
def code_mail(monkeypatch):
    """Every code email (sent through the shared email verification): `send_email`'s keyword
    arguments. `code_of(mail)` reads the code out of one."""
    emails: list[dict] = []

    def _record(**kwargs):
        emails.append(kwargs)
        return 1, 0

    monkeypatch.setattr('apps.core.services.email_verification.send_email', _record)
    return emails


def code_of(mail: dict) -> str:
    found = re.search(r'\n(\d{6,10})\n', mail['text_body'])
    assert found is not None
    return found.group(1)


class Charge:
    """A `charge` callback that records its calls."""

    def __init__(self):
        self.calls: list[int] = []

    def __call__(self, count: int) -> None:
        self.calls.append(count)


def reload(share: W9Share) -> W9Share:
    return W9Share.objects.select_related('user').get(pk=share.pk)
