"""The dashboard's default range (issue #363): the last 30 days, **or no receipt date yet**.

These tests deliberately do not use the `all_dates` fixture the other dashboard tests do.
"""

import re
from datetime import date

import pytest
from django.urls import reverse
from django.utils import timezone

from ..models import ReceiptStatus
from .factories import create_receipt

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HX = {'HTTP_HX_REQUEST': 'true'}
TODAY = date(2026, 10, 12)


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    monkeypatch.setattr(timezone, 'localdate', lambda: TODAY)


@pytest.fixture
def make(funded_user, fake_storage):
    def _make(**fields):
        fields.setdefault('status', ReceiptStatus.PROCESSED)
        return create_receipt(funded_user, fake_storage, **fields)

    return _make


def ids(response) -> set[str]:
    return set(re.findall(r'<li id="receipt-([0-9a-f-]{36})"', response.content.decode()))


def badge(response, key: str) -> int | None:
    """The count on the tab `key`, from the view's context."""
    return next(tab['count'] for tab in response.context['tabs'] if tab['key'] == key)


@pytest.fixture
def scene(make):
    return {
        'review': make(status=ReceiptStatus.NEEDS_REVIEW, vendor='Undated review'),
        'busy': make(status=ReceiptStatus.PROCESSING, vendor='Undated busy'),
        'failed': make(status=ReceiptStatus.FAILED, vendor='Undated failed'),
        'recent': make(vendor='Recent', receipt_date=date(2026, 10, 1)),
        'old': make(vendor='Old', receipt_date=date(2025, 1, 5)),
        'old_review': make(
            status=ReceiptStatus.NEEDS_REVIEW, vendor='Old review', receipt_date=date(2025, 1, 6)
        ),
    }


class TestDefaultRange:
    def test_undated_and_recent_are_listed_and_old_ones_are_not(self, web, scene):
        got = ids(web.get(reverse('receipts:dashboard')))

        assert got == {str(scene[k].pk) for k in ('review', 'busy', 'failed', 'recent')}

    def test_all_shows_the_old_ones(self, web, scene):
        got = ids(web.get(reverse('receipts:dashboard'), {'date_range': 'any'}))

        assert got == {str(r.pk) for r in scene.values()}

    def test_an_explicit_last_30_days_leaves_the_undated_out(self, web, scene):
        got = ids(web.get(reverse('receipts:dashboard'), {'date_range': 'last_30_days'}))

        assert got == {str(scene['recent'].pk)}

    @pytest.mark.parametrize(
        ('tab', 'expected'),
        [
            ('needs_review', {'review'}),
            ('processing', {'busy'}),
            ('failed', {'failed'}),
        ],
    )
    def test_each_status_tab_lists_its_undated_receipts_and_its_count_matches(
        self, web, scene, tab, expected
    ):
        page = web.get(reverse('receipts:dashboard'))
        listed = web.get(reverse('receipts:dashboard'), {'status': tab})

        assert ids(listed) == {str(scene[k].pk) for k in expected}
        assert badge(page, tab) == len(expected)
        # The tab's own link keeps the default (no date parameter), so it opens that same list.
        href = next(t['href'] for t in page.context['tabs'] if t['key'] == tab)
        assert href == f'/receipts/?status={tab}'

    def test_the_list_partial_agrees_with_the_page(self, web, scene):
        response = web.get(reverse('receipts:list'), {'status': 'needs_review'}, **HX)

        assert ids(response) == {str(scene['review'].pk)}
        assert response['HX-Push-Url'] == '/receipts/?status=needs_review'

    def test_the_counts_follow_an_explicit_range(self, web, scene):
        page = web.get(reverse('receipts:dashboard'), {'date_range': 'any'})

        assert badge(page, 'needs_review') == 2

    def test_an_in_progress_undated_receipt_keeps_the_list_polling(self, web, scene):
        content = web.get(reverse('receipts:dashboard')).content.decode()

        assert 'hx-get="/receipts/list/?polls=1"' in content

    def test_choosing_last_30_days_in_the_select_is_the_implicit_default(self, web, scene):
        content = web.get(reverse('receipts:dashboard')).content.decode()

        assert '<option value="" selected>Last 30 days</option>' in content
        got = ids(web.get(reverse('receipts:list'), {'date_range': ''}, **HX))
        assert str(scene['busy'].pk) in got


class TestEmptyState:
    def test_a_new_account_is_invited_to_upload(self, web):
        content = web.get(reverse('receipts:dashboard')).content.decode()

        assert 'No receipts yet' in content
        assert 'No receipts found' not in content

    def test_an_explicit_range_with_nothing_in_it_says_no_receipts_found(self, web, make):
        make(receipt_date=date(2025, 1, 5))

        content = web.get(reverse('receipts:dashboard'), {'date_range': 'last_30_days'}).content

        assert b'No receipts found' in content
