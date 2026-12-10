"""The app entry (`INSTALLED_APPS`) that installs the fakes of `receipts_e2e_settings.py`."""

from django.apps import AppConfig


class E2EConfig(AppConfig):
    name = 'tests_e2e.receipts_e2e'
    label = 'receipts_e2e'

    def ready(self) -> None:
        from django.conf import settings

        from apps.receipts.services import ai

        from .receipts_fakes import E2EReceiptsAI
        from .todo_fakes import install_title_parser
        from .w9_fakes import install_w9_reader

        ai._client = E2EReceiptsAI()
        # To-do reads dates out of a title with the AI: a fake that understands a few titles.
        install_title_parser()
        # W-9 Tracker reads an uploaded W-9 with the AI: a fake scripted by the file's text.
        install_w9_reader()
        _start_accounts_without_auto_shrink()
        _start_todo_accounts_without_auto_shrink()
        if settings.E2E_SERVICES == 'real':
            # Postgres, Floci and SMTP/IMAP (`real_services.py`); the storages build themselves
            # from the settings, which point every product at the e2e bucket.
            from .real_services import install_smtp_backend

            install_smtp_backend()
            return

        from apps.file_transfer.services import storage as file_transfer_storage
        from apps.notes.services import storage as notes_storage
        from apps.receipts.services import storage
        from apps.todo.services import storage as todo_storage
        from apps.w9.services import storage as w9_storage

        from .receipts_fakes import E2EStorage
        from .site_fakes import (
            FileTransferE2EStorage,
            NotesE2EStorage,
            TodoE2EStorage,
            W9E2EStorage,
            install_mailbox,
        )

        storage._storage = E2EStorage()
        # File transfer's send page talks to S3 when a file is added (a multipart upload): an
        # in-memory bucket whose presigned URLs point back at this server (`site_fakes`).
        file_transfer_storage._storage = FileTransferE2EStorage()
        # To-do attachments and comment files: the same, a bucket at `/__e2e__/todo-s3/`.
        todo_storage._storage = TodoE2EStorage()
        # W-9 Tracker's files: the same, a bucket at `/__e2e__/w9-s3/` (this also switches W-9 uploads on).
        w9_storage._storage = W9E2EStorage()
        # The images of notes: the same, a bucket at `/__e2e__/notes-s3/` (this switches them on).
        notes_storage._storage = NotesE2EStorage()
        install_mailbox()


def _start_accounts_without_auto_shrink() -> None:
    """A Receipts account made on this server starts with "shrink new files" off (issue #391),
    unlike a real one: the shrink turns a photo black and white, and the browser tests and the AI
    plan's other cases check the colours of what they uploaded. The cases about shrinking turn it
    on for their account (`shrinking.update_settings`)."""
    from django.db.models.signals import post_save

    from apps.receipts.models import ReceiptsAccount

    def off(sender, instance, created, **kwargs):
        if created:
            ReceiptsAccount.objects.filter(pk=instance.pk).update(shrink_new_files=False)

    post_save.connect(off, sender=ReceiptsAccount, weak=False, dispatch_uid='e2e_no_auto_shrink')


def _start_todo_accounts_without_auto_shrink() -> None:
    """A To-do account made on this server starts with "Shrink new images" off (issue #403),
    unlike a real one: the shrink turns an uploaded image into a WebP with another name and size,
    which the other browser tests and AI plan cases check. The cases about shrinking turn it on
    (the box of the upload area, or the setting)."""
    from django.db.models.signals import post_save

    from apps.todo.models import TodoAccount

    def off(sender, instance, created, **kwargs):
        if created:
            TodoAccount.objects.filter(pk=instance.pk).update(shrink_new_images=False)

    post_save.connect(
        off, sender=TodoAccount, weak=False, dispatch_uid='e2e_no_auto_shrink_todo_images'
    )
