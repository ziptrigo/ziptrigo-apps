from datetime import timedelta

from django.apps import AppConfig


class NotesConfig(AppConfig):
    name = 'apps.notes'
    label = 'notes'
    verbose_name = 'Notes'

    def ready(self):
        from apps.core import kept_originals
        from apps.core.products import ProductApp, register

        from . import checks  # noqa: F401 -- registers the system checks
        from .services.costs import cost_section
        from .services.shrinking import KEPT_ORIGINALS

        register(
            ProductApp(
                label=self.label,
                name='Notes',
                description='Markdown notes with code blocks, tags and share links.',
                url_name='notes:list',
                icon='fas fa-note-sticky',
                costs=cost_section,
            )
        )
        kept_originals.register(KEPT_ORIGINALS)
        self._register_jobs()
        self._connect_signals()

    def _register_jobs(self):
        from apps.core.scheduler import JobSpec
        from apps.core.scheduler import register as register_job

        from . import jobs

        register_job(
            JobSpec(
                name='notes.purge_trash',
                func=jobs.purge_trash,
                description=(
                    'Permanently deletes notes that have been in the Trash longer '
                    'than the Trash period in the Notes settings.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='notes.renew',
                func=jobs.renew,
                description=(
                    'Charges the renewal of paid notes that fall due, locking a note whose '
                    "owner's balance cannot cover it; unlocks notes locked earlier once the "
                    'owner can pay; and warns users whose balance will not cover the renewals '
                    'coming up.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )

        register_job(
            JobSpec(
                name='notes.purge_report_ips',
                func=jobs.purge_report_ips,
                description='Removes the IP address from reports of shared notes older than 90 days.',
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='notes.meter_storage',
                func=jobs.meter_storage,
                description=(
                    'Charges each account a day of storage for the images in its notes, pausing '
                    'the images of an owner whose balance cannot cover it, and resumes those '
                    'paused earlier once they can pay.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='notes.cleanup_uploads',
                func=jobs.cleanup_uploads,
                description='Removes images of notes whose upload was never finished within a day.',
                interval=timedelta(hours=1),
                lease=timedelta(minutes=15),
            )
        )
        register_job(
            JobSpec(
                name='notes.purge_kept_originals',
                func=jobs.purge_kept_originals,
                description=(
                    'Deletes the originals of shrunk note images whose time is over (the Core '
                    'settings "Keep originals for").'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='notes.resume_shrinks',
                func=jobs.resume_shrinks,
                description=(
                    'Starts again the shrinking of note images that has been waiting for half an '
                    'hour (its task was lost), giving up on one that fails twice.'
                ),
                interval=timedelta(minutes=5),
                lease=timedelta(minutes=10),
            )
        )

    def _connect_signals(self):
        import logging

        from django.conf import settings
        from django.db.models.signals import pre_delete
        from django.dispatch import receiver

        from apps.billing.signals import credits_added
        from apps.core.services.queue import enqueue_after_commit

        from .services import billing, lifecycle, metering, storage

        logger = logging.getLogger(__name__)

        # `weak=False`, as for the other products' receivers: a local closure with nothing else
        # holding it would be garbage-collected as soon as `ready()` returns. `credits_added` is
        # sent with `send`, not `send_robust`, so an exception here would stop the remaining
        # receivers (file transfer's re-enable, receipts' and To-do's resume): never let one
        # escape. Each only queues an idempotent task, and one failing doesn't skip the other.
        @receiver(credits_added, dispatch_uid='notes.resume_on_credits_added', weak=False)
        def _resume_on_credits_added(sender, user, amount, **kwargs):
            try:
                billing.on_credits_added(user)
            except Exception:
                logger.exception('Could not queue the Notes resume for user %s', user.pk)
            try:
                metering.on_credits_added(user)
            except Exception:
                logger.exception('Could not queue the Notes images resume for user %s', user.pk)

        # Deleting a user cascades their images' rows; their objects, all under one prefix, are
        # deleted by a task once the deletion has committed.
        @receiver(
            pre_delete,
            sender=settings.AUTH_USER_MODEL,
            dispatch_uid='notes.delete_user_storage',
            weak=False,
        )
        def _delete_images_of_a_deleted_user(sender, instance, **kwargs):
            if storage.is_configured():
                enqueue_after_commit(lifecycle.delete_user_storage, str(instance.pk))
