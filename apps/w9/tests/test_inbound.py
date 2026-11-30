"""Receive W-9s by email (issue #360, phase 5a): `services.inbound`, from a raw message in the (fake)
bucket to W-9s. Fixtures are built with the SES-shaped email builder Receipts' tests use
(`apps.receipts.tests.emails`), as To-do's tests do."""

import uuid
from datetime import timedelta

import pytest
from botocore.exceptions import ClientError
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.billing.services import get_balance
from apps.receipts.tests.emails import (
    Attachment,
    Ses,
    build_email,
    jpeg,
    logo,
    pdf,
    png,
)

from ..models import (
    FormSource,
    W9Account,
    W9Form,
    W9InboundEmail,
    W9InboundEmailStatus,
    W9InboundMessage,
    W9InboundMessageStatus,
    W9InboxCode,
    W9Settings,
    W9Status,
)
from ..services import get_account, inbound, processing, uploads
from ..services.accounts import take_intake_slot
from ..services.errors import DailyLimitExceededError
from ..services.inbox import inbox_address_for, regenerate_inbox_code
from ..services.storage import (
    FAILED_PREFIX,
    INBOUND_PREFIX,
    failed_key_for,
    file_key,
    user_prefix,
)
from . import samples

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def inbox(funded_user) -> str:
    """The funded user's real `w9+<code>@...` address."""
    return inbox_address_for(funded_user)


@pytest.fixture
def deliver(fake_storage, django_capture_on_commit_callbacks):
    """Put a raw email in the inbound prefix and run its ingest, queued work included."""

    def _deliver(raw: bytes, *, recipients=None) -> W9InboundMessage:
        key = f'{INBOUND_PREFIX}{uuid.uuid4()}'
        fake_storage.seed(key, raw)
        message = W9InboundMessage.objects.create(s3_key=key)
        with django_capture_on_commit_callbacks(execute=True):
            inbound.ingest(message.pk, recipients=recipients)
        message.refresh_from_db()
        return message

    return _deliver


def mail(inbox: str, *, subject: str = 'My W-9', text: str | None = 'Attached.', **fields):
    fields.setdefault('attachments', [pdf('w9.pdf')])
    return build_email(subject=subject, text=text, ses=Ses(recipient=inbox), **fields)


def one_email(message: W9InboundMessage) -> W9InboundEmail:
    [email] = list(message.emails.all())
    return email


def forms_of(message: W9InboundMessage) -> list[W9Form]:
    return list(one_email(message).forms.order_by('created_at', 'pk'))


def the_form(message: W9InboundMessage) -> W9Form:
    [form] = forms_of(message)
    return form


def assert_parked(fake_storage, message: W9InboundMessage) -> None:
    assert message.status == W9InboundMessageStatus.FAILED
    assert message.failed_key == failed_key_for(message.s3_key)
    assert message.failed_key.startswith(FAILED_PREFIX)
    assert message.failed_key in fake_storage.objects
    assert message.s3_key not in fake_storage.objects
    assert not fake_storage.list_keys(INBOUND_PREFIX)


def user_objects(fake_storage, user) -> list[str]:
    return [k for k in fake_storage.objects if k.startswith(user_prefix(user.pk))]


class TestAcceptedForm:
    def test_an_attachment_becomes_a_w9(self, deliver, inbox, funded_user, fake_storage):
        attachment = pdf('Northwind W-9.pdf')

        message = deliver(mail(inbox, attachments=[attachment]))

        email = one_email(message)
        form = the_form(message)
        assert email.status == W9InboundEmailStatus.ACCEPTED and email.note == ''
        assert (email.from_address, email.subject) == ('orders@staples.com', 'My W-9')
        assert form.user == funded_user
        assert form.source == FormSource.EMAIL and form.inbound_email == email
        assert form.uploaded and form.deleted_at is None and form.vendor is None
        assert form.original_filename == 'Northwind W-9.pdf'
        assert form.content_type == 'application/pdf'
        assert form.size_bytes == len(attachment.data)
        import hashlib

        assert form.sha256 == hashlib.sha256(attachment.data).hexdigest()
        assert form.file_key == file_key(funded_user.pk, form.pk)
        assert fake_storage.objects[form.file_key] == attachment.data

    def test_with_reading_off_it_waits_for_the_user(self, deliver, inbox):
        form = the_form(deliver(mail(inbox)))

        assert form.status == W9Status.NEEDS_REVIEW

    def test_the_inbound_object_is_deleted_and_nothing_else_is_kept(
        self, deliver, inbox, fake_storage, funded_user
    ):
        message = deliver(mail(inbox, text='Please find my W-9 attached. SSN 123-45-6789'))

        assert message.status == W9InboundMessageStatus.DONE
        assert not fake_storage.list_keys(INBOUND_PREFIX)
        # No `.eml` and no body: only the file.
        [key] = user_objects(fake_storage, funded_user)
        assert key == the_form(message).file_key
        assert b'123-45-6789' not in b''.join(fake_storage.objects.values())

    def test_stored_bytes_are_exactly_the_files(self, deliver, inbox, funded_user):
        a, b = pdf('a.pdf'), jpeg('b.jpg')

        deliver(mail(inbox, attachments=[a, b]))

        assert get_account(funded_user).stored_bytes == len(a.data) + len(b.data)

    def test_several_attachments_several_w9s(self, deliver, inbox):
        message = deliver(mail(inbox, attachments=[pdf('a.pdf'), jpeg('b.jpg'), png('c.png')]))

        forms = forms_of(message)

        assert {f.content_type for f in forms} == {'application/pdf', 'image/jpeg', 'image/png'}
        assert len({f.pk for f in forms}) == 3
        assert all(f.inbound_email_id == one_email(message).pk for f in forms)

    def test_the_type_comes_from_the_bytes_not_the_name(self, deliver, inbox):
        message = deliver(
            mail(
                inbox,
                attachments=[Attachment('w9.pdf', samples.png_bytes(), 'application', 'pdf')],
            )
        )

        assert the_form(message).content_type == 'image/png'

    def test_a_nameless_attachment_gets_a_name_with_its_extension(self, deliver, inbox):
        message = deliver(mail(inbox, attachments=[Attachment('', samples.pdf_bytes())]))

        assert the_form(message).original_filename == 'w9.pdf'

    def test_a_hostile_name_is_cleaned(self, deliver, inbox):
        message = deliver(mail(inbox, attachments=[pdf('../../etc/passwd\x07.pdf')]))

        name = the_form(message).original_filename
        assert '/' not in name and '\x07' not in name and name.endswith('.pdf')

    def test_a_sender_that_ses_authenticated_is_recorded_as_such(self, deliver, inbox):
        message = deliver(mail(inbox))

        assert one_email(message).sender_authenticated
        form = the_form(message)
        assert form.email_from == 'orders@staples.com' and form.email_from_authenticated

    def test_an_unauthenticated_sender_is_recorded_as_such(self, deliver, inbox):
        raw = build_email(
            attachments=[pdf()],
            ses=Ses(recipient=inbox, spf=None, dkim=None, dmarc=None),
        )

        message = deliver(raw)

        assert one_email(message).status == 'accepted'
        assert not one_email(message).sender_authenticated
        assert not the_form(message).email_from_authenticated

    def test_the_w9_page_says_where_it_came_from(self, deliver, inbox, web):
        form = the_form(deliver(mail(inbox)))

        html = web.get(f'/w9/{form.pk}/').content.decode()

        assert 'Received by email from orders@staples.com' in html

    def test_an_unproven_from_is_shown_as_a_claim(self, deliver, inbox, web):
        raw = build_email(
            attachments=[pdf()], ses=Ses(recipient=inbox, spf=None, dkim=None, dmarc=None)
        )
        form = the_form(deliver(raw))

        html = web.get(f'/w9/{form.pk}/').content.decode()

        assert 'claiming to be from orders@staples.com' in html
        assert 'Received by email from' not in html

    def test_an_uploaded_w9_says_nothing_of_email(self, web, make_w9):
        form = make_w9()

        assert 'Received by email' not in web.get(f'/w9/{form.pk}/').content.decode()

    def test_the_w9_is_in_the_list_with_a_plain_dashboard(self, deliver, inbox, web):
        form = the_form(deliver(mail(inbox)))

        response = web.get('/w9/?status=all')

        assert str(form.pk) in response.content.decode()


def list_sender(user, *addresses: str) -> None:
    """The account's accepted senders (the way W-9s sent by email get read automatically)."""
    W9Account.objects.filter(pk=get_account(user).pk).update(
        sender_allowlist=list(addresses) or ['orders@staples.com']
    )


class TestReading:
    """A W-9 is read automatically only when the sender matched a non-empty allowlist (and SES
    authenticated it): with "Anyone" nobody vouches for the sender and a reading costs credits."""

    @pytest.fixture
    def listed(self, funded_user):
        list_sender(funded_user)

    def test_a_listed_sender_is_read_and_charged_per_w9(
        self, listed, deliver, inbox, funded_user, reader
    ):
        before = get_balance(funded_user)

        message = deliver(mail(inbox, attachments=[jpeg('a.jpg'), jpeg('b.jpg')]))

        forms = forms_of(message)
        assert [f.legal_name for f in forms] == ['Northwind Studio LLC'] * 2
        assert all(f.status != W9Status.RECEIVED for f in forms)
        assert len(reader.calls) == 2
        price = W9Settings.load().price_per_file
        assert get_balance(funded_user) == before - 2 * price
        assert all(f.credits_charged == price for f in forms)
        assert one_email(message).note == ''

    def test_anyone_is_stored_unread_and_nothing_is_charged(
        self, deliver, inbox, funded_user, reader
    ):
        before = get_balance(funded_user)

        message = deliver(mail(inbox, attachments=[jpeg('a.jpg'), jpeg('b.jpg')]))

        forms = forms_of(message)
        assert [f.status for f in forms] == [W9Status.NEEDS_REVIEW] * 2
        assert all(f.never_read and f.legal_name == '' for f in forms)
        assert reader.calls == []
        assert get_balance(funded_user) == before
        assert one_email(message).note == inbound.NOT_READ_NOTE

    def test_unauthenticated_mail_from_a_listed_address_is_rejected_not_read(
        self, listed, deliver, inbox, reader
    ):
        raw = build_email(
            attachments=[pdf()], ses=Ses(recipient=inbox, spf=None, dkim=None, dmarc=None)
        )

        email = one_email(deliver(raw))

        assert email.status == W9InboundEmailStatus.REJECTED_SENDER
        assert reader.calls == []

    def test_a_note_about_reading_is_only_for_a_site_that_reads(
        self, deliver, inbox, funded_user, monkeypatch
    ):
        monkeypatch.setattr(inbound.ai, 'reading_enabled', lambda config=None: False)

        assert one_email(deliver(mail(inbox))).note == ''

    def test_reading_is_queued_not_done_inline(
        self, listed, fake_storage, inbox, reader, funded_user
    ):
        """Without the on-commit callbacks run, the W-9 is stored and `received`."""
        key = f'{INBOUND_PREFIX}{uuid.uuid4()}'
        fake_storage.seed(key, mail(inbox))
        message = W9InboundMessage.objects.create(s3_key=key)

        inbound.ingest(message.pk)

        assert the_form(message).status in (W9Status.RECEIVED, W9Status.READY)

    def test_an_emailed_w9_has_an_attempt_so_it_is_charged_once(
        self, listed, deliver, inbox, funded_user, reader
    ):
        """It never relies on `processing.claim`'s fallback for a row from before reading
        existed: the attempt is set at creation, as `complete_upload` does."""
        form = the_form(deliver(mail(inbox)))

        assert form.attempt_id is not None
        assert form.charged_attempt_id == form.attempt_id
        price = W9Settings.load().price_per_file
        assert form.credits_charged == price
        before = get_balance(funded_user)
        processing.process(str(form.pk))  # a stray duplicate task
        assert get_balance(funded_user) == before
        assert len(reader.calls) == 1

    def test_an_unread_emailed_w9_has_an_attempt_too(self, deliver, inbox):
        form = the_form(deliver(mail(inbox)))

        assert form.attempt_id is not None and form.charged_attempt_id is None

    def test_without_credits_a_listed_senders_w9_is_stored_and_waits(self, deliver, reader, db):
        from apps.receipts.tests.factories import make_user

        poor = make_user()
        list_sender(poor)

        message = deliver(mail(inbox_address_for(poor)))

        assert the_form(message).status == W9Status.WAITING_FOR_CREDITS
        assert reader.calls == []


class TestReadIt:
    """A W-9 stored unread asks to be read from its page, through the "Read again" flow with its
    cost confirmation."""

    def test_the_page_offers_read_it_with_the_cost(self, deliver, inbox, web, reader):
        form = the_form(deliver(mail(inbox)))
        price = W9Settings.load().price_per_file

        html = web.get(f'/w9/{form.pk}/').content.decode()

        assert 'id="w9-unread-email"' in html and 'has not been read' in html
        assert 'Read this W-9?' in html and 'Read this W-9 again?' not in html
        assert f'Read it ({price} credit' in html and 'Read again' not in html

    def test_reading_it_charges_once_and_then_it_is_read_again_wording(
        self, deliver, inbox, web, funded_user, reader, django_capture_on_commit_callbacks
    ):
        form = the_form(deliver(mail(inbox)))
        before = get_balance(funded_user)

        with django_capture_on_commit_callbacks(execute=True):
            response = web.post(f'/w9/{form.pk}/reprocess/', HTTP_HX_REQUEST='true')

        assert response.status_code in (200, 204)
        form.refresh_from_db()
        assert form.legal_name == 'Northwind Studio LLC'
        assert not form.never_read
        assert get_balance(funded_user) == before - W9Settings.load().price_per_file
        html = web.get(f'/w9/{form.pk}/').content.decode()
        assert 'id="w9-unread-email"' not in html
        assert 'Read this W-9 again?' in html

    def test_an_uploaded_w9_is_never_called_unread_email(self, web, make_w9):
        form = make_w9()

        html = web.get(f'/w9/{form.pk}/').content.decode()

        assert 'id="w9-unread-email"' not in html

    def test_a_listed_senders_w9_that_was_read_says_read_again(
        self, deliver, inbox, web, funded_user, reader
    ):
        list_sender(funded_user)
        form = the_form(deliver(mail(inbox)))

        html = web.get(f'/w9/{form.pk}/').content.decode()

        assert 'id="w9-unread-email"' not in html
        assert 'Read again' in html

    def test_the_flash_after_the_first_reading(self, deliver, inbox, web, reader):
        form = the_form(deliver(mail(inbox)))

        web.post(f'/w9/{form.pk}/reprocess/')
        page = web.get(f'/w9/{form.pk}/').content.decode()

        assert 'Reading the W-9. This usually takes a few seconds.' in page


class TestFrozenAccount:
    def test_a_frozen_account_stores_nothing(self, deliver, inbox, funded_user, fake_storage):
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=timezone.now())
        list_sender(funded_user)

        message = deliver(mail(inbox, attachments=[pdf('a.pdf'), pdf('b.pdf')]))

        email = one_email(message)
        assert email.status == W9InboundEmailStatus.ACCEPTED
        assert email.note == 'files skipped: storage is paused'
        assert not W9Form.objects.exists()
        assert user_objects(fake_storage, funded_user) == []
        account = get_account(funded_user)
        assert account.stored_bytes == 0 and account.intake_count == 0
        assert message.status == W9InboundMessageStatus.DONE
        assert not fake_storage.list_keys(INBOUND_PREFIX)

    def test_the_settings_page_does_not_claim_a_w9_was_received(
        self, deliver, inbox, funded_user, web
    ):
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=timezone.now())
        deliver(mail(inbox))

        html = web.get('/w9/settings/').content.decode()

        assert 'nothing stored' in html and 'W-9 received' not in html
        assert 'files skipped: storage is paused' in html

    def test_nothing_attached_is_still_no_attachment(self, deliver, inbox, funded_user):
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=timezone.now())

        email = one_email(deliver(mail(inbox, attachments=[])))

        assert email.status == W9InboundEmailStatus.NO_ATTACHMENT

    def test_a_flood_cannot_pile_up_objects_for_an_abandoned_account(
        self, deliver, inbox, funded_user, fake_storage
    ):
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=timezone.now())
        for _ in range(3):
            deliver(mail(inbox))

        assert user_objects(fake_storage, funded_user) == []

    def test_it_stores_again_once_unfrozen(self, deliver, inbox, funded_user):
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=timezone.now())
        deliver(mail(inbox))
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(frozen_at=None)

        assert len(forms_of(deliver(mail(inbox)))) == 1


class TestRecipients:
    def test_an_unknown_code_is_dropped_without_a_row(self, deliver, fake_storage, caplog):
        message = deliver(mail('w9+zzzzzzzz@ziptrigo.com'))

        assert message.status == W9InboundMessageStatus.DONE
        assert not message.emails.exists() and not W9Form.objects.exists()
        assert not fake_storage.list_keys(INBOUND_PREFIX)

    def test_a_retired_code_is_dropped(self, deliver, funded_user, inbox):
        regenerate_inbox_code(funded_user)

        message = deliver(mail(inbox))

        assert not message.emails.exists() and not W9Form.objects.exists()

    def test_the_new_code_works_after_regenerating(self, deliver, funded_user, inbox):
        new = regenerate_inbox_code(funded_user)

        message = deliver(mail(f'w9+{new.code}@ziptrigo.com'))

        assert the_form(message).user == funded_user

    def test_an_inactive_user_gets_nothing(self, deliver, inbox, funded_user):
        funded_user.status = funded_user.STATUS_INACTIVE
        funded_user.save()

        message = deliver(mail(inbox))

        assert not message.emails.exists() and not W9Form.objects.exists()

    def test_two_recipients_two_users(self, deliver, funded_user, inbox):
        from apps.billing.services import add_credits
        from apps.receipts.tests.factories import make_user

        other = make_user()
        add_credits(other, 10, source='test')
        both = f'{inbox}, {inbox_address_for(other)}'

        message = deliver(build_email(attachments=[pdf()], ses=Ses(recipient=both)))

        assert message.emails.count() == 2
        assert W9Form.objects.filter(user=funded_user).count() == 1
        assert W9Form.objects.filter(user=other).count() == 1

    def test_explicit_recipients_replace_the_headers(self, deliver, inbox):
        message = deliver(mail('w9+zzzzzzzz@ziptrigo.com'), recipients=[inbox])

        assert the_form(message).original_filename == 'w9.pdf'

    def test_another_products_address_is_not_ours(self, deliver, funded_user, inbox):
        code = W9InboxCode.objects.get(account__user=funded_user).code

        message = deliver(mail(f'todo+{code}@ziptrigo.com'))

        assert not message.emails.exists()

    def test_a_message_for_nobody_we_know_is_done(self, deliver):
        message = deliver(build_email())  # addressed to a receipts address

        assert message.status == W9InboundMessageStatus.DONE and not message.emails.exists()


class TestAttachments:
    def test_images_are_accepted_too(self, deliver, inbox):
        message = deliver(mail(inbox, attachments=[jpeg(), png()]))

        assert len(forms_of(message)) == 2

    def test_only_attachments_become_w9s_never_the_body(self, deliver, inbox):
        message = deliver(mail(inbox, attachments=[], text='x' * 500))

        email = one_email(message)
        assert email.status == W9InboundEmailStatus.NO_ATTACHMENT
        assert not W9Form.objects.exists()

    def test_an_html_body_is_not_a_w9_either(self, deliver, inbox):
        raw = build_email(
            text=None,
            html='<html><body>' + 'Here is my W-9. ' * 40 + '</body></html>',
            ses=Ses(recipient=inbox),
        )

        assert one_email(deliver(raw)).status == W9InboundEmailStatus.NO_ATTACHMENT

    def test_no_attachment_says_what_was_expected(self, deliver, inbox):
        email = one_email(deliver(mail(inbox, attachments=[])))

        assert email.note == 'No PDF, JPG, PNG, HEIC or WebP file attached.'

    def test_an_attachment_of_another_type_is_not_a_w9(self, deliver, inbox):
        message = deliver(
            mail(inbox, attachments=[Attachment('notes.txt', b'hello', 'text', 'plain')])
        )

        assert one_email(message).status == W9InboundEmailStatus.NO_ATTACHMENT
        assert not W9Form.objects.exists()

    def test_an_executable_named_pdf_is_not_a_w9(self, deliver, inbox):
        message = deliver(
            mail(
                inbox, attachments=[Attachment('w9.pdf', b'MZ\x90\x00 evil', 'application', 'pdf')]
            )
        )

        assert one_email(message).status == W9InboundEmailStatus.NO_ATTACHMENT

    def test_the_allowed_types_setting_is_honoured(self, deliver, inbox):
        W9Settings.objects.update_or_create(pk=1, defaults={'allowed_types': 'application/pdf'})

        message = deliver(mail(inbox, attachments=[pdf(), jpeg()]))

        assert [f.content_type for f in forms_of(message)] == ['application/pdf']
        assert '1 file(s) of another type skipped.' in one_email(message).note

    def test_a_tiny_inline_logo_is_not_a_w9(self, deliver, inbox):
        raw = build_email(
            text='Hi',
            html='<html><body><img src="cid:logo@vendor"><p>My W-9</p></body></html>',
            attachments=[logo(), pdf()],
            ses=Ses(recipient=inbox),
        )

        message = deliver(raw)

        assert [f.content_type for f in forms_of(message)] == ['application/pdf']

    def test_a_logo_alone_is_no_attachment(self, deliver, inbox):
        raw = build_email(
            text='Hi',
            html='<html><body><img src="cid:logo@vendor"><p>Hello</p></body></html>',
            attachments=[logo()],
            ses=Ses(recipient=inbox),
        )

        assert one_email(deliver(raw)).status == W9InboundEmailStatus.NO_ATTACHMENT

    def test_a_large_inline_image_is_a_w9(self, deliver, inbox):
        raw = build_email(
            text='Hi',
            html='<html><body><img src="cid:scan@vendor"><p>My W-9</p></body></html>',
            attachments=[logo(size=(600, 800), cid='scan@vendor')],
            ses=Ses(recipient=inbox),
        )

        assert len(forms_of(deliver(raw))) == 1

    def test_a_file_over_the_size_limit_is_skipped_with_a_note(self, deliver, inbox):
        small = pdf('small.pdf')
        big = Attachment('big.pdf', samples.pdf_bytes(b'x' * 2000), 'application', 'pdf')
        W9Settings.objects.update_or_create(
            pk=1, defaults={'max_file_bytes': len(small.data) + 100}
        )

        message = deliver(mail(inbox, attachments=[small, big]))

        assert [f.original_filename for f in forms_of(message)] == ['small.pdf']
        assert one_email(message).note == '1 file(s) over the 0 MB limit skipped.'

    def test_every_file_over_the_limit_is_rejected_too_large(self, deliver, inbox, fake_storage):
        W9Settings.objects.update_or_create(pk=1, defaults={'max_file_bytes': 10})

        message = deliver(mail(inbox))

        email = one_email(message)
        assert email.status == W9InboundEmailStatus.REJECTED_TOO_LARGE
        assert 'over the' in email.note and 'limit' in email.note
        assert not W9Form.objects.exists()

    def test_nothing_is_stored_for_a_rejection(self, deliver, inbox, fake_storage, funded_user):
        deliver(mail(inbox, attachments=[]))

        assert user_objects(fake_storage, funded_user) == []
        assert get_account(funded_user).stored_bytes == 0

    def test_a_message_forwarded_as_an_attachment_is_searched_too(self, deliver, inbox):
        inner = build_email(attachments=[pdf('inner.pdf')], ses=Ses(recipient='x@y.test'))
        raw = build_email(
            subject='Fwd: W-9', text='see below', nested=inner, ses=Ses(recipient=inbox)
        )

        message = deliver(raw)

        assert [f.original_filename for f in forms_of(message)] == ['inner.pdf']


class TestVerdictRejections:
    def test_spam_and_virus_are_dropped_keeping_metadata_only(
        self, deliver, inbox, fake_storage, funded_user
    ):
        for ses, status in (
            (Ses(recipient=inbox, spam='FAIL'), 'rejected_spam'),
            (Ses(recipient=inbox, virus='FAIL'), 'rejected_virus'),
        ):
            email = one_email(deliver(build_email(attachments=[pdf()], ses=ses)))

            assert email.status == status and email.subject
        assert not W9Form.objects.exists()
        assert user_objects(fake_storage, funded_user) == []

    def test_gray_is_accepted(self, deliver, inbox):
        raw = build_email(attachments=[pdf()], ses=Ses(recipient=inbox, spam='GRAY'))

        assert one_email(deliver(raw)).status == 'accepted'


class TestDecisionOrder:
    def _restricted(self, funded_user):
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(
            sender_allowlist=['boss@acme.test']
        )

    def test_spam_is_decided_before_the_allowlist(self, deliver, inbox, funded_user):
        self._restricted(funded_user)
        raw = build_email(attachments=[pdf()], ses=Ses(recipient=inbox, spam='FAIL'))

        assert one_email(deliver(raw)).status == 'rejected_spam'

    def test_spam_wins_over_virus(self, deliver, inbox):
        raw = build_email(attachments=[pdf()], ses=Ses(recipient=inbox, spam='FAIL', virus='FAIL'))

        assert one_email(deliver(raw)).status == 'rejected_spam'

    def test_the_allowlist_is_decided_before_the_attachments(self, deliver, inbox, funded_user):
        self._restricted(funded_user)

        email = one_email(deliver(mail(inbox, attachments=[])))

        assert email.status == 'rejected_sender'

    def test_the_attachments_are_decided_before_the_cap(self, deliver, inbox, funded_user):
        W9Settings.objects.update_or_create(pk=1, defaults={'max_files_per_user_per_day': 1})
        take_intake_slot(funded_user, 1)

        email = one_email(deliver(mail(inbox, attachments=[])))

        assert email.status == 'no_attachment'


class TestAllowlist:
    @pytest.fixture(autouse=True)
    def _allowlist(self, funded_user):
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(
            sender_allowlist=['orders@staples.com', '*@acme.test']
        )

    def status(self, deliver, inbox, *, from_addr='orders@staples.com', **ses) -> str:
        raw = build_email(from_addr=from_addr, attachments=[pdf()], ses=Ses(recipient=inbox, **ses))
        return one_email(deliver(raw)).status

    def test_a_listed_sender_with_spf_passes(self, deliver, inbox):
        assert self.status(deliver, inbox, spf='PASS', dkim='FAIL') == 'accepted'

    def test_a_listed_sender_with_only_an_aligned_dkim_passes(self, deliver, inbox):
        assert self.status(deliver, inbox, spf='FAIL', dkim='PASS') == 'accepted'

    def test_a_listed_sender_that_ses_did_not_authenticate_is_rejected(self, deliver, inbox):
        assert self.status(deliver, inbox, spf='FAIL', dkim='FAIL') == 'rejected_sender'

    def test_the_rejection_says_why(self, deliver, inbox):
        raw = build_email(attachments=[pdf()], ses=Ses(recipient=inbox, spf='FAIL', dkim='FAIL'))

        assert 'could not be verified' in one_email(deliver(raw)).note

    def test_an_unlisted_sender_is_rejected_even_when_authenticated(self, deliver, inbox):
        assert self.status(deliver, inbox, from_addr='boss@other.test') == 'rejected_sender'

    def test_a_dkim_pass_for_an_unrelated_domain_does_not_authenticate_a_listed_from(
        self, deliver, inbox
    ):
        status = self.status(
            deliver, inbox, spf='FAIL', dkim='PASS', dkim_domain='attacker.test', dmarc=None
        )

        assert status == 'rejected_sender'

    def test_spf_for_an_unrelated_envelope_domain_does_not_authenticate_a_listed_from(
        self, deliver, inbox
    ):
        status = self.status(
            deliver, inbox, return_path='bounce@attacker.test', dkim='FAIL', dmarc='FAIL'
        )

        assert status == 'rejected_sender'

    def test_headers_the_sender_wrote_authenticate_nothing(self, deliver, inbox):
        raw = build_email(
            attachments=[pdf()],
            headers=[('X-SES-Spf-Verdict', 'PASS'), ('Received-SPF', 'pass')],
            ses=Ses(recipient=inbox, spf=None, dkim=None, dmarc=None),
        )

        assert one_email(deliver(raw)).status == 'rejected_sender'

    def test_a_domain_wildcard(self, deliver, inbox):
        assert self.status(deliver, inbox, from_addr='anyone@acme.test') == 'accepted'

    def test_a_wildcard_does_not_cover_subdomains(self, deliver, inbox):
        assert self.status(deliver, inbox, from_addr='anyone@mail.acme.test') == 'rejected_sender'

    def test_plus_tags_and_case_are_normalized(self, deliver, inbox):
        assert self.status(deliver, inbox, from_addr='Orders+x@Staples.com') == 'accepted'

    def test_a_rejected_sender_creates_nothing(self, deliver, inbox, fake_storage, funded_user):
        email = one_email(deliver(mail(inbox, from_addr='boss@other.test')))

        assert email.status == 'rejected_sender'
        assert not W9Form.objects.exists()
        assert user_objects(fake_storage, funded_user) == []

    def test_an_empty_allowlist_accepts_anyone_without_authentication(
        self, deliver, inbox, funded_user
    ):
        W9Account.objects.filter(pk=get_account(funded_user).pk).update(sender_allowlist=[])

        status = self.status(
            deliver, inbox, from_addr='stranger@anywhere.test', spf=None, dkim=None, dmarc=None
        )

        assert status == 'accepted'


class TestDailyCap:
    def set_cap(self, cap: int) -> None:
        W9Settings.objects.update_or_create(pk=1, defaults={'max_files_per_user_per_day': cap})

    def test_files_beyond_the_cap_are_skipped_with_a_note(self, deliver, inbox, funded_user):
        self.set_cap(2)

        message = deliver(
            mail(inbox, attachments=[pdf('a.pdf'), pdf('b.pdf'), pdf('c.pdf'), pdf('d.pdf')])
        )

        email = one_email(message)
        assert email.status == W9InboundEmailStatus.ACCEPTED
        assert len(forms_of(message)) == 2
        assert email.note == '2 of 4 files skipped: daily limit of 2 W-9s reached.'
        assert get_account(funded_user).intake_count == 2

    def test_none_fitting_is_rejected_cap(self, deliver, inbox, fake_storage, funded_user):
        self.set_cap(1)
        deliver(mail(inbox))

        message = deliver(mail(inbox))

        email = one_email(message)
        assert email.status == W9InboundEmailStatus.REJECTED_CAP
        assert email.note == 'Daily limit of 1 W-9s reached.'
        assert W9Form.objects.count() == 1
        assert len(user_objects(fake_storage, funded_user)) == 1

    def test_web_uploads_and_email_share_one_cap(self, deliver, inbox, funded_user):
        self.set_cap(2)
        ticket = uploads.start_upload(
            funded_user, 'a.pdf', 10, 'application/pdf', _checksum(b'0123456789')
        )
        assert ticket.form.source == FormSource.UPLOAD

        message = deliver(mail(inbox, attachments=[pdf('a.pdf'), pdf('b.pdf')]))

        assert len(forms_of(message)) == 1  # one slot was left
        assert 'daily limit' in one_email(message).note

    def test_an_email_uses_up_slots_a_web_upload_would_have_had(self, deliver, inbox, funded_user):
        self.set_cap(2)
        deliver(mail(inbox, attachments=[pdf('a.pdf'), pdf('b.pdf')]))

        with pytest.raises(DailyLimitExceededError, match='up to 2 W-9s per day'):
            uploads.check_upload(funded_user, 'c.pdf', 10, 'application/pdf', _checksum(b'x'))
        with pytest.raises(DailyLimitExceededError):
            uploads.start_upload(funded_user, 'c.pdf', 10, 'application/pdf', _checksum(b'x'))

    def test_the_web_start_view_answers_422_without_spending_the_budget(
        self, deliver, inbox, web, settings
    ):
        import json

        self.set_cap(1)
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_UPLOAD_USER': (1, 3600)}
        deliver(mail(inbox))
        body = json.dumps(
            {
                'name': 'a.pdf',
                'size': 10,
                'content_type': 'application/pdf',
                'checksum_sha256': _checksum(b'0123456789'),
            }
        )

        # A budget of one request an hour: had the refusals spent it, the second would be a 429.
        for _ in range(2):
            response = web.post('/w9/upload/start/', data=body, content_type='application/json')
            assert response.status_code == 422
            assert 'up to 1 W-9s per day' in response.json()['error']

    def test_deleting_a_w9_does_not_give_the_slot_back(self, deliver, inbox):
        self.set_cap(1)
        message = deliver(mail(inbox))
        W9Form.objects.filter(pk=the_form(message).pk).delete()

        assert one_email(deliver(mail(inbox))).status == W9InboundEmailStatus.REJECTED_CAP

    def test_the_window_starts_over_after_24_hours(self, deliver, inbox, funded_user):
        self.set_cap(1)
        deliver(mail(inbox))
        W9Account.objects.filter(pk=funded_user.pk).update(
            intake_window_started_at=timezone.now() - timedelta(hours=25)
        )

        assert one_email(deliver(mail(inbox))).status == W9InboundEmailStatus.ACCEPTED

    def test_a_race_for_the_last_slot_plans_again(
        self, fake_storage, inbox, funded_user, django_capture_on_commit_callbacks, monkeypatch
    ):
        self.set_cap(2)
        key = f'{INBOUND_PREFIX}{uuid.uuid4()}'
        fake_storage.seed(key, mail(inbox, attachments=[pdf('a.pdf'), pdf('b.pdf')]))
        message = W9InboundMessage.objects.create(s3_key=key)
        real = inbound.intake_slots_remaining
        answers = iter([2])  # the first look says 2, but a web upload then takes one

        def planned(user, limit, email_limit=None):
            value = next(answers, None)
            if value is not None:
                take_intake_slot(user, limit)
                return value
            return real(user, limit, email_limit)

        monkeypatch.setattr(inbound, 'intake_slots_remaining', planned)

        with django_capture_on_commit_callbacks(execute=True):
            inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.DONE
        assert len(forms_of(message)) == 1
        assert get_account(funded_user).intake_count == 2
        assert len(user_objects(fake_storage, funded_user)) == 1  # the second object was removed

    def test_a_lost_race_keeps_the_objects_it_still_needs_and_writes_them_once(
        self, fake_storage, inbox, funded_user, django_capture_on_commit_callbacks, monkeypatch
    ):
        self.set_cap(3)
        key = f'{INBOUND_PREFIX}{uuid.uuid4()}'
        fake_storage.seed(key, mail(inbox, attachments=[pdf('a.pdf'), pdf('b.pdf'), pdf('c.pdf')]))
        message = W9InboundMessage.objects.create(s3_key=key)
        real = inbound.intake_slots_remaining
        answers = iter([3])  # the first look says 3; a web upload then takes one

        def planned(user, limit, email_limit=None):
            value = next(answers, None)
            if value is not None:
                take_intake_slot(user, limit)
                return value
            return real(user, limit, email_limit)

        monkeypatch.setattr(inbound, 'intake_slots_remaining', planned)
        puts: list[str] = []
        original = fake_storage.put_object
        monkeypatch.setattr(
            fake_storage,
            'put_object',
            lambda k, body, **kw: (puts.append(k), original(k, body, **kw))[1],
        )

        with django_capture_on_commit_callbacks(execute=True):
            inbound.ingest(message.pk)

        forms = forms_of(message)
        assert len(forms) == 2  # two slots were left
        assert len(puts) == len(set(puts)) == 3  # each object written once, none re-uploaded
        assert sorted(user_objects(fake_storage, funded_user)) == sorted(f.file_key for f in forms)

    def test_a_cap_that_keeps_changing_deletes_what_it_wrote(
        self, fake_storage, inbox, funded_user, monkeypatch
    ):
        self.set_cap(2)
        key = f'{INBOUND_PREFIX}{uuid.uuid4()}'
        fake_storage.seed(key, mail(inbox, attachments=[pdf('a.pdf'), pdf('b.pdf')]))
        message = W9InboundMessage.objects.create(s3_key=key)

        def always_full(user, limit, **kwargs):
            raise DailyLimitExceededError('another upload took the slot')

        monkeypatch.setattr(inbound, 'intake_slots_remaining', lambda *args: 2)
        monkeypatch.setattr(inbound, 'take_intake_slot', always_full)
        monkeypatch.setattr(inbound, '_cap_reason', lambda user, config: 'x')

        inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.PENDING  # a retry decides again
        assert 'kept changing' in message.last_error
        assert user_objects(fake_storage, funded_user) == []
        assert not W9Form.objects.exists()


class TestEmailCap:
    """Email may take at most `max_email_files_per_day` of the shared daily slots, so a flood of
    mail can't use up what web uploads need."""

    def set_caps(self, *, total: int = 50, email: int) -> None:
        W9Settings.objects.update_or_create(
            pk=1, defaults={'max_files_per_user_per_day': total, 'max_email_files_per_day': email}
        )

    def test_files_beyond_the_email_cap_are_skipped_with_a_note(self, deliver, inbox, funded_user):
        self.set_caps(email=2)

        message = deliver(mail(inbox, attachments=[pdf(f'{n}.pdf') for n in 'abcd']))

        email = one_email(message)
        assert email.status == W9InboundEmailStatus.ACCEPTED
        assert len(forms_of(message)) == 2
        assert email.note == '2 of 4 files skipped: limit of 2 W-9s a day by email reached.'
        account = get_account(funded_user)
        assert (account.intake_count, account.email_intake_count) == (2, 2)

    def test_none_fitting_is_rejected_cap_with_the_email_wording(
        self, deliver, inbox, fake_storage, funded_user
    ):
        self.set_caps(email=1)
        deliver(mail(inbox))

        message = deliver(mail(inbox))

        email = one_email(message)
        assert email.status == W9InboundEmailStatus.REJECTED_CAP
        assert email.note == 'Limit of 1 W-9s a day by email reached.'
        assert len(user_objects(fake_storage, funded_user)) == 1

    def test_an_email_flood_leaves_the_web_uploads_their_slots(self, deliver, inbox, funded_user):
        self.set_caps(total=3, email=2)
        deliver(mail(inbox, attachments=[pdf('a.pdf'), pdf('b.pdf'), pdf('c.pdf')]))

        ticket = uploads.start_upload(
            funded_user, 'x.pdf', 10, 'application/pdf', _checksum(b'0123456789')
        )

        assert ticket.form.source == FormSource.UPLOAD
        with pytest.raises(DailyLimitExceededError):
            uploads.start_upload(funded_user, 'y.pdf', 10, 'application/pdf', _checksum(b'x'))

    def test_web_uploads_do_not_count_toward_the_email_cap(self, deliver, inbox, funded_user):
        self.set_caps(total=5, email=2)
        for n in range(3):
            uploads.start_upload(
                funded_user, f'{n}.pdf', 10, 'application/pdf', _checksum(b'0123456789')
            )

        message = deliver(mail(inbox, attachments=[pdf('a.pdf'), pdf('b.pdf')]))

        assert len(forms_of(message)) == 2  # the shared total is 5: 3 + 2
        assert get_account(funded_user).email_intake_count == 2

    def test_the_total_cap_still_binds_first_when_it_is_smaller(self, deliver, inbox):
        self.set_caps(total=1, email=20)

        message = deliver(mail(inbox, attachments=[pdf('a.pdf'), pdf('b.pdf')]))

        assert one_email(message).note == '1 of 2 files skipped: daily limit of 1 W-9s reached.'

    def test_the_window_resets_the_email_count_too(self, deliver, inbox, funded_user):
        self.set_caps(email=1)
        deliver(mail(inbox))
        W9Account.objects.filter(pk=funded_user.pk).update(
            intake_window_started_at=timezone.now() - timedelta(hours=25)
        )

        assert one_email(deliver(mail(inbox))).status == W9InboundEmailStatus.ACCEPTED
        assert get_account(funded_user).email_intake_count == 1

    def test_the_slot_function_refuses_past_the_email_limit_only_for_email(self, funded_user):
        take_intake_slot(funded_user, 10, email_limit=1)

        with pytest.raises(DailyLimitExceededError, match='received by email'):
            take_intake_slot(funded_user, 10, email_limit=1)
        take_intake_slot(funded_user, 10)  # a web upload is not limited by it

    def test_a_race_on_the_email_cap_plans_again(
        self, fake_storage, inbox, funded_user, django_capture_on_commit_callbacks, monkeypatch
    ):
        self.set_caps(email=2)
        key = f'{INBOUND_PREFIX}{uuid.uuid4()}'
        fake_storage.seed(key, mail(inbox, attachments=[pdf('a.pdf'), pdf('b.pdf')]))
        message = W9InboundMessage.objects.create(s3_key=key)
        real = inbound.intake_slots_remaining
        answers = iter([2])

        def planned(user, limit, email_limit=None):
            value = next(answers, None)
            if value is not None:
                take_intake_slot(user, limit, email_limit=email_limit)  # another delivery
                return value
            return real(user, limit, email_limit)

        monkeypatch.setattr(inbound, 'intake_slots_remaining', planned)

        with django_capture_on_commit_callbacks(execute=True):
            inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.DONE
        assert len(forms_of(message)) == 1
        assert get_account(funded_user).email_intake_count == 2
        assert len(user_objects(fake_storage, funded_user)) == 1


def _checksum(data: bytes) -> str:
    import base64
    import hashlib

    return base64.b64encode(hashlib.sha256(data).digest()).decode()


class TestRowsCeiling:
    def set_ceiling(self, rows: int) -> None:
        W9Settings.objects.update_or_create(pk=1, defaults={'max_inbound_rows_per_day': rows})

    def spam(self, inbox: str) -> bytes:
        return build_email(attachments=[pdf()], ses=Ses(recipient=inbox, spam='FAIL'))

    def test_junk_beyond_the_ceiling_is_logged_not_listed(
        self, deliver, inbox, funded_user, caplog
    ):
        self.set_ceiling(3)

        messages = [deliver(self.spam(inbox)) for _ in range(6)]

        assert W9InboundEmail.objects.filter(user=funded_user).count() == 3
        assert all(m.status == W9InboundMessageStatus.DONE for m in messages)
        assert 'not recorded' in caplog.text

    def test_accepted_mail_is_never_dropped_by_the_ceiling(self, deliver, inbox):
        self.set_ceiling(2)
        for _ in range(3):
            deliver(self.spam(inbox))

        message = deliver(mail(inbox))

        assert one_email(message).status == W9InboundEmailStatus.ACCEPTED
        assert W9Form.objects.count() == 1

    def test_the_other_unaccepted_kinds_are_covered_too(self, deliver, inbox):
        self.set_ceiling(1)
        deliver(self.spam(inbox))

        assert not deliver(mail(inbox, attachments=[])).emails.exists()

    def test_only_the_last_24_hours_count(self, deliver, inbox, funded_user):
        self.set_ceiling(1)
        deliver(self.spam(inbox))
        W9InboundEmail.objects.filter(user=funded_user).update(
            created_at=timezone.now() - timedelta(hours=25)
        )

        assert deliver(self.spam(inbox)).emails.count() == 1

    def test_the_ceiling_is_per_user(self, deliver, inbox):
        from apps.billing.services import add_credits
        from apps.receipts.tests.factories import make_user

        self.set_ceiling(1)
        other = make_user()
        add_credits(other, 10, source='test')
        deliver(self.spam(inbox))

        assert deliver(self.spam(inbox_address_for(other))).emails.count() == 1

    def test_a_dropped_row_does_not_make_the_message_fail_or_retry(self, deliver, inbox):
        self.set_ceiling(1)
        deliver(self.spam(inbox))

        message = deliver(self.spam(inbox))

        assert message.status == W9InboundMessageStatus.DONE and message.attempts == 1


class TestRetries:
    def seed(self, fake_storage, raw: bytes) -> W9InboundMessage:
        key = f'{INBOUND_PREFIX}{uuid.uuid4()}'
        fake_storage.seed(key, raw)
        return W9InboundMessage.objects.create(s3_key=key)

    def test_a_failure_schedules_a_retry_with_backoff(self, fake_storage, inbox, monkeypatch):
        message = self.seed(fake_storage, mail(inbox))
        monkeypatch.setattr(
            fake_storage,
            'get_object_bytes',
            lambda *a, **k: (_ for _ in ()).throw(
                ClientError({'Error': {'Code': 'InternalError', 'Message': 'x'}}, 'GetObject')
            ),
        )

        inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.PENDING
        assert message.attempts == 1
        assert 'ClientError' in message.last_error
        delay = message.next_attempt_at - timezone.now()
        assert timedelta(seconds=30) < delay <= inbound.RETRY_BACKOFF[0]
        assert message.queued_at is None

    def test_it_is_not_retried_before_its_time_and_succeeds_after(
        self, fake_storage, inbox, django_capture_on_commit_callbacks, monkeypatch
    ):
        message = self.seed(fake_storage, mail(inbox))
        real = fake_storage.get_object_bytes
        calls = []

        def flaky(key, **kwargs):
            calls.append(key)
            if len(calls) == 1:
                raise ClientError({'Error': {'Code': 'InternalError', 'Message': 'x'}}, 'GetObject')
            return real(key, **kwargs)

        monkeypatch.setattr(fake_storage, 'get_object_bytes', flaky)
        inbound.ingest(message.pk)

        inbound.ingest(message.pk)  # too early: the claim is refused
        assert len(calls) == 1
        W9InboundMessage.objects.filter(pk=message.pk).update(
            next_attempt_at=timezone.now() - timedelta(seconds=1)
        )
        with django_capture_on_commit_callbacks(execute=True):
            inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.DONE and message.attempts == 2
        assert W9Form.objects.count() == 1

    def test_after_three_attempts_it_fails_and_parks_the_object(
        self, fake_storage, inbox, monkeypatch
    ):
        message = self.seed(fake_storage, mail(inbox))
        monkeypatch.setattr(
            fake_storage,
            'get_object_bytes',
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')),
        )

        for _ in range(inbound.MAX_ATTEMPTS):
            W9InboundMessage.objects.filter(pk=message.pk).update(next_attempt_at=None)
            inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.attempts == 3 and message.next_attempt_at is None
        assert 'RuntimeError: boom' in message.last_error
        monkeypatch.undo()
        assert_parked(fake_storage, message)

    def test_a_failed_message_is_never_claimed_again(self, fake_storage):
        message = self.seed(fake_storage, b'raw')
        W9InboundMessage.objects.filter(pk=message.pk).update(status='failed')

        inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.attempts == 0

    def test_a_message_that_keeps_killing_its_worker_is_given_up_on(self, fake_storage):
        message = self.seed(fake_storage, b'raw')
        W9InboundMessage.objects.filter(pk=message.pk).update(attempts=inbound.MAX_ATTEMPTS)

        inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.FAILED
        assert 'interrupted too many times' in message.last_error

    def test_a_running_claim_is_not_taken_twice(self, fake_storage, inbox):
        message = self.seed(fake_storage, mail(inbox))
        assert inbound._claim(message.pk) is not None

        assert inbound._claim(message.pk) is None

    def test_an_expired_lease_can_be_claimed_again(self, fake_storage):
        message = self.seed(fake_storage, b'raw')
        assert inbound._claim(message.pk) is not None
        W9InboundMessage.objects.filter(pk=message.pk).update(
            next_attempt_at=timezone.now() - timedelta(seconds=1)
        )

        again = inbound._claim(message.pk)

        assert again is not None and again.attempts == 2

    def test_a_slow_worker_whose_lease_ran_out_cannot_overwrite_the_new_claim(self, fake_storage):
        message = self.seed(fake_storage, b'raw')
        slow = inbound._claim(message.pk)
        W9InboundMessage.objects.filter(pk=message.pk).update(
            next_attempt_at=timezone.now() - timedelta(seconds=1)
        )
        fast = inbound._claim(message.pk)
        assert slow is not None and fast is not None

        assert not inbound._mark_done(slow)
        assert inbound._mark_done(fast)

    def test_an_oversized_object_fails_at_once(self, fake_storage, monkeypatch):
        message = self.seed(fake_storage, b'x' * 100)
        monkeypatch.setattr(inbound, 'MAX_RAW_BYTES', 10)

        inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.attempts == 1
        assert 'over 10 bytes' in message.last_error
        monkeypatch.undo()
        assert_parked(fake_storage, message)

    def test_a_missing_object_fails_at_once(self, fake_storage):
        message = W9InboundMessage.objects.create(s3_key=f'{INBOUND_PREFIX}gone')

        inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.FAILED
        assert 'missing' in message.last_error

    def test_an_unparseable_message_fails_at_once(self, fake_storage, monkeypatch):
        message = self.seed(fake_storage, b'raw')

        def broken(raw):
            raise ValueError('not a message')

        monkeypatch.setattr(inbound.mime, 'parse_message', broken)

        inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.FAILED
        assert 'could not be parsed' in message.last_error
        monkeypatch.undo()
        assert_parked(fake_storage, message)

    def test_a_missing_object_after_the_work_was_done_is_done(self, deliver, inbox, fake_storage):
        message = deliver(mail(inbox))
        W9InboundMessage.objects.filter(pk=message.pk).update(
            status=W9InboundMessageStatus.PENDING, next_attempt_at=None
        )

        inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.DONE

    def test_nothing_happens_while_storage_is_not_set_up(self, unconfigured, db):
        message = W9InboundMessage.objects.create(s3_key=f'{INBOUND_PREFIX}x')

        inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.attempts == 0 and message.status == W9InboundMessageStatus.PENDING


class TestAtomicity:
    def seed(self, fake_storage, raw: bytes) -> W9InboundMessage:
        key = f'{INBOUND_PREFIX}{uuid.uuid4()}'
        fake_storage.seed(key, raw)
        return W9InboundMessage.objects.create(s3_key=key)

    def test_a_failure_for_one_recipient_does_not_redo_the_other(
        self, fake_storage, funded_user, inbox, django_capture_on_commit_callbacks, monkeypatch
    ):
        from apps.billing.services import add_credits
        from apps.receipts.tests.factories import make_user

        other = make_user()
        add_credits(other, 50, source='test')
        second = inbox_address_for(other)
        message = self.seed(
            fake_storage,
            build_email(
                subject='Both', attachments=[pdf()], ses=Ses(recipient=f'{inbox}, {second}')
            ),
        )
        real_put = fake_storage.put_object

        def failing_put(key, body, **kwargs):
            if key.startswith(user_prefix(other.pk)):
                raise ClientError({'Error': {'Code': 'InternalError', 'Message': 'x'}}, 'PutObject')
            real_put(key, body, **kwargs)

        monkeypatch.setattr(fake_storage, 'put_object', failing_put)
        with django_capture_on_commit_callbacks(execute=True):
            inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.PENDING and message.attempts == 1
        assert W9InboundEmail.objects.filter(user=funded_user).count() == 1
        assert not W9InboundEmail.objects.filter(user=other).exists()
        assert not W9Form.objects.filter(user=other).exists()
        assert user_objects(fake_storage, other) == []
        assert get_account(other).stored_bytes == 0 and get_account(other).intake_count == 0

        monkeypatch.setattr(fake_storage, 'put_object', real_put)
        W9InboundMessage.objects.filter(pk=message.pk).update(next_attempt_at=None)
        with django_capture_on_commit_callbacks(execute=True):
            inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.DONE
        assert W9Form.objects.filter(user=funded_user).count() == 1  # not duplicated
        assert W9Form.objects.filter(user=other).count() == 1

    def test_a_failing_second_file_deletes_the_first_again(
        self, fake_storage, inbox, funded_user, monkeypatch
    ):
        message = self.seed(fake_storage, mail(inbox, attachments=[pdf('a.pdf'), jpeg('b.jpg')]))
        real_put = fake_storage.put_object
        puts = []

        def failing_put(key, body, **kwargs):
            puts.append(key)
            if len(puts) == 2:
                raise ClientError({'Error': {'Code': 'InternalError', 'Message': 'x'}}, 'PutObject')
            real_put(key, body, **kwargs)

        monkeypatch.setattr(fake_storage, 'put_object', failing_put)

        inbound.ingest(message.pk)

        assert user_objects(fake_storage, funded_user) == []
        assert not W9Form.objects.exists()

    def test_a_failing_transaction_leaves_no_objects_rows_slots_or_bytes(
        self, fake_storage, inbox, funded_user, monkeypatch
    ):
        message = self.seed(fake_storage, mail(inbox))

        def boom(*args, **kwargs):
            raise RuntimeError('the database is down')

        monkeypatch.setattr(inbound, 'add_stored_bytes', boom)

        inbound.ingest(message.pk)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.PENDING
        assert not W9InboundEmail.objects.exists() and not W9Form.objects.exists()
        assert user_objects(fake_storage, funded_user) == []
        account = get_account(funded_user)
        assert account.stored_bytes == 0 and account.intake_count == 0

    def test_the_ids_are_the_same_on_every_try(self):
        first = inbound.form_id_for(1, 'w9+a@x.test', 3)
        assert first == inbound.form_id_for(1, 'w9+a@x.test', 3)
        assert first != inbound.form_id_for(1, 'w9+a@x.test', 4)
        assert first != inbound.form_id_for(2, 'w9+a@x.test', 3)
        assert inbound.email_id_for(1, 'w9+a@x.test') == inbound.email_id_for(1, 'w9+a@x.test')
        assert inbound.email_id_for(1, 'w9+a@x.test') != inbound.email_id_for(2, 'w9+a@x.test')

    def test_a_recipient_is_not_ingested_twice(self, deliver, inbox, fake_storage):
        message = deliver(mail(inbox))
        W9InboundMessage.objects.filter(pk=message.pk).update(
            status=W9InboundMessageStatus.PENDING, next_attempt_at=None
        )
        fake_storage.seed(message.s3_key, mail(inbox))

        inbound.ingest(message.pk)

        assert W9Form.objects.count() == 1 and W9InboundEmail.objects.count() == 1

    def test_objects_written_by_a_killed_try_are_overwritten_not_orphaned(
        self, fake_storage, inbox, funded_user
    ):
        message = self.seed(fake_storage, mail(inbox))
        [leaf] = [
            a.index
            for a in inbound.mime.analyze(
                inbound.mime.parse_message(fake_storage.objects[message.s3_key]),
                allowed_types=None,
                max_file_bytes=10**9,
                min_inline_image_px=0,
                sniff=inbound.sniff.sniff_content_type,
            ).attachments
        ]
        orphan = file_key(funded_user.pk, inbound.form_id_for(message.pk, inbox, leaf))
        fake_storage.seed(orphan, b'stale')

        inbound.ingest(message.pk)

        form = the_form(message)
        assert form.file_key == orphan
        assert fake_storage.objects[orphan] != b'stale'
        assert user_objects(fake_storage, funded_user) == [orphan]


class TestFailedMessagesAreParked:
    def seed(self, fake_storage, raw: bytes) -> W9InboundMessage:
        key = f'{INBOUND_PREFIX}{uuid.uuid4()}'
        fake_storage.seed(key, raw)
        return W9InboundMessage.objects.create(s3_key=key)

    def test_a_retry_moves_the_object_back_and_the_ingest_then_works(
        self, fake_storage, inbox, django_capture_on_commit_callbacks, monkeypatch
    ):
        message = self.seed(fake_storage, mail(inbox))
        limit = inbound.MAX_RAW_BYTES
        monkeypatch.setattr(inbound, 'MAX_RAW_BYTES', 10)
        inbound.ingest(message.pk)
        message.refresh_from_db()
        assert_parked(fake_storage, message)
        parked_key = message.failed_key
        monkeypatch.setattr(inbound, 'MAX_RAW_BYTES', limit)

        with django_capture_on_commit_callbacks(execute=True):
            assert inbound.reset_message_for_retry(message)

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.DONE
        assert message.failed_key == '' and parked_key not in fake_storage.objects
        assert W9Form.objects.count() == 1

    def test_only_a_failed_message_is_reset(self, fake_storage):
        message = self.seed(fake_storage, b'raw')

        assert not inbound.reset_message_for_retry(message)

    def test_a_retry_whose_move_back_fails_changes_nothing(self, fake_storage, monkeypatch):
        message = self.seed(fake_storage, b'raw')
        parked = failed_key_for(message.s3_key)
        fake_storage.objects[parked] = fake_storage.objects.pop(message.s3_key)
        W9InboundMessage.objects.filter(pk=message.pk).update(status='failed', failed_key=parked)
        message.refresh_from_db()

        def broken(*args, **kwargs):
            raise ClientError({'Error': {'Code': 'AccessDenied', 'Message': 'x'}}, 'CopyObject')

        monkeypatch.setattr(fake_storage, 'copy_object', broken)

        assert not inbound.reset_message_for_retry(message)
        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.FAILED and message.failed_key == parked

    def test_the_failed_key_replaces_the_prefix(self):
        assert failed_key_for(f'{INBOUND_PREFIX}abc') == f'{FAILED_PREFIX}abc'
        assert failed_key_for('elsewhere/abc').startswith(FAILED_PREFIX)


class TestPoll:
    def test_a_new_key_gets_a_row_and_is_ingested(
        self, fake_storage, inbox, django_capture_on_commit_callbacks
    ):
        fake_storage.seed(f'{INBOUND_PREFIX}msg-1', mail(inbox))

        with django_capture_on_commit_callbacks(execute=True):
            inbound.poll()

        message = W9InboundMessage.objects.get(s3_key=f'{INBOUND_PREFIX}msg-1')
        assert message.status == W9InboundMessageStatus.DONE
        assert W9Form.objects.count() == 1
        assert not fake_storage.list_keys(INBOUND_PREFIX)

    def test_a_known_key_is_not_registered_twice(self, fake_storage, inbox):
        fake_storage.seed(f'{INBOUND_PREFIX}msg-1', b'raw')
        W9InboundMessage.objects.create(s3_key=f'{INBOUND_PREFIX}msg-1', queued_at=timezone.now())

        inbound.poll()

        assert W9InboundMessage.objects.count() == 1

    def test_a_done_message_whose_delete_failed_is_deleted_now(self, fake_storage):
        key = f'{INBOUND_PREFIX}msg-1'
        fake_storage.seed(key, b'raw')
        W9InboundMessage.objects.create(s3_key=key, status='done')

        inbound.poll()

        assert key not in fake_storage.objects

    def test_a_failed_message_still_listed_is_parked(self, fake_storage):
        key = f'{INBOUND_PREFIX}msg-1'
        fake_storage.seed(key, b'raw')
        message = W9InboundMessage.objects.create(s3_key=key, status='failed')

        inbound.poll()

        message.refresh_from_db()
        assert_parked(fake_storage, message)

    def test_a_pending_message_nobody_picked_up_is_queued_again(
        self, fake_storage, inbox, django_capture_on_commit_callbacks
    ):
        key = f'{INBOUND_PREFIX}msg-1'
        fake_storage.seed(key, mail(inbox))
        message = W9InboundMessage.objects.create(s3_key=key)
        W9InboundMessage.objects.filter(pk=message.pk).update(
            created_at=timezone.now() - timedelta(minutes=30)
        )

        with django_capture_on_commit_callbacks(execute=True):
            inbound.poll()

        message.refresh_from_db()
        assert message.status == W9InboundMessageStatus.DONE

    def test_a_recently_queued_message_is_not_queued_again(self, fake_storage, monkeypatch):
        key = f'{INBOUND_PREFIX}msg-1'
        fake_storage.seed(key, b'raw')
        message = W9InboundMessage.objects.create(s3_key=key, queued_at=timezone.now())
        W9InboundMessage.objects.filter(pk=message.pk).update(
            created_at=timezone.now() - timedelta(minutes=30)
        )
        queued = []
        monkeypatch.setattr(inbound, 'queue_message', queued.append)

        inbound.poll()

        assert queued == []

    def test_a_listing_over_the_batch_does_not_register_more_than_the_batch(
        self, fake_storage, monkeypatch
    ):
        monkeypatch.setattr(inbound, 'POLL_BATCH', 3)
        monkeypatch.setattr(inbound, '_requeue_due', lambda: None)
        for index in range(6):
            fake_storage.seed(f'{INBOUND_PREFIX}msg-{index}', b'raw')

        inbound.poll()

        assert W9InboundMessage.objects.count() == 3


class TestPurge:
    def old(self, key: str, *, days: int = 31, **fields) -> W9InboundMessage:
        message = W9InboundMessage.objects.create(s3_key=key, status='done', **fields)
        stamp = timezone.now() - timedelta(days=days)
        W9InboundMessage.objects.filter(pk=message.pk).update(processed_at=stamp, created_at=stamp)
        return message

    def test_an_old_done_message_without_emails_goes_with_its_object(self, fake_storage):
        message = self.old(f'{INBOUND_PREFIX}old')
        fake_storage.seed(message.s3_key, b'raw')

        assert inbound.purge_done_messages() == 1

        assert not W9InboundMessage.objects.exists()
        assert message.s3_key not in fake_storage.objects

    def test_a_recent_one_stays(self, fake_storage):
        self.old(f'{INBOUND_PREFIX}new', days=2)

        assert inbound.purge_done_messages() == 0

    def test_one_with_an_email_stays(self, deliver, inbox):
        message = deliver(mail(inbox))
        stamp = timezone.now() - timedelta(days=60)
        W9InboundMessage.objects.filter(pk=message.pk).update(processed_at=stamp)

        assert inbound.purge_done_messages() == 0
        assert W9InboundMessage.objects.filter(pk=message.pk).exists()

    def test_pending_and_failed_ones_stay(self, fake_storage):
        for status in ('pending', 'failed'):
            message = self.old(f'{INBOUND_PREFIX}{status}')
            W9InboundMessage.objects.filter(pk=message.pk).update(status=status)

        assert inbound.purge_done_messages() == 0

    def test_a_storage_error_leaves_the_rows(self, fake_storage, monkeypatch):
        self.old(f'{INBOUND_PREFIX}old')

        def broken(keys):
            raise RuntimeError('S3 is down')

        monkeypatch.setattr(fake_storage, 'delete_objects', broken)

        with pytest.raises(RuntimeError):
            inbound.purge_done_messages()
        assert W9InboundMessage.objects.count() == 1


class TestPurgeFailed:
    """A failed message is a raw email, taxpayer IDs and all: it is kept for the admin to retry for
    `FAILED_MESSAGE_RETENTION` and then deleted, object first."""

    def failed(self, fake_storage, name: str, *, days: int = 31, parked: bool = True):
        key = f'{INBOUND_PREFIX}{name}'
        message = W9InboundMessage.objects.create(s3_key=key, status='failed', attempts=3)
        stamp = timezone.now() - timedelta(days=days)
        W9InboundMessage.objects.filter(pk=message.pk).update(processed_at=stamp, created_at=stamp)
        if parked:
            parked_key = failed_key_for(key)
            fake_storage.seed(parked_key, b'raw email with a full SSN')
            W9InboundMessage.objects.filter(pk=message.pk).update(failed_key=parked_key)
        else:
            fake_storage.seed(key, b'raw')
        message.refresh_from_db()
        return message

    def test_an_old_failed_message_goes_with_its_parked_object(self, fake_storage):
        message = self.failed(fake_storage, 'old')

        assert inbound.purge_failed_messages() == 1

        assert not W9InboundMessage.objects.exists()
        assert message.failed_key not in fake_storage.objects

    def test_the_original_goes_too_when_the_move_never_finished(self, fake_storage):
        message = self.failed(fake_storage, 'half', parked=False)

        inbound.purge_failed_messages()

        assert message.s3_key not in fake_storage.objects
        assert not W9InboundMessage.objects.exists()

    def test_a_recent_failure_stays_for_a_retry(self, fake_storage):
        message = self.failed(fake_storage, 'recent', days=5)

        assert inbound.purge_failed_messages() == 0

        assert W9InboundMessage.objects.filter(pk=message.pk).exists()
        assert message.failed_key in fake_storage.objects

    def test_the_age_is_counted_from_when_it_failed(self, fake_storage):
        message = self.failed(fake_storage, 'late', days=40)
        W9InboundMessage.objects.filter(pk=message.pk).update(
            processed_at=timezone.now() - timedelta(days=2)
        )

        assert inbound.purge_failed_messages() == 0

    def test_a_row_without_a_failure_time_falls_back_to_when_it_was_created(self, fake_storage):
        message = self.failed(fake_storage, 'nostamp')
        W9InboundMessage.objects.filter(pk=message.pk).update(processed_at=None)

        assert inbound.purge_failed_messages() == 1

    def test_pending_and_done_ones_are_not_touched(self, fake_storage):
        for status in ('pending', 'done'):
            message = self.failed(fake_storage, status)
            W9InboundMessage.objects.filter(pk=message.pk).update(status=status)

        assert inbound.purge_failed_messages() == 0
        assert W9InboundMessage.objects.count() == 2

    def test_its_email_lines_go_with_it_and_the_w9s_stay(self, deliver, inbox, fake_storage):
        message = deliver(mail(inbox))
        form = the_form(message)
        stamp = timezone.now() - timedelta(days=40)
        parked = failed_key_for(message.s3_key)
        fake_storage.seed(parked, b'raw')
        W9InboundMessage.objects.filter(pk=message.pk).update(
            status='failed', processed_at=stamp, failed_key=parked
        )

        assert inbound.purge_failed_messages() == 1

        assert not W9InboundEmail.objects.exists()
        form.refresh_from_db()
        assert form.inbound_email_id is None and fake_storage.objects[form.file_key]

    def test_a_storage_error_leaves_the_rows_for_the_next_run(self, fake_storage, monkeypatch):
        self.failed(fake_storage, 'old')

        def broken(keys):
            raise RuntimeError('S3 is down')

        monkeypatch.setattr(fake_storage, 'delete_objects', broken)

        with pytest.raises(RuntimeError):
            inbound.purge_failed_messages()
        assert W9InboundMessage.objects.count() == 1

    def test_it_works_in_batches(self, fake_storage, monkeypatch):
        monkeypatch.setattr(inbound, 'PURGE_BATCH', 2)
        for index in range(5):
            self.failed(fake_storage, f'm{index}')

        assert inbound.purge_failed_messages() == 5
        assert not fake_storage.objects

    def test_a_message_retried_meanwhile_is_not_deleted(self, fake_storage, monkeypatch):
        message = self.failed(fake_storage, 'retried')
        real = fake_storage.delete_objects

        def retried_then_delete(keys):
            W9InboundMessage.objects.filter(pk=message.pk).update(status='pending')
            return real(keys)

        monkeypatch.setattr(fake_storage, 'delete_objects', retried_then_delete)

        assert inbound.purge_failed_messages() == 0
        assert W9InboundMessage.objects.filter(pk=message.pk).exists()


def test_uploads_still_work_with_the_cap_in_place(funded_user):
    ticket = uploads.start_upload(
        funded_user, 'a.pdf', 10, 'application/pdf', _checksum(b'0123456789')
    )

    assert ticket.form.source == FormSource.UPLOAD
    assert get_account(funded_user).intake_count == 1


def test_a_refused_upload_does_not_take_a_slot(funded_user):
    with pytest.raises(ValidationError):
        uploads.start_upload(funded_user, 'a.exe', 10, 'application/x-msdownload', _checksum(b'x'))

    assert get_account(funded_user).intake_count == 0
