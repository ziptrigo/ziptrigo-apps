from datetime import timedelta
from html.parser import HTMLParser

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.tests.factories import UserFactory
from apps.billing.services import get_balance, spend_credits

from ..models import TransferRecipient, TransferStatus
from ..services.actions import RESEND_COOLDOWN

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

#: Every dashboard action form also has a plain `action`/`method="post"`, so it still works with
#: JS disabled -- htmx just intercepts the same submit and adds this header. Most of these tests
#: exercise the htmx path (matching what the templates' `hx-post` actually sends); a couple of
#: dedicated tests below cover the non-htmx fallback.
HX_HEADERS = {'HTTP_HX_REQUEST': 'true'}


def _active(transfer, **overrides):
    transfer.status = TransferStatus.ACTIVE
    for key, value in overrides.items():
        setattr(transfer, key, value)
    transfer.save()
    return transfer


def test_dashboard_requires_login(client):
    assert client.get(reverse('file_transfer:dashboard')).status_code == 302


def test_dashboard_lists_only_own_transfers(client, draft_transfer):
    _active(draft_transfer)
    other = UserFactory()
    client.force_login(other)

    response = client.get(reverse('file_transfer:dashboard'))

    assert response.status_code == 200
    assert draft_transfer.display_name not in response.content.decode()


def test_dashboard_row_copy_link_has_its_url_and_a_handler(client, draft_transfer):
    """The row's "Copy link" button carries the download URL, and the page binds a (delegated)
    click handler for it: it used to render with nothing listening."""
    transfer = _active(draft_transfer)
    client.force_login(transfer.owner)

    content = client.get(reverse('file_transfer:dashboard')).content.decode()

    assert f'data-copy-url="{transfer.absolute_download_url}"' in content
    assert "closest('.copy-link-btn')" in content


class _ActionGroup(HTMLParser):
    """The classes of the group of buttons around a row's "Copy link" (`group`) and of the element
    around that group (`container`)."""

    VOID = {'br', 'hr', 'img', 'input', 'link', 'meta', 'source'}

    def __init__(self):
        super().__init__()
        self.stack: list[set[str]] = []
        self.group: set[str] = set()
        self.container: set[str] = set()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if 'data-copy-url' in attributes:
            self.container, self.group = self.stack[-2], self.stack[-1]
        if tag not in self.VOID:
            self.stack.append(set((attributes.get('class') or '').split()))

    def handle_endtag(self, tag):
        if tag not in self.VOID:
            self.stack.pop()


@pytest.fixture(params=['send', 'request'])
def listed_row(request, draft_transfer, make_request):
    """An active row of each kind: a send and a file request."""
    return _active(draft_transfer) if request.param == 'send' else make_request()


def _list_html(client, transfer, filter_):
    client.force_login(transfer.owner)
    query = {'kind': transfer.kind, 'filter': filter_}
    return client.get(reverse('file_transfer:transfer-list'), query).content.decode()


def test_row_buttons_are_on_their_own_line_below_the_details(client, listed_row):
    """Issue #401: whatever the title's length, a card's buttons are right-aligned on a line of
    their own under the details, never beside the title."""
    content = _list_html(client, listed_row, 'active')

    assert content.index('Credits charged:') < content.index('data-copy-url=')
    row = _ActionGroup()
    row.feed(content)
    assert 'flex-col' in row.container
    assert 'justify-end' in row.group
    assert 'ml-auto' not in row.group


def test_an_ended_row_has_no_button_group(client, listed_row):
    listed_row.status = TransferStatus.EXPIRED
    listed_row.ended_at = timezone.now()
    listed_row.save()

    content = _list_html(client, listed_row, 'ended')

    assert f'id="transfer-row-{listed_row.id}"' in content
    assert '<button' not in content
    # Not even an empty group, which would leave a gap at the bottom of the card.
    assert 'justify-end' not in content


def test_dashboard_offers_to_resume_a_draft_with_files(client, draft_transfer, fake_storage):
    """A draft is never listed as a transfer (`_UNLISTED_STATUSES`), so without this banner an
    unfinished upload started from the nav (no `?resume=` in the URL) would be stranded until
    `cleanup_drafts` reaps it -- see `_resumable_draft`'s docstring."""
    from .. import services

    services.add_file(draft_transfer, 'a.bin', 10, storage=fake_storage)
    client.force_login(draft_transfer.owner)

    response = client.get(reverse('file_transfer:dashboard'))

    assert response.status_code == 200
    content = response.content.decode()
    assert 'unfinished upload' in content
    assert f'resume={draft_transfer.id}' in content


def test_dashboard_does_not_offer_to_resume_an_empty_draft(client, draft_transfer):
    """An empty draft is the ordinary one every visit to the send page creates/reuses
    (`services.get_or_create_draft`) -- not something to surface as "unfinished"."""
    client.force_login(draft_transfer.owner)

    response = client.get(reverse('file_transfer:dashboard'))

    assert 'unfinished upload' not in response.content.decode()


def test_transfer_list_partial_filters_active_vs_ended(client, draft_transfer):
    _active(draft_transfer)
    client.force_login(draft_transfer.owner)

    active_response = client.get(reverse('file_transfer:transfer-list'), {'filter': 'active'})
    ended_response = client.get(reverse('file_transfer:transfer-list'), {'filter': 'ended'})

    assert (
        str(draft_transfer.id) in active_response.content.decode()
        or 'transfer-row' in active_response.content.decode()
    )
    assert 'No ended transfers' in ended_response.content.decode()


def test_disable_and_reenable_round_trip(client, draft_transfer):
    _active(draft_transfer)
    client.force_login(draft_transfer.owner)

    disable_response = client.post(
        reverse('file_transfer:disable', args=[draft_transfer.id]), **HX_HEADERS
    )
    assert disable_response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.DISABLED

    reenable_response = client.post(
        reverse('file_transfer:reenable', args=[draft_transfer.id]), **HX_HEADERS
    )
    assert reenable_response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.ACTIVE


def test_disable_other_users_transfer_is_404(client, draft_transfer):
    _active(draft_transfer)
    other = UserFactory()
    client.force_login(other)

    response = client.post(reverse('file_transfer:disable', args=[draft_transfer.id]), **HX_HEADERS)

    assert response.status_code == 404


def test_reenable_without_credits_returns_422(client, draft_transfer):
    draft_transfer.status = TransferStatus.SUSPENDED
    draft_transfer.suspended_at = timezone.now()
    draft_transfer.save()
    spend_credits(draft_transfer.owner, get_balance(draft_transfer.owner), source='test')
    client.force_login(draft_transfer.owner)

    response = client.post(
        reverse('file_transfer:reenable', args=[draft_transfer.id]), **HX_HEADERS
    )

    assert response.status_code == 422
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.SUSPENDED


def test_delete_now(client, draft_transfer, uploaded_file, fake_storage):
    _active(draft_transfer)
    client.force_login(draft_transfer.owner)

    response = client.post(reverse('file_transfer:delete', args=[draft_transfer.id]), **HX_HEADERS)

    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.DELETED
    assert uploaded_file.storage_key not in fake_storage.objects


def test_update_settings_success(client, draft_transfer):
    _active(draft_transfer)
    client.force_login(draft_transfer.owner)

    response = client.post(
        reverse('file_transfer:update-settings', args=[draft_transfer.id]),
        data={'expiry_choice': '5', 'max_downloads': '3', 'password': ''},
        **HX_HEADERS,
    )

    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.max_downloads == 3
    assert draft_transfer.expires_at is not None


def test_update_settings_without_password_keeps_it_unchanged(draft_transfer, client):
    """A settings save that only touches expiry/max-downloads must not silently strip an existing
    password -- the combined form always posts a `password` field (blank, since the hash can't be
    pre-filled), so blank has to mean "unchanged" rather than "remove" (see
    `apps.file_transfer.forms.dashboard_actions.PasswordActionForm`)."""
    from ..services.password import hash_password

    _active(draft_transfer, password_hash=hash_password('sekret'))
    client.force_login(draft_transfer.owner)

    response = client.post(
        reverse('file_transfer:update-settings', args=[draft_transfer.id]),
        data={'expiry_choice': '5', 'max_downloads': '3', 'password': ''},
        **HX_HEADERS,
    )

    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.password_hash


def test_update_settings_remove_password_checkbox_clears_it(draft_transfer, client):
    from ..services.password import hash_password

    _active(draft_transfer, password_hash=hash_password('sekret'))
    client.force_login(draft_transfer.owner)

    response = client.post(
        reverse('file_transfer:update-settings', args=[draft_transfer.id]),
        data={
            'expiry_choice': 'none',
            'max_downloads': '',
            'password': '',
            'remove_password': 'true',
        },
        **HX_HEADERS,
    )

    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.password_hash == ''


def test_update_settings_new_password_replaces_old_one(draft_transfer, client):
    from ..services.password import hash_password, verify_password

    _active(draft_transfer, password_hash=hash_password('old-one'))
    client.force_login(draft_transfer.owner)

    response = client.post(
        reverse('file_transfer:update-settings', args=[draft_transfer.id]),
        data={'expiry_choice': 'none', 'max_downloads': '', 'password': 'new-one'},
        **HX_HEADERS,
    )

    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert verify_password('new-one', draft_transfer.password_hash)


def test_update_settings_is_atomic_a_later_service_failure_rolls_back_an_earlier_change(
    client, draft_transfer, monkeypatch
):
    """`update_settings` applies expiry, then max-downloads, then password, as separate service
    calls from one submit. Nothing in today's validation can make a later one fail after an
    earlier one already succeeded, but the `transaction.atomic()` wrap exists precisely so that,
    if it ever does (or under the JWT API's equivalent race), the whole submit rolls back rather
    than leaving a silent partial update -- proven here by forcing exactly that failure."""
    from django.core.exceptions import ValidationError

    from .. import services as ft_services

    _active(draft_transfer)
    client.force_login(draft_transfer.owner)
    original_expires_at = draft_transfer.expires_at

    def boom(transfer, max_downloads):
        raise ValidationError('boom')

    monkeypatch.setattr(ft_services, 'set_max_downloads', boom)

    response = client.post(
        reverse('file_transfer:update-settings', args=[draft_transfer.id]),
        data={'expiry_choice': '5', 'max_downloads': '3', 'password': ''},
        **HX_HEADERS,
    )

    assert response.status_code == 422
    draft_transfer.refresh_from_db()
    assert draft_transfer.expires_at == original_expires_at


def test_update_settings_validation_error(client, draft_transfer):
    _active(draft_transfer)
    client.force_login(draft_transfer.owner)

    response = client.post(
        reverse('file_transfer:update-settings', args=[draft_transfer.id]),
        data={'expiry_choice': 'custom', 'expiry_date': '', 'max_downloads': ''},
        **HX_HEADERS,
    )

    assert response.status_code == 422


def test_update_settings_without_htmx_redirects_to_dashboard(client, draft_transfer):
    """The plain-form fallback (`CLAUDE.md`'s HTMX convention: redirect without htmx) for a
    JS-disabled visitor, or a validation error with nothing to swap a partial into."""
    _active(draft_transfer)
    client.force_login(draft_transfer.owner)

    response = client.post(
        reverse('file_transfer:update-settings', args=[draft_transfer.id]),
        data={'expiry_choice': 'custom', 'expiry_date': '', 'max_downloads': ''},
    )

    assert response.status_code == 302
    assert response['Location'] == reverse('file_transfer:dashboard')


def test_add_recipients_and_resend(client, draft_transfer):
    _active(draft_transfer)
    client.force_login(draft_transfer.owner)

    add_response = client.post(
        reverse('file_transfer:add-recipients', args=[draft_transfer.id]),
        data={'recipients': 'friend@example.com'},
        **HX_HEADERS,
    )
    assert add_response.status_code == 200
    recipient = TransferRecipient.objects.get(transfer=draft_transfer, email='friend@example.com')

    resend_url = reverse('file_transfer:resend-recipient', args=[draft_transfer.id, recipient.id])
    # Just added, so a resend is refused (422, message in the row) until the cooldown has passed.
    too_soon = client.post(resend_url, **HX_HEADERS)
    assert too_soon.status_code == 422
    assert 'emailed recently' in too_soon.content.decode()

    recipient.last_sent_at = timezone.now() - RESEND_COOLDOWN - timedelta(seconds=1)
    recipient.save()
    resend_response = client.post(resend_url, **HX_HEADERS)
    assert resend_response.status_code == 200
    recipient.refresh_from_db()
    assert recipient.last_sent_at > timezone.now() - timedelta(minutes=1)


def test_add_recipients_refused_while_held(client, draft_transfer):
    """Issue #59 code review: a hold freezes the transfer -- adding recipients (a send path) is
    refused, with a neutral error message in the row rather than a raw 500 or a silent no-op."""
    _active(draft_transfer, held_for_review_at=timezone.now())
    client.force_login(draft_transfer.owner)

    response = client.post(
        reverse('file_transfer:add-recipients', args=[draft_transfer.id]),
        data={'recipients': 'friend@example.com'},
        **HX_HEADERS,
    )

    assert response.status_code == 422
    assert 'hold' in response.content.decode().lower()
    assert not TransferRecipient.objects.filter(
        transfer=draft_transfer, email='friend@example.com'
    ).exists()


def test_resend_recipient_refused_while_held(client, draft_transfer):
    _active(draft_transfer)
    recipient = TransferRecipient.objects.create(transfer=draft_transfer, email='a@example.com')
    draft_transfer.held_for_review_at = timezone.now()
    draft_transfer.save()
    client.force_login(draft_transfer.owner)

    response = client.post(
        reverse('file_transfer:resend-recipient', args=[draft_transfer.id, recipient.id]),
        **HX_HEADERS,
    )

    assert response.status_code == 422
    recipient.refresh_from_db()
    assert recipient.last_sent_at is None


def test_delete_refused_while_held(client, draft_transfer):
    _active(draft_transfer, held_for_review_at=timezone.now())
    client.force_login(draft_transfer.owner)

    response = client.post(reverse('file_transfer:delete', args=[draft_transfer.id]), **HX_HEADERS)

    assert response.status_code == 422
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.ACTIVE


def test_disable_still_works_while_held(client, draft_transfer):
    """The one dashboard action a hold does not freeze."""
    _active(draft_transfer, held_for_review_at=timezone.now())
    client.force_login(draft_transfer.owner)

    response = client.post(reverse('file_transfer:disable', args=[draft_transfer.id]), **HX_HEADERS)

    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.DISABLED


def test_add_recipients_refused_when_owner_blocked(client, draft_transfer):
    from ..models import BlockedSender, BlockedSenderKind

    _active(draft_transfer)
    BlockedSender.objects.create(kind=BlockedSenderKind.EMAIL, value=draft_transfer.owner.email)
    client.force_login(draft_transfer.owner)

    response = client.post(
        reverse('file_transfer:add-recipients', args=[draft_transfer.id]),
        data={'recipients': 'friend@example.com'},
        **HX_HEADERS,
    )

    assert response.status_code == 422
    assert not TransferRecipient.objects.filter(
        transfer=draft_transfer, email='friend@example.com'
    ).exists()


def test_reenable_refused_when_owner_blocked(client, draft_transfer):
    from ..models import BlockedSender, BlockedSenderKind

    _active(draft_transfer, status=TransferStatus.DISABLED)
    BlockedSender.objects.create(kind=BlockedSenderKind.EMAIL, value=draft_transfer.owner.email)
    client.force_login(draft_transfer.owner)

    response = client.post(
        reverse('file_transfer:reenable', args=[draft_transfer.id]), **HX_HEADERS
    )

    assert response.status_code == 422
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.DISABLED


def test_download_log_is_bounded_and_does_not_n_plus_one(
    client, draft_transfer, uploaded_file, django_assert_max_num_queries
):
    """The dashboard list's `download_events` prefetch (`views.dashboard._transfers_for`) selects
    each event's `file` up front and caps the log at `_DOWNLOAD_LOG_LIMIT` -- otherwise the row
    partial's `event.file.name` would fire one query per shown event, and a heavily-downloaded
    transfer would drag its entire history into memory just to render a handful of rows."""
    from ..models import DownloadEvent

    _active(draft_transfer)
    client.force_login(draft_transfer.owner)

    for _ in range(25):
        DownloadEvent.objects.create(transfer=draft_transfer, file=uploaded_file, ip='1.2.3.4')

    with django_assert_max_num_queries(10):
        response = client.get(reverse('file_transfer:dashboard'))

    assert response.status_code == 200
    transfer = response.context['transfers'][0]
    assert len(transfer.recent_download_events) == 20
