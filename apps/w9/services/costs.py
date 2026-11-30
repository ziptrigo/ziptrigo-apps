"""What W-9 Tracker costs, for the Costs page (`apps.core.costs`)."""

from apps.accounts.models import User
from apps.billing.services import get_storage_price_per_gb_per_day
from apps.core.costs import CostSection, charge, free, storage, storage_usage

from ..models import W9Account, W9Settings
from . import ai


def cost_section(user: User) -> CostSection:
    config = W9Settings.load()
    price = config.price_per_file
    reading_note = (
        'Charged when a W-9 is uploaded, or arrives by email from one of your accepted senders. '
        "A file that can't be read is refunded."
        if ai.reading_enabled(config)
        else 'Reading is switched off on this site: you fill in the details yourself and nothing '
        'is charged.'
    )
    lines = [
        charge('Read a W-9 with AI', price, 'per file', reading_note),
        charge(
            'Read a W-9 again',
            price,
            'per run',
            'You confirm the cost first. The same for "Read it" on a W-9 emailed to you by a '
            'sender you have not listed: those are kept for you to check, not read automatically.',
        ),
        storage(
            'Store W-9s',
            'The W-9 files you upload, W-9s in the Trash included.',
            unit='per day',
        ),
        charge(
            'Download all W-9s as zip',
            config.export_price_per_file,
            'per W-9',
            f'You confirm the cost first. Kept for {config.export_retention_days} days.',
        ),
        free(
            'Fill in the details, track what accounting has, send W-9s to accounting by a link, '
            '1099 decisions, vendors and exporting your W-9s to a CSV'
        ),
    ]

    # Read only: opening the Costs page must not create a W-9 Tracker account.
    account = W9Account.objects.filter(user=user).only('stored_bytes', 'frozen_at').first()
    usage = []
    if account is not None and account.stored_bytes:
        usage.append(storage_usage(account.stored_bytes, get_storage_price_per_gb_per_day()))
    if account is not None and account.frozen_at is not None:
        usage.append('Storage is paused until you top up.')

    return CostSection(
        lines=lines,
        usage=usage,
        footnote='Out of credits: storage pauses and nothing is deleted. You can still read, edit '
        'and track your W-9s; uploads, downloads and reading new W-9s wait until you top up.',
    )
