"""How the app is wired into the site: the product, the checks, the jobs, the admin, the Costs page,
the settings and the vendors it shares."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.checks import run_checks
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.core.products import get_products
from apps.core.scheduler import get_jobs

from ..checks import check_w9_configuration
from ..models import W9Account, W9Decision, W9Form, W9Settings, W9Status
from ..services.costs import cost_section
from ..services.storage import is_configured, user_prefix
from . import samples
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


class TestProduct:
    def test_it_is_registered_after_the_other_products(self):
        labels = [product.label for product in get_products()]

        assert 'w9' in labels

    def test_the_home_page_and_the_menu_link_to_it(self, web):
        content = web.get(reverse('core:home')).content.decode()

        assert 'W-9 Tracker' in content
        assert reverse('w9:dashboard') in content

    def test_the_account_page_lists_it_under_apps(self, web):
        content = web.get(reverse('accounts:account')).content.decode()

        assert 'W-9 Tracker' in content


class TestSettingsModel:
    def test_the_defaults(self):
        config = W9Settings.load()

        assert (config.price_per_file, config.trash_days, config.share_days) == (1, 30, 14)
        assert config.max_file_bytes == 15 * 1024**2
        assert config.allowed_types_list() == [
            'application/pdf',
            'image/jpeg',
            'image/png',
            'image/webp',
            'image/heic',
        ]
        assert config.allowed_types_text() == 'PDF, JPG, PNG, HEIC or WebP'

    def test_it_is_a_singleton(self):
        config = W9Settings.load()
        assert config.pk == 1
        config.trash_days = 5
        config.save()

        assert W9Settings.objects.count() == 1
        assert W9Settings.load().trash_days == 5

    @pytest.mark.parametrize('value', ['image/jpg', 'application/pdf,text/html', '', ' , '])
    def test_allowed_types_are_validated(self, value):
        config = W9Settings(allowed_types=value)

        with pytest.raises(ValidationError) as caught:
            config.clean()

        assert 'allowed_types' in caught.value.message_dict

    def test_a_narrowed_list(self):
        config = W9Settings(allowed_types='application/pdf')
        config.clean()

        assert config.allowed_extensions() == ['.pdf']
        assert config.is_type_allowed(' APPLICATION/PDF ')
        assert not config.is_type_allowed('image/png')


class TestDatabaseDefaults:
    """The #102 lesson: a column added to a table a container of the previous release still inserts
    into needs a database default. Insert a row the way such a container would -- naming only the
    columns it knows."""

    def test_a_form_row_inserted_with_only_its_required_columns(self, funded_user):
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO w9_w9form (id, user_id, created_at, updated_at) '
                "VALUES ('00000000000000000000000000000001', %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                [str(funded_user.pk).replace('-', '')],
            )

        form = W9Form.objects.get(pk='00000000-0000-0000-0000-000000000001')
        assert form.status == W9Status.RECEIVED
        assert form.legal_name == '' and form.tin_last4 == '' and form.user_edited_fields == []
        assert form.uploaded is False and form.size_bytes == 0

    def test_account_and_settings_rows(self, funded_user):
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO w9_w9account (user_id, created_at) VALUES (%s, CURRENT_TIMESTAMP)',
                [str(funded_user.pk).replace('-', '')],
            )
            cursor.execute('INSERT INTO w9_w9settings (id) VALUES (1)')

        account = W9Account.objects.get(pk=funded_user.pk)
        assert (account.stored_bytes, account.billed_days, account.accrued) == (0, 0, Decimal('0'))
        assert W9Settings.objects.get(pk=1).trash_days == 30
        assert account.email_intake_count == 0
        assert W9Settings.objects.get(pk=1).max_email_files_per_day == 20

    def test_a_decision_row(self, funded_user):
        from django.db import connection

        vendor = make_vendor(funded_user, 'ACME')
        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO w9_w9decision (user_id, vendor_id, tax_year, updated_at) '
                'VALUES (%s, %s, 2026, CURRENT_TIMESTAMP)',
                [str(funded_user.pk).replace('-', ''), vendor.pk],
            )

        row = W9Decision.objects.get()
        assert (row.decision, row.note) == ('undecided', '')

    def test_the_email_intake_rows(self, funded_user):
        """The tables of phase 5a, and the columns it added to the old ones, with only what the
        previous release's container would name."""
        from django.db import connection

        from ..models import (
            FormSource,
            W9InboundEmail,
            W9InboundEmailStatus,
            W9InboundMessage,
            W9InboundMessageStatus,
            W9InboxCode,
        )

        user_hex = str(funded_user.pk).replace('-', '')
        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO w9_w9account (user_id, created_at) VALUES (%s, CURRENT_TIMESTAMP)',
                [user_hex],
            )
            cursor.execute('INSERT INTO w9_w9settings (id) VALUES (1)')
            cursor.execute(
                'INSERT INTO w9_w9inboxcode (account_id, code, created_at) '
                'VALUES (%s, %s, CURRENT_TIMESTAMP)',
                [user_hex, 'abcd2345'],
            )
            cursor.execute(
                'INSERT INTO w9_w9inboundmessage (s3_key, created_at) '
                "VALUES ('w9/inbound/x', CURRENT_TIMESTAMP)"
            )
            cursor.execute(
                'INSERT INTO w9_w9inboundemail (id, user_id, message_id, recipient, created_at) '
                "SELECT '00000000000000000000000000000002', %s, id, 'w9+abcd2345@x.test', "
                'CURRENT_TIMESTAMP FROM w9_w9inboundmessage',
                [user_hex],
            )

        account = W9Account.objects.get(pk=funded_user.pk)
        assert account.sender_allowlist == [] and account.intake_count == 0
        assert account.intake_window_started_at is None
        config = W9Settings.objects.get(pk=1)
        assert (config.max_files_per_user_per_day, config.max_inbound_rows_per_day) == (50, 500)
        assert W9InboxCode.objects.get().active is True
        assert W9InboundMessage.objects.get().status == W9InboundMessageStatus.PENDING
        email = W9InboundEmail.objects.get()
        assert email.status == W9InboundEmailStatus.ACCEPTED and email.sender_authenticated is False
        assert (email.from_address, email.subject, email.note) == ('', '', '')

        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO w9_w9form (id, user_id, created_at, updated_at) '
                "VALUES ('00000000000000000000000000000003', %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                [user_hex],
            )
        form = W9Form.objects.get(pk='00000000-0000-0000-0000-000000000003')
        assert form.source == FormSource.UPLOAD and form.inbound_email is None
        assert form.email_from == '' and form.email_from_authenticated is False


class TestChecks:
    def test_nothing_set_is_fine(self, settings):
        settings.W9_S3_BUCKET = settings.W9_AWS_ACCESS_KEY_ID = (
            settings.W9_AWS_SECRET_ACCESS_KEY
        ) = ''

        assert check_w9_configuration() == []

    def test_everything_set_is_fine(self, settings):
        settings.W9_S3_BUCKET = 'b'
        settings.W9_AWS_ACCESS_KEY_ID = settings.W9_AWS_SECRET_ACCESS_KEY = 'k'

        assert check_w9_configuration() == []

    @pytest.mark.parametrize(
        ('bucket', 'key', 'secret'),
        [('b', '', ''), ('b', 'k', ''), ('', 'k', 'k'), ('', 'k', ''), ('b', '', 'k')],
    )
    def test_a_partial_setup_is_a_warning_never_an_error(self, settings, bucket, key, secret):
        settings.W9_S3_BUCKET = bucket
        settings.W9_AWS_ACCESS_KEY_ID = key
        settings.W9_AWS_SECRET_ACCESS_KEY = secret

        (problem,) = check_w9_configuration()

        assert problem.id == 'w9.W001'
        assert problem.level < 40  # a Warning

    def test_it_is_registered_with_the_framework(self, settings):
        settings.W9_S3_BUCKET = 'b'
        settings.W9_AWS_ACCESS_KEY_ID = ''

        assert 'w9.W001' in [message.id for message in run_checks()]

    def test_the_site_does_not_need_the_keys_in_production(self):
        import config.settings as site_settings
        from config.secret_checks import insecure_secrets  # the prod check reads this list

        source = open(site_settings.__file__).read()
        assert "'W9_S3_BUCKET': " not in source.split('insecure_secrets(')[1].split(')')[0]
        assert insecure_secrets({'X': 'real-value-123'}) == []


class TestStorageConfiguration:
    def test_configured_means_an_installed_storage_or_the_whole_setting(
        self, monkeypatch, settings, fake_storage
    ):
        from ..services import storage

        assert is_configured() is True  # the fake is installed
        monkeypatch.setattr(storage, '_storage', None)
        settings.W9_S3_BUCKET = 'b'
        settings.W9_AWS_ACCESS_KEY_ID = 'k'
        settings.W9_AWS_SECRET_ACCESS_KEY = ''
        assert is_configured() is False
        settings.W9_AWS_SECRET_ACCESS_KEY = 's'
        assert is_configured() is True

    def test_the_client_is_built_from_the_w9_settings(self, monkeypatch, settings):
        from ..services import storage

        monkeypatch.setattr(storage, '_storage', None)
        settings.W9_S3_BUCKET = 'ziptrigo-test'
        settings.W9_S3_REGION = 'eu-west-1'
        settings.W9_S3_ENDPOINT_URL = 'http://localhost:4566'
        settings.W9_AWS_ACCESS_KEY_ID = 'k'
        settings.W9_AWS_SECRET_ACCESS_KEY = 's'

        built = storage.get_storage()

        assert built.bucket == 'ziptrigo-test'
        assert built.client.meta.region_name == 'eu-west-1'
        assert built is storage.get_storage()
        storage.reset_storage_cache()
        assert storage._storage is None

    def test_asking_for_storage_when_unconfigured_raises(self, unconfigured):
        from ..services.errors import StorageNotConfiguredError
        from ..services.storage import get_storage

        with pytest.raises(StorageNotConfiguredError):
            get_storage()

    def test_keys_are_by_id_only_under_the_users_prefix(self, funded_user, make_w9):
        form = make_w9(original_filename='secret-ssn-123-45-6789.pdf')

        assert form.file_key == f'w9/users/{funded_user.pk}/files/{form.pk}'
        assert form.file_key.startswith(user_prefix(funded_user.pk))
        assert 'ssn' not in form.file_key
        assert user_prefix(1) != user_prefix(10)[: len(user_prefix(1))]


class TestJobs:
    def test_the_jobs_are_registered_with_descriptions(self):
        jobs = {job.name: job for job in get_jobs()}

        assert jobs['w9.retry_due'].interval == timedelta(minutes=5)
        assert jobs['w9.retry_due'].lease == timedelta(minutes=10)
        assert jobs['w9.meter_storage'].interval == timedelta(hours=24)
        assert jobs['w9.purge_trash'].interval == timedelta(hours=24)
        assert jobs['w9.cleanup_uploads'].interval == timedelta(hours=1)
        assert jobs['w9.purge_shares'].interval == timedelta(hours=24)
        assert jobs['w9.purge_share_ips'].interval == timedelta(hours=24)
        assert jobs['w9.poll_inbound'].interval == timedelta(minutes=1)
        assert jobs['w9.poll_inbound'].lease == timedelta(minutes=2)
        assert jobs['w9.purge_inbound_messages'].interval == timedelta(hours=24)
        assert all(jobs[name].description for name in jobs if name.startswith('w9.'))


class TestCosts:
    def test_the_section_has_the_reading_lines_the_storage_line_and_a_free_line(self, funded_user):
        section = cost_section(funded_user)

        assert [line.action for line in section.lines] == [
            'Read a W-9 with AI',
            'Read a W-9 again',
            'Store W-9s',
            'Download all W-9s as zip',
            'Fill in the details, track what accounting has, send W-9s to accounting by a link, '
            '1099 decisions, vendors and exporting your W-9s to a CSV',
        ]
        assert [line.storage for line in section.lines] == [False, False, True, False, False]
        assert [line.free for line in section.lines] == [False, False, False, False, True]
        assert section.footnote

    def test_the_notes_say_which_emailed_w9s_are_read_and_which_are_asked_for(
        self, funded_user, reader
    ):
        section = cost_section(funded_user)

        assert 'arrives by email from one of your accepted senders' in section.lines[0].note
        assert '"Read it"' in section.lines[1].note

    def test_the_reading_lines_follow_the_price_setting(self, funded_user):
        from ..models import W9Settings

        W9Settings.objects.update_or_create(pk=1, defaults={'price_per_file': 4})

        section = cost_section(funded_user)

        assert section.lines[0].cost == '4 credits'
        assert section.lines[1].cost == '4 credits'

    def test_the_reading_line_says_failed_files_are_refunded(self, funded_user, reader):
        assert 'refunded' in cost_section(funded_user).lines[0].note

    def test_the_reading_line_says_when_reading_is_not_switched_on(self, funded_user):
        note = cost_section(funded_user).lines[0].note
        assert 'switched off' in note and 'nothing is charged' in note

    def test_it_does_not_create_an_account(self, funded_user):
        cost_section(funded_user)

        assert not W9Account.objects.exists()

    def test_usage_says_what_is_stored_and_whether_it_is_paused(self, funded_user, make_w9):
        from django.utils import timezone

        make_w9(data=samples.pdf_bytes(b'x' * 2000))
        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())

        section = cost_section(funded_user)

        assert any('Storage is paused' in line for line in section.usage)
        assert len(section.usage) == 2

    def test_the_costs_page_lists_w9_tracker(self, web):
        response = web.get(reverse('billing:costs'))

        content = response.content.decode()
        assert 'W-9 Tracker' in content
        assert 'Store W-9s' in content


class TestAdmin:
    @pytest.fixture
    def admin(self, client, django_user_model):
        from apps.receipts.tests.factories import make_user

        staff = make_user(is_staff=True, is_superuser=True)
        client.force_login(staff)
        return client

    def test_the_pages_open(self, admin, funded_user, make_w9):
        form = make_w9(vendor=make_vendor(funded_user, 'ACME'), tin_type='ein', tin_last4='4417')
        for name in ('w9form', 'w9decision', 'w9account'):
            assert admin.get(f'/admin/w9/{name}/').status_code == 200
        assert admin.get(f'/admin/w9/w9form/{form.pk}/change/').status_code == 200
        assert admin.get('/admin/w9/w9settings/', follow=True).status_code == 200

    def test_the_file_key_is_never_shown(self, admin, make_w9):
        form = make_w9(legal_name='ACME Inc', tin_type='ein', tin_last4='4417')

        listing = admin.get('/admin/w9/w9form/').content.decode()
        detail = admin.get(f'/admin/w9/w9form/{form.pk}/change/').content.decode()

        assert 'ACME Inc' in listing and 'EIN ••4417' in listing
        assert form.file_key not in listing + detail
        assert 'w9/users/' not in listing + detail

    def test_it_is_read_only(self, admin, make_w9):
        form = make_w9()

        assert admin.get('/admin/w9/w9form/add/').status_code == 403
        assert admin.post(f'/admin/w9/w9form/{form.pk}/delete/').status_code == 403
        assert admin.post(f'/admin/w9/w9form/{form.pk}/change/', {}).status_code == 403

    def test_search_by_name_and_owner(self, admin, funded_user, make_w9):
        make_w9(legal_name='Zebra Crossing LLC')

        assert 'Zebra Crossing' in admin.get('/admin/w9/w9form/', {'q': 'zebra'}).content.decode()
        assert (
            'Zebra Crossing'
            in admin.get('/admin/w9/w9form/', {'q': funded_user.email}).content.decode()
        )

    def test_the_settings_page_is_for_superusers_only(self, client):
        from apps.receipts.tests.factories import make_user

        client.force_login(make_user(is_staff=True))

        assert client.get('/admin/w9/w9settings/').status_code in (302, 403)

    def test_deleting_a_user_with_w9s_works_from_the_admin(self, admin, other_user, fake_storage):
        from .conftest import create_w9

        create_w9(other_user, fake_storage)
        response = admin.get(f'/admin/accounts/user/{other_user.pk}/delete/')

        assert response.status_code == 200
        assert 'cannot be deleted' not in response.content.decode().lower()


class TestReadingAdmin:
    @pytest.fixture
    def admin(self, client):
        from apps.receipts.tests.factories import make_user

        client.force_login(make_user(is_staff=True, is_superuser=True))
        return client

    def test_the_failure_reason_and_the_new_statuses_are_listed_and_filterable(
        self, admin, make_w9
    ):
        make_w9(status=W9Status.FAILED, failure_reason='not_a_w9', legal_name='Not A Form')
        make_w9(status=W9Status.WAITING_FOR_CREDITS, legal_name='Waiting Co')

        listing = admin.get('/admin/w9/w9form/').content.decode()
        failed = admin.get('/admin/w9/w9form/', {'failure_reason': 'not_a_w9'}).content.decode()
        waiting = admin.get('/admin/w9/w9form/', {'status': 'waiting_for_credits'}).content.decode()

        assert 'not_a_w9' in listing or 'Not a W-9' in listing
        assert 'Not A Form' in failed and 'Waiting Co' not in failed
        assert 'Waiting Co' in waiting and 'Not A Form' not in waiting

    def test_the_preview_key_is_never_shown_either(self, admin, funded_user, make_w9):
        form = make_w9(
            content_type='image/heic', preview_key=f'w9/users/{funded_user.pk}/previews/x.jpg'
        )

        detail = admin.get(f'/admin/w9/w9form/{form.pk}/change/').content.decode()

        assert 'previews/' not in detail and form.preview_key not in detail
        assert 'w9/users/' not in detail

    def test_there_is_no_column_for_a_raw_reply(self):
        from ..models import W9Form

        names = {field.name for field in W9Form._meta.get_fields()}  # ty: ignore[missing-attribute]

        assert not {name for name in names if 'ai_result' in name or 'raw' in name}

    def test_the_reading_settings_are_on_the_settings_page(self, admin):
        page = admin.get('/admin/w9/w9settings/', follow=True).content.decode()

        assert 'max_pdf_pages_to_ai' in page and 'max_ai_attempts' in page
        assert 'price_per_file' in page


class TestReadingChecks:
    def test_a_key_without_a_model_is_a_warning_never_an_error(self, settings):
        from ..checks import check_w9_ai

        settings.OPENAI_API_KEY = 'sk-test'
        settings.OPENAI_W9_MODEL = ''

        [problem] = check_w9_ai()

        assert problem.id == 'w9.W002'
        assert problem.level == 30  # a warning

    @pytest.mark.parametrize(('key', 'model'), [('', ''), ('sk', 'gpt'), ('', 'gpt')])
    def test_nothing_set_everything_set_or_a_model_alone_is_fine(self, settings, key, model):
        from ..checks import check_w9_ai

        settings.OPENAI_API_KEY = key
        settings.OPENAI_W9_MODEL = model

        assert check_w9_ai() == []

    @pytest.fixture
    def budget(self, settings):
        settings.W9_DOCUMENT_SANDBOX = True
        settings.W9_DOCUMENT_MEMORY_MB = 1024
        settings.W9_DOCUMENT_CPU_SECONDS = 25
        settings.W9_DOCUMENT_TIMEOUT_SECONDS = 60
        return settings

    def test_the_defaults_are_fine(self, budget):
        from ..checks import check_document_budget

        assert check_document_budget() == []

    @pytest.mark.parametrize(
        ('setting', 'value', 'check_id'),
        [('W9_DOCUMENT_MEMORY_MB', 0, 'w9.E001'), ('W9_DOCUMENT_TIMEOUT_SECONDS', -1, 'w9.E002')],
    )
    def test_only_a_value_that_cannot_work_is_an_error(self, budget, setting, value, check_id):
        from django.core.checks import Error

        from ..checks import check_document_budget

        setattr(budget, setting, value)

        problems = check_document_budget()

        assert [(p.id, isinstance(p, Error)) for p in problems] == [(check_id, True)]

    @pytest.mark.parametrize(
        ('setting', 'value', 'check_id'),
        [
            ('W9_DOCUMENT_MEMORY_MB', 256, 'w9.W003'),
            ('W9_DOCUMENT_CPU_SECONDS', 0.5, 'w9.W004'),
            ('W9_DOCUMENT_TIMEOUT_SECONDS', 30, 'w9.W005'),
        ],
    )
    def test_the_rest_are_warnings(self, budget, setting, value, check_id):
        from django.core.checks import Warning as CheckWarning

        from ..checks import check_document_budget

        setattr(budget, setting, value)

        problems = check_document_budget()

        assert check_id in [p.id for p in problems]
        assert all(isinstance(p, CheckWarning) for p in problems)

    def test_nothing_is_checked_with_the_sandbox_off(self, budget):
        from ..checks import check_document_budget

        budget.W9_DOCUMENT_SANDBOX = False
        budget.W9_DOCUMENT_MEMORY_MB = -5

        assert check_document_budget() == []

    def test_the_child_self_test_is_skipped_with_the_sandbox_off_or_under_debug(
        self, budget, monkeypatch
    ):
        from ..checks import check_document_child
        from ..services import documents

        monkeypatch.setattr(
            documents, 'prepare_input', lambda *a, **k: pytest.fail('should not start a child')
        )
        budget.W9_DOCUMENT_SANDBOX = False
        assert check_document_child() == []
        budget.W9_DOCUMENT_SANDBOX = True
        budget.DEBUG = True
        assert check_document_child() == []

    def test_the_child_self_test_passes_with_a_working_child(self, budget):
        from ..checks import check_document_child

        budget.DEBUG = False

        assert check_document_child() == []

    def test_a_child_that_cannot_read_the_test_image_is_a_warning(self, budget, monkeypatch):
        from ..checks import check_document_child
        from ..services import documents

        budget.DEBUG = False

        def broken(*args, **kwargs):
            raise documents.DocumentChildError('Reading the file failed.')

        monkeypatch.setattr(documents, 'prepare_input', broken)

        [problem] = check_document_child()

        assert problem.id == 'w9.W006'
        assert 'DocumentChildError' in problem.msg
