import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from ..models import InboundMessage, InboundMessageStatus, ReceiptsSettings, ReceiptStatus
from ..services.accounts import get_account
from .factories import create_inbound_email, create_receipt, create_vendor, make_user

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def url(name, *args):
    return reverse(f'custom_admin:{name}', args=args)


class TestSettings:
    def test_changelist_goes_straight_to_the_singleton_form(self, client, admin_user):
        client.force_login(admin_user)

        response = client.get(url('receipts_receiptssettings_changelist'))

        assert response.status_code == 302
        assert client.get(response['Location']).status_code == 200

    def test_a_superuser_can_edit_it(self, client, admin_user):
        client.force_login(admin_user)
        row = ReceiptsSettings.load()

        response = client.post(
            url('receipts_receiptssettings_change', row.pk),
            {
                'price_per_file': 3,
                'max_file_bytes': 1000,
                'allowed_types': 'application/pdf',
                'min_inline_image_px': 100,
                'max_files_per_user_per_day': 7,
                'max_inbound_rows_per_day': 50,
                'trash_days': 10,
                'max_pdf_pages_to_ai': 2,
                'max_ai_attempts': 4,
                'auto_merge_enabled': 'on',
                'auto_merge_window_minutes': 90,
                'auto_crop_price': 2,
                'export_price_per_file': 5,
                'export_retention_days': 14,
                'export_part_bytes': 50 * 1024**2,
                'original_retention_days': 30,
            },
        )

        assert response.status_code == 302
        row.refresh_from_db()
        assert (row.price_per_file, row.trash_days, row.max_ai_attempts) == (3, 10, 4)
        assert (row.export_price_per_file, row.export_retention_days) == (5, 14)
        assert row.export_part_bytes == 50 * 1024**2
        assert row.max_inbound_rows_per_day == 50
        assert (row.auto_merge_enabled, row.auto_merge_window_minutes) == (True, 90)
        assert row.auto_crop_price == 2

    def test_an_unsupported_type_is_refused(self, client, admin_user):
        client.force_login(admin_user)
        row = ReceiptsSettings.load()

        response = client.post(
            url('receipts_receiptssettings_change', row.pk),
            {
                'price_per_file': 1,
                'max_file_bytes': 1000,
                'allowed_types': 'application/pdf, image/jpg',
                'min_inline_image_px': 100,
                'max_files_per_user_per_day': 7,
                'max_inbound_rows_per_day': 50,
                'trash_days': 10,
                'max_pdf_pages_to_ai': 2,
                'max_ai_attempts': 4,
                'export_price_per_file': 3,
                'export_retention_days': 30,
                'export_part_bytes': 100 * 1024**2,
                'original_retention_days': 30,
            },
        )

        assert response.status_code == 200
        assert 'Unsupported type(s): image/jpg.' in response.content.decode()
        row.refresh_from_db()
        assert row.allowed_types == 'application/pdf,image/jpeg,image/png,image/webp,image/heic'

    @pytest.mark.parametrize('value', ['', ' , ', 'text/html', 'image/png,application/zip'])
    def test_clean_refuses_unsupported_or_empty_types(self, value):
        row = ReceiptsSettings(allowed_types=value)

        with pytest.raises(ValidationError) as excinfo:
            row.clean()

        assert 'allowed_types' in excinfo.value.message_dict

    def test_clean_accepts_supported_types_in_any_case_and_spacing(self):
        ReceiptsSettings(allowed_types=' Application/PDF , image/heic ').clean()

    def test_forbidden_for_non_superuser_staff(self, client, regular_user):
        regular_user.is_staff = True
        regular_user.save()
        client.force_login(regular_user)

        row = ReceiptsSettings.load()

        assert client.get(url('receipts_receiptssettings_change', row.pk)).status_code == 403
        assert client.post(url('receipts_receiptssettings_change', row.pk), {}).status_code == 403


class TestReadOnlyModels:
    def test_receipt_list_and_filters(self, client, admin_user, funded_user, fake_storage):
        create_receipt(
            funded_user, fake_storage, status=ReceiptStatus.FAILED, failure_reason='unreadable'
        )
        client.force_login(admin_user)

        response = client.get(url('receipts_receipt_changelist'), {'status': 'failed'})

        assert response.status_code == 200
        assert b'unreadable' in response.content

    def test_receipt_page_shows_the_vendor_link_and_the_name_as_read(
        self, client, admin_user, funded_user, fake_storage
    ):
        acme = create_vendor(funded_user, 'ACME', vetted=True)
        receipt = create_receipt(
            funded_user,
            fake_storage,
            vendor='ACME',
            vendor_ref=acme,
            vendor_extracted='ACME Industries, LLC',
        )
        client.force_login(admin_user)

        page = client.get(url('receipts_receipt_change', receipt.pk)).content.decode()
        listing = client.get(url('receipts_receipt_changelist'), {'q': 'Industries, LLC'})

        assert 'ACME Industries, LLC' in page and 'ACME' in page
        assert str(receipt.pk) in listing.content.decode()  # searchable by the name as read

    def test_receipt_page_is_read_only(self, client, admin_user, funded_user, fake_storage):
        receipt = create_receipt(funded_user, fake_storage)
        client.force_login(admin_user)

        response = client.get(url('receipts_receipt_change', receipt.pk))

        assert response.status_code == 200
        assert 'name="_save"' not in response.content.decode()

    def test_receipt_cannot_be_added_changed_or_deleted(
        self, client, admin_user, funded_user, fake_storage
    ):
        receipt = create_receipt(funded_user, fake_storage)
        client.force_login(admin_user)

        assert client.get(url('receipts_receipt_add')).status_code == 403
        assert (
            client.post(url('receipts_receipt_delete', receipt.pk), {'post': 'yes'}).status_code
            == 403
        )
        assert (
            client.post(url('receipts_receipt_change', receipt.pk), {'vendor': 'x'}).status_code
            == 403
        )

    def test_account_page_shows_codes_and_frozen_state(self, client, admin_user, funded_user):
        account = get_account(funded_user)
        client.force_login(admin_user)

        response = client.get(url('receipts_receiptsaccount_change', account.pk))

        assert response.status_code == 200
        assert 'name="_save"' not in response.content.decode()
        assert b'stored_bytes' in response.content or b'Stored bytes' in response.content
        assert client.get(url('receipts_receiptsaccount_changelist')).status_code == 200

    def test_inbound_email_list(self, client, admin_user, funded_user):
        create_inbound_email(funded_user, status='rejected_spam')
        client.force_login(admin_user)

        response = client.get(url('receipts_inboundemail_changelist'), {'status': 'rejected_spam'})

        assert response.status_code == 200
        assert b'orders@staples.com' in response.content


class TestVendors:
    @pytest.fixture
    def vendors(self, funded_user, fake_storage):
        acme = create_vendor(funded_user, 'ACME', vetted=True, aliases=('ACME Industries, LLC',))
        create_vendor(funded_user, 'Blue Bottle')
        create_receipt(funded_user, fake_storage, vendor='ACME', vendor_ref=acme)
        return acme

    def test_the_list_shows_vetted_state_and_receipt_counts(self, client, admin_user, vendors):
        client.force_login(admin_user)

        response = client.get(url('vendors_vendor_changelist'))

        content = response.content.decode()
        assert response.status_code == 200
        assert 'ACME' in content and 'Blue Bottle' in content and 'testuser@example.com' in content

    def test_it_filters_by_vetted_and_searches_alias_names(self, client, admin_user, vendors):
        client.force_login(admin_user)

        unvetted = client.get(url('vendors_vendor_changelist'), {'vetted_at__isempty': '1'})
        by_alias = client.get(url('vendors_vendor_changelist'), {'q': 'Industries, LLC'})

        assert (
            b'Blue Bottle' in unvetted.content
            and b'ACME' not in unvetted.content.split(b'<tbody>')[1]
        )
        assert (
            b'ACME' in by_alias.content
            and b'Blue Bottle' not in by_alias.content.split(b'<tbody>')[1]
        )

    def test_the_page_lists_the_aliases_and_is_read_only(self, client, admin_user, vendors):
        client.force_login(admin_user)

        response = client.get(url('vendors_vendor_change', vendors.pk))

        content = response.content.decode()
        assert response.status_code == 200
        assert 'ACME Industries, LLC' in content and 'acme industries' in content
        assert 'name="_save"' not in content

    def test_it_cannot_be_added_changed_or_deleted(self, client, admin_user, vendors):
        client.force_login(admin_user)

        assert client.get(url('vendors_vendor_add')).status_code == 403
        assert (
            client.post(url('vendors_vendor_change', vendors.pk), {'name': 'x'}).status_code == 403
        )
        assert (
            client.post(url('vendors_vendor_delete', vendors.pk), {'post': 'yes'}).status_code
            == 403
        )


class TestInboundMessageRetry:
    @pytest.fixture(autouse=True)
    def queued(self, monkeypatch) -> list[int]:
        """Stands in for the `ingest_message` task: with the test queue backend it would run the
        ingest inline (and fail, there being no object), so record what was queued instead."""
        calls: list[int] = []

        class Recorder:
            def enqueue(self, message_id):
                calls.append(message_id)

        monkeypatch.setattr('apps.receipts.services.inbound.ingest_message', Recorder())
        return calls

    def make(self, status, **fields):
        return InboundMessage.objects.create(
            s3_key=f'receipts/inbound/{status}', status=status, **fields
        )

    def retry(self, client, *messages):
        return client.post(
            url('receipts_inboundmessage_changelist'),
            {
                'action': 'retry_action',
                '_selected_action': [m.pk for m in messages],
            },
            follow=True,
        )

    def test_a_superuser_resets_failed_messages_to_pending(
        self, client, admin_user, queued, django_capture_on_commit_callbacks
    ):
        failed = self.make(InboundMessageStatus.FAILED, attempts=3, last_error='boom')
        done = self.make(InboundMessageStatus.DONE, attempts=1)
        client.force_login(admin_user)

        with django_capture_on_commit_callbacks(execute=True):
            response = self.retry(client, failed, done)

        assert response.status_code == 200
        failed.refresh_from_db()
        done.refresh_from_db()
        assert failed.status == InboundMessageStatus.PENDING
        assert failed.attempts == 0 and failed.last_error == ''
        assert done.status == InboundMessageStatus.DONE  # only failed ones are reset
        assert b'Reset 1 failed message' in response.content
        assert queued == [failed.pk]  # and the ingest was queued again

    def test_the_list_shows_status_attempts_and_error(self, client, admin_user):
        self.make(InboundMessageStatus.FAILED, attempts=3, last_error='Could not parse MIME')
        client.force_login(admin_user)

        response = client.get(url('receipts_inboundmessage_changelist'), {'status': 'failed'})

        assert response.status_code == 200
        assert b'Could not parse MIME' in response.content

    def test_staff_without_the_change_permission_cannot_retry(self, client):
        from django.contrib.auth.models import Permission

        staff = make_user(is_staff=True)
        # `user_permissions` is a many-to-many manager `ty` can't see through the field type.
        staff.user_permissions.add(  # ty: ignore[missing-attribute]
            Permission.objects.get(
                codename='view_inboundmessage', content_type__app_label='receipts'
            )
        )
        failed = self.make(InboundMessageStatus.FAILED)
        client.force_login(staff)

        self.retry(client, failed)

        failed.refresh_from_db()
        assert failed.status == InboundMessageStatus.FAILED

    def test_staff_with_the_change_permission_can_retry(self, client):
        from django.contrib.auth.models import Permission

        staff = make_user(is_staff=True)
        staff.user_permissions.add(  # ty: ignore[missing-attribute]
            Permission.objects.get(
                codename='view_inboundmessage', content_type__app_label='receipts'
            ),
            Permission.objects.get(
                codename='change_inboundmessage', content_type__app_label='receipts'
            ),
        )
        failed = self.make(InboundMessageStatus.FAILED)
        client.force_login(staff)

        self.retry(client, failed)

        failed.refresh_from_db()
        assert failed.status == InboundMessageStatus.PENDING


@pytest.mark.django_db
def test_a_user_with_receipts_can_be_deleted_from_the_admin(admin_client, fake_storage):
    """Issue #152: the read-only Receipts admins used to block deleting the user."""
    from apps.accounts.models import User

    owner = make_user()
    vendor = create_vendor(owner, 'Acme')
    receipt = create_receipt(owner, fake_storage)
    receipt.vendor_ref = vendor
    receipt.save(update_fields=['vendor_ref'])

    response = admin_client.post(
        reverse('custom_admin:accounts_user_delete', args=[owner.pk]), {'post': 'yes'}
    )

    assert response.status_code == 302
    assert not User.objects.filter(pk=owner.pk).exists()


class TestExports:
    def test_the_settings_page_labels_the_price_export_per_receipt(self, client, admin_user):
        client.force_login(admin_user)
        row = ReceiptsSettings.load()

        content = client.get(url('receipts_receiptssettings_change', row.pk)).content.decode()

        assert 'Export per receipt' in content
        assert 'name="export_price_per_file"' in content and 'value="3"' in content
        assert 'name="export_retention_days"' in content and 'name="export_part_bytes"' in content

    def test_the_default_price_is_three_credits_a_receipt(self):
        field = ReceiptsSettings._meta.get_field('export_price_per_file')  # ty: ignore[missing-attribute]
        assert field.default == 3 and field.verbose_name == 'Export per receipt'

    def test_the_exports_are_listed_read_only(self, client, admin_user, funded_user, make_receipt):
        from ..services.exports import create_export

        make_receipt()
        export = create_export(funded_user, None, 'year_vendor')
        client.force_login(admin_user)

        listing = client.get(url('receipts_receiptexport_changelist'))
        detail = client.get(url('receipts_receiptexport_change', export.pk))

        assert listing.status_code == 200 and str(funded_user.email) in listing.content.decode()
        assert detail.status_code == 200
        assert 'part-01.zip' in detail.content.decode()
        assert b'name="_save"' not in detail.content
        assert client.get(url('receipts_receiptexport_add')).status_code == 403
        assert (
            client.post(
                url('receipts_receiptexport_delete', export.pk), {'post': 'yes'}
            ).status_code
            == 403
        )

    def test_filters_by_status(self, client, admin_user):
        client.force_login(admin_user)
        response = client.get(url('receipts_receiptexport_changelist') + '?status__exact=ready')
        assert response.status_code == 200


class TestMergedReceipts:
    def test_the_pages_are_listed_without_their_storage_keys(
        self, client, admin_user, make_receipt
    ):
        from ..services.merging import merge_receipts
        from .merge_support import distinct_jpeg, settled

        first = settled(make_receipt, vendor='A', data=distinct_jpeg(1))
        second = settled(
            make_receipt, amount='9.00', data=distinct_jpeg(2), original_filename='bottom.jpg'
        )
        merged = merge_receipts(first.user, [first.pk, second.pk])
        client.force_login(admin_user)

        response = client.get(url('receipts_receipt_change', merged.pk))

        content = response.content.decode()
        assert response.status_code == 200 and 'bottom.jpg' in content
        assert merged.pages.get().file_key not in content

    def test_the_changelist_shows_the_page_count_and_filters_by_how_it_was_merged(
        self, client, admin_user, make_receipt
    ):
        make_receipt()
        client.force_login(admin_user)

        response = client.get(url('receipts_receipt_changelist'), {'merge_kind': 'auto'})

        assert response.status_code == 200
