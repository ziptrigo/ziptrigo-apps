"""Ingest a local `.eml` file as if SES had just delivered it, without SES or the S3 poller.

    ./manage.py w9_ingest_eml w9.eml --to w9+abcd2345@ziptrigo.com

The file is uploaded to the inbound prefix (`w9/inbound/local-<uuid>`, in whatever bucket
`W9_S3_*` points at -- Floci locally) and the real ingest then runs on it inline: claim,
download, parse, allowlist, store, create the W-9s, delete. The only difference from a delivery by
SES is that `--to` (repeatable) *replaces* the recipient found in the headers, since a saved `.eml`
rarely has the envelope recipient SES would have added; leave `--to` out to use the headers. The
SES headers (`X-SES-Spam-Verdict`, `X-SES-Virus-Verdict` and an `Authentication-Results:
amazonses.com; ...` with the SPF/DKIM/DMARC results) are read from the file as usual, so add them
to test an allowlist or a rejection.
"""

import uuid
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.w9.models import W9InboundMessage, W9InboundMessageStatus
from apps.w9.services import inbound
from apps.w9.services.storage import INBOUND_PREFIX, get_storage, is_configured


class Command(BaseCommand):
    help = 'Ingest a local .eml file through the real email-intake path (no SES, no polling).'

    def add_arguments(self, parser) -> None:
        parser.add_argument('eml', type=Path, help='Path of the .eml file.')
        parser.add_argument(
            '--to',
            action='append',
            dest='recipients',
            metavar='ADDRESS',
            help='Inbox address(es) to deliver to, e.g. w9+abcd2345@ziptrigo.com. Replaces '
            'the recipient in the file; omit to use the headers.',
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if not is_configured():
            raise CommandError('W-9 storage is not set up (W9_S3_BUCKET and the W9_AWS_* keys).')
        path: Path = options['eml']
        if not path.is_file():
            raise CommandError(f'{path} is not a file.')
        raw = path.read_bytes()
        if len(raw) > inbound.MAX_RAW_BYTES:
            raise CommandError('The file is over the 40 MB limit SES has.')

        key = f'{INBOUND_PREFIX}local-{uuid.uuid4()}'
        get_storage().put_object(key, raw, content_type='message/rfc822')
        message = W9InboundMessage.objects.create(s3_key=key)
        inbound.ingest(message.pk, recipients=options['recipients'])
        message.refresh_from_db()

        for email in message.emails.order_by('created_at'):
            count = email.forms.count()
            created = f', {count} W-9(s)' if count else ''
            self.stdout.write(
                f'{email.recipient}: {email.status}'
                + (f' ({email.note})' if email.note else '')
                + created
            )
        if not message.emails.exists():
            self.stdout.write('No recipient matched an active inbox code.')
        if message.status != W9InboundMessageStatus.DONE:
            raise CommandError(
                f'Ingest {message.status} after {message.attempts} attempt(s): {message.last_error}'
                f' (the object is at {message.failed_key or key})'
            )
        self.stdout.write(self.style.SUCCESS(f'Done ({key}).'))
