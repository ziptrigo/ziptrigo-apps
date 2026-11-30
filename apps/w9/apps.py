from datetime import timedelta

from django.apps import AppConfig


class W9Config(AppConfig):
    name = 'apps.w9'
    label = 'w9'

    def ready(self):
        # Registers the system checks (`@register()` runs at import).
        from apps.core.products import ProductApp, register

        from . import checks  # noqa: F401
        from .services.account_actions import account_actions
        from .services.costs import cost_section
        from .services.vendors import VENDOR_USE

        register(
            ProductApp(
                label=self.label,
                name='W-9 Tracker',
                description='Keep the W-9s your vendors send you, and know which ones accounting has.',
                url_name='w9:dashboard',
                icon='fas fa-file-signature',
                costs=cost_section,
                actions=account_actions,
            )
        )

        # The apps that use vendors tell `apps.vendors` how (it can't import a product).
        from apps.vendors import registry as vendor_registry

        vendor_registry.register(VENDOR_USE)

        # Other products can move a document here (`apps.core.document_targets`: Receipts' "Move to
        # W-9 Tracker").
        from apps.core import document_targets

        from .services.intake_target import TARGET

        document_targets.register(TARGET)

        self._register_jobs()
        self._connect_signals()

    def _register_jobs(self):
        from apps.core.scheduler import JobSpec
        from apps.core.scheduler import register as register_job

        from . import jobs

        register_job(
            JobSpec(
                name='w9.meter_storage',
                func=jobs.meter_storage,
                description=(
                    'Charges each W-9 Tracker account one day of storage for its files, '
                    "pauses accounts that can't pay, and resumes paused accounts "
                    'whose owner has topped up.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='w9.purge_trash',
                func=jobs.purge_trash,
                description=(
                    'Permanently deletes W-9s (rows and files) that have been in the Trash '
                    'longer than the Trash period in the W-9 Tracker settings.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='w9.retry_due',
                func=jobs.retry_due,
                description=(
                    'Queues W-9s whose automatic reading is due for another try, recovers '
                    'W-9s whose reading got stuck, and queues ones that were never picked up.'
                ),
                interval=timedelta(minutes=5),
                lease=timedelta(minutes=10),
            )
        )
        register_job(
            JobSpec(
                name='w9.purge_shares',
                func=jobs.purge_shares,
                description=(
                    'Deletes the "download all" zips of W-9 shares that were revoked or expired, '
                    'and the shares that expired more than 90 days ago with their download log.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='w9.purge_requests',
                func=jobs.purge_requests,
                description=(
                    'Deletes the requests for a W-9 that were revoked or expired more than 90 '
                    'days ago and never got a W-9, and requests answered more than 90 days ago '
                    'whose W-9 has since been deleted for good (a request whose W-9 is still '
                    'there is kept).'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='w9.purge_share_ips',
                func=jobs.purge_share_ips,
                description=(
                    'Forgets the IP address kept with each download of shared W-9s and with '
                    'each report of a W-9 request after 90 days (the download and the report '
                    'themselves stay).'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='w9.poll_inbound',
                func=jobs.poll_inbound,
                description=(
                    'Looks for new emails sent to W-9 Tracker addresses in the inbound bucket '
                    'prefix and queues each one to be read; also retries emails whose reading '
                    'failed. Does nothing while W-9 storage is not set up.'
                ),
                interval=timedelta(minutes=1),
                lease=timedelta(minutes=2),
            )
        )
        register_job(
            JobSpec(
                name='w9.purge_inbound_messages',
                func=jobs.purge_inbound_messages,
                description=(
                    'Deletes the bookkeeping rows (and any leftover objects) of inbound W-9 '
                    'emails that were processed more than 30 days ago and produced nothing to '
                    'show the user, and the kept copy and row of emails that could not be '
                    'processed more than 30 days ago.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='w9.cleanup_uploads',
                func=jobs.cleanup_uploads,
                description=(
                    'Removes W-9 uploads that were started but not completed within 24 hours.'
                ),
                interval=timedelta(hours=1),
                lease=timedelta(minutes=30),
            )
        )

        register_job(
            JobSpec(
                name='w9.purge_exports',
                func=jobs.purge_exports,
                description=(
                    'Deletes the zip files of W-9 exports once their retention days have '
                    'passed, and finishes deleting ended exports whose files are still there.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='w9.retry_exports',
                func=jobs.retry_exports,
                description=(
                    'Resumes W-9 exports whose build stalled: queues the next zip file of one '
                    'nobody is working on, and fails and refunds one that was interrupted too '
                    'many times.'
                ),
                interval=timedelta(minutes=5),
                lease=timedelta(minutes=10),
            )
        )

    def _connect_signals(self):
        import logging

        from django.contrib.auth import get_user_model
        from django.db.models.signals import pre_delete
        from django.dispatch import receiver

        from apps.billing.signals import credits_added
        from apps.core.services.queue import enqueue_after_commit

        from .models import W9Account, W9Form, W9Status
        from .services import lifecycle, metering

        logger = logging.getLogger(__name__)

        # `weak=False` and never raising, as Receipts' receiver (see there): `credits_added` is sent
        # with `send`, so an exception would stop the receivers after this one.
        @receiver(credits_added, dispatch_uid='w9.resume_on_credits_added', weak=False)
        def _resume_on_credits_added(sender, user, amount, **kwargs):
            try:
                # A frozen account to unfreeze, or W-9s parked because the reading couldn't be
                # paid for (or the account was frozen) to queue now that credits arrived.
                if (
                    W9Account.objects.filter(user=user, frozen_at__isnull=False).exists()
                    or W9Form.objects.filter(
                        user=user, status=W9Status.WAITING_FOR_CREDITS
                    ).exists()
                ):
                    metering.resume_account.enqueue(str(user.pk))
            except Exception:
                logger.exception('Could not queue the W-9 resume for user %s', user.pk)

        # Deleting a user deletes their W-9 rows by cascade; their S3 objects (all under one
        # prefix) are deleted by a queued task once the deletion has committed.
        @receiver(
            pre_delete,
            sender=get_user_model(),
            dispatch_uid='w9.delete_storage_on_user_delete',
            weak=False,
        )
        def _delete_storage_on_user_delete(sender, instance, **kwargs):
            try:
                enqueue_after_commit(lifecycle.delete_user_storage, str(instance.pk))
            except Exception:
                logger.exception('Could not queue deletion of W-9 storage for %s', instance.pk)
