"""Exports (issue #360, phase 5c): "Download files" packs the user's W-9 files into independent zip
files (about `W9Settings.export_part_bytes` each, no compression) with two CSVs (`w9s.csv`, the
W-9s with where each file is, and `1099_decisions.csv`, in part 1), kept in S3 for
`export_retention_days` and then deleted. "Export CSV" is `w9s.csv` on its own, free
(`views.exports.export_csv`).

The lifecycle from the moment the rows are written (the build, the refunds, the resilience, the
download and the ending) is shared with Receipts' and To-do's exports and lives in
`apps.core.services.exports`, described there; this module is W-9 Tracker's side of it: `KIND`, the
public functions that call the engine with it, and what is W-9 Tracker's own.

**What is exported.** The user's live W-9s (a finished upload, not in the Trash), whatever their
status, **added** in a date range (`export_range.ExportRange`: the account page's "Date added"
select). One W-9 = one file = one price. Never an upload still in flight, a W-9 in the Trash, or a
HEIC's preview.

**Flow.** `prepare_export` reads the W-9s and plans them (`export_plan.plan_export`) with no lock;
`quote_export` is its `Quote` (no writes). `check_export` is `create_export`'s refusals, told with
no lock and no write; `create_export` re-checks in one transaction only what can have changed
(frozen, the number of files, the settings), raises `ExportCostChangedError` (nothing charged) when
the cost is not what the user confirmed, writes the export, its parts and its items and only then
spends the credits and queues the first part. **It takes no lock on the W-9 account**: "one export
at a time" is the partial unique constraint `w9_export_one_building_per_user` (an `IntegrityError`
becomes `ExportInProgressError`). **Nothing to export is refused**: with no W-9 in the range there
is no zip to make (the list is the free CSV).

**The CSVs** are written when part 1 is built (last), from the database as of then, for the W-9s
of the export's items that are still there (`export_csv`): what was edited since is what is written,
a W-9 trashed since is still listed (its file is in the zips), and a file whose W-9 row is gone
altogether is listed by its path alone, so no file in the zips is unlisted.
"""

import io
import logging
import zipfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.tasks import task
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.services.timezones import user_tz
from apps.billing.models import CreditTransactionType
from apps.billing.services import (
    InsufficientCreditsError,
    add_credits,
    get_balance,
    spend_credits,
)
from apps.core.services import exports as engine
from apps.core.services.export_errors import ExportCostChangedError, ExportInProgressError
from apps.core.services.exports import (  # noqa: F401  (re-exported for the callers and tests)
    ENDED_STATUSES,
    LEASE,
    MAX_ATTEMPTS,
    RETRY_BACKOFF,
    STALL_AFTER,
    WRITER_PART_BYTES,
    ExportKind,
    Quote,
    build_order,
    first_part_to_build,
)
from apps.core.services.queue import enqueue_after_commit

from ..models import (
    ExportStatus,
    W9Decision,
    W9Export,
    W9ExportItem,
    W9ExportPart,
    W9Form,
    W9Settings,
)
from . import export_csv, storage
from .accounts import is_frozen
from .emails import send_export_ready_email
from .errors import AccountFrozenError, ExportStorageNotConfiguredError
from .export_plan import DOWNLOAD_PREFIX, ExportRow, Plan, plan_export
from .export_range import ExportRange

logger = logging.getLogger(__name__)

#: Nothing to download: the message the dialog and the page show.
NOTHING_TO_EXPORT = 'No W-9s in this range; use Export CSV for the list.'

#: The CSVs in part 1 of the zips.
W9S_CSV_NAME = 'w9s.csv'
DECISIONS_CSV_NAME = '1099_decisions.csv'

#: Ids per query when the CSV reads the W-9s of an export's items.
_ID_CHUNK = 1000


# -- Reading and planning -----------------------------------------------------------------------


def _forms(user: User, start: datetime | None, end: datetime | None) -> QuerySet:
    """The W-9s that are exported: finished uploads with a stored file, out of the Trash, added in
    `[start, end)` (either end may be `None`: no bound)."""
    queryset = W9Form.objects.filter(user=user, uploaded=True, deleted_at__isnull=True).exclude(
        file_key=''
    )
    if start is not None:
        queryset = queryset.filter(created_at__gte=start)
    if end is not None:
        queryset = queryset.filter(created_at__lt=end)
    return queryset.order_by()


def select_rows(user: User, start: datetime | None, end: datetime | None) -> list[ExportRow]:
    """The W-9 files of the user added in `[start, end)` (see the module docstring)."""
    queryset = _forms(user, start, end).values_list(
        'id',
        'vendor__name',
        'legal_name',
        'business_name',
        'signed_on',
        'created_at',
        'content_type',
        'original_filename',
        'file_key',
        'size_bytes',
    )
    return [
        ExportRow(
            form_id=form_id,
            vendor=vendor or '',
            legal_name=legal_name,
            business_name=business_name,
            signed_on=signed_on,
            created_at=created_at,
            content_type=content_type,
            original_filename=original_filename,
            file_key=file_key,
            size_bytes=size_bytes,
        )
        for (
            form_id,
            vendor,
            legal_name,
            business_name,
            signed_on,
            created_at,
            content_type,
            original_filename,
            file_key,
            size_bytes,
        ) in queryset.iterator(chunk_size=1000)
    ]


@dataclass(frozen=True, slots=True)
class Prepared:
    """What reading and planning the W-9s came to: the plan, the settings it was made with and the
    quote. Made once per request, outside any lock, and handed from `check_export` to
    `create_export` so a confirm reads the W-9s once."""

    export_range: ExportRange
    plan: Plan
    config: W9Settings
    quote: Quote

    @property
    def cost(self) -> int:
        return self.quote.cost


def prepare_export(user: User, export_range: ExportRange | None = None) -> Prepared:
    """Read what the range lists and plan it. No writes, no locks."""
    export_range = export_range or ExportRange()
    config = W9Settings.load()
    start, end = export_range.bounds(user)
    plan = plan_export(select_rows(user, start, end), config.export_part_bytes)
    quote = Quote(
        file_count=len(plan.items),
        total_bytes=plan.total_bytes,
        part_count=plan.part_count,
        price_per_file=config.export_price_per_file,
        cost=len(plan.items) * config.export_price_per_file,
        balance=get_balance(user),
        frozen=is_frozen(user),
        retention_days=config.export_retention_days,
        part_bytes=config.export_part_bytes,
    )
    return Prepared(export_range=export_range, plan=plan, config=config, quote=quote)


def quote_export(user: User, export_range: ExportRange | None = None) -> Quote:
    """The number of files, their size, the number of zip files and the cost. No writes."""
    return prepare_export(user, export_range).quote


# -- Creating -----------------------------------------------------------------------------------


def _refuse_early(user: User) -> None:
    """The refusals that need no reading of the W-9s."""
    if not storage.is_configured():
        raise ExportStorageNotConfiguredError()
    if is_frozen(user):
        raise AccountFrozenError()
    if W9Export.objects.filter(user=user, status=ExportStatus.BUILDING).exists():
        raise ExportInProgressError()


def _refuse_for(prepared: Prepared, expected_cost: int | None) -> None:
    if not prepared.plan.items:
        raise ValidationError(NOTHING_TO_EXPORT)
    if expected_cost is not None and expected_cost != prepared.cost:
        raise ExportCostChangedError(prepared.cost)


def check_export(
    user: User,
    export_range: ExportRange | None,
    *,
    expected_cost: int | None = None,
    prepared: Prepared | None = None,
) -> Prepared:
    """`create_export`'s refusals, told without locks or writes, so a view can refuse before it
    spends a rate-limit hit. The same exceptions; `create_export` decides again before it writes.
    Returns what it read, to pass on as `prepared` (a caller that already has one passes it in and
    nothing is read again)."""
    _refuse_early(user)
    prepared = prepared or prepare_export(user, export_range)
    _refuse_for(prepared, expected_cost)
    if prepared.cost and get_balance(user) < prepared.cost:
        raise InsufficientCreditsError()
    return prepared


def _count_files(user: User, export_range: ExportRange) -> int:
    start, end = export_range.bounds(user)
    return _forms(user, start, end).count()


def _recheck(
    user: User, export_range: ExportRange, prepared: Prepared, expected_cost: int | None
) -> Prepared:
    """Inside the transaction, right before anything is written: only what can have changed since
    the W-9s were planned -- the frozen state, the number of files and the settings. If any differs
    they are planned again (rare), so what is charged is always what is written."""
    if is_frozen(user):
        raise AccountFrozenError()
    config = W9Settings.load()
    if (
        _count_files(user, export_range) != len(prepared.plan.items)
        or config.export_part_bytes != prepared.config.export_part_bytes
        or config.export_price_per_file != prepared.config.export_price_per_file
    ):
        prepared = prepare_export(user, export_range)
    _refuse_for(prepared, expected_cost)
    return prepared


def create_export(
    user: User,
    export_range: ExportRange | None,
    *,
    expected_cost: int | None = None,
    prepared: Prepared | None = None,
) -> W9Export:
    """Charge for and start an export of the W-9s added in `export_range`.

    Raises `ExportStorageNotConfiguredError` (a `StorageNotConfiguredError`: no W-9 storage on this site), `AccountFrozenError`
    (storage unpaid), `ExportInProgressError` (one at a time), `ValidationError` (nothing to
    export), `ExportCostChangedError` (the cost is not `expected_cost`; `None` accepts whatever it
    is, for a caller with no one to ask) and `InsufficientCreditsError`. A refusal changes and
    charges nothing. `prepared` is what `check_export` returned; it is re-checked, not trusted.

    The export, its parts and its items are written in one transaction with the charge, which is
    the last write (it locks the billing row, so it is held for as short a time as possible). No
    lock on the W-9 account is taken.
    """
    export_range = export_range or ExportRange()
    _refuse_early(user)
    prepared = prepared or prepare_export(user, export_range)
    _refuse_for(prepared, expected_cost)
    try:
        with transaction.atomic():
            prepared = _recheck(user, export_range, prepared, expected_cost)
            export = _write_export(user, export_range, prepared)
            if prepared.cost:
                spend_credits(
                    user,
                    prepared.cost,
                    description=f'W-9 export: {len(prepared.plan.items)} files',
                    source='w9',
                )
            enqueue_after_commit(build_part, str(export.pk), first_part_to_build(export.part_count))
    except IntegrityError:
        # Two requests passed the early check together: the constraint lets one through.
        if W9Export.objects.filter(user=user, status=ExportStatus.BUILDING).exists():
            raise ExportInProgressError() from None
        raise
    return export


def _write_export(user: User, export_range: ExportRange, prepared: Prepared) -> W9Export:
    plan = prepared.plan
    start, end = export_range.bounds(user)
    export = W9Export.objects.create(
        user=user,
        filters={
            'summary': export_range.describe(user),
            'params': export_range.params,
            'start': start.isoformat() if start else None,
            'end': end.isoformat() if end else None,
        },
        file_count=len(plan.items),
        total_bytes=plan.total_bytes,
        part_count=plan.part_count,
        price_per_file=prepared.config.export_price_per_file,
        charged_credits=prepared.cost,
    )
    per_part = Counter(item.part_number for item in plan.items)
    W9ExportPart.objects.bulk_create(
        W9ExportPart(
            export=export,
            number=number,
            key=storage.export_key(user.pk, export.pk, number),
            file_count=per_part[number],
        )
        for number in range(1, plan.part_count + 1)
    )
    W9ExportItem.objects.bulk_create(
        (
            W9ExportItem(
                export=export,
                part_number=item.part_number,
                form_id=item.row.form_id,
                file_key=item.row.file_key,
                path=item.path,
                size_bytes=item.row.size_bytes,
            )
            for item in plan.items
        ),
        batch_size=1000,
    )
    return export


# -- The CSVs -------------------------------------------------------------------------------------


def csv_forms(user: User, start: datetime | None, end: datetime | None) -> Iterator[W9Form]:
    """The W-9s of the free CSV, in the order a person reads them: by vendor, then when signed,
    then when added."""
    queryset = (
        _forms(user, start, end)
        .select_related('vendor')
        .order_by('vendor__name', 'signed_on', 'created_at', 'id')
    )
    return queryset.iterator(chunk_size=500)


def _forms_by_id(user_id: object, ids: list[UUID]) -> dict[UUID, W9Form]:
    found: dict[UUID, W9Form] = {}
    for offset in range(0, len(ids), _ID_CHUNK):
        chunk = ids[offset : offset + _ID_CHUNK]
        for form in W9Form.objects.filter(user_id=user_id, pk__in=chunk).select_related('vendor'):
            found[form.pk] = form
    return found


def export_csvs(export: W9Export) -> tuple[str, str]:
    """`(w9s.csv, 1099_decisions.csv)` of an export as text: from the database as of now, for the
    W-9s of the export's items that went into the zips (a skipped file is not listed)."""
    zone = user_tz(export.user)
    items = list(
        export.items.filter(skipped=False)
        .order_by('path')
        .values_list('form_id', 'path', 'part_number')
    )
    forms = _forms_by_id(export.user_id, [form_id for form_id, _, _ in items])
    files = {form_id: (path, part) for form_id, path, part in items if form_id in forms}
    gone = [(path, part) for form_id, path, part in items if form_id not in forms]

    w9s = io.StringIO(newline='')
    export_csv.write_w9s(
        w9s, (forms[form_id] for form_id, _, _ in items if form_id in forms), zone, files=files
    )
    export_csv.write_missing_w9s(w9s, gone)

    vendor_ids = {form.vendor_id for form in forms.values() if form.vendor_id is not None}
    decisions = (
        W9Decision.objects.filter(user_id=export.user_id, vendor_id__in=vendor_ids)
        .select_related('vendor')
        .order_by('vendor__name', 'tax_year')
    )
    decided = io.StringIO(newline='')
    export_csv.write_decisions(decided, decisions, zone)
    return w9s.getvalue(), decided.getvalue()


def _write_index(export: W9Export, zf: zipfile.ZipFile) -> None:
    """Both CSVs into part 1's zip."""
    w9s, decisions = export_csvs(export)
    engine.write_zip_entry(zf, export, W9S_CSV_NAME, export_csv.encoded(w9s))
    engine.write_zip_entry(zf, export, DECISIONS_CSV_NAME, export_csv.encoded(decisions))


def free_csv_stream(user: User, export_range: ExportRange | None) -> Iterator[bytes]:
    """The free "Export CSV" as UTF-8 chunks, a line at a time (constant memory). The W-9s are read
    as the response is sent; the zone is read now."""
    start, end = (export_range or ExportRange()).bounds(user)
    return export_csv.stream_w9s(csv_forms(user, start, end), user_tz(user))


def free_csv(user: User, export_range: ExportRange | None, target) -> int:
    """The free "Export CSV": `w9s.csv` of the W-9s added in the range (no file columns), written
    into `target` (a text file). Returns the number of W-9s."""
    start, end = (export_range or ExportRange()).bounds(user)
    return export_csv.write_w9s(target, csv_forms(user, start, end), user_tz(user))


# -- The kind -------------------------------------------------------------------------------------


def _refund(user: User, credits: int, description: str) -> None:
    add_credits(
        user,
        credits,
        tx_type=CreditTransactionType.REFUND,
        description=description,
        source='w9',
    )


def _can_notify(user: User) -> bool:
    return bool(user.is_active and user.status == User.STATUS_ACTIVE)


def _is_frozen(user: User) -> bool:
    return is_frozen(user)


@task(queue_name='default')
def build_part(export_id: str, number: int) -> None:
    """Build one zip file of an export, then queue the next, or finish the export. Never raises:
    a failure is retried (`resume_stalled`) until the attempts run out, then fails the export."""
    engine.build_part(KIND, export_id, number)


KIND = ExportKind(
    source='w9',
    label='W-9 export',
    ready_title='Your W-9 export is ready',
    failed_title='Your W-9 export could not be prepared',
    file_noun='W-9',
    download_prefix=DOWNLOAD_PREFIX,
    detail_url_name='w9:export-detail',
    export_model=W9Export,
    part_model=W9ExportPart,
    item_model=W9ExportItem,
    build_task=build_part,
    send_ready_email=send_export_ready_email,
    load_config=W9Settings.load,
    get_storage=storage.get_storage,
    export_prefix=storage.export_prefix,
    is_frozen=_is_frozen,
    frozen_error=AccountFrozenError,
    refund=_refund,
    can_notify=_can_notify,
    write_index=_write_index,
    timezone_of=user_tz,
)


def notice_key(export_id: object) -> str:
    return engine.notice_key(KIND, export_id)


def export_url_path(export_id: object) -> str:
    return engine.export_url_path(KIND, export_id)


# -- Building, resuming, downloading and ending (the shared lifecycle, `KIND`'s) -----------------


def next_part_to_build(export: W9Export) -> int | None:
    return engine.next_part_to_build(export)


def resume_stalled(now: datetime | None = None) -> int:
    """Queue the next part of every build nobody is working on (`w9.retry_exports`)."""
    return engine.resume_stalled(KIND, now)


NO_STORAGE_REASON = 'W-9 storage is not set up on this site.'


def fail_without_storage() -> int:
    """W-9 storage is not set up (an operator removed or broke it while exports were being made):
    no part can ever be built, so every export still `building` fails now -- the full refund (once,
    the engine's compare-and-swap), the notice -- instead of staying charged and stuck (it can't be
    deleted while it builds, and blocks the next one). The files can't be deleted without storage:
    `fail_export` leaves the rows, and the daily job finishes them once storage is back. Returns how
    many were failed."""
    handled = 0
    for export_id in list(
        W9Export.objects.filter(status=ExportStatus.BUILDING).values_list('pk', flat=True)
    ):
        try:
            if fail_export(export_id, NO_STORAGE_REASON):
                handled += 1
        except Exception:
            logger.exception('Could not fail export %s', export_id)
    return handled


def expire_without_storage(now: datetime | None = None) -> int:
    """W-9 storage is not set up: the exports past `expires_at` are marked expired anyway (a status
    change only), so they stop offering Download buttons that could only fail. Their files and rows
    are left for `expire_exports`, which finishes any ended export that still has some once
    storage is back. Returns how many were marked."""
    return W9Export.objects.filter(
        status=ExportStatus.READY, expires_at__lte=now or timezone.now()
    ).update(status=ExportStatus.EXPIRED)


def finish_export(export_id: UUID) -> bool:
    """Every part is built: the export is ready, what had vanished is refunded, the user told."""
    return engine.finish_export(KIND, export_id)


def fail_export(export_id: UUID, reason: str = '') -> bool:
    """The build failed for good: refund everything charged, tell the user, delete the files."""
    return engine.fail_export(KIND, export_id, reason)


def part_name(export: W9Export, number: int) -> str:
    """The name a part is downloaded as."""
    return engine.part_name(KIND, export, number)


def part_download(export: W9Export, number: int) -> tuple[str, W9ExportPart]:
    """A short-lived "Save As" URL for one zip file of a ready export, with that file's row."""
    return engine.part_download(KIND, export, number)


def part_download_url(export: W9Export, number: int) -> str:
    """`part_download`'s URL alone."""
    return engine.part_download_url(KIND, export, number)


def discard(export: W9Export) -> bool:
    """Delete an ended export's objects, then its parts and items rows."""
    return engine.discard(KIND, export)


def delete_export(export: W9Export) -> bool:
    """The user deletes an export: its files go now. No refund. Idempotent."""
    return engine.delete_export(KIND, export)


def expire_exports(now: datetime | None = None) -> int:
    """Daily: exports past `expires_at` are marked expired and their files deleted."""
    return engine.expire_exports(KIND, now)
