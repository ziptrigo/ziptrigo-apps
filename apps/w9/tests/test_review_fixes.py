"""Fixes from the review of PR #367: stale vendor reads, the vendor-first lock order, the sent
date in the user's zone, taxpayer IDs in free text, refusals that spend no upload budget, the
cheap Missing W-9 count, notes carried through a merge, and mark-as-sent needing a ready W-9."""

import importlib
import json
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import QuerySet
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.core.datetime_format import DisplayFormats, override
from apps.vendors.models import Vendor
from apps.vendors.services import delete_vendor, merge_vendors

from ..models import MAX_DECISION_NOTE_LENGTH, Decision, W9Account, W9Decision, W9Form, W9Status
from ..services import UnknownVendorError, actions, current_tax_year, decisions, set_decision
from ..services.actions import contains_full_tin, update_w9
from ..services.listing import missing_count, missing_vendors
from ..services.vendors import join_notes
from ..templatetags.w9_ui import w9_status_pill
from . import samples
from .fakes import b64_sha256
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


@pytest.fixture
def locks(monkeypatch) -> list[tuple[str, bool]]:
    """Every `select_for_update` as `(model name, no_key)`, in the order asked (SQLite has no row
    locks, so a deadlock can't be shown; the order is what is checked)."""
    recorded: list[tuple[str, bool]] = []
    real = QuerySet.select_for_update

    def recording(self, *args, **kwargs):
        recorded.append((self.model.__name__, bool(kwargs.get('no_key'))))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(QuerySet, 'select_for_update', recording)
    return recorded


def deleting_before_the_lock(monkeypatch, module):
    """Make the vendor vanish after the caller looked it up and before it locks it."""
    real = module.lock_vendor

    def lock(vendor_id):
        Vendor.objects.filter(pk=vendor_id).delete()
        return real(vendor_id)

    monkeypatch.setattr(module, 'lock_vendor', lock)


class TestVendorGoneBeforeTheLock:
    def test_saving_under_a_vendor_deleted_meanwhile_is_a_keyed_refusal(
        self, funded_user, make_w9, monkeypatch
    ):
        make_vendor(funded_user, 'Staples', vetted=True)
        form = make_w9()
        deleting_before_the_lock(monkeypatch, actions)

        with pytest.raises(ValidationError) as caught:
            update_w9(form, {'vendor': 'Staples', 'legal_name': 'Staples Inc'})

        assert list(caught.value.message_dict) == ['vendor_id']
        assert 'no longer exists' in caught.value.message_dict['vendor_id'][0]
        form.refresh_from_db()
        assert form.vendor_id is None and form.legal_name == ''

    def test_saving_under_a_vendor_merged_away_meanwhile(self, funded_user, make_w9, monkeypatch):
        gone = make_vendor(funded_user, 'Staples', vetted=True)
        kept = make_vendor(funded_user, 'Staples Supplies', vetted=True)
        form = make_w9()
        real = actions.lock_vendor

        def merge_then_lock(vendor_id):
            merge_vendors(kept, [gone])
            return real(vendor_id)

        monkeypatch.setattr(actions, 'lock_vendor', merge_then_lock)

        with pytest.raises(ValidationError) as caught:
            update_w9(form, {'vendor': 'Staples', 'vendor_id': str(gone.pk)})

        assert 'vendor_id' in caught.value.message_dict
        assert W9Form.objects.get(pk=form.pk).vendor_id is None

    def test_the_page_shows_it_as_a_422_under_the_vendor_field(
        self, web, funded_user, make_w9, monkeypatch
    ):
        make_vendor(funded_user, 'Staples', vetted=True)
        form = make_w9()
        deleting_before_the_lock(monkeypatch, actions)

        response = web.post(
            reverse('w9:detail', args=[form.pk]),
            {'vendor': 'Staples', 'legal_name': 'Staples Inc'},
            **HTMX,
        )

        assert response.status_code == 422
        assert 'Vendor: That vendor no longer exists' in response.content.decode()

    def test_a_decision_on_a_vendor_deleted_meanwhile(self, funded_user, monkeypatch):
        vendor = make_vendor(funded_user, 'ACME', vetted=True)
        deleting_before_the_lock(monkeypatch, decisions)

        with pytest.raises(UnknownVendorError):
            set_decision(funded_user, vendor, current_tax_year(funded_user), Decision.NEEDED)

        assert not W9Decision.objects.exists()

    def test_the_decision_view_answers_404_for_it(self, web, funded_user, monkeypatch):
        vendor = make_vendor(funded_user, 'ACME', vetted=True)
        deleting_before_the_lock(monkeypatch, decisions)

        response = web.post(
            reverse('w9:decision'),
            {
                'vendor': vendor.pk,
                'tax_year': current_tax_year(funded_user),
                'decision': 'needed',
            },
            **HTMX,
        )

        assert response.status_code == 404
        assert not W9Decision.objects.exists()


class TestLockOrder:
    def test_a_save_without_a_vendor_key_locks_the_forms_vendor_first(
        self, funded_user, make_w9, locks
    ):
        vendor = make_vendor(funded_user, 'ACME', vetted=True)
        form = make_w9(vendor=vendor)

        saved = update_w9(form, {'legal_name': 'ACME Corp', 'business_name': 'Acme Studio'})

        assert locks.index(('Vendor', True)) < locks.index(('W9Form', False))
        assert saved.vendor_id == vendor.pk
        assert vendor.aliases.filter(key='acme studio').exists()  # the alias is still written

    def test_a_typed_vendor_is_locked_before_the_form(self, funded_user, make_w9, locks):
        make_vendor(funded_user, 'ACME', vetted=True)

        update_w9(make_w9(), {'vendor': 'ACME', 'legal_name': 'ACME'})

        assert locks.index(('Vendor', True)) < locks.index(('W9Form', False))

    def test_a_save_with_no_vendor_at_all_takes_no_vendor_lock(self, make_w9, locks):
        update_w9(make_w9(), {'legal_name': 'ACME'})

        assert ('Vendor', True) not in locks
        assert ('W9Form', False) in locks

    def test_a_form_merged_to_another_vendor_before_its_lock_is_refused(
        self, funded_user, make_w9, monkeypatch
    ):
        first = make_vendor(funded_user, 'ACME', vetted=True)
        second = make_vendor(funded_user, 'Other', vetted=True)
        form = make_w9(vendor=first)
        real = actions.lock_vendor

        def lock_then_move(vendor_id):
            locked = real(vendor_id)
            W9Form.objects.filter(pk=form.pk).update(vendor=second)  # a merge landing in between
            return locked

        monkeypatch.setattr(actions, 'lock_vendor', lock_then_move)

        with pytest.raises(ValidationError, match='changed in another tab'):
            update_w9(form, {'legal_name': 'X'})

        assert W9Form.objects.get(pk=form.pk).legal_name == ''


class TestSentPillInTheUsersZone:
    SENT = datetime(2026, 11, 20, 3, 30, tzinfo=UTC)  # 9:30 PM on the 19th in Chicago

    def test_the_tag_converts_the_datetime(self, make_w9):
        form = make_w9(status=W9Status.READY, sent_at=self.SENT)

        with override(DisplayFormats('mdy', '12h')):
            with timezone.override(ZoneInfo('America/Chicago')):
                assert 'Sent 11/19/2026' in w9_status_pill(form)
            with timezone.override(ZoneInfo('UTC')):
                assert 'Sent 11/20/2026' in w9_status_pill(form)

    def test_the_dashboard_and_the_page_agree(self, web, funded_user, make_w9):
        funded_user.timezone = 'America/Chicago'
        funded_user.save()
        form = make_w9(status=W9Status.READY, sent_at=self.SENT, legal_name='Zone Co')

        dashboard = web.get(reverse('w9:dashboard'), {'status': 'sent'}).content.decode()
        page = web.get(reverse('w9:detail', args=[form.pk])).content.decode()

        assert 'Sent 11/19/2026' in dashboard
        assert 'Sent to accounting 11/19/2026' in page


class TestSensitiveAndCache:
    def test_the_taxpayer_number_is_hidden_from_error_reports(self, web, make_w9):
        from django.views.debug import SafeExceptionReporterFilter

        form = make_w9()

        response = web.post(
            reverse('w9:detail', args=[form.pk]), {'legal_name': 'X', 'tin_last4': '123-45-6789'}
        )

        request = response.wsgi_request
        shown = SafeExceptionReporterFilter().get_post_parameters(request)
        assert shown['tin_last4'] != '123-45-6789'
        assert shown['legal_name'] == 'X'

    def test_the_page_is_not_cached(self, web, make_w9):
        form = make_w9()

        response = web.get(reverse('w9:detail', args=[form.pk]))

        assert response.status_code == 200
        assert response['Cache-Control'] == 'private, no-store'


class TestTaxpayerIdInFreeText:
    @pytest.mark.parametrize(
        'text',
        [
            '123456789',
            'my ein is 123456789 ok',
            '123-45-6789',
            '123 45 6789',
            '123 - 45 - 6789',
            '12-3456789',
            '12 3456789',
            'EIN: 12-3456789.',
            'ssn 123 45 6789',
        ],
    )
    @pytest.mark.parametrize('field', ['notes', 'address'])
    def test_a_whole_number_is_refused_and_never_echoed(self, field, text):
        with pytest.raises(ValidationError) as caught:
            actions.clean_fields({field: text})

        assert caught.value.message_dict == {
            field: ['Only the last 4 digits are kept. Remove the full number.']
        }
        assert '6789' not in str(caught.value) and '3456789' not in str(caught.value)

    @pytest.mark.parametrize(
        'text',
        [
            '97204',
            'Portland, OR 97204-1234',
            '12345-6789',
            '410 Harbor St, Suite 200',
            'Call (555) 123-4567',
            '555-123-4567',
            '+1 555 123 4567',
            '+1 (555) 123-4567 ext. 89',
            '5551234567',  # ten digits: a phone number, not nine
            '1234567890123',
            'PO Box 1234',
            'invoice 2026-11-29',
            'last 4: 4417',
            'xx-xxx4417',
            '123 45',
        ],
    )
    @pytest.mark.parametrize('field', ['notes', 'address'])
    def test_ordinary_content_passes(self, field, text):
        assert actions.clean_fields({field: text})[field] == text

    def test_the_predicate(self):
        assert contains_full_tin('a 123456789 b')
        assert not contains_full_tin('12345-6789')

    def test_a_save_with_a_number_in_the_notes_writes_nothing(self, make_w9):
        form = make_w9()

        with pytest.raises(ValidationError) as caught:
            update_w9(form, {'legal_name': 'ACME', 'notes': 'ein 12-3456789'})

        assert 'notes' in caught.value.message_dict
        form.refresh_from_db()
        assert form.legal_name == '' and form.notes == ''

    def test_the_page_puts_it_under_the_field(self, web, make_w9):
        form = make_w9()

        response = web.post(
            reverse('w9:detail', args=[form.pk]), {'address': 'EIN 12-3456789'}, **HTMX
        )

        content = response.content.decode()
        assert response.status_code == 422
        assert 'Address: Only the last 4 digits are kept. Remove the full number.' in content
        assert '3456789' not in content


class TestUploadRefusalsSpendNoBudget:
    @pytest.fixture(autouse=True)
    def one_hit(self, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_UPLOAD_USER': (1, 3600)}

    def start(self, web, **overrides):
        data = samples.pdf_bytes()
        body = {
            'name': 'w9.pdf',
            'size': len(data),
            'content_type': 'application/pdf',
            'checksum_sha256': b64_sha256(data),
            **overrides,
        }
        return web.post(
            reverse('w9:upload-start'), json.dumps(body), content_type='application/json'
        )

    def test_validation_refusals(self, web, other_user):
        theirs = make_vendor(other_user, 'Theirs')

        refused = [
            self.start(web, size=0),
            self.start(web, size=15 * 1024**2 + 1),
            self.start(web, content_type='text/html', name='x.html'),
            self.start(web, checksum_sha256='junk'),
            self.start(web, vendor_id=theirs.pk),
            self.start(web, name=' '),
        ]

        assert {response.status_code for response in refused} == {422}
        assert self.start(web).status_code == 201  # the one hit of the budget is still there
        assert self.start(web).status_code == 429

    def test_a_frozen_account(self, web, funded_user):
        W9Account.objects.update_or_create(pk=funded_user.pk)
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        assert self.start(web).status_code == 402
        assert self.start(web).status_code == 402  # never 429
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=None)
        assert self.start(web).status_code == 201

    def test_storage_not_set_up(self, web, unconfigured, fake_storage, monkeypatch):
        from ..services import storage

        assert self.start(web).status_code == 503
        assert self.start(web).status_code == 503  # never 429
        monkeypatch.setattr(storage, '_storage', fake_storage)
        assert self.start(web).status_code == 201


class TestMissingCount:
    @pytest.fixture
    def year(self, funded_user):
        return current_tax_year(funded_user)

    def test_it_matches_the_rows(self, funded_user, make_receipt, make_w9, year):
        covered = make_vendor(funded_user, 'Covered', vetted=True)
        make_receipt(covered, day=date(year, 2, 1))
        make_w9(vendor=covered)
        for name, vetted in (('Alpha', True), ('Beta', True), ('Gamma', False)):
            make_receipt(make_vendor(funded_user, name, vetted=vetted), day=date(year, 2, 1))

        for vetted_only in (True, False):
            assert missing_count(funded_user, year, vetted_only=vetted_only) == len(
                missing_vendors(funded_user, year, vetted_only=vetted_only)
            )
        assert missing_count(funded_user, year) == 2
        assert missing_count(funded_user, year, vetted_only=False) == 3
        assert missing_count(funded_user, year - 1) == 0

    def test_it_counts_in_the_database_without_loading_vendors(
        self, funded_user, make_receipt, year
    ):
        for n in range(10):
            make_receipt(make_vendor(funded_user, f'V{n}', vetted=True), day=date(year, 2, 1))

        with CaptureQueriesContext(connection) as queries:
            assert missing_count(funded_user, year) == 10

        assert len(queries) == 2
        assert 'COUNT(' in queries[1]['sql'].upper()

    def test_the_rows_are_built_only_for_the_missing_tab(
        self, web, funded_user, make_receipt, year, monkeypatch
    ):
        dashboard = importlib.import_module('apps.w9.views.dashboard')

        make_receipt(make_vendor(funded_user, 'ACME', vetted=True), day=date(year, 2, 1))
        calls = {'rows': 0, 'count': 0}
        rows, count = dashboard.missing_vendors, dashboard.missing_count

        def counting_rows(*args, **kwargs):
            calls['rows'] += 1
            return rows(*args, **kwargs)

        def counting_count(*args, **kwargs):
            calls['count'] += 1
            return count(*args, **kwargs)

        monkeypatch.setattr(dashboard, 'missing_vendors', counting_rows)
        monkeypatch.setattr(dashboard, 'missing_count', counting_count)

        other = web.get(reverse('w9:dashboard'))
        assert calls == {'rows': 0, 'count': 1}
        assert other.context['tabs'][2]['count'] == 1

        missing = web.get(reverse('w9:dashboard'), {'status': 'missing'})
        assert calls == {'rows': 1, 'count': 1}
        assert missing.context['tabs'][2]['count'] == 1
        assert 'ACME' in missing.content.decode()


class TestNotesCarriedThroughAMerge:
    def test_join_notes(self):
        assert join_notes('a', 'b') == 'a\n\nb'
        assert join_notes('a', '') == 'a'
        assert join_notes('', 'b') == 'b'
        assert join_notes('call Sam about it', 'call Sam') == 'call Sam about it'
        assert join_notes('a', 'a') == 'a'
        assert len(join_notes('x' * 400, 'y' * 400)) == MAX_DECISION_NOTE_LENGTH
        assert join_notes('x' * 400, 'y' * 400).startswith('x' * 400)

    def test_the_undecided_kept_rows_note_goes_to_the_decided_one_taken(self, funded_user):
        keep, other = make_vendor(funded_user, 'ACME'), make_vendor(funded_user, 'Acme Supplies')
        W9Decision.objects.create(
            user=funded_user, vendor=keep, tax_year=2025, decision='undecided', note='ask Sam'
        )
        W9Decision.objects.create(
            user=funded_user, vendor=other, tax_year=2025, decision='not_needed', note='under $600'
        )

        merge_vendors(keep, [other])

        row = W9Decision.objects.get()
        assert (row.vendor_id, row.decision) == (keep.pk, 'not_needed')
        assert row.note == 'under $600\n\nask Sam'

    def test_the_kept_decision_wins_and_takes_the_others_note(self, funded_user):
        keep, other = make_vendor(funded_user, 'ACME'), make_vendor(funded_user, 'Acme Supplies')
        W9Decision.objects.create(
            user=funded_user, vendor=keep, tax_year=2025, decision='needed', note='contractor'
        )
        W9Decision.objects.create(
            user=funded_user, vendor=other, tax_year=2025, decision='not_needed', note='no, under'
        )

        merge_vendors(keep, [other])

        row = W9Decision.objects.get()
        assert (row.decision, row.note) == ('needed', 'contractor\n\nno, under')

    def test_a_note_alone_is_not_lost_when_the_other_row_has_none(self, funded_user):
        keep, other = make_vendor(funded_user, 'ACME'), make_vendor(funded_user, 'Acme Supplies')
        W9Decision.objects.create(
            user=funded_user, vendor=keep, tax_year=2025, decision='undecided', note='ask Sam'
        )
        W9Decision.objects.create(
            user=funded_user, vendor=other, tax_year=2025, decision='needed', note=''
        )

        merge_vendors(keep, [other])

        row = W9Decision.objects.get()
        assert (row.decision, row.note) == ('needed', 'ask Sam')

    def test_several_merged_vendors_fold_all_their_notes_in(self, funded_user):
        keep = make_vendor(funded_user, 'ACME')
        a, b = make_vendor(funded_user, 'A'), make_vendor(funded_user, 'B')
        for vendor, note in ((keep, 'k'), (a, 'one'), (b, 'two')):
            W9Decision.objects.create(
                user=funded_user, vendor=vendor, tax_year=2025, decision='needed', note=note
            )

        merge_vendors(keep, [a, b])

        row = W9Decision.objects.get()
        assert set(row.note.split('\n\n')) == {'k', 'one', 'two'}


class TestDeleteWording:
    def test_a_vendor_with_only_a_decision_is_not_said_to_have_w9s(self, funded_user):
        vendor = make_vendor(funded_user, 'ACME')
        W9Decision.objects.create(user=funded_user, vendor=vendor, tax_year=2025, decision='needed')

        with pytest.raises(ValidationError) as caught:
            delete_vendor(vendor)

        assert 'still has W-9 records' in caught.value.messages[0]


class TestMarkAsSentNeedsAReadyW9:
    def test_the_button_is_there_only_for_a_ready_w9(self, web, make_w9):
        ready = make_w9(status=W9Status.READY)
        review = make_w9()

        ready_page = web.get(reverse('w9:detail', args=[ready.pk])).content.decode()
        review_page = web.get(reverse('w9:detail', args=[review.pk])).content.decode()

        assert reverse('w9:mark-sent', args=[ready.pk]) in ready_page
        assert 'data-w9-not-ready' not in ready_page
        assert reverse('w9:mark-sent', args=[review.pk]) not in review_page
        assert 'Finish the W-9 (vendor and legal name) before marking it as sent.' in review_page

    def test_a_hand_made_post_is_a_422_for_htmx_and_a_flash_otherwise(self, web, make_w9):
        form = make_w9()
        post = reverse('w9:mark-sent', args=[form.pk])

        htmx = web.post(post, **HTMX)
        plain = web.post(post, follow=True)

        assert htmx.status_code == 422
        assert htmx['HX-Retarget'] == '#w9-sent-msg'
        assert 'Finish the W-9' in htmx.content.decode()
        assert 'Finish the W-9' in plain.content.decode()
        assert W9Form.objects.get(pk=form.pk).sent_at is None

    def test_the_bulk_action_skips_it(self, web, make_w9):
        ready = make_w9(status=W9Status.READY)
        review = make_w9()

        web.post(reverse('w9:bulk-sent'), {'ids': [str(ready.pk), str(review.pk)]}, **HTMX)

        assert W9Form.objects.get(pk=ready.pk).sent_at is not None
        assert W9Form.objects.get(pk=review.pk).sent_at is None
