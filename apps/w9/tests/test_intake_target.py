"""W-9 Tracker as a place a document can be moved to (`services.intake_target`, issue #360, phase 5f):
the hooks the registry calls and what `receive` stores."""

import hashlib

import pytest
from botocore.exceptions import ClientError
from django.db import transaction

from apps.billing.services import get_balance
from apps.core import document_targets
from apps.core.document_targets import DocumentTargetRefused
from apps.receipts.tests.factories import create_vendor

from ..models import FormSource, W9Account, W9Form, W9Settings, W9Status
from ..services import intake_target
from ..services.accounts import get_account, take_intake_slot
from ..services.storage import file_key
from . import samples

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def receive(user, data=None, *, filename='w9.pdf', content_type='application/pdf', **kwargs):
    data = samples.pdf_bytes() if data is None else data
    return intake_target.receive(
        user,
        data=data,
        filename=filename,
        content_type=content_type,
        source_label='Receipts',
        **kwargs,
    )


def only_form(user) -> W9Form:
    return W9Form.objects.get(user=user)


class TestRegistration:
    def test_it_says_in_its_own_words_when_to_move_a_document_here(self):
        assert intake_target.TARGET.hint == "If it's a W-9, move it to W-9 Tracker."

    def test_w9_tracker_is_a_registered_target(self):
        target = document_targets.get('w9')

        assert target is intake_target.TARGET
        assert target.name == 'W-9 Tracker'

    def test_it_is_offered_for_a_pdf(self, funded_user):
        assert [
            t.label for t in document_targets.targets_for(funded_user, 'application/pdf', 10)
        ] == ['w9']

    def test_it_is_not_offered_to_a_user_who_switched_it_off(self, funded_user):
        funded_user.hidden_apps = ['w9']

        assert document_targets.targets_for(funded_user, 'application/pdf', 10) == []


class TestAccepts:
    @pytest.mark.parametrize(
        'content_type', ['application/pdf', 'image/jpeg', 'image/png', 'image/webp', 'image/heic']
    )
    def test_the_types_it_takes(self, content_type):
        assert intake_target.accepts(content_type, 100)

    @pytest.mark.parametrize('content_type', ['text/html', 'text/plain', 'application/zip', ''])
    def test_other_types_are_not_taken(self, content_type):
        assert not intake_target.accepts(content_type, 100)

    def test_follows_the_admins_allowed_types(self):
        W9Settings.objects.update_or_create(pk=1, defaults={'allowed_types': 'application/pdf'})

        assert intake_target.accepts('application/pdf', 100)
        assert not intake_target.accepts('image/png', 100)

    def test_the_size_must_be_within_the_limit(self):
        limit = W9Settings.load().max_file_bytes

        assert intake_target.accepts('application/pdf', limit)
        assert not intake_target.accepts('application/pdf', limit + 1)
        assert not intake_target.accepts('application/pdf', 0)

    def test_a_content_type_with_parameters_is_read_without_them(self):
        assert intake_target.accepts('application/pdf; charset=binary', 100)


class TestAvailable:
    def test_when_storage_is_set_up_and_the_account_is_not_frozen(self, funded_user):
        assert intake_target.available(funded_user)

    def test_not_when_storage_is_not_set_up(self, funded_user, unconfigured):
        assert not intake_target.available(funded_user)

    def test_not_when_the_account_is_frozen(self, funded_user):
        from django.utils import timezone

        get_account(funded_user)
        W9Account.objects.filter(user=funded_user).update(frozen_at=timezone.now())

        assert not intake_target.available(funded_user)

    def test_asking_makes_no_account(self, funded_user):
        intake_target.available(funded_user)

        assert not W9Account.objects.filter(user=funded_user).exists()


class TestQuote:
    def test_is_free_while_reading_is_off(self):
        assert intake_target.quote(None) == 0

    def test_is_the_reading_price_when_reading_is_on(self, reader):
        W9Settings.objects.update_or_create(pk=1, defaults={'price_per_file': 4})

        assert intake_target.quote(None) == 4

    def test_is_free_when_the_admin_turned_reading_off(self, reader):
        W9Settings.objects.update_or_create(
            pk=1, defaults={'price_per_file': 4, 'ai_reading_enabled': False}
        )

        assert intake_target.quote(None) == 0


class TestReceive:
    def test_stores_the_file_as_a_w9_of_the_user(self, funded_user, fake_storage):
        data = samples.pdf_bytes()

        url = receive(funded_user, data)

        form = only_form(funded_user)
        assert url == f'/w9/{form.pk}/'
        assert form.source == FormSource.RECEIPTS
        assert form.uploaded is True
        assert form.original_filename == 'w9.pdf'
        assert form.content_type == 'application/pdf'
        assert form.size_bytes == len(data)
        assert form.sha256 == hashlib.sha256(data).hexdigest()
        assert form.file_key == file_key(funded_user.pk, form.pk)
        assert fake_storage.objects[form.file_key] == data
        assert fake_storage.content_types[form.file_key] == 'application/pdf'

    def test_without_reading_the_user_fills_it_in(self, funded_user):
        receive(funded_user)

        assert only_form(funded_user).status == W9Status.NEEDS_REVIEW

    def test_the_bytes_are_counted_as_stored(self, funded_user):
        data = samples.pdf_bytes()

        receive(funded_user, data)

        assert W9Account.objects.get(user=funded_user).stored_bytes == len(data)

    def test_it_takes_a_slot_of_the_shared_daily_cap(self, funded_user):
        receive(funded_user)

        assert W9Account.objects.get(user=funded_user).intake_count == 1

    def test_the_cap_is_the_uploads_cap_with_no_sub_cap(self, funded_user):
        W9Settings.objects.update_or_create(pk=1, defaults={'max_files_per_user_per_day': 2})
        W9Settings.objects.filter(pk=1).update(
            max_email_files_per_day=1, max_request_files_per_day=1
        )

        receive(funded_user)
        receive(funded_user)

        assert W9Form.objects.filter(user=funded_user).count() == 2
        account = W9Account.objects.get(user=funded_user)
        assert (account.email_intake_count, account.request_intake_count) == (0, 0)

    def test_the_vendor_is_preset_when_it_is_the_users(self, funded_user):
        vendor = create_vendor(funded_user, 'Northwind', vetted=False)

        receive(funded_user, vendor_id=vendor.pk)

        form = only_form(funded_user)
        assert form.vendor_id == vendor.pk
        vendor.refresh_from_db()
        assert vendor.vetted is False  # nothing is confirmed until the user saves the form

    def test_another_users_vendor_is_ignored(self, funded_user, other_user):
        vendor = create_vendor(other_user, 'Northwind')

        receive(funded_user, vendor_id=vendor.pk)

        assert only_form(funded_user).vendor_id is None

    def test_an_unknown_vendor_is_ignored(self, funded_user):
        import uuid

        receive(funded_user, vendor_id=uuid.uuid4())

        assert only_form(funded_user).vendor_id is None

    def test_reading_is_queued_and_charged_like_an_uploads(
        self, funded_user, reader, django_capture_on_commit_callbacks
    ):
        W9Settings.objects.update_or_create(pk=1, defaults={'price_per_file': 3})

        with django_capture_on_commit_callbacks(execute=True):
            receive(
                funded_user,
                samples.jpeg_bytes(),
                filename='w9.jpg',
                content_type='image/jpeg',
            )

        form = only_form(funded_user)
        assert form.legal_name  # the fake reader answered
        assert form.credits_charged == 3
        assert get_balance(funded_user) == 97
        assert len(reader.calls) == 1

    def test_the_form_waits_to_be_read_until_the_transaction_commits(
        self, funded_user, reader, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            receive(funded_user)

        assert only_form(funded_user).status == W9Status.RECEIVED
        assert len(callbacks) == 1
        assert reader.calls == []

    def test_a_file_name_is_cleaned(self, funded_user):
        receive(funded_user, filename='/tmp/evil/../w9.pdf\x00')

        assert only_form(funded_user).original_filename == 'w9.pdf'


class TestRefusals:
    def refused(self, user, message_part, **kwargs):
        with pytest.raises(DocumentTargetRefused) as raised:
            receive(user, **kwargs)
        assert message_part in raised.value.message
        return raised.value

    def nothing_stored(self, user, fake_storage):
        assert not W9Form.objects.filter(user=user).exists()
        assert fake_storage.objects == {}
        assert not W9Account.objects.filter(user=user, stored_bytes__gt=0).exists()
        account = W9Account.objects.filter(user=user).first()
        assert account is None or account.intake_count == 0

    def test_storage_not_set_up(self, funded_user, unconfigured):
        self.refused(funded_user, "aren't set up")

    def test_a_frozen_account(self, funded_user, fake_storage):
        from django.utils import timezone

        get_account(funded_user)
        W9Account.objects.filter(user=funded_user).update(frozen_at=timezone.now())

        self.refused(funded_user, 'paused until you add credits')
        self.nothing_stored(funded_user, fake_storage)

    def test_the_daily_cap_is_used_up(self, funded_user, fake_storage):
        W9Settings.objects.update_or_create(pk=1, defaults={'max_files_per_user_per_day': 1})
        take_intake_slot(funded_user, 1)

        self.refused(funded_user, 'up to 1 W-9s per day')
        assert fake_storage.objects == {}
        assert not W9Form.objects.filter(user=funded_user).exists()

    def test_the_cap_taken_by_a_race_deletes_the_object(
        self, funded_user, fake_storage, monkeypatch
    ):
        """The unlocked check passed, then another upload took the last slot."""
        real = intake_target.take_intake_slot
        W9Settings.objects.update_or_create(pk=1, defaults={'max_files_per_user_per_day': 1})

        def late(user, limit, **kwargs):
            real(user, limit)  # someone else's
            return real(user, limit, **kwargs)

        monkeypatch.setattr(intake_target, 'take_intake_slot', late)

        self.refused(funded_user, 'up to 1 W-9s per day')

        assert fake_storage.objects == {}
        assert not W9Form.objects.filter(user=funded_user).exists()

    def test_an_empty_file(self, funded_user, fake_storage):
        self.refused(funded_user, 'empty', data=b'')
        self.nothing_stored(funded_user, fake_storage)

    def test_a_file_over_the_limit(self, funded_user, fake_storage):
        W9Settings.objects.update_or_create(pk=1, defaults={'max_file_bytes': 20})

        self.refused(funded_user, 'too large', data=samples.pdf_bytes(b'x' * 50))
        self.nothing_stored(funded_user, fake_storage)

    def test_a_type_it_does_not_take(self, funded_user, fake_storage):
        self.refused(funded_user, 'not supported', content_type='text/html', filename='mail.html')
        self.nothing_stored(funded_user, fake_storage)

    def test_contents_that_are_not_a_supported_type(self, funded_user, fake_storage):
        self.refused(funded_user, 'not a supported type', data=b'just text, no magic')
        self.nothing_stored(funded_user, fake_storage)

    def test_contents_that_do_not_match_the_claimed_type(self, funded_user, fake_storage):
        self.refused(funded_user, 'do not match', data=samples.jpeg_bytes())
        self.nothing_stored(funded_user, fake_storage)


class TestFailureAfterTheObjectWasWritten:
    def test_the_object_is_deleted_when_creating_the_row_fails(
        self, funded_user, fake_storage, monkeypatch
    ):
        def boom(*args, **kwargs):
            raise RuntimeError('database trouble')

        monkeypatch.setattr(intake_target, 'add_stored_bytes', boom)

        with pytest.raises(RuntimeError):
            receive(funded_user)

        assert fake_storage.objects == {}
        assert len(fake_storage.deleted) == 1
        assert not W9Form.objects.filter(user=funded_user).exists()
        account = W9Account.objects.get(user=funded_user)
        assert account.intake_count == 0  # the slot went back with the transaction

    def test_a_storage_error_while_deleting_does_not_hide_the_first_failure(
        self, funded_user, fake_storage, monkeypatch
    ):
        monkeypatch.setattr(
            intake_target,
            'add_stored_bytes',
            lambda *a, **k: (_ for _ in ()).throw(ValueError('first')),
        )
        original = fake_storage.delete_object

        def failing(key):
            raise ClientError({'Error': {'Code': 'InternalError', 'Message': 'x'}}, 'DeleteObject')

        monkeypatch.setattr(fake_storage, 'delete_object', failing)

        with pytest.raises(ValueError, match='first'):
            receive(funded_user)
        monkeypatch.setattr(fake_storage, 'delete_object', original)


class TestReceiveRefusesToRunInsideATransaction:
    """`receive` writes its object and then owns the one transaction that records it: inside a
    caller's transaction a rollback after it returned would leave the object behind with no row
    (review of #377), so it refuses, before writing anything."""

    def test_inside_a_transaction_it_raises_and_writes_nothing(self, funded_user, fake_storage):
        with pytest.raises(RuntimeError, match='must not be called inside a database'):
            with transaction.atomic():
                receive(funded_user)

        assert fake_storage.objects == {}
        assert not W9Form.objects.filter(user=funded_user).exists()
        assert not W9Account.objects.filter(user=funded_user).exists()

    def test_inside_a_nested_savepoint_too(self, funded_user, fake_storage):
        with transaction.atomic():
            with transaction.atomic():
                with pytest.raises(RuntimeError):
                    receive(funded_user)

        assert fake_storage.objects == {}

    def test_outside_one_it_commits_row_and_object_together(self, funded_user, fake_storage):
        receive(funded_user)

        form = only_form(funded_user)
        assert form.file_key in fake_storage.objects
