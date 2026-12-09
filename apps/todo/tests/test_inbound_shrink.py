"""Images emailed to a task follow the account's "Shrink new images" setting (issue #403)."""

import uuid

import pytest

from apps.receipts.tests.emails import Attachment as MailAttachment
from apps.receipts.tests.emails import Ses, build_email

from ..models import Attachment, InboundMessage, TodoAccount
from ..services import get_account, inbound, shrinking
from ..services.accounts import inbox_address_for
from ..services.storage import INBOUND_PREFIX
from .shrink_support import big_png, small_png

pytestmark = [pytest.mark.django_db, pytest.mark.unit, pytest.mark.auto_shrink]


@pytest.fixture
def inbox(funded_user) -> str:
    return inbox_address_for(funded_user)


@pytest.fixture
def deliver(fake_storage, django_capture_on_commit_callbacks):
    def _deliver(raw: bytes) -> InboundMessage:
        key = f'{INBOUND_PREFIX}{uuid.uuid4()}'
        fake_storage.seed(key, raw)
        message = InboundMessage.objects.create(s3_key=key)
        with django_capture_on_commit_callbacks(execute=True):
            inbound.ingest(message.pk)
        message.refresh_from_db()
        return message

    return _deliver


def mail(inbox: str, *attachments: MailAttachment) -> bytes:
    return build_email(
        subject='Whiteboard',
        text='See attached.',
        ses=Ses(recipient=inbox),
        attachments=list(attachments),
    )


def photo(name: str, data: bytes) -> MailAttachment:
    return MailAttachment(name, data, 'image', 'png')


class TestEmailedImages:
    def test_a_big_image_is_shrunk_by_default(self, deliver, inbox, funded_user, fake_storage):
        deliver(mail(inbox, photo('board.png', big_png())))

        attachment = Attachment.objects.get()
        assert attachment.shrink_requested is True
        assert attachment.shrink['state'] == shrinking.SHRUNK
        assert attachment.filename == 'board.webp'
        assert attachment.kept_filename == 'board.png'
        assert attachment.kept_file_key in fake_storage.objects
        stored = get_account(funded_user).stored_bytes
        assert stored == attachment.size_bytes + attachment.kept_size_bytes

    def test_a_small_image_is_kept_as_it_is(self, deliver, inbox):
        deliver(mail(inbox, photo('tiny.png', small_png())))

        attachment = Attachment.objects.get()
        assert attachment.shrink['state'] == shrinking.KEPT
        assert attachment.filename == 'tiny.png'

    def test_with_the_setting_off_nothing_is_shrunk(self, deliver, inbox, funded_user):
        TodoAccount.objects.filter(pk=funded_user.pk).update(shrink_new_images=False)

        deliver(mail(inbox, photo('board.png', big_png())))

        attachment = Attachment.objects.get()
        assert attachment.shrink_requested is False
        assert attachment.shrink == {}
        assert attachment.filename == 'board.png'

    def test_a_file_that_is_not_an_image_is_not_queued(self, deliver, inbox):
        from apps.receipts.tests.emails import pdf

        deliver(mail(inbox, pdf('contract.pdf')))

        attachment = Attachment.objects.get()
        assert attachment.shrink_requested is True and attachment.shrink == {}

    def test_it_is_not_in_the_task_activity_log(self, deliver, inbox):
        from ..models import EventKind, TaskEvent

        deliver(mail(inbox, photo('board.png', big_png())))

        kinds = set(TaskEvent.objects.values_list('kind', flat=True))
        assert EventKind.ATTACHMENT_ADDED in kinds
        assert all('shrink' not in kind for kind in kinds)
        # One entry for the file: shrinking it adds none (and does not rename it in the log).
        assert TaskEvent.objects.filter(kind=EventKind.ATTACHMENT_ADDED).count() == 1
        assert not TaskEvent.objects.filter(kind=EventKind.ATTACHMENT_RENAMED).exists()
