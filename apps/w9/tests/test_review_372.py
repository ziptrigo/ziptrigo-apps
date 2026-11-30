"""Fixes from the review of PR #372 (asking a vendor for a W-9): the merge/upload lock order, the
unconfirmed owner, what a link can use of the owner's daily cap, the replaced upload's object,
ended requests and deleting a vendor, the neutral answer of a dead link's completion, the vendor
read from the locked row, the retention rule and the report form with its admin."""

from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from apps.core.admin_site import custom_admin_site
from apps.core.models import Notification
from apps.core.scheduler import registry
from apps.vendors.models import Vendor
from apps.vendors.services import delete_vendor, merge_vendors
from apps.w9 import jobs
from apps.w9.admin import W9RequestAdmin
from apps.w9.limits import MAX_STARTS_PER_REQUEST, RESEND_COOLDOWN
from apps.w9.models import (
    W9Account,
    W9Form,
    W9ReportStatus,
    W9Request,
    W9RequestReport,
    W9Settings,
)
from apps.w9.services import get_account, request_reports, uploads
from apps.w9.services import vendor_requests as vr
from apps.w9.services.accounts import take_intake_slot
from apps.w9.services.errors import DailyLimitExceededError
from apps.w9.services.vendors import count_by_vendor, exists_for_vendor

from . import samples
from .fakes import b64_sha256
from .test_actions import make_vendor
from .test_request_public import (
    assert_private,
    complete,
    page_url,
    post_json,
    start,
)

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


def ask(user, name='Northwind Studio', **kwargs) -> W9Request:
    return vr.create_request(user, vendor_name=name, **kwargs)


@pytest.fixture
def anon():
    return Client()


@pytest.fixture
def req(funded_user):
    return ask(funded_user, message='Please send your W-9.')


def age(form_id, hours=25) -> None:
    W9Form.objects.filter(pk=form_id).update(created_at=timezone.now() - timedelta(hours=hours))


# -- 1. The merge and the upload take the same lock order ---------------------------------------


class TestMergeLockOrder:
    def test_a_merge_moves_the_requests_before_the_w9_rows(self, funded_user, make_w9, monkeypatch):
        keep = make_vendor(funded_user, 'Northwind Studio')
        other = make_vendor(funded_user, 'Northwind Design')
        found = vr.create_request(funded_user, vendor_name='x', vendor_id=other.pk)
        make_w9(vendor=other, uploaded=False)  # the request's in-flight upload, say
        make_w9(vendor=other)
        written: list[str] = []
        real = QuerySet.update

        def recording(self, *args, **kwargs):
            written.append(self.model.__name__)
            return real(self, *args, **kwargs)

        monkeypatch.setattr(QuerySet, 'update', recording)

        merge_vendors(keep, [other])

        # Request, then W-9 rows: the order an upload takes (it locks the request, then writes the
        # W-9). SQLite has no row locks, so the order is what is asserted.
        assert 'W9Request' in written and 'W9Form' in written
        assert written.index('W9Request') < written.index('W9Form')
        found.refresh_from_db()
        assert found.vendor_id == keep.pk
        assert W9Form.objects.filter(vendor=keep).count() == 2

    def test_the_upload_takes_the_request_row_before_it_writes_the_w9(
        self, anon, req, fake_storage, monkeypatch
    ):
        """The other half of the order: `complete_request_upload` locks the request first."""
        calls: list[tuple[str, str]] = []
        real_lock = QuerySet.select_for_update
        real_update = QuerySet.update

        def lock(self, *args, **kwargs):
            calls.append(('lock', self.model.__name__))
            return real_lock(self, *args, **kwargs)

        def update(self, *args, **kwargs):
            calls.append(('update', self.model.__name__))
            return real_update(self, *args, **kwargs)

        started = start(anon, req).json()['upload_id']
        fake_storage.seed(W9Form.objects.get(pk=started).file_key, samples.pdf_bytes())
        monkeypatch.setattr(QuerySet, 'select_for_update', lock)
        monkeypatch.setattr(QuerySet, 'update', update)

        assert complete(anon, req, started).status_code == 200

        assert calls.index(('lock', 'W9Request')) < calls.index(('update', 'W9Form'))


# -- 2. An unconfirmed owner -------------------------------------------------------------------


class TestUnconfirmedOwner:
    def test_the_requests_page_offers_the_confirmation_link_by_a_flag_not_by_text(
        self, web, funded_user
    ):
        found = ask(funded_user, email='a@x.org')
        W9Request.objects.filter(pk=found.pk).update(
            last_sent_at=timezone.now() - RESEND_COOLDOWN - timedelta(seconds=5)
        )
        funded_user.email_confirmed = False
        funded_user.save()

        response = web.get(reverse('w9:request', args=[found.pk]))
        content = response.content.decode()

        assert response.context['needs_confirmation'] is True
        assert 'Confirm your email address to request W-9s.' in content
        assert reverse('accounts:resend-confirmation') in content

    def test_another_reason_does_not_offer_it(self, web, funded_user):
        found = ask(funded_user, email='a@x.org')  # the cooldown is the reason

        response = web.get(reverse('w9:request', args=[found.pk]))

        assert response.context['needs_confirmation'] is False
        assert reverse('accounts:resend-confirmation') not in response.content.decode()


# -- 3a. A link allows a few starts --------------------------------------------------------------


class TestStartsPerLink:
    def test_the_sixth_start_says_the_link_has_been_used_too_many_times(
        self, anon, req, funded_user
    ):
        for _ in range(MAX_STARTS_PER_REQUEST):
            assert start(anon, req).status_code == 201

        response = start(anon, req)

        assert response.status_code == 422
        assert response.json() == {
            'error': 'This link has been used too many times. Ask Test User for a new one.'
        }
        req.refresh_from_db()
        assert req.upload_starts == MAX_STARTS_PER_REQUEST
        assert get_account(funded_user).intake_count == MAX_STARTS_PER_REQUEST
        assert (
            W9Form.objects.count() == MAX_STARTS_PER_REQUEST
        )  # the replaced ones wait for cleanup

    def test_the_refusal_spends_none_of_the_ip_budget(self, anon, req, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {
            **settings.RATELIMIT_RULES,
            'W9_REQUEST_UPLOAD_IP': (MAX_STARTS_PER_REQUEST, 3600),
        }

        statuses = [start(anon, req).status_code for _ in range(MAX_STARTS_PER_REQUEST)]
        refused = start(anon, req)

        assert statuses == [201] * MAX_STARTS_PER_REQUEST
        assert refused.status_code == 422  # not a 429: the check came first

    def test_a_link_with_no_owner_name_says_someone(self, anon, funded_user):
        funded_user.name = ''
        funded_user.save()
        found = ask(funded_user)
        W9Request.objects.filter(pk=found.pk).update(upload_starts=MAX_STARTS_PER_REQUEST)

        error = start(anon, found).json()['error']

        assert error == 'This link has been used too many times. Ask Someone for a new one.'

    def test_the_count_is_decided_again_under_the_lock(self, req, funded_user):
        stale = W9Request.objects.select_related('user', 'vendor').get(pk=req.pk)
        W9Request.objects.filter(pk=req.pk).update(upload_starts=MAX_STARTS_PER_REQUEST)

        with pytest.raises(ValidationError, match='used too many times'):
            vr.start_request_upload(
                stale,
                'w9.pdf',
                len(samples.pdf_bytes()),
                'application/pdf',
                b64_sha256(samples.pdf_bytes()),
            )

        assert get_account(funded_user).intake_count == 0 and not W9Form.objects.exists()

    def test_a_start_that_fails_after_the_count_leaves_no_trace(
        self, req, funded_user, monkeypatch
    ):
        data = samples.pdf_bytes()

        def over(*args, **kwargs):
            raise DailyLimitExceededError('full')

        monkeypatch.setattr(vr, 'take_intake_slot', over)
        stale = W9Request.objects.select_related('user', 'vendor').get(pk=req.pk)

        with pytest.raises(ValidationError, match="can't be accepted"):
            vr.start_request_upload(stale, 'w9.pdf', len(data), 'application/pdf', b64_sha256(data))

        req.refresh_from_db()
        assert req.upload_starts == 0 and req.form_id is None


# -- 3b. Request links share a sub-cap of the owner's daily slots ---------------------------------


class TestRequestSubCap:
    def test_the_sub_cap_is_counted_and_refuses_without_saying_why(self, anon, funded_user):
        config = W9Settings.load()
        config.max_request_files_per_day = 2
        config.save()
        requests = [
            ask(funded_user, name) for name in ('Alpha Studio', 'Bravo Works', 'Cedar Group')
        ]

        statuses = [start(anon, found).status_code for found in requests]
        refused = start(anon, requests[2])

        assert statuses == [201, 201, 422]
        assert refused.json() == {'error': vr.CANT_ACCEPT_NOW_MESSAGE}
        account = get_account(funded_user)
        assert (account.intake_count, account.request_intake_count) == (2, 2)
        assert account.email_intake_count == 0
        requests[2].refresh_from_db()
        assert requests[2].upload_starts == 0

    def test_web_uploads_are_never_limited_by_it(self, anon, funded_user):
        config = W9Settings.load()
        config.max_request_files_per_day = 1
        config.save()
        found = ask(funded_user)
        assert start(anon, found).status_code == 201

        for n in range(3):
            ticket = uploads.start_upload(
                funded_user,
                f'mine{n}.pdf',
                len(samples.pdf_bytes()),
                'application/pdf',
                b64_sha256(samples.pdf_bytes()),
            )
            assert ticket.form.source != 'request'

        assert get_account(funded_user).intake_count == 4

    def test_the_owners_own_slots_stay_when_links_are_used_up(self, anon, funded_user):
        config = W9Settings.load()
        config.max_request_files_per_day = 1
        config.max_files_per_user_per_day = 5
        config.save()
        assert start(anon, ask(funded_user, 'First Vendor')).status_code == 201
        assert start(anon, ask(funded_user, 'Second Vendor')).status_code == 422

        uploads.start_upload(
            funded_user, 'a.pdf', 10, 'application/pdf', b64_sha256(samples.pdf_bytes())
        )

        assert get_account(funded_user).intake_count == 2

    def test_the_window_resets_it(self, anon, funded_user):
        config = W9Settings.load()
        config.max_request_files_per_day = 1
        config.save()
        found = ask(funded_user)
        assert start(anon, found).status_code == 201
        W9Account.objects.filter(pk=funded_user.pk).update(
            intake_window_started_at=timezone.now() - timedelta(hours=25)
        )
        other = ask(funded_user, 'Other Vendor')

        assert start(anon, other).status_code == 201
        assert get_account(funded_user).request_intake_count == 1

    def test_take_intake_slot_counts_each_kind_apart(self, funded_user):
        take_intake_slot(funded_user, 10, request_limit=2)
        take_intake_slot(funded_user, 10, email_limit=2)
        take_intake_slot(funded_user, 10)
        account = get_account(funded_user)
        assert (
            account.intake_count,
            account.email_intake_count,
            account.request_intake_count,
        ) == (3, 1, 1)

        take_intake_slot(funded_user, 10, request_limit=2)
        with pytest.raises(DailyLimitExceededError, match='request links'):
            take_intake_slot(funded_user, 10, request_limit=2)
        take_intake_slot(funded_user, 10, email_limit=2)  # email has its own room
        assert get_account(funded_user).request_intake_count == 2

    def test_the_default_and_the_database_default(self):
        from django.db import connection

        assert W9Settings.load().max_request_files_per_day == 20
        with connection.cursor() as cursor:
            cursor.execute('SELECT max_request_files_per_day FROM w9_w9settings')
            assert cursor.fetchone()[0] == 20

    def test_the_settings_page_says_so(self, web):
        content = web.get(reverse('w9:settings')).content.decode()

        assert 'vendors answering a request link at most 20' in content


# -- 4. A replaced upload is detached, not deleted ---------------------------------------------


class TestReplacedUpload:
    def test_the_replaced_upload_keeps_its_row_and_its_object(self, anon, req, fake_storage):
        first = start(anon, req).json()['upload_id']
        key = W9Form.objects.get(pk=first).file_key
        fake_storage.seed(key, samples.pdf_bytes())

        second = start(anon, req).json()['upload_id']

        req.refresh_from_db()
        assert req.form_id.hex == second.replace('-', '')
        assert W9Form.objects.get(pk=first).uploaded is False
        assert key in fake_storage.objects

    def test_a_late_complete_of_the_replaced_upload_is_refused_and_changes_nothing(
        self, anon, req, fake_storage, funded_user
    ):
        first = start(anon, req).json()['upload_id']
        key = W9Form.objects.get(pk=first).file_key
        fake_storage.seed(key, samples.pdf_bytes())
        start(anon, req)

        late = complete(anon, req, first)

        assert late.status_code == 422 and late.json() == {'error': vr.REPLACED_MESSAGE}
        assert W9Form.objects.get(pk=first).uploaded is False
        assert get_account(funded_user).stored_bytes == 0
        req.refresh_from_db()
        assert req.fulfilled_at is None

    def test_the_hourly_cleanup_removes_it_and_an_object_that_landed_late(
        self, anon, req, fake_storage
    ):
        first = start(anon, req).json()['upload_id']
        key = W9Form.objects.get(pk=first).file_key
        second = start(anon, req).json()['upload_id']
        # The first ticket's PUT lands after the request moved on: no row-less object results.
        fake_storage.seed(key, samples.pdf_bytes())
        age(first)

        jobs.cleanup_uploads()

        assert not W9Form.objects.filter(pk=first).exists()
        assert key not in fake_storage.objects
        assert W9Form.objects.filter(pk=second).exists()  # the current upload is not 25 h old

    def test_the_current_upload_still_completes_after_a_replacement(self, anon, req, fake_storage):
        start(anon, req)
        second = start(anon, req).json()['upload_id']
        fake_storage.seed(W9Form.objects.get(pk=second).file_key, samples.pdf_bytes())

        assert complete(anon, req, second).status_code == 200
        req.refresh_from_db()
        assert req.fulfilled_at is not None

    def test_replaced_between_the_check_and_the_lock_is_refused_and_left_alone(
        self, anon, req, fake_storage, monkeypatch
    ):
        first = start(anon, req).json()['upload_id']
        key = W9Form.objects.get(pk=first).file_key
        fake_storage.seed(key, samples.pdf_bytes())
        real = vr.uploads.verify_upload

        def verify_then_get_replaced(form):
            verified = real(form)
            start(anon, req)  # another tab starts over
            return verified

        monkeypatch.setattr(vr.uploads, 'verify_upload', verify_then_get_replaced)

        late = complete(anon, req, first)

        assert late.status_code == 422 and late.json() == {'error': vr.REPLACED_MESSAGE}
        assert W9Form.objects.get(pk=first).uploaded is False
        assert key in fake_storage.objects

    def test_another_requests_current_upload_is_untouched_by_a_stray_id(
        self, anon, req, funded_user, fake_storage
    ):
        other = ask(funded_user, 'Other Vendor')
        theirs = start(anon, other).json()['upload_id']
        fake_storage.seed(W9Form.objects.get(pk=theirs).file_key, samples.pdf_bytes())

        assert complete(anon, req, theirs).status_code == 422

        assert W9Form.objects.get(pk=theirs).uploaded is False
        assert W9Form.objects.get(pk=theirs).file_key in fake_storage.objects

    def test_the_form_is_filed_under_the_vendor_of_the_locked_row(self, req, funded_user):
        """A merge that moves the request between the view's read and the lock must not leave the
        new W-9 under the vendor that was merged away."""
        keep = make_vendor(funded_user, 'Kept Vendor')
        stale = W9Request.objects.select_related('user', 'vendor').get(pk=req.pk)
        W9Request.objects.filter(pk=req.pk).update(vendor=keep)
        data = samples.pdf_bytes()

        ticket = vr.start_request_upload(
            stale, 'w9.pdf', len(data), 'application/pdf', b64_sha256(data)
        )

        assert ticket.form.vendor_id == keep.pk
        assert W9Form.objects.get(pk=ticket.form.pk).vendor_id == keep.pk


# -- 5. Only an open request is a use of its vendor ----------------------------------------------


class TestEndedRequestsAndTheVendor:
    def test_an_open_request_blocks_deleting_the_vendor(self, funded_user):
        found = ask(funded_user)
        vendor = found.vendor
        assert vendor is not None

        assert count_by_vendor(funded_user.pk, [vendor.pk]) == {vendor.pk: 1}
        assert exists_for_vendor(funded_user.pk, vendor.pk) is True
        with pytest.raises(ValidationError, match='W-9 record'):
            delete_vendor(vendor)
        assert Vendor.objects.filter(pk=vendor.pk).exists()

    @pytest.mark.parametrize('how', ['revoked', 'expired'])
    def test_an_ended_request_does_not(self, funded_user, how):
        found = ask(funded_user, message='hello')
        vendor = found.vendor
        assert vendor is not None
        if how == 'revoked':
            vr.revoke_request(found)
        else:
            W9Request.objects.filter(pk=found.pk).update(expires_at=timezone.now())

        assert count_by_vendor(funded_user.pk, [vendor.pk]) == {}
        assert exists_for_vendor(funded_user.pk, vendor.pk) is False
        delete_vendor(vendor)

        found.refresh_from_db()
        assert found.vendor_id is None and found.vendor_name == 'Northwind Studio'
        assert found.state == how
        # The owner's page still reads: the wording comes from the request itself.
        assert not Vendor.objects.filter(pk=vendor.pk).exists()

    def test_the_owners_pages_work_for_a_request_whose_vendor_is_gone(self, web, funded_user):
        found = ask(funded_user)
        vendor = found.vendor
        assert vendor is not None
        vr.revoke_request(found)
        delete_vendor(vendor)

        listing = web.get(reverse('w9:requests'))
        detail = web.get(reverse('w9:request', args=[found.pk]))

        assert listing.status_code == detail.status_code == 200
        assert 'Northwind Studio' in detail.content.decode()

    def test_a_fulfilled_request_is_kept_alive_by_its_w9_not_by_itself(self, funded_user, make_w9):
        found = ask(funded_user)
        vendor = found.vendor
        assert vendor is not None
        form = make_w9(vendor=vendor)
        W9Request.objects.filter(pk=found.pk).update(form=form, fulfilled_at=timezone.now())

        assert count_by_vendor(funded_user.pk, [vendor.pk]) == {vendor.pk: 1}  # the W-9 only
        with pytest.raises(ValidationError):
            delete_vendor(vendor)

    def test_an_ended_request_still_follows_a_merge(self, funded_user):
        keep = make_vendor(funded_user, 'Kept Vendor')
        other = make_vendor(funded_user, 'Other Vendor')
        found = vr.create_request(funded_user, vendor_name='x', vendor_id=other.pk)
        vr.revoke_request(found)

        merge_vendors(keep, [other])

        found.refresh_from_db()
        assert found.vendor_id == keep.pk and found.vendor_name == 'Other Vendor'

    def test_two_open_requests_after_a_merge_are_allowed_and_the_newest_is_offered(
        self, funded_user
    ):
        keep = make_vendor(funded_user, 'Kept Vendor')
        other = make_vendor(funded_user, 'Other Vendor')
        first = vr.create_request(funded_user, vendor_name='x', vendor_id=keep.pk)
        second = vr.create_request(funded_user, vendor_name='x', vendor_id=other.pk)

        merge_vendors(keep, [other])

        assert W9Request.objects.filter(vendor=keep).count() == 2
        assert vr.open_request_for_vendor(funded_user, keep) == second
        assert first != second


# -- Suggestions ------------------------------------------------------------------------------


class TestDeadLinkCompletion:
    @pytest.mark.parametrize('body', [{}, {'upload_id': None}, {'upload_id': 'whatever'}])
    @pytest.mark.parametrize('how', ['revoked', 'expired'])
    def test_with_no_upload_in_flight_it_is_the_neutral_not_available_json(
        self, anon, req, how, body
    ):
        if how == 'revoked':
            vr.revoke_request(req)
        else:
            W9Request.objects.filter(pk=req.pk).update(expires_at=timezone.now())

        dead = post_json(anon, f'{page_url(req)}/upload/complete', body)
        unknown = post_json(anon, '/w9r/made-up-code/upload/complete', body)

        assert dead.status_code == unknown.status_code == 404
        assert dead.content == unknown.content
        assert dead.json() == {'error': 'This link is not available.'}
        assert_private(dead)

    def test_naming_the_upload_in_flight_still_refuses_and_deletes_it(
        self, anon, req, fake_storage
    ):
        upload_id = start(anon, req).json()['upload_id']
        fake_storage.seed(W9Form.objects.get(pk=upload_id).file_key, samples.pdf_bytes())
        vr.revoke_request(req)

        response = complete(anon, req, upload_id)

        assert response.status_code == 422
        assert response.json() == {'error': vr.NOT_ACCEPTING_MESSAGE}
        assert not W9Form.objects.exists()

    def test_a_dead_link_with_an_unfinished_upload_but_none_named_is_neutral_too(self, anon, req):
        start(anon, req)
        vr.revoke_request(req)

        dead = post_json(anon, f'{page_url(req)}/upload/complete', {})

        assert dead.status_code == 404
        assert dead.json() == {'error': 'This link is not available.'}


class TestRetention:
    def test_a_request_answered_long_ago_goes_as_soon_as_its_w9_does(self, funded_user, make_w9):
        old = timezone.now() - timedelta(days=91)
        recent = timezone.now() - timedelta(days=5)
        gone = ask(funded_user, 'Answered long ago')
        kept_new = ask(funded_user, 'Answered lately')
        form = make_w9()
        W9Request.objects.filter(pk=gone.pk).update(fulfilled_at=old, form=form)
        W9Request.objects.filter(pk=kept_new.pk).update(fulfilled_at=recent, form=None)

        assert vr.purge_ended() == 0  # its W-9 is still there

        W9Form.objects.filter(pk=form.pk).delete()
        assert vr.purge_ended() == 1
        assert set(W9Request.objects.values_list('pk', flat=True)) == {kept_new.pk}

    def test_the_words_agree_with_the_rule(self):
        privacy = (
            Path(settings.PROJECT_ROOT) / 'apps/core/templates/core/legal/privacy.md'
        ).read_text()
        assert 'if it was answered more than 90 days ago' in privacy

        description = next(
            spec.description for spec in registry.get_jobs() if spec.name == 'w9.purge_requests'
        )
        assert 'answered more than 90 days ago whose W-9 has since been deleted' in description


# -- 6. Reporting a request --------------------------------------------------------------------


def report(client, req, **fields):
    fields.setdefault('reason', 'phishing')
    return client.post(f'{page_url(req)}/report', fields)


class TestReportForm:
    def test_the_page_has_a_collapsed_report_form(self, anon, req):
        content = anon.get(page_url(req)).content.decode()

        assert 'data-request-report' in content and 'Report this request' in content
        assert f'/w9r/{req.code}/report' in content
        assert 'style="display: none"' in content  # collapsed

    def test_a_fulfilled_page_has_none(self, anon, req):
        W9Request.objects.filter(pk=req.pk).update(fulfilled_at=timezone.now())

        assert 'Report this request' not in anon.get(page_url(req)).content.decode()

    def test_a_plain_post_creates_a_report_and_shows_the_page_with_thanks(
        self, anon, req, funded_user
    ):
        response = report(anon, req, details='Looks fake', reporter_email='me@example.org')

        content = response.content.decode()
        assert response.status_code == 200 and assert_private(response) is None
        assert 'Thank you, your report has been submitted.' in content
        found = W9RequestReport.objects.get()
        assert found.request_id == req.pk and found.reason == 'phishing'
        assert found.details == 'Looks fake' and found.reporter_email == 'me@example.org'
        assert found.reporter_ip and found.status == W9ReportStatus.PENDING
        # The owner is told nothing.
        assert not Notification.objects.filter(user=funded_user).exists()

    def test_htmx_gets_the_box_back(self, anon, req):
        response = anon.post(f'{page_url(req)}/report', {'reason': 'spam'}, **HTMX)

        content = response.content.decode()
        assert response.status_code == 200
        assert 'id="report-box"' in content and '<html' not in content
        assert 'Thank you' in content

    def test_a_bad_form_is_a_422_with_the_errors_and_creates_nothing(self, anon, req):
        plain = report(anon, req, reason='')
        htmx = anon.post(f'{page_url(req)}/report', {'reason': 'nope'}, **HTMX)
        long = report(anon, req, details='x' * 2001)

        assert plain.status_code == htmx.status_code == long.status_code == 422
        assert 'id="report-box"' in htmx.content.decode() and '<html' not in htmx.content.decode()
        assert not W9RequestReport.objects.exists()

    def test_a_repeat_from_the_same_address_is_a_form_error_not_a_second_row(self, anon, req):
        assert report(anon, req).status_code == 200

        again = report(anon, req)

        assert again.status_code == 422
        assert 'You already reported this request recently.' in again.content.decode()
        assert W9RequestReport.objects.count() == 1

    def test_ipv6_privacy_addresses_in_one_block_count_as_one_reporter(self, req):
        request_reports.create_report(
            req, reason='spam', reporter_ip='2001:db8:1:2:aaaa:bbbb:cccc:dddd'
        )

        with pytest.raises(ValidationError, match='already reported'):
            request_reports.create_report(
                req, reason='spam', reporter_ip='2001:db8:1:2:1111:2222:3333:4444'
            )
        request_reports.create_report(
            req, reason='spam', reporter_ip='2001:db8:9:9:1111:2222:3333:4444'
        )
        assert W9RequestReport.objects.count() == 2

    def test_the_repeat_window_ends(self, req):
        request_reports.create_report(req, reason='spam', reporter_ip='203.0.113.5')
        W9RequestReport.objects.update(created_at=timezone.now() - timedelta(minutes=11))

        request_reports.create_report(req, reason='spam', reporter_ip='203.0.113.5')

        assert W9RequestReport.objects.count() == 2

    def test_no_csrf_no_report(self, req):
        strict = Client(enforce_csrf_checks=True)

        assert strict.post(f'{page_url(req)}/report', {'reason': 'spam'}).status_code == 403

    def test_a_get_is_refused(self, anon, req):
        assert anon.get(f'{page_url(req)}/report').status_code == 405

    @pytest.mark.parametrize('how', ['revoked', 'expired', 'unconfirmed'])
    def test_a_dead_link_is_the_neutral_page_and_htmx_refreshes(self, anon, req, funded_user, how):
        if how == 'revoked':
            vr.revoke_request(req)
        elif how == 'expired':
            W9Request.objects.filter(pk=req.pk).update(expires_at=timezone.now())
        else:
            funded_user.email_confirmed = False
            funded_user.save()
        dead_page = anon.get(page_url(req))

        plain = report(anon, req)
        htmx = anon.post(f'{page_url(req)}/report', {'reason': 'spam'}, **HTMX)
        unknown = anon.post('/w9r/made-up-code/report', {'reason': 'spam'})

        assert plain.status_code == 404 and plain.content == dead_page.content
        assert plain.content == unknown.content
        assert htmx.status_code == 204 and htmx['HX-Refresh'] == 'true'
        assert not W9RequestReport.objects.exists()

    def test_it_became_unavailable_between_the_lookup_and_the_lock(self, anon, req, monkeypatch):
        real = request_reports.is_available

        def revoked_meanwhile(found, now=None):
            vr.revoke_request(req)
            found.revoked_at = timezone.now()
            return real(found, now)

        monkeypatch.setattr(request_reports, 'is_available', revoked_meanwhile)

        response = report(anon, req)

        assert response.status_code == 404 and not W9RequestReport.objects.exists()

    def test_the_ip_is_forgotten_after_90_days_by_the_daily_job(self, req):
        request_reports.create_report(req, reason='spam', reporter_ip='203.0.113.5')
        request_reports.create_report(req, reason='spam', reporter_ip='203.0.113.6')
        old = W9RequestReport.objects.order_by('created_at').first()
        W9RequestReport.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=91)
        )

        jobs.purge_share_ips()

        old.refresh_from_db()
        assert old.reporter_ip is None and old.reason == 'spam'
        assert W9RequestReport.objects.filter(reporter_ip__isnull=False).count() == 1


class TestReportsAndDeletion:
    def test_deleting_the_owner_takes_the_requests_and_their_reports_with_them(
        self, req, funded_user
    ):
        request_reports.create_report(req, reason='spam', reporter_ip='203.0.113.5')

        funded_user.delete()

        assert not W9Request.objects.exists() and not W9RequestReport.objects.exists()

    def test_a_reviewer_who_is_deleted_leaves_the_report(self, req):
        from apps.receipts.tests.factories import make_user

        staff = make_user(is_staff=True)
        found = request_reports.create_report(req, reason='spam')
        request_reports.dismiss_report(found, by=staff)

        staff.delete()

        found.refresh_from_db()
        assert found.status == W9ReportStatus.DISMISSED and found.reviewed_by is None


class TestReportRateLimits:
    @pytest.fixture(autouse=True)
    def _limits(self, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True

    def test_the_ip_rule_counts_every_submission_and_comes_first(self, anon, req, settings):
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_REPORT_IP': (2, 3600)}

        first = report(anon, req, reason='')  # refused by the form: still counted
        second = report(anon, req, reason='')
        third = report(anon, req)
        unknown = anon.post('/w9r/made-up-code/report', {'reason': 'spam'})

        assert [first.status_code, second.status_code] == [422, 422]
        assert third.status_code == 429 and unknown.status_code == 429
        assert not W9RequestReport.objects.exists()

    def test_the_per_request_rule_is_peeked_and_hit_only_on_creation(self, anon, req, settings):
        settings.RATELIMIT_RULES = {
            **settings.RATELIMIT_RULES,
            'W9_REQUEST_REPORT_IP': (50, 3600),
            'W9_REQUEST_REPORT_CODE': (1, 3600),
        }

        for _ in range(3):  # attempts that never become a report spend none of it
            assert report(anon, req, reason='').status_code == 422
        created = report(anon, req)
        blocked = report(anon, req)

        assert created.status_code == 200 and blocked.status_code == 429
        assert W9RequestReport.objects.count() == 1

    def test_a_made_up_code_creates_no_per_request_key(self, anon, settings):
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_REQUEST_REPORT_CODE': (1, 3600)}

        for _ in range(3):
            assert anon.post('/w9r/made-up-code/report', {'reason': 'spam'}).status_code == 404


class TestReportAdmin:
    @pytest.fixture
    def staff(self, client, db):
        from apps.receipts.tests.factories import make_user

        def _log_in(*codenames, superuser=False):
            user = make_user(is_staff=True, is_superuser=superuser)
            for codename in codenames:
                user.user_permissions.add(  # ty: ignore[missing-attribute]
                    Permission.objects.get(codename=codename)
                )
            client.force_login(user)
            return user

        return _log_in

    def make_reports(self, req, n=2):
        return [
            request_reports.create_report(req, reason='phishing', reporter_ip=f'203.0.113.{i}')
            for i in range(n)
        ]

    def run(self, client, action, reports):
        return client.post(
            reverse('admin:w9_w9requestreport_changelist'),
            {
                'action': action,
                '_selected_action': [str(report.pk) for report in reports],
            },
            follow=True,
        )

    def test_the_list_never_shows_a_full_code_and_the_request_admin_counts_pending(
        self, client, staff, req
    ):
        self.make_reports(req, 2)
        staff(superuser=True)

        listing = client.get(reverse('admin:w9_w9requestreport_changelist')).content.decode()
        requests_page = client.get(reverse('admin:w9_w9request_changelist')).content.decode()

        assert req.code not in listing and f'{req.code[:6]}...' in listing
        assert 'Northwind Studio' in listing and 'phishing' in listing
        assert 'Pending reports' in requests_page and req.code not in requests_page

    @pytest.mark.parametrize('query', ['request__code__startswith=Ab', 'request__code=x'])
    def test_no_lookup_reaches_a_code(self, client, staff, req, query):
        self.make_reports(req, 1)
        staff(superuser=True)

        response = client.get(reverse('admin:w9_w9requestreport_changelist') + '?' + query)

        assert response.status_code == 400

    def test_read_only(self, client, staff, req):
        (found,) = self.make_reports(req, 1)
        staff(superuser=True)

        assert client.get(reverse('admin:w9_w9requestreport_add')).status_code == 403
        change = client.get(reverse('admin:w9_w9requestreport_change', args=[found.pk]))
        assert change.status_code == 200 and req.code not in change.content.decode()
        assert (
            client.post(reverse('admin:w9_w9requestreport_delete', args=[found.pk])).status_code
            == 403
        )

    def test_dismiss(self, client, staff, req):
        reports = self.make_reports(req, 2)
        user = staff('revoke_request', 'view_w9requestreport')

        response = self.run(client, 'dismiss_action', reports)

        assert 'Dismissed 2 report(s).' in response.content.decode()
        for found in W9RequestReport.objects.all():
            assert found.status == W9ReportStatus.DISMISSED and found.reviewed_by == user
            assert found.reviewed_at is not None
        req.refresh_from_db()
        assert req.revoked_at is None
        assert LogEntry.objects.filter(user=user, change_message__contains='Dismissed').count() == 2

    def test_dismissing_twice_says_so(self, client, staff, req):
        reports = self.make_reports(req, 1)
        staff('revoke_request', 'view_w9requestreport')
        self.run(client, 'dismiss_action', reports)

        again = self.run(client, 'dismiss_action', reports)

        assert 'Dismissed 0 report(s). 1 had already been reviewed.' in again.content.decode()

    def test_revoke_the_reported_request_once_however_many_reports(
        self, client, staff, req, funded_user
    ):
        reports = self.make_reports(req, 3)
        user = staff('revoke_request', 'view_w9requestreport')

        response = self.run(client, 'revoke_action', reports)

        assert 'Revoked 1 request(s).' in response.content.decode()
        req.refresh_from_db()
        assert req.revoked_at is not None and req.state == 'revoked'
        assert {r.status for r in W9RequestReport.objects.all()} == {W9ReportStatus.ACTIONED}
        assert LogEntry.objects.filter(user=user, change_message__contains='Revoked').count() == 1
        # No notice or email to the owner, and the vendor's link now answers the neutral page.
        assert not Notification.objects.filter(user=funded_user).exists()
        assert Client().get(page_url(req)).status_code == 404

    def test_an_already_revoked_request_is_skipped_and_said_so(self, client, staff, req):
        reports = self.make_reports(req, 1)
        vr.revoke_request(req)
        staff('revoke_request', 'view_w9requestreport')

        response = self.run(client, 'revoke_action', reports)

        assert 'Revoked 0 request(s). 1 had already been revoked.' in response.content.decode()
        assert W9RequestReport.objects.get().status == W9ReportStatus.ACTIONED

    @pytest.mark.parametrize('action', ['dismiss_action', 'revoke_action'])
    def test_both_actions_need_the_permission(self, client, staff, req, action):
        reports = self.make_reports(req, 1)
        staff('view_w9requestreport')  # may look, may not act

        response = self.run(client, action, reports)

        req.refresh_from_db()
        assert req.revoked_at is None
        assert W9RequestReport.objects.get().status == W9ReportStatus.PENDING
        assert response.status_code in (200, 403)

    def test_the_request_admin_counts_only_pending_reports(self, client, staff, req):
        reports = self.make_reports(req, 2)
        request_reports.dismiss_report(reports[0], by=staff(superuser=True))

        admin = W9RequestAdmin(W9Request, custom_admin_site)
        row = admin.get_queryset(RequestFactory().get('/')).get(pk=req.pk)
        assert admin.pending_reports(row) == 1
