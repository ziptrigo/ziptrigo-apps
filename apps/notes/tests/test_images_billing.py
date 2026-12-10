"""Billing a note's images by storage, pausing them, and the Costs page (issue #407)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.billing.models import BillingSettings, CreditTransaction
from apps.billing.services import add_credits, spend_credits
from apps.core.models import Notification

from .. import jobs
from ..models import NotesAccount
from ..services import create_note, metering
from .conftest import balance
from .images_support import account_of, add_image

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


GIB = 1024**3


@pytest.fixture
def price(db):
    """A price of 1 credit per GB per day."""
    config = BillingSettings.load()
    config.storage_price_per_gb_per_day = Decimal('1')
    config.save()
    return config.storage_price_per_gb_per_day


@pytest.fixture
def stored(funded_user):
    """`funded_user` with an image, the account counting 3 GB stored, due to be billed."""
    note = create_note(funded_user, title='Plan')
    image = add_image(note)
    set_account(
        funded_user,
        stored_bytes=3 * GIB,
        last_billed_at=timezone.now() - timedelta(days=1, minutes=1),
    )
    return note, image


def set_account(user, **fields):
    account_of(user)
    NotesAccount.objects.filter(user=user).update(**fields)


def drain(user):
    spend_credits(user, balance(user), description='drain', source='test')


class TestMetering:
    def test_a_day_of_storage_is_charged(self, funded_user, stored, price):
        metering.meter_account(funded_user.pk)

        assert balance(funded_user) == 97
        line = CreditTransaction.objects.filter(description='Notes storage, day 1').get()
        assert line.source == 'notes' and abs(line.amount) == 3
        assert account_of(funded_user).billed_days == 1

    def test_not_twice_in_a_day(self, funded_user, stored, price):
        metering.meter_account(funded_user.pk)
        after = balance(funded_user)

        metering.meter_account(funded_user.pk)

        assert balance(funded_user) == after

    def test_the_clock_starts_with_the_first_image(self, funded_user):
        note = create_note(funded_user, title='n')
        set_account(funded_user, last_billed_at=timezone.now() - timedelta(days=90))

        add_image(note)

        assert timezone.now() - account_of(funded_user).last_billed_at < timedelta(minutes=1)

    def test_too_few_credits_pauses_and_tells(
        self, funded_user, stored, price, sent_emails, django_capture_on_commit_callbacks
    ):
        drain(funded_user)

        with django_capture_on_commit_callbacks(execute=True):
            metering.meter_account(funded_user.pk)

        account = account_of(funded_user)
        assert account.is_frozen and account.billed_days == 0
        notice = Notification.objects.get(key='notes_account:frozen')
        assert notice.title == 'Your note images are paused'
        assert notice.url == reverse('notes:settings')
        assert [email['subject'] for email in sent_emails] == ['Your note images are paused']
        assert '/billing/credits/?tab=history' in sent_emails[0]['text_body']

    def test_nothing_is_deleted_when_paused(self, funded_user, stored, price, fake_storage):
        note, image = stored
        drain(funded_user)

        metering.meter_account(funded_user.pk)

        assert image.object_key in fake_storage.objects
        assert note.images.count() == 1

    def test_credits_resume_without_billing_the_paused_days(
        self, funded_user, stored, price, django_capture_on_commit_callbacks
    ):
        drain(funded_user)
        metering.meter_account(funded_user.pk)
        set_account(funded_user, last_billed_at=timezone.now() - timedelta(days=20))

        with django_capture_on_commit_callbacks(execute=True):
            add_credits(funded_user, 1000, description='top up', source='test')

        account = account_of(funded_user)
        assert not account.is_frozen
        assert timezone.now() - account.last_billed_at < timedelta(minutes=1)
        assert not Notification.objects.filter(key='notes_account:frozen').exists()
        assert balance(funded_user) == 1000

    def test_too_small_a_top_up_stays_paused(self, funded_user, stored, price):
        drain(funded_user)
        metering.meter_account(funded_user.pk)
        add_credits(funded_user, 2, description='top up', source='test')

        assert metering.daily_storage_cost(account_of(funded_user).stored_bytes) == 3
        assert metering.resume(str(funded_user.pk)) is False
        assert account_of(funded_user).is_frozen

    def test_a_deactivated_account_is_paused_quietly(
        self, funded_user, stored, price, sent_emails, django_capture_on_commit_callbacks
    ):
        drain(funded_user)
        funded_user.status = funded_user.STATUS_INACTIVE
        funded_user.save()

        with django_capture_on_commit_callbacks(execute=True):
            metering.meter_account(funded_user.pk)

        assert account_of(funded_user).is_frozen
        assert sent_emails == [] and not Notification.objects.exists()


class TestJob:
    def test_it_meters_every_account_with_images(self, funded_user, stored, price):
        jobs.meter_storage()

        assert balance(funded_user) < 100

    def test_it_does_not_resume_what_it_just_paused(self, funded_user, stored, price, monkeypatch):
        drain(funded_user)
        resumed = []
        monkeypatch.setattr(metering, 'resume', lambda user_id: resumed.append(user_id))

        jobs.meter_storage()

        assert account_of(funded_user).is_frozen and resumed == []

    def test_it_resumes_what_was_paused_before(self, funded_user, stored, price):
        set_account(funded_user, frozen_at=timezone.now() - timedelta(days=2))

        jobs.meter_storage()

        assert not account_of(funded_user).is_frozen

    def test_the_jobs_are_registered(self):
        from apps.core.scheduler.registry import get_jobs

        names = {spec.name for spec in get_jobs()}

        assert {
            'notes.meter_storage',
            'notes.cleanup_uploads',
            'notes.purge_kept_originals',
            'notes.resume_shrinks',
        } <= names


class TestPages:
    def test_the_costs_page_lists_storage_and_shrinking(self, web, funded_user, stored):
        html = web.get(reverse('billing:costs')).content.decode()

        assert 'Store images' in html and 'Shrink images' in html

    def test_the_costs_page_creates_no_account(self, web):
        NotesAccount.objects.all().delete()

        web.get(reverse('billing:costs'))

        assert not NotesAccount.objects.exists()

    def test_the_banner_is_on_every_notes_page(self, web, funded_user):
        set_account(funded_user, frozen_at=timezone.now())

        for name in ('notes:list', 'notes:trash', 'notes:tags', 'notes:settings'):
            html = web.get(reverse(name)).content.decode()
            assert 'Storage is paused.' in html, name

    def test_no_banner_otherwise(self, web, funded_user):
        assert 'Storage is paused.' not in web.get(reverse('notes:list')).content.decode()


class TestSettingsPage:
    def test_it_shows_the_setting_and_the_storage(self, web, funded_user, stored):
        html = web.get(reverse('notes:settings')).content.decode()

        assert 'Shrink new images (free)' in html and 'of images stored' in html
        assert 'kept for 30 days' in html

    def test_saving(self, web, funded_user):
        response = web.post(
            reverse('notes:settings-images'),
            {'shrink_posted': '1'},
            headers={'HX-Request': 'true'},
        )

        assert response.status_code == 200 and 'Saved' in response.content.decode()
        assert account_of(funded_user).shrink_new_images is False

        web.post(reverse('notes:settings-images'), {'shrink_posted': '1', 'shrink_new_images': '1'})
        assert account_of(funded_user).shrink_new_images is True

    def test_a_post_without_the_setting_changes_nothing(self, web, funded_user):
        response = web.post(reverse('notes:settings-images'), {}, headers={'HX-Request': 'true'})

        assert response.status_code == 422
        assert account_of(funded_user).shrink_new_images is True

    def test_it_is_in_the_sidebar(self, web):
        assert reverse('notes:settings') in web.get(reverse('notes:list')).content.decode()
