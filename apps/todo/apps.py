from datetime import timedelta

from django.apps import AppConfig


class TodoConfig(AppConfig):
    name = 'apps.todo'
    label = 'todo'
    verbose_name = 'To-do'

    def ready(self):
        # Registers the system checks (`@register()` runs at import).
        from apps.core.products import ProductApp, register

        from . import checks  # noqa: F401
        from .services.account_actions import account_actions
        from .services.costs import cost_section

        register(
            ProductApp(
                label=self.label,
                name='To-do',
                description='Tasks with due dates, labels and reminders, repeating when you need them.',
                url_name='todo:home',
                icon='fas fa-check-square',
                costs=cost_section,
                actions=account_actions,
            )
        )

        # How long originals of shrunk images are kept is core's setting; core moves the dates of
        # the originals kept here when it changes (it can't import a product).
        from apps.core import kept_originals

        from .services.shrinking import KEPT_ORIGINALS

        kept_originals.register(KEPT_ORIGINALS)

        self._register_jobs()
        self._connect_signals()
        self._register_push_answers()

    def _register_push_answers(self):
        """A tap on Complete or Snooze on a pushed reminder (`services.reminders.answer_push`)."""
        from apps.core.services import push

        from .services import reminders

        push.register_action_handler(reminders.PUSH_KIND, reminders.answer_push)

    def _register_jobs(self):
        from apps.core.scheduler import JobSpec
        from apps.core.scheduler import register as register_job

        from . import jobs

        register_job(
            JobSpec(
                name='todo.purge_trash',
                func=jobs.purge_trash,
                description=(
                    'Permanently deletes tasks that have been in the Trash longer '
                    'than the Trash period in the To-do settings.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='todo.meter_storage',
                func=jobs.meter_storage,
                description=(
                    'Charges each To-do account one day of storage for its '
                    "attachments, pauses accounts that can't pay, and resumes paused "
                    'accounts whose owner has topped up.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='todo.cleanup_uploads',
                func=jobs.cleanup_uploads,
                description=(
                    'Removes attachment uploads that were started but not completed '
                    'within 24 hours, and comment files that were never saved with a '
                    'comment.'
                ),
                interval=timedelta(hours=1),
                lease=timedelta(minutes=30),
            )
        )
        register_job(
            JobSpec(
                name='todo.purge_kept_originals',
                func=jobs.purge_kept_originals,
                description=(
                    'Deletes the original files of shrunk images once the site\'s "Keep '
                    'originals for" days have passed (their storage stops being billed).'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='todo.resume_shrinks',
                func=jobs.resume_shrinks,
                description=(
                    'Queues again the image shrinks that were never run: a file left '
                    '"Shrinking" for over 15 minutes.'
                ),
                interval=timedelta(minutes=5),
                lease=timedelta(minutes=10),
            )
        )
        register_job(
            JobSpec(
                name='todo.send_reminders',
                func=jobs.send_reminders,
                description=(
                    'Sends the task reminders that are due (in-app, push, email) and '
                    'marks ones more than an hour late as skipped.'
                ),
                interval=timedelta(minutes=1),
                lease=timedelta(minutes=5),
            )
        )

        register_job(
            JobSpec(
                name='todo.poll_inbound',
                func=jobs.poll_inbound,
                description=(
                    'Checks the S3 inbox for tasks emailed in and queues each new '
                    'message to be turned into a task.'
                ),
                interval=timedelta(minutes=1),
                lease=timedelta(minutes=2),
            )
        )
        register_job(
            JobSpec(
                name='todo.purge_inbound_messages',
                func=jobs.purge_inbound_messages,
                description=(
                    'Deletes the records (and leftover files) of processed inbound '
                    'emails older than 30 days that matched no inbox address, such as '
                    'junk mail.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )

        register_job(
            JobSpec(
                name='todo.purge_exports',
                func=jobs.purge_exports,
                description=(
                    'Deletes the zip files of to-do exports once their retention days '
                    'have passed, and finishes deleting ended exports whose files are '
                    'still there.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='todo.retry_exports',
                func=jobs.retry_exports,
                description=(
                    'Resumes to-do exports whose build stalled: queues the next zip file '
                    'of one nobody is working on, and fails and refunds one that was '
                    'interrupted too many times.'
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

        from .services import billing, lifecycle

        logger = logging.getLogger(__name__)

        # `weak=False`, as for receipts' and file_transfer's receivers: a local closure with nothing
        # else holding it would be garbage-collected as soon as `ready()` returns.
        #
        # `credits_added` is sent with `send`, not `send_robust`, so an exception here would stop
        # the remaining receivers (file transfer's re-enable, receipts' resume) from running:
        # never let one escape. It only queues work (`settle_unpaid_tasks`, and `resume_account`
        # for frozen attachment storage), and both are idempotent.
        @receiver(credits_added, dispatch_uid='todo.settle_on_credits_added', weak=False)
        def _settle_on_credits_added(sender, user, amount, **kwargs):
            try:
                billing.on_credits_added(user)
            except Exception:
                logger.exception('Could not queue the To-do work for user %s', user.pk)

        # Deleting a user deletes their To-do rows by cascade; their S3 objects (all under one
        # prefix) are deleted by a queued task, once the deletion has actually committed. The task
        # takes the plain id: the user row is gone by then.
        @receiver(
            pre_delete,
            sender=get_user_model(),
            dispatch_uid='todo.delete_storage_on_user_delete',
            weak=False,
        )
        def _delete_storage_on_user_delete(sender, instance, **kwargs):
            try:
                enqueue_after_commit(lifecycle.delete_user_storage, str(instance.pk))
            except Exception:
                logger.exception('Could not queue deletion of to-do storage for %s', instance.pk)

        from apps.accounts.signals import timezone_changed

        from .services import reminders

        # A new time zone moves every reminder's instant. Queued, not done here: a user can have
        # thousands of tasks, and the signal is sent in the request that changed the zone.
        # `timezone_changed` is sent with `send_robust` (a failing receiver is logged), but never
        # let one escape anyway.
        @receiver(timezone_changed, dispatch_uid='todo.reschedule_reminders', weak=False)
        def _reschedule_reminders(sender, user, old, new, **kwargs):
            try:
                enqueue_after_commit(reminders.reschedule_user_reminders, str(user.pk))
            except Exception:
                logger.exception('Could not queue reschedule_user_reminders for user %s', user.pk)
