"""A whole taxpayer ID in words somebody else typed (a file's name, an email's subject, a vendor's
name) is masked wherever W-9 Tracker shows it: the website, the API (see `test_api_*.py`) and the
exports agree, and what is stored is untouched."""

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.w9.models import (
    W9Form,
    W9InboundEmail,
    W9InboundEmailStatus,
    W9InboundMessage,
    W9ShareDownload,
)
from apps.w9.services.tin import redact_filename

from .share_support import code_mail, code_of, make_share, sent_mail  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HOSTILE_NAME = 'w9_EIN_12-3456789 and 123-45-6789.pdf'
MASKED_NAME = 'w9_EIN_••6789 and ••6789.pdf'


def leaked(content: str) -> bool:
    return '3456789' in content or '45-6789' in content


class TestRedactFilename:
    @pytest.mark.parametrize(
        ('name', 'expected'),
        [
            (HOSTILE_NAME, MASKED_NAME),
            ('12-3456789.pdf', '••6789.pdf'),
            ('123456789.HEIC', '••6789.HEIC'),
            ('no number.pdf', 'no number.pdf'),
            ('ZIP 78701-1234 and 512-555-0100.png', 'ZIP 78701-1234 and 512-555-0100.png'),
            ('README', 'README'),
            ('.env', '.env'),
            ('', ''),
        ],
    )
    def test_masks_the_stem_and_keeps_the_extension(self, name, expected):
        assert redact_filename(name) == expected


class TestModel:
    def test_safe_names_and_the_display_name_fallbacks(self, make_w9, make_ready):
        bare = make_w9(original_filename=HOSTILE_NAME, legal_name='')
        assert bare.safe_filename == MASKED_NAME
        assert bare.safe_vendor_name == ''
        assert bare.display_name == MASKED_NAME  # the file's name is the last resort

        filed = make_ready('', vendor='Store 12-3456789')
        assert filed.safe_vendor_name == 'Store ••6789'
        assert filed.display_name == 'Store ••6789'
        assert W9Form.objects.get(pk=filed.pk).vendor.name == 'Store 12-3456789'  # as stored


class TestWebsitePages:
    def test_the_detail_page_masks_the_file_name_and_the_title(self, web, make_w9):
        form = make_w9(original_filename=HOSTILE_NAME, legal_name='')

        content = web.get(reverse('w9:detail', args=[form.pk])).content.decode()

        assert MASKED_NAME in content and not leaked(content)

    def test_the_lists_and_the_trash_mask_a_vendor_name(self, web, make_ready):
        make_ready('Store LLC', vendor='Store 12-3456789')
        gone = make_ready('Old LLC', vendor='Old 123-45-6789')
        W9Form.objects.filter(pk=gone.pk).update(deleted_at=timezone.now())

        dashboard = web.get(reverse('w9:dashboard'), {'tab': 'all'}).content.decode()
        trash = web.get(reverse('w9:trash')).content.decode()

        assert 'Store ••6789' in dashboard and not leaked(dashboard)
        assert 'Old ••6789' in trash and not leaked(trash)

    def test_the_settings_page_masks_an_emails_subject_and_note(self, web, funded_user):
        message = W9InboundMessage.objects.create(s3_key='w9/inbound/x')
        W9InboundEmail.objects.create(
            user=funded_user,
            message=message,
            recipient='w9+x@ziptrigo.com',
            from_address='vendor@acme.com',
            subject='W-9 for EIN 12-3456789',
            note='kept w9 123456789.pdf',
            status=W9InboundEmailStatus.NO_ATTACHMENT,
        )

        content = web.get(reverse('w9:settings')).content.decode()

        assert 'W-9 for EIN ••6789' in content and 'kept w9 ••6789.pdf' in content
        assert not leaked(content)
        assert W9InboundEmail.objects.get().subject == 'W-9 for EIN 12-3456789'

    def test_a_share_masks_its_labels_for_the_owner_and_the_reader(
        self, web, funded_user, make_ready, code_mail, django_capture_on_commit_callbacks
    ):
        form = make_ready('Store LLC', vendor='Store 12-3456789')
        share = make_share(funded_user, [form], ['books@harbor-cpa.com'])
        W9ShareDownload.objects.create(
            share=share, form=form, email='books@harbor-cpa.com', label='w9 123-45-6789.pdf'
        )

        owner_page = web.get(reverse('w9:share', args=[share.pk])).content.decode()

        assert 'Store ••6789' in owner_page and 'w9 ••6789.pdf' in owner_page
        assert not leaked(owner_page)

        reader = Client()
        with django_capture_on_commit_callbacks(execute=True):
            reader.post(reverse('w9s:code', args=[share.code]), {'email': 'books@harbor-cpa.com'})
        reader.post(
            reverse('w9s:verify', args=[share.code]),
            {'email': 'books@harbor-cpa.com', 'code': code_of(code_mail[-1])},
        )
        reader_page = reader.get(reverse('w9s:page', args=[share.code])).content.decode()

        assert 'Store ••6789' in reader_page and not leaked(reader_page)

    def test_the_share_dialog_masks_a_vendor_name(self, web, make_ready):
        form = make_ready('Store LLC', vendor='Store 12-3456789')

        content = web.get(
            reverse('w9:share-new'), {'ids': [str(form.pk)]}, HTTP_HX_REQUEST='true'
        ).content.decode()

        assert 'Store ••6789' in content and not leaked(content)
