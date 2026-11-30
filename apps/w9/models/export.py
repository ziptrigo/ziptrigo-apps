"""Exports (issue #360, phase 5c): a user's W-9 files packed into independent zip files kept in S3
for a while, next to two CSVs (the W-9s and the 1099 decisions). `W9Export` is one request, its
`W9ExportPart`s are the zip files and its `W9ExportItem`s are the files that go into them (the
plan). Items and parts are deleted when the export ends (expired, failed or deleted), so the tables
stay small.

The columns every product's export has are the abstract bases in `apps.core.models.exports`
(shared with Receipts and To-do); what is W-9 Tracker's own is here: the owner, what was selected,
and the id an item needs to be listed against its W-9 in the CSV.

Every new column has a `db_default` (the container still serving during the migration doesn't know
them).
"""

import uuid
from typing import TYPE_CHECKING, ClassVar, cast

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models

from apps.accounts.models import User
from apps.core.models.exports import BaseExport, BaseExportItem, BaseExportPart, ExportStatus

if TYPE_CHECKING:
    from django.db.models import Manager

__all__ = ['ExportStatus', 'W9Export', 'W9ExportItem', 'W9ExportPart']


class W9Export(BaseExport):
    """One "download my W-9s" request (the shared lifecycle columns are `BaseExport`'s)."""

    objects: ClassVar['Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]
    # The reverse accessors (`related_name`), declared for the type checker.
    parts: ClassVar['Manager']
    items: ClassVar['Manager']

    user = cast(
        'User',
        models.ForeignKey(
            settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='w9_exports'
        ),
    )
    user_id: uuid.UUID
    filters = cast(
        dict,
        models.JSONField(
            default=dict,
            db_default={},
            blank=True,
            help_text='What was selected when the export was asked for: `summary` (lines for '
            'display), `params` (the account page query, `date_range` / `date_from` / `date_to`) '
            'and `start` / `end` (the instants: W-9s added from `start`, before `end`; either '
            'may be null).',
        ),
    )

    class Meta:
        verbose_name = 'W-9 export'
        indexes = [
            models.Index(fields=['user', 'status']),
            models.Index(fields=['status', 'expires_at']),
        ]
        constraints = [
            # One export being prepared per user, whatever races: what lets `create_export` take no
            # lock on the account while it writes the plan.
            models.UniqueConstraint(
                fields=['user'],
                condition=models.Q(status='building'),
                name='w9_export_one_building_per_user',
            )
        ]
        ordering = ['-created_at']


class W9ExportPart(BaseExportPart):
    """One zip file of an export. `built_at` is null until it is written."""

    objects: ClassVar['Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    export = cast(
        'W9Export',
        models.ForeignKey(W9Export, on_delete=models.CASCADE, related_name='parts'),
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['export', 'number'], name='w9_export_part_unique')
        ]
        ordering = ['number']


class W9ExportItem(BaseExportItem):
    """One W-9 file in an export. `form_id` is a plain UUID, not a foreign key: a W-9 deleted for
    good meanwhile must not break the export (its file is then simply `skipped`). The CSV lists the
    file against its W-9 by this id."""

    objects: ClassVar['Manager']

    export = cast(
        'W9Export',
        models.ForeignKey(W9Export, on_delete=models.CASCADE, related_name='items'),
    )
    form_id = cast(uuid.UUID, models.UUIDField())

    class Meta:
        indexes = [models.Index(fields=['export', 'part_number'])]
        ordering = ['part_number', 'path']
