"""The W-9 endpoints of the API (`/api/w9/forms`): list, read, edit, Trash, mark as sent, reading
again, fill in yourself, and the file's URL."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.billing.services import get_balance
from apps.vendors.models import Vendor

from ..models import W9Account, W9Form, W9Settings, W9Status
from ..services.errors import ChangedElsewhereError
from .api_support import (  # noqa: F401 -- the fixtures are used by name
    auth,
    delete,
    get,
    limit_rule,
    other_auth,
    patch,
    post,
)

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

FORM_KEYS = {
    'id',
    'status',
    'failure_reason',
    'source',
    'original_filename',
    'content_type',
    'size_bytes',
    'vendor',
    'legal_name',
    'business_name',
    'tax_classification',
    'llc_tax_class',
    'other_classification',
    'exempt_payee_code',
    'fatca_code',
    'address',
    'tin_type',
    'tin_last4',
    'signed_on',
    'form_revision',
    'notes',
    'user_edited_fields',
    'missing_fields',
    'email_from',
    'email_from_authenticated',
    'sent_at',
    'sent_note',
    'reading',
    'created_at',
    'updated_at',
    'deleted_at',
}


def names(response) -> list[str]:
    return [form['legal_name'] for form in response.json()['results']]


class TestShape:
    def test_a_w9_has_exactly_these_fields_and_only_the_last_four_digits(
        self, client, auth, make_ready
    ):
        form = make_ready('Northwind Studio LLC', vendor='Northwind', tin_last4='4417')

        body = get(client, f'/forms/{form.pk}', auth).json()

        assert set(body) == FORM_KEYS
        assert body['tin_last4'] == '4417' and body['tin_type'] == 'ein'
        assert body['vendor']['name'] == 'Northwind'
        assert body['vendor']['vetted'] is True
        assert body['reading'] == {'credits_charged': 0, 'refunded': False, 'never_read': True}
        text = str(body)
        for secret in (form.file_key, form.sha256, form.upload_checksum_sha256):
            assert not secret or secret not in text


class TestList:
    def test_lists_the_callers_live_w9s_newest_first(self, client, auth, make_w9, other_user):
        first = make_w9(legal_name='First')
        second = make_w9(legal_name='Second')
        make_w9(legal_name='Trashed', deleted_at=timezone.now())
        make_w9(legal_name='Unfinished', uploaded=False)
        W9Form.objects.create(user=other_user, legal_name='Theirs', uploaded=True)

        body = get(client, '/forms', auth).json()

        assert body['count'] == 2 and body['limit'] == 50 and body['offset'] == 0
        assert names(get(client, '/forms', auth)) == ['Second', 'First']
        assert {first.pk.hex, second.pk.hex} == {r['id'].replace('-', '') for r in body['results']}

    def test_tabs(self, client, auth, make_ready, make_w9):
        make_ready('Ready One')
        make_ready('Sent One', sent_at=timezone.now())
        make_w9(legal_name='Review One')

        assert sorted(names(get(client, '/forms', auth, tab='to_send'))) == ['Ready One']
        assert names(get(client, '/forms', auth, tab='sent')) == ['Sent One']
        assert get(client, '/forms', auth, tab='all').json()['count'] == 3
        assert get(client, '/forms', auth, tab='nope').status_code == 400

    def test_status_filter_with_the_in_progress_shorthand(self, client, auth, make_w9):
        make_w9(legal_name='Done', status=W9Status.READY)
        make_w9(legal_name='Waiting', status=W9Status.WAITING_FOR_CREDITS)
        make_w9(legal_name='Reading', status=W9Status.PROCESSING)

        assert names(get(client, '/forms', auth, status='ready')) == ['Done']
        assert sorted(names(get(client, '/forms', auth, status='in_progress'))) == [
            'Reading',
            'Waiting',
        ]
        assert get(client, '/forms', auth, status='ready,failed').json()['count'] == 1
        refused = get(client, '/forms', auth, status='bogus')
        assert refused.status_code == 400 and 'status must be one of' in refused.json()['detail']

    def test_vendor_filter(self, client, auth, make_ready, make_w9):
        form = make_ready('Northwind Studio LLC', vendor='Northwind')
        make_w9(legal_name='Loose')

        assert names(get(client, '/forms', auth, vendor=form.vendor_id)) == ['Northwind Studio LLC']
        assert names(get(client, '/forms', auth, vendor='none')) == ['Loose']
        assert get(client, '/forms', auth, vendor=999999).json()['count'] == 0
        assert get(client, '/forms', auth, vendor='abc').status_code == 400

    def test_search(self, client, auth, make_ready, make_w9):
        make_ready('Northwind Studio LLC', vendor='Northwind')
        make_w9(legal_name='Other')

        assert names(get(client, '/forms', auth, q='north')) == ['Northwind Studio LLC']
        assert names(get(client, '/forms', auth, q='nothing')) == []

    def test_the_trash(self, client, auth, make_w9):
        make_w9(legal_name='Live')
        make_w9(legal_name='Gone', deleted_at=timezone.now())

        assert names(get(client, '/forms', auth, trashed='true')) == ['Gone']
        refused = get(client, '/forms', auth, trashed='true', tab='sent')
        assert refused.status_code == 400

    def test_paging_is_clamped(self, client, auth, make_w9):
        for index in range(3):
            make_w9(legal_name=f'W{index}')

        page = get(client, '/forms', auth, limit=2, offset=1).json()
        assert (page['count'], page['limit'], page['offset'], len(page['results'])) == (3, 2, 1, 2)
        assert get(client, '/forms', auth, limit=500).json()['limit'] == 100
        assert get(client, '/forms', auth, limit=0).json()['limit'] == 1

    def test_a_page_costs_the_same_queries_whatever_its_size(self, client, auth, make_ready):
        make_ready('One LLC', vendor='One')
        with CaptureQueriesContext(connection) as small:
            assert get(client, '/forms', auth).status_code == 200
        for index in range(8):
            make_ready(f'Vendor {index} LLC', vendor=f'Vendor {index}')
        with CaptureQueriesContext(connection) as large:
            assert get(client, '/forms', auth).json()['count'] == 9

        assert len(large) == len(small)
        assert len(large) <= 4  # the token's user, the count, the page (vendors joined)


class TestRead:
    def test_a_trashed_w9_is_readable(self, client, auth, make_w9):
        form = make_w9(deleted_at=timezone.now())

        body = get(client, f'/forms/{form.pk}', auth).json()

        assert body['deleted_at'] is not None

    def test_another_users_and_an_unfinished_one_are_404(self, client, auth, other_auth, make_w9):
        mine = make_w9()
        unfinished = make_w9(uploaded=False)

        assert get(client, f'/forms/{mine.pk}', other_auth).status_code == 404
        assert get(client, f'/forms/{unfinished.pk}', auth).status_code == 404
        assert get(client, '/forms/not-a-uuid', auth).status_code == 422


class TestEdit:
    def test_changes_only_the_keys_sent(self, client, auth, make_ready):
        form = make_ready('Northwind Studio LLC', vendor='Northwind')

        response = patch(
            client, f'/forms/{form.pk}', auth, {'business_name': 'Northwind', 'notes': 'hi'}
        )

        body = response.json()
        assert response.status_code == 200
        assert body['business_name'] == 'Northwind' and body['notes'] == 'hi'
        assert body['legal_name'] == 'Northwind Studio LLC' and body['tin_last4'] == '4417'
        assert set(body['user_edited_fields']) == {'business_name', 'notes'}

    def test_null_clears_a_field(self, client, auth, make_ready):
        form = make_ready()

        body = patch(
            client,
            f'/forms/{form.pk}',
            auth,
            {'tin_last4': None, 'signed_on': None, 'tin_type': None},
        ).json()

        assert body['tin_last4'] == '' and body['signed_on'] is None and body['tin_type'] == ''

    def test_an_empty_body_changes_and_writes_nothing(self, client, auth, make_ready):
        form = make_ready()
        before = W9Form.objects.get(pk=form.pk).updated_at

        assert patch(client, f'/forms/{form.pk}', auth, {}).status_code == 200

        assert W9Form.objects.get(pk=form.pk).updated_at == before

    def test_unknown_keys_are_a_422(self, client, auth, make_ready):
        form = make_ready()

        assert patch(client, f'/forms/{form.pk}', auth, {'status': 'ready'}).status_code == 422
        assert patch(client, f'/forms/{form.pk}', auth, {'file_key': 'x'}).status_code == 422

    def test_a_whole_taxpayer_id_is_refused_and_never_kept_or_echoed(
        self, client, auth, make_ready
    ):
        form = make_ready(tin_last4='4417')

        for value in ('123456789', '12-3456789', '123-45-6789'):
            response = patch(client, f'/forms/{form.pk}', auth, {'tin_last4': value})
            assert response.status_code == 400
            assert response.json() == {'detail': 'tin_last4: Only the last 4 digits are kept.'}
            assert value not in response.content.decode()
        assert W9Form.objects.get(pk=form.pk).tin_last4 == '4417'

    def test_a_wrong_type_is_a_422_that_does_not_echo_the_value(self, client, auth, make_ready):
        form = make_ready()

        response = patch(client, f'/forms/{form.pk}', auth, {'tin_last4': 123456789})

        assert response.status_code == 422
        assert '123456789' not in response.content.decode()

    def test_a_taxpayer_id_in_free_text_is_refused_by_field(self, client, auth, make_ready):
        form = make_ready()

        for field in ('notes', 'business_name', 'address', 'other_classification'):
            response = patch(client, f'/forms/{form.pk}', auth, {field: 'EIN 12-3456789 here'})
            assert response.status_code == 400, field
            assert response.json()['detail'].startswith(f'{field}: Only the last 4 digits')
            assert '3456789' not in response.content.decode()

    def test_masks_of_the_last_four_are_accepted(self, client, auth, make_ready):
        form = make_ready()

        body = patch(client, f'/forms/{form.pk}', auth, {'tin_last4': '••0921'}).json()

        assert body['tin_last4'] == '0921'

    def test_refusals_by_field(self, client, auth, make_ready):
        form = make_ready()

        for payload, text in (
            (
                {'tax_classification': 'bogus'},
                'tax_classification: Choose one of the classifications.',
            ),
            ({'tin_type': 'xyz'}, 'tin_type: Choose SSN or EIN.'),
            ({'llc_tax_class': 'z'}, 'llc_tax_class: Choose C, S or P.'),
            ({'legal_name': 'x' * 300}, 'legal_name: Keep the name to 255'),
        ):
            response = patch(client, f'/forms/{form.pk}', auth, payload)
            assert response.status_code == 400
            assert response.json()['detail'].startswith(text), payload

    def test_a_typed_vendor_name_creates_a_vetted_vendor_and_makes_it_ready(
        self, client, auth, make_w9, funded_user
    ):
        form = make_w9(legal_name='Acme Inc', status=W9Status.NEEDS_REVIEW)

        body = patch(client, f'/forms/{form.pk}', auth, {'vendor': 'Acme'}).json()

        assert body['vendor']['name'] == 'Acme' and body['vendor']['vetted'] is True
        assert body['status'] == 'ready' and body['missing_fields'] == []
        assert Vendor.objects.filter(user=funded_user, name='Acme').count() == 1

    def test_a_vendor_by_id(self, client, auth, make_ready, funded_user):
        from apps.receipts.tests.factories import create_vendor

        form = make_ready('Acme Inc', vendor='Acme')
        other = create_vendor(funded_user, 'Globex')

        body = patch(client, f'/forms/{form.pk}', auth, {'vendor_id': other.pk}).json()

        assert body['vendor']['id'] == other.pk and body['vendor']['vetted'] is True

    def test_vendor_and_vendor_id_together_are_a_400(self, client, auth, make_ready):
        form = make_ready()
        vendor_id = form.vendor_id

        response = patch(client, f'/forms/{form.pk}', auth, {'vendor': 'X', 'vendor_id': vendor_id})

        assert response.status_code == 400
        assert response.json() == {
            'detail': 'vendor_id: Send either vendor or vendor_id, not both.'
        }

    def test_another_users_vendor_id_is_a_400_not_a_404(self, client, auth, make_ready, other_user):
        from apps.receipts.tests.factories import create_vendor

        form = make_ready()
        theirs = create_vendor(other_user, 'Theirs')

        response = patch(client, f'/forms/{form.pk}', auth, {'vendor_id': theirs.pk})

        assert response.status_code == 400
        assert response.json() == {'detail': 'vendor_id: Unknown vendor.'}

    def test_null_vendor_takes_it_off_and_the_w9_needs_review(self, client, auth, make_ready):
        form = make_ready()

        body = patch(client, f'/forms/{form.pk}', auth, {'vendor': None}).json()

        assert body['vendor'] is None and body['status'] == 'needs_review'
        assert body['missing_fields'] == ['vendor']

    def test_vendor_id_null_alone_also_takes_it_off(self, client, auth, make_ready):
        form = make_ready()

        assert (
            patch(client, f'/forms/{form.pk}', auth, {'vendor_id': None}).json()['vendor'] is None
        )

    def test_a_trashed_w9_cannot_be_changed(self, client, auth, make_w9):
        form = make_w9(deleted_at=timezone.now())

        response = patch(client, f'/forms/{form.pk}', auth, {'notes': 'x'})

        assert response.status_code == 400
        assert response.json() == {'detail': 'Restore the W-9 before changing it.'}

    def test_a_w9_being_read_is_a_409(self, client, auth, make_w9, reader):
        form = make_w9(status=W9Status.PROCESSING, processing_started_at=timezone.now())

        response = patch(client, f'/forms/{form.pk}', auth, {'legal_name': 'X'})

        assert response.status_code == 409
        assert 'being read' in response.json()['detail']
        # The notes are the user's alone: allowed while it is read.
        assert patch(client, f'/forms/{form.pk}', auth, {'notes': 'x'}).status_code == 200

    def test_a_change_in_another_tab_is_a_409(self, client, auth, make_ready, monkeypatch):
        form = make_ready()

        def boom(*args, **kwargs):
            raise ChangedElsewhereError()

        monkeypatch.setattr('apps.w9.api.forms.services.update_w9', boom)
        response = patch(client, f'/forms/{form.pk}', auth, {'notes': 'x'})

        assert response.status_code == 409
        assert 'changed in another tab' in response.json()['detail']

    def test_another_users_w9_is_a_404(self, client, other_auth, make_ready):
        form = make_ready()

        assert patch(client, f'/forms/{form.pk}', other_auth, {'notes': 'x'}).status_code == 404


class TestTrash:
    def test_delete_trashes_idempotently_and_restore_brings_it_back(self, client, auth, make_ready):
        form = make_ready()

        assert delete(client, f'/forms/{form.pk}', auth).status_code == 204
        assert delete(client, f'/forms/{form.pk}', auth).status_code == 204
        assert W9Form.objects.get(pk=form.pk).deleted_at is not None
        restored = post(client, f'/forms/{form.pk}/restore', auth)
        assert restored.status_code == 200 and restored.json()['deleted_at'] is None
        assert post(client, f'/forms/{form.pk}/restore', auth).status_code == 200

    def test_another_users_is_a_404(self, client, other_auth, make_ready):
        form = make_ready()

        assert delete(client, f'/forms/{form.pk}', other_auth).status_code == 404
        assert post(client, f'/forms/{form.pk}/restore', other_auth).status_code == 404
        assert W9Form.objects.get(pk=form.pk).deleted_at is None


class TestSent:
    def test_marks_with_a_note_and_unmarks(self, client, auth, make_ready):
        form = make_ready()

        marked = post(client, f'/forms/{form.pk}/sent', auth, {'note': 'Sent by post'}).json()
        again = post(client, f'/forms/{form.pk}/sent', auth, {'note': 'later'}).json()
        unmarked = post(client, f'/forms/{form.pk}/unsent', auth).json()

        assert marked['sent_at'] is not None and marked['sent_note'] == 'Sent by post'
        assert again['sent_note'] == 'Sent by post'  # already sent: as it is
        assert unmarked['sent_at'] is None and unmarked['sent_note'] == ''

    def test_a_w9_that_is_not_ready_cannot_be_marked(self, client, auth, make_w9):
        form = make_w9(status=W9Status.NEEDS_REVIEW)

        response = post(client, f'/forms/{form.pk}/sent', auth, {})

        assert response.status_code == 400
        assert response.json()['detail'].startswith('Finish the W-9')

    def test_a_long_note_and_a_taxpayer_id_in_it_are_refused_by_the_apis_name(
        self, client, auth, make_ready
    ):
        form = make_ready()

        long = post(client, f'/forms/{form.pk}/sent', auth, {'note': 'x' * 300})
        tin = post(client, f'/forms/{form.pk}/sent', auth, {'note': 'EIN 12-3456789'})

        assert long.status_code == 400 and long.json()['detail'].startswith('note: Keep the note')
        assert tin.status_code == 400 and tin.json()['detail'].startswith('note: Only the last 4')

    def test_trashed_is_a_400_and_other_users_a_404(self, client, auth, other_auth, make_ready):
        form = make_ready(deleted_at=timezone.now())

        assert post(client, f'/forms/{form.pk}/sent', auth, {}).status_code == 400
        assert post(client, f'/forms/{form.pk}/unsent', auth).status_code == 400
        assert post(client, f'/forms/{form.pk}/sent', other_auth, {}).status_code == 404


class TestReprocess:
    def test_reads_again_and_goes_back_to_received(self, client, auth, make_w9, reader):
        form = make_w9(status=W9Status.NEEDS_REVIEW)

        response = post(client, f'/forms/{form.pk}/reprocess', auth)

        assert response.status_code == 200
        assert response.json()['status'] == 'received'

    def test_expected_cost_guards_the_price_and_charges_nothing(
        self, client, auth, make_w9, reader, funded_user
    ):
        form = make_w9(status=W9Status.NEEDS_REVIEW)
        balance = get_balance(funded_user)
        W9Settings.objects.update_or_create(pk=1, defaults={'price_per_file': 4})

        wrong = post(client, f'/forms/{form.pk}/reprocess', auth, expected_cost=1)
        right = post(client, f'/forms/{form.pk}/reprocess', auth, expected_cost=4)

        assert wrong.status_code == 409
        assert (
            'now 4 credits' in wrong.json()['detail']
            and 'expected_cost=4' in wrong.json()['detail']
        )
        assert wrong.json()['cost'] == 4  # a client keys on this, not on the wording
        assert set(wrong.json()) == {'detail', 'cost'}
        assert W9Form.objects.get(pk=form.pk).status == W9Status.RECEIVED  # the right one went
        assert right.status_code == 200
        assert get_balance(funded_user) == balance  # charged when it is read, not now

    def test_a_negative_expected_cost_is_a_422(self, client, auth, make_w9, reader):
        form = make_w9()

        assert (
            post(client, f'/forms/{form.pk}/reprocess', auth, expected_cost=-1).status_code == 422
        )

    def test_refusals(self, client, auth, make_w9, reader, funded_user):
        trashed = make_w9(deleted_at=timezone.now())
        too_large = make_w9(status=W9Status.FAILED, failure_reason='too_large')
        waiting = make_w9(status=W9Status.WAITING_FOR_CREDITS)

        assert post(client, f'/forms/{trashed.pk}/reprocess', auth).status_code == 400
        assert post(client, f'/forms/{too_large.pk}/reprocess', auth).status_code == 400
        in_progress = post(client, f'/forms/{waiting.pk}/reprocess', auth)
        assert in_progress.status_code == 409
        assert in_progress.json()['detail'] == 'This W-9 is already being read.'

    def test_reading_off_is_a_400(self, client, auth, make_w9):
        form = make_w9()

        response = post(client, f'/forms/{form.pk}/reprocess', auth)

        assert response.status_code == 400
        assert 'switched off' in response.json()['detail']

    def test_frozen_is_402_and_too_few_credits_402(
        self, client, auth, make_w9, reader, funded_user
    ):
        from apps.billing.services import spend_credits

        form = make_w9()
        spend_credits(funded_user, get_balance(funded_user), description='x', source='test')
        assert post(client, f'/forms/{form.pk}/reprocess', auth).status_code == 402
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())
        frozen = post(client, f'/forms/{form.pk}/reprocess', auth)
        assert frozen.status_code == 402 and 'paused' in frozen.json()['detail']

    def test_a_refused_request_spends_none_of_the_budget(
        self, client, auth, make_w9, reader, settings
    ):
        limit_rule(settings, 'W9_REPROCESS_USER', 1)
        trashed = make_w9(deleted_at=timezone.now())
        form = make_w9()

        assert post(client, f'/forms/{trashed.pk}/reprocess', auth).status_code == 400
        assert (
            post(client, f'/forms/{form.pk}/reprocess', auth, expected_cost=99).status_code == 409
        )
        assert post(client, f'/forms/{form.pk}/reprocess', auth).status_code == 200
        second = make_w9()
        limited = post(client, f'/forms/{second.pk}/reprocess', auth)
        assert limited.status_code == 429 and 'Retry-After' in limited

    def test_another_users_is_a_404(self, client, other_auth, make_w9, reader):
        form = make_w9()

        assert post(client, f'/forms/{form.pk}/reprocess', other_auth).status_code == 404


class TestFillIn:
    def test_cancels_the_reading_of_a_w9_waiting_for_credits(self, client, auth, make_w9, reader):
        form = make_w9(status=W9Status.WAITING_FOR_CREDITS, legal_name='')

        response = post(client, f'/forms/{form.pk}/fill-in', auth)

        assert response.status_code == 200
        assert response.json()['status'] == 'needs_review'

    def test_a_w9_that_is_not_waiting_is_a_409(self, client, auth, make_w9):
        form = make_w9(status=W9Status.NEEDS_REVIEW)

        response = post(client, f'/forms/{form.pk}/fill-in', auth)

        assert response.status_code == 409
        assert response.json() == {'detail': 'This W-9 is no longer waiting for credits.'}


class TestFile:
    def test_a_download_and_an_inline_url_without_the_key_field(
        self, client, auth, make_w9, fake_storage
    ):
        form = make_w9(original_filename='north.pdf')

        attachment = get(client, f'/forms/{form.pk}/file', auth).json()
        inline = get(client, f'/forms/{form.pk}/file', auth, disposition='inline').json()

        assert set(attachment) == {'url', 'filename', 'content_type', 'disposition', 'expires_in'}
        assert attachment['filename'] == 'north.pdf' and attachment['disposition'] == 'attachment'
        assert (
            inline['disposition'] == 'inline'
            and 'inline' in fake_storage.get_urls[-1]['disposition']
        )
        assert attachment['expires_in'] > 0

    def test_nothing_to_show_inline_is_a_400(self, client, auth, make_w9):
        form = make_w9(content_type='image/heic', original_filename='w9.heic')

        response = get(client, f'/forms/{form.pk}/file', auth, disposition='inline')

        assert response.status_code == 400
        assert 'no preview' in response.json()['detail']
        assert get(client, f'/forms/{form.pk}/file', auth).status_code == 200

    def test_bad_disposition_frozen_unconfigured_and_foreign(
        self, client, auth, other_auth, make_w9, funded_user, monkeypatch
    ):
        form = make_w9()
        assert get(client, f'/forms/{form.pk}/file', auth, disposition='x').status_code == 400
        assert get(client, f'/forms/{form.pk}/file', other_auth).status_code == 404
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())
        assert get(client, f'/forms/{form.pk}/file', auth).status_code == 402

    def test_storage_not_set_up_is_a_503(self, client, auth, make_w9, unconfigured):
        form = make_w9()

        response = get(client, f'/forms/{form.pk}/file', auth)

        assert response.status_code == 503
        assert response.json() == {'detail': "W-9 uploads aren't set up on this site yet."}

    def test_a_refusal_spends_none_of_the_budget(
        self, client, auth, make_w9, settings, funded_user
    ):
        limit_rule(settings, 'W9_DOWNLOAD_USER', 1)
        form = make_w9()
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())
        assert get(client, f'/forms/{form.pk}/file', auth).status_code == 402
        assert get(client, f'/forms/{form.pk}/file', auth, disposition='bad').status_code == 400
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=None)

        assert get(client, f'/forms/{form.pk}/file', auth).status_code == 200
        limited = get(client, f'/forms/{form.pk}/file', auth)
        assert limited.status_code == 429 and 'Retry-After' in limited


HOSTILE_NAME = 'w9_EIN_12-3456789 and 123-45-6789.pdf'
MASKED_NAME = 'w9_EIN_••6789 and ••6789.pdf'


class TestTaxpayerIdInPassThroughText:
    """A file's name is typed by the owner, an email's sender or a vendor, so a whole taxpayer ID
    in it is masked wherever the API (and the website) show it; the stored name is untouched."""

    def test_the_w9_shows_the_masked_file_name_with_its_extension(
        self, client, auth, make_w9, funded_user
    ):
        form = make_w9(original_filename=HOSTILE_NAME)

        body = get(client, f'/forms/{form.pk}', auth).json()
        listed = get(client, '/forms', auth).json()['results'][0]

        assert body['original_filename'] == MASKED_NAME
        assert listed['original_filename'] == MASKED_NAME
        assert '3456789' not in str(body) + str(listed) and '45-6789' not in str(body)
        assert W9Form.objects.get(pk=form.pk).original_filename == HOSTILE_NAME  # as stored

    def test_the_file_url_names_the_download_by_the_masked_name(
        self, client, auth, make_w9, fake_storage
    ):
        form = make_w9(original_filename=HOSTILE_NAME)

        attachment = get(client, f'/forms/{form.pk}/file', auth).json()
        inline = get(client, f'/forms/{form.pk}/file', auth, disposition='inline').json()

        assert attachment['filename'] == MASKED_NAME and inline['filename'] == MASKED_NAME
        # The name signed into the URL (what a browser saves it as) is the masked one too.
        assert [u['filename'] for u in fake_storage.get_urls] == [MASKED_NAME, MASKED_NAME]

    def test_a_vendor_name_with_a_taxpayer_id_is_masked_too(self, client, auth, make_ready):
        form = make_ready('Store LLC', vendor='Store 123-45-6789')

        body = get(client, f'/forms/{form.pk}', auth).json()

        assert body['vendor']['name'] == 'Store ••6789'


class TestHeicInlineUrl:
    def test_an_inline_url_of_a_heic_names_the_jpeg_made_from_it(
        self, client, auth, make_w9, fake_storage
    ):
        form = make_w9(
            content_type='image/heic',
            original_filename='scan 12-3456789.heic',
            preview_key='w9/users/x/previews/p',
        )

        inline = get(client, f'/forms/{form.pk}/file', auth, disposition='inline').json()
        attachment = get(client, f'/forms/{form.pk}/file', auth).json()

        assert inline['filename'] == 'scan ••6789.jpg' and inline['content_type'] == 'image/jpeg'
        assert fake_storage.get_urls[0]['filename'] == 'scan ••6789.jpg'
        assert fake_storage.get_urls[0]['content_type'] == 'image/jpeg'
        # The original is still the original.
        assert attachment['filename'] == 'scan ••6789.heic'
        assert attachment['content_type'] == 'image/heic'

    def test_a_pdf_inline_keeps_its_own_name_and_type(self, client, auth, make_w9):
        form = make_w9(original_filename='north.pdf')

        inline = get(client, f'/forms/{form.pk}/file', auth, disposition='inline').json()

        assert inline['filename'] == 'north.pdf' and inline['content_type'] == 'application/pdf'


class TestNewVendorsSpendABudget:
    def test_only_a_name_no_vendor_has_costs_a_hit(
        self, client, auth, make_w9, settings, funded_user
    ):
        from apps.receipts.tests.factories import create_vendor

        limit_rule(settings, 'W9_EDIT_USER', 2)
        form = make_w9(legal_name='Acme Inc')
        create_vendor(funded_user, 'Globex')

        # Free: fields, an existing vendor by name, by id, taking it off.
        assert patch(client, f'/forms/{form.pk}', auth, {'notes': 'a'}).status_code == 200
        assert patch(client, f'/forms/{form.pk}', auth, {'vendor': 'globex'}).status_code == 200
        assert patch(client, f'/forms/{form.pk}', auth, {'vendor': None}).status_code == 200
        # Two new names are two hits; the third is over the budget and creates nothing.
        assert patch(client, f'/forms/{form.pk}', auth, {'vendor': 'New One'}).status_code == 200
        assert patch(client, f'/forms/{form.pk}', auth, {'vendor': 'New Two'}).status_code == 200
        limited = patch(client, f'/forms/{form.pk}', auth, {'vendor': 'New Three'})

        assert limited.status_code == 429 and 'Retry-After' in limited
        assert not Vendor.objects.filter(user=funded_user, name='New Three').exists()
        # The free kinds still work over the budget.
        assert patch(client, f'/forms/{form.pk}', auth, {'vendor': 'Globex'}).status_code == 200

    def test_a_refused_request_spends_none_of_it(
        self, client, auth, make_w9, make_ready, settings, other_user, reader
    ):
        from apps.receipts.tests.factories import create_vendor

        limit_rule(settings, 'W9_EDIT_USER', 1)
        form = make_w9(legal_name='Acme Inc')
        trashed = make_w9(legal_name='Old Inc', deleted_at=timezone.now())
        theirs = create_vendor(other_user, 'Theirs')
        reading = make_w9(status=W9Status.RECEIVED, legal_name='')

        refused = [
            patch(
                client, f'/forms/{form.pk}', auth, {'vendor': 'Brand New', 'tin_last4': '123456789'}
            ),
            patch(
                client, f'/forms/{form.pk}', auth, {'vendor': 'Brand New', 'vendor_id': theirs.pk}
            ),
            patch(client, f'/forms/{trashed.pk}', auth, {'vendor': 'Brand New'}),
            patch(client, f'/forms/{reading.pk}', auth, {'vendor': 'Brand New', 'legal_name': 'x'}),
            patch(client, f'/forms/{form.pk}', auth, {'vendor': 'x' * 400}),
        ]

        assert [r.status_code for r in refused] == [400, 400, 400, 409, 400]
        assert not Vendor.objects.filter(name='Brand New').exists()
        assert patch(client, f'/forms/{form.pk}', auth, {'vendor': 'Brand New'}).status_code == 200
