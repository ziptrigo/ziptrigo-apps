"""The file_transfer JWT API (`/api/ft/`, spec section 14), as used by external clients (the
`admin/filetransfer.py` CLI, and anyone else who authenticates with a JWT rather than a session).
Exercises the same services the web send/dashboard flow does, just through
`/api/ft/transfers/...` instead of session-authenticated HTMX views -- see `apps/file_transfer/api/`.
"""

import base64
import hashlib
import json
from datetime import UTC, date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tokens import CustomAccessToken
from apps.billing.services import get_balance, spend_credits

from ..models import Transfer, TransferFile, TransferStatus

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.unit,
    # Two requests per fixed rate-limit window: a real clock crossing a boundary breaks them.
    pytest.mark.usefixtures('ratelimit_clock'),
]

_CHECKSUM = base64.b64encode(b'\x00' * 32).decode()


def _part_checksum(data: bytes) -> str:
    """What `FakeS3Storage.list_parts` reports for a part recorded with these bytes -- see its
    docstring."""
    return base64.b64encode(hashlib.sha256(data).digest()).decode()


@pytest.fixture
def auth_headers(funded_user) -> dict[str, str]:
    return {'HTTP_AUTHORIZATION': f'Bearer {CustomAccessToken.for_user(funded_user)}'}


def _post(client, url, payload, headers):
    return client.post(url, data=json.dumps(payload), content_type='application/json', **headers)


def _patch(client, url, payload, headers):
    return client.patch(url, data=json.dumps(payload), content_type='application/json', **headers)


# -- Auth --


def test_requires_a_token(client):
    assert client.get('/api/ft/transfers/').status_code == 401


def test_rejects_an_inactive_user(client, funded_user):
    funded_user.status = User.STATUS_INACTIVE
    funded_user.save()
    headers = {'HTTP_AUTHORIZATION': f'Bearer {CustomAccessToken.for_user(funded_user)}'}

    response = client.get('/api/ft/transfers/', **headers)

    assert response.status_code == 401


# -- Full happy path: create -> add file -> part URLs -> complete -> finalize --


def test_full_send_flow(client, funded_user, auth_headers, fake_storage):
    create_resp = _post(client, '/api/ft/transfers/', {}, auth_headers)
    assert create_resp.status_code == 201
    transfer_id = create_resp.json()['id']
    assert create_resp.json()['status'] == 'draft'

    add_resp = _post(
        client,
        f'/api/ft/transfers/{transfer_id}/files/',
        {'name': 'report.pdf', 'size': 10, 'client_last_modified': 1700000000000},
        auth_headers,
    )
    assert add_resp.status_code == 201
    added = add_resp.json()
    file_id = added['file_id']
    assert added['part_count'] == 1
    file = TransferFile.objects.get(id=file_id)
    assert file.client_last_modified == 1700000000000

    parts_resp = _post(
        client,
        f'/api/ft/transfers/{transfer_id}/files/{file_id}/parts/',
        {'parts': [{'part_number': 1, 'checksum_sha256': _CHECKSUM}]},
        auth_headers,
    )
    assert parts_resp.status_code == 200
    assert '1' in parts_resp.json()['urls']

    fake_storage.seed_object(file.storage_key, 10)
    complete_resp = _post(
        client,
        f'/api/ft/transfers/{transfer_id}/files/{file_id}/complete/',
        {'parts': [{'part_number': 1, 'etag': 'e1'}]},
        auth_headers,
    )
    assert complete_resp.status_code == 200
    file.refresh_from_db()
    assert file.uploaded is True

    send_resp = _post(
        client,
        f'/api/ft/transfers/{transfer_id}/send',
        {'recipients': ['friend@example.com'], 'message': 'hi', 'expiry_choice': 'none'},
        auth_headers,
    )
    assert send_resp.status_code == 200
    body = send_resp.json()
    assert body['status'] == 'active'
    assert [r['email'] for r in body['recipients']] == ['friend@example.com']
    assert body['display_name'] == 'report.pdf'

    get_resp = client.get(f'/api/ft/transfers/{transfer_id}', **auth_headers)
    assert get_resp.status_code == 200
    assert get_resp.json()['status'] == 'active'


def test_get_transfer_includes_a_draft_and_its_files(
    client, draft_transfer, uploaded_file, auth_headers
):
    """Unlike the list endpoint, `GET /transfers/{id}` on a known id must return a draft too --
    `admin/filetransfer.py send --draft-id` resumes an interrupted send by fetching it."""
    response = client.get(f'/api/ft/transfers/{draft_transfer.id}', **auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert body['status'] == 'draft'
    assert body['files'] == [
        {
            'id': str(uploaded_file.id),
            'name': uploaded_file.name,
            'size': uploaded_file.size,
            'uploaded': True,
            'client_last_modified': None,
        }
    ]


def test_finalize_validation_error_returns_400(client, draft_transfer, uploaded_file, auth_headers):
    response = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/send',
        {'recipients': ['a@example.com'], 'expiry_choice': 'someday'},
        auth_headers,
    )
    assert response.status_code == 400
    assert response.json()['detail']


def test_finalize_without_recipients_sends_nobody_an_email(
    client,
    draft_transfer,
    uploaded_file,
    auth_headers,
    sent_emails,
    django_capture_on_commit_callbacks,
):
    """Recipients are optional (issue #310): none (or the field left out) is a transfer nobody is
    emailed about; only the sender gets their own copy, with the link."""
    for body in ({'recipients': []}, {}):
        transfer = Transfer.objects.create(owner=draft_transfer.owner, status=TransferStatus.DRAFT)
        file = TransferFile.objects.get(pk=uploaded_file.pk)
        file.pk = None
        file.transfer = transfer
        file.save()
        sent_emails.clear()

        with django_capture_on_commit_callbacks(execute=True):
            response = _post(client, f'/api/ft/transfers/{transfer.id}/send', body, auth_headers)

        assert response.status_code == 200, response.content
        assert response.json()['recipients'] == []
        assert response.json()['status'] == 'active'
        assert [e['to'] for e in sent_emails] == [draft_transfer.owner.email]
        assert transfer.slug in sent_emails[0]['text_body']
        assert 'Nobody was emailed' in sent_emails[0]['text_body']
        assert sent_emails[0]['subject'].endswith('is ready to share')


def test_finalize_rejects_a_recipient_that_is_not_an_email(
    client, draft_transfer, uploaded_file, auth_headers
):
    response = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/send',
        {'recipients': ['not an email'], 'expiry_choice': 'none'},
        auth_headers,
    )

    assert response.status_code == 400


def _future(**kwargs) -> datetime:
    """An aware moment `kwargs` from now, whole seconds."""
    return (timezone.now() + timedelta(**kwargs)).replace(microsecond=0)


def _end_of(day: date) -> datetime:
    return datetime.combine(day, time(23, 59, 59), tzinfo=UTC)


def _send(client, auth_headers, transfer, **options):
    return _post(
        client,
        f'/api/ft/transfers/{transfer.id}/send',
        {'recipients': ['a@example.com'], 'expiry_choice': 'custom', **options},
        auth_headers,
    )


def test_finalize_custom_expiry_without_a_timezone_is_read_in_the_current_time_zone(
    client, draft_transfer, uploaded_file, auth_headers
):
    """pydantic parses "2027-12-31T00:00:00" as a naive datetime; comparing it with an aware
    `now` used to raise `TypeError` (a 500)."""
    naive = _future(days=10).replace(tzinfo=None)

    response = _send(client, auth_headers, draft_transfer, expiry_date=naive.isoformat())

    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.expires_at == naive.replace(tzinfo=UTC)


def test_finalize_naive_custom_expiry_follows_settings_time_zone(
    client, draft_transfer, uploaded_file, auth_headers, settings
):
    settings.TIME_ZONE = 'America/New_York'
    naive = _future(days=10).replace(tzinfo=None)

    response = _send(client, auth_headers, draft_transfer, expiry_date=naive.isoformat())

    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.expires_at == naive.replace(tzinfo=ZoneInfo('America/New_York'))


def test_finalize_custom_expiry_in_the_past_without_a_timezone_returns_400(
    client, draft_transfer, uploaded_file, auth_headers
):
    naive = _future(days=-1).replace(tzinfo=None)

    response = _send(client, auth_headers, draft_transfer, expiry_date=naive.isoformat())

    assert response.status_code == 400
    assert 'future' in response.json()['detail']


def test_finalize_date_only_expiry_means_the_end_of_that_day(
    client, draft_transfer, uploaded_file, auth_headers
):
    """The web date picker expires a transfer at the end of the chosen day; so does the API."""
    day = _future(days=10).date()

    response = _send(client, auth_headers, draft_transfer, expiry_date=day.isoformat())

    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.expires_at == _end_of(day)


def test_finalize_date_only_expiry_follows_settings_time_zone(
    client, draft_transfer, uploaded_file, auth_headers, settings
):
    settings.TIME_ZONE = 'America/New_York'
    day = _future(days=10).date()

    response = _send(client, auth_headers, draft_transfer, expiry_date=day.isoformat())

    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.expires_at == datetime.combine(
        day, time(23, 59, 59), tzinfo=ZoneInfo('America/New_York')
    )


def test_finalize_date_only_expiry_in_the_past_returns_400(
    client, draft_transfer, uploaded_file, auth_headers
):
    day = _future(days=-2).date()

    response = _send(client, auth_headers, draft_transfer, expiry_date=day.isoformat())

    assert response.status_code == 400
    assert 'future' in response.json()['detail']


def test_finalize_today_as_a_date_only_expiry_is_still_in_the_future(
    client, draft_transfer, uploaded_file, auth_headers
):
    """ "Today" as a date means the end of today, not midnight that has already passed."""
    today = timezone.localdate()

    response = _send(client, auth_headers, draft_transfer, expiry_date=today.isoformat())

    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.expires_at == _end_of(today)


def test_finalize_rejects_an_unparseable_expiry_date(
    client, draft_transfer, uploaded_file, auth_headers
):
    response = _send(client, auth_headers, draft_transfer, expiry_date='2027-13-45')

    assert response.status_code == 422


def test_update_custom_expiry_naive_date_only_and_aware(
    client, draft_transfer, uploaded_file, auth_headers
):
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))
    url = f'/api/ft/transfers/{draft_transfer.id}'

    naive = _future(days=20).replace(tzinfo=None)
    response = _patch(
        client,
        url,
        {'expiry_choice': 'custom', 'expiry_date': naive.isoformat()},
        auth_headers,
    )
    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.expires_at == naive.replace(tzinfo=UTC)

    day = _future(days=25).date()
    response = _patch(
        client,
        url,
        {'expiry_choice': 'custom', 'expiry_date': day.isoformat()},
        auth_headers,
    )
    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.expires_at == _end_of(day)

    aware = _future(days=30).astimezone(dt_timezone(timedelta(hours=2)))
    response = _patch(
        client,
        url,
        {'expiry_choice': 'custom', 'expiry_date': aware.isoformat()},
        auth_headers,
    )
    assert response.status_code == 200
    draft_transfer.refresh_from_db()
    assert draft_transfer.expires_at == aware

    for past in (
        _future(days=-1).replace(tzinfo=None).isoformat(),
        _future(days=-2).date().isoformat(),
    ):
        response = _patch(
            client, url, {'expiry_choice': 'custom', 'expiry_date': past}, auth_headers
        )
        assert response.status_code == 400
        draft_transfer.refresh_from_db()
        assert draft_transfer.expires_at == aware


def test_finalize_insufficient_credits_returns_402(
    client, draft_transfer, uploaded_file, auth_headers
):
    spend_credits(draft_transfer.owner, get_balance(draft_transfer.owner), source='test')

    response = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/send',
        {'recipients': ['a@example.com'], 'expiry_choice': 'none'},
        auth_headers,
    )

    assert response.status_code == 402
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.DRAFT


def test_add_file_rejects_invalid_size(client, draft_transfer, auth_headers, fake_storage):
    response = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/files/',
        {'name': 'a.bin', 'size': -1},
        auth_headers,
    )
    assert response.status_code == 400


def test_resume_reports_uploaded_parts(client, draft_transfer, auth_headers, fake_storage):
    added = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/files/',
        {'name': 'a.bin', 'size': 200 * 1024 * 1024},
        auth_headers,
    ).json()
    file = TransferFile.objects.get(id=added['file_id'])
    fake_storage.upload_part(file.storage_key, file.upload_id, 1, b'\0' * 10)

    response = _post(
        client, f'/api/ft/transfers/{draft_transfer.id}/files/{file.id}/resume/', {}, auth_headers
    )

    assert response.status_code == 200
    body = response.json()
    assert body['restarted'] is False
    assert body['uploaded_parts'] == [
        {
            'part_number': 1,
            'etag': f'etag-{file.upload_id}-1',
            'size': 10,
            'checksum_sha256': _part_checksum(b'\0' * 10),
        }
    ]


def test_resume_then_complete_round_trips_the_checksum(
    client, draft_transfer, auth_headers, fake_storage
):
    """End-to-end through `/api/ft/` (issue #55 phase 3 review's critical fix): a part already
    landed in S3 is reported by `.../resume/` with its checksum, and completing the upload with
    that checksum carried straight through (exactly what `admin/filetransfer.py`'s `_upload_file`
    now does) succeeds."""
    added = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/files/',
        {'name': 'a.bin', 'size': 10},
        auth_headers,
    ).json()
    file = TransferFile.objects.get(id=added['file_id'])
    fake_storage.upload_part(file.storage_key, file.upload_id, 1, b'\0' * 10)

    resumed = _post(
        client, f'/api/ft/transfers/{draft_transfer.id}/files/{file.id}/resume/', {}, auth_headers
    ).json()
    part = resumed['uploaded_parts'][0]
    assert part['checksum_sha256']

    complete_resp = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/files/{file.id}/complete/',
        {
            'parts': [
                {
                    'part_number': part['part_number'],
                    'etag': part['etag'],
                    'checksum_sha256': part['checksum_sha256'],
                }
            ]
        },
        auth_headers,
    )

    assert complete_resp.status_code == 200
    file.refresh_from_db()
    assert file.uploaded is True


def test_resume_restarts_an_expired_upload(client, draft_transfer, auth_headers, fake_storage):
    added = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/files/',
        {'name': 'a.bin', 'size': 10},
        auth_headers,
    ).json()
    file = TransferFile.objects.get(id=added['file_id'])
    old_upload_id = file.upload_id
    fake_storage.abort_multipart_upload(file.storage_key, old_upload_id)

    response = _post(
        client, f'/api/ft/transfers/{draft_transfer.id}/files/{file.id}/resume/', {}, auth_headers
    )

    assert response.status_code == 200
    assert response.json()['restarted'] is True
    file.refresh_from_db()
    assert file.upload_id != old_upload_id


@pytest.mark.parametrize('finished', [True, False])
def test_resume_without_an_upload_in_progress(
    client, draft_transfer, auth_headers, fake_storage, finished
):
    """A finished file is still refused; one whose size was wrong starts over."""
    added = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/files/',
        {'name': 'a.bin', 'size': 10},
        auth_headers,
    ).json()
    TransferFile.objects.filter(id=added['file_id']).update(upload_id='', uploaded=finished)

    response = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/files/{added["file_id"]}/resume/',
        {},
        auth_headers,
    )

    assert response.status_code == (400 if finished else 200)
    assert finished or response.json()['restarted'] is True


def test_remove_file(client, draft_transfer, auth_headers, fake_storage):
    added = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/files/',
        {'name': 'a.bin', 'size': 10},
        auth_headers,
    ).json()

    response = client.delete(
        f'/api/ft/transfers/{draft_transfer.id}/files/{added["file_id"]}', **auth_headers
    )

    assert response.status_code == 204
    assert not TransferFile.objects.filter(id=added['file_id']).exists()


# -- Ownership: another user's transfer is a 404, never a 403 (doesn't confirm it exists) --


def test_other_users_transfer_is_404(client, draft_transfer, auth_headers, regular_user):
    other_headers = {'HTTP_AUTHORIZATION': f'Bearer {CustomAccessToken.for_user(regular_user)}'}

    response = client.get(f'/api/ft/transfers/{draft_transfer.id}', **other_headers)

    assert response.status_code == 404


def test_add_file_to_other_users_draft_is_404(client, draft_transfer, auth_headers, regular_user):
    other_headers = {'HTTP_AUTHORIZATION': f'Bearer {CustomAccessToken.for_user(regular_user)}'}

    response = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/files/',
        {'name': 'a.bin', 'size': 10},
        other_headers,
    )

    assert response.status_code == 404


# -- List: filter + pagination --


def test_list_filters_active_vs_ended(client, draft_transfer, uploaded_file, auth_headers):
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))

    active_resp = client.get('/api/ft/transfers/?filter=active', **auth_headers)
    assert active_resp.status_code == 200
    assert active_resp.json()['count'] == 1
    assert active_resp.json()['results'][0]['id'] == str(draft_transfer.id)

    ended_resp = client.get('/api/ft/transfers/?filter=ended', **auth_headers)
    assert ended_resp.json()['count'] == 0


def test_list_excludes_drafts_by_default(client, draft_transfer, auth_headers):
    response = client.get('/api/ft/transfers/', **auth_headers)
    assert response.json()['count'] == 0


def test_list_unknown_filter_returns_400(client, draft_transfer, auth_headers):
    response = client.get('/api/ft/transfers/?filter=bogus', **auth_headers)
    assert response.status_code == 400


def test_create_transfer_reuses_an_existing_empty_draft(client, funded_user, auth_headers):
    """Mirrors the web send page (`services.get_or_create_draft`): calling this more than once
    without adding a file must not litter the account with empty draft rows (issue #55 phase 3
    review)."""
    first = _post(client, '/api/ft/transfers/', {}, auth_headers)
    second = _post(client, '/api/ft/transfers/', {}, auth_headers)

    assert first.json()['id'] == second.json()['id']


def test_list_pagination(client, funded_user, auth_headers, fake_storage):
    from ..services.send import SendOptions, finalize_send
    from ..services.uploads import add_file, complete_file_upload, create_draft

    for i in range(3):
        transfer = create_draft(funded_user)
        file = add_file(transfer, f'f{i}.bin', 10, storage=fake_storage)
        fake_storage.seed_object(file.storage_key, 10)
        complete_file_upload(file, [{'PartNumber': 1, 'ETag': 'e'}], storage=fake_storage)
        finalize_send(transfer, SendOptions(recipients=['a@example.com']))

    page1 = client.get('/api/ft/transfers/?limit=2&offset=0', **auth_headers).json()
    page2 = client.get('/api/ft/transfers/?limit=2&offset=2', **auth_headers).json()

    assert page1['count'] == 3
    assert len(page1['results']) == 2
    assert len(page2['results']) == 1


# -- Update actions --


def test_update_disable_and_reenable(client, draft_transfer, uploaded_file, auth_headers):
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))

    disable_resp = _patch(
        client, f'/api/ft/transfers/{draft_transfer.id}', {'disabled': True}, auth_headers
    )
    assert disable_resp.status_code == 200
    assert disable_resp.json()['status'] == 'disabled'

    reenable_resp = _patch(
        client, f'/api/ft/transfers/{draft_transfer.id}', {'disabled': False}, auth_headers
    )
    assert reenable_resp.status_code == 200
    assert reenable_resp.json()['status'] == 'active'


def test_update_expiry_max_downloads_password_and_notify(
    client, draft_transfer, uploaded_file, auth_headers
):
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))

    response = _patch(
        client,
        f'/api/ft/transfers/{draft_transfer.id}',
        {
            'expiry_choice': '5',
            'max_downloads': 3,
            'password': 'sekret',
            'notify_on_download': False,
        },
        auth_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body['max_downloads'] == 3
    assert body['has_password'] is True
    assert body['notify_on_download'] is False
    assert body['expires_at'] is not None


def test_update_remove_password(client, draft_transfer, uploaded_file, auth_headers):
    from ..services import actions
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))
    actions.set_password(draft_transfer, 'sekret')

    response = _patch(
        client,
        f'/api/ft/transfers/{draft_transfer.id}',
        {'remove_password': True},
        auth_headers,
    )

    assert response.status_code == 200
    assert response.json()['has_password'] is False


def test_update_validation_error_returns_400(client, draft_transfer, uploaded_file, auth_headers):
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))

    response = _patch(
        client, f'/api/ft/transfers/{draft_transfer.id}', {'max_downloads': 0}, auth_headers
    )

    assert response.status_code == 400


def test_update_is_atomic_a_later_field_failing_rolls_back_an_earlier_one(
    client, draft_transfer, uploaded_file, auth_headers
):
    """`expiry_choice` (applied first) would otherwise succeed and commit even though the same
    request's `max_downloads` (applied after) is invalid -- a partial update from one PATCH call
    is worse than rejecting it outright."""
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))
    original_expires_at = draft_transfer.expires_at

    response = _patch(
        client,
        f'/api/ft/transfers/{draft_transfer.id}',
        {'expiry_choice': '5', 'max_downloads': 0},
        auth_headers,
    )

    assert response.status_code == 400
    draft_transfer.refresh_from_db()
    assert draft_transfer.expires_at == original_expires_at


def test_update_expiry_date_without_expiry_choice_returns_400(
    client, draft_transfer, uploaded_file, auth_headers
):
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))

    response = _patch(
        client,
        f'/api/ft/transfers/{draft_transfer.id}',
        {'expiry_date': '2026-12-31T00:00:00Z'},
        auth_headers,
    )

    assert response.status_code == 400


def test_update_omitted_fields_are_left_unchanged(
    client, draft_transfer, uploaded_file, auth_headers
):
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com'], max_downloads=5))

    response = _patch(
        client,
        f'/api/ft/transfers/{draft_transfer.id}',
        {'notify_on_download': False},
        auth_headers,
    )

    assert response.status_code == 200
    assert response.json()['max_downloads'] == 5


# -- Recipients --


def test_add_recipients_and_resend(client, draft_transfer, uploaded_file, auth_headers):
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))

    add_resp = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/recipients',
        {'recipients': ['b@example.com']},
        auth_headers,
    )
    assert add_resp.status_code == 200
    emails = [r['email'] for r in add_resp.json()['recipients']]
    assert sorted(emails) == ['a@example.com', 'b@example.com']

    from ..models import TransferRecipient

    recipient = TransferRecipient.objects.get(transfer=draft_transfer, email='b@example.com')
    resend_url = f'/api/ft/transfers/{draft_transfer.id}/recipients/{recipient.id}/resend'

    # Just added, so a resend is refused until the cooldown has passed ...
    too_soon = _post(client, resend_url, {}, auth_headers)
    assert too_soon.status_code == 400
    assert 'emailed recently' in too_soon.json()['detail']

    from datetime import timedelta

    from ..services.actions import RESEND_COOLDOWN

    recipient.last_sent_at = timezone.now() - RESEND_COOLDOWN - timedelta(seconds=1)
    recipient.save()
    resend_resp = _post(client, resend_url, {}, auth_headers)
    assert resend_resp.status_code == 200


# -- Send-path checks on an *existing* transfer (issue #59 code review): adding recipients,
# resending, and re-enabling are send paths too, so a hold refuses them (409) and a blocked
# sender is turned away (403) exactly like starting a new transfer would be. --


def test_add_recipients_returns_409_when_held(client, draft_transfer, uploaded_file, auth_headers):

    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))
    draft_transfer.held_for_review_at = timezone.now()
    draft_transfer.save()

    response = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/recipients',
        {'recipients': ['b@example.com']},
        auth_headers,
    )

    assert response.status_code == 409


def test_resend_returns_409_when_held(client, draft_transfer, uploaded_file, auth_headers):

    from ..models import TransferRecipient
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))
    recipient = TransferRecipient.objects.get(transfer=draft_transfer, email='a@example.com')
    draft_transfer.held_for_review_at = timezone.now()
    draft_transfer.save()

    response = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/recipients/{recipient.id}/resend',
        {},
        auth_headers,
    )

    assert response.status_code == 409


def test_update_reenable_returns_402_below_a_days_cost(
    client, draft_transfer, uploaded_file, auth_headers, billing_settings
):
    from decimal import Decimal

    from ..services.send import SendOptions, finalize_send

    billing_settings.storage_price_per_gb_per_day = Decimal('3.0')
    billing_settings.save()
    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))
    draft_transfer.status = TransferStatus.SUSPENDED
    draft_transfer.size_bytes = 1024**3
    draft_transfer.save()
    spend_credits(draft_transfer.owner, get_balance(draft_transfer.owner) - 2, source='test')

    response = _patch(
        client, f'/api/ft/transfers/{draft_transfer.id}', {'disabled': False}, auth_headers
    )

    assert response.status_code == 402
    assert 'at least 3 credits' in response.json()['detail']
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.SUSPENDED


def test_update_reenable_returns_409_when_held(client, draft_transfer, uploaded_file, auth_headers):

    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))
    draft_transfer.status = TransferStatus.DISABLED
    draft_transfer.held_for_review_at = timezone.now()
    draft_transfer.save()

    response = _patch(
        client, f'/api/ft/transfers/{draft_transfer.id}', {'disabled': False}, auth_headers
    )

    assert response.status_code == 409


def test_add_recipients_returns_403_when_owner_blocked(
    client, draft_transfer, uploaded_file, auth_headers
):
    from ..models import BlockedSender, BlockedSenderKind
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))
    BlockedSender.objects.create(kind=BlockedSenderKind.EMAIL, value=draft_transfer.owner.email)

    response = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/recipients',
        {'recipients': ['b@example.com']},
        auth_headers,
    )

    assert response.status_code == 403


# -- Delete --


def test_delete_draft_aborts_it(client, draft_transfer, uploaded_file, auth_headers):
    response = client.delete(f'/api/ft/transfers/{draft_transfer.id}', **auth_headers)

    assert response.status_code == 204
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.DELETED


def test_delete_active_transfer(client, draft_transfer, uploaded_file, auth_headers):
    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))

    response = client.delete(f'/api/ft/transfers/{draft_transfer.id}', **auth_headers)

    assert response.status_code == 204
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.DELETED


def test_delete_returns_409_when_held(client, draft_transfer, uploaded_file, auth_headers):

    from ..services.send import SendOptions, finalize_send

    finalize_send(draft_transfer, SendOptions(recipients=['a@example.com']))
    draft_transfer.held_for_review_at = timezone.now()
    draft_transfer.save()

    response = client.delete(f'/api/ft/transfers/{draft_transfer.id}', **auth_headers)

    assert response.status_code == 409
    draft_transfer.refresh_from_db()
    assert draft_transfer.status == TransferStatus.ACTIVE


# -- Rate limiting (issue #53): same rule as the web upload endpoints, per user --


def test_add_file_429_after_rate_limit(
    client, draft_transfer, auth_headers, fake_storage, settings
):
    settings.RATELIMIT_ENABLE = True
    settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'FT_UPLOAD_USER': (1, 60)}

    _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/files/',
        {'name': 'a.bin', 'size': 10},
        auth_headers,
    )
    response = _post(
        client,
        f'/api/ft/transfers/{draft_transfer.id}/files/',
        {'name': 'b.bin', 'size': 10},
        auth_headers,
    )

    assert response.status_code == 429
    assert 'Retry-After' in response
