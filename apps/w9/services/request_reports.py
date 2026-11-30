"""Abuse reports of W-9 requests (issue #360, phase 5b review): the public "Report this request"
form on a vendor's page (`views.request_public.report_request`) and their review in the admin
(`apps.w9.admin`: dismiss, revoke the request). A copy of QR code sharing's
(`apps.qr_code.services.share_reports`): products may not import each other.

The page of a request asks a stranger to upload a document that holds a taxpayer ID, and shows only
the owner's account name, so the recipient needs a way to say "this is not legitimate". **The owner
is never told a report exists, or who made it.** The remedy is staff revoking the request
(`revoke_reported`).
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.core.ratelimit import normalize_ip_for_key

from ..limits import MAX_REPORT_DETAILS_LENGTH, REPORT_DEDUPE_WINDOW
from ..models import W9ReportReason, W9ReportStatus, W9Request, W9RequestReport
from .vendor_requests import is_available, revoke_request

REPEAT_MESSAGE = 'You already reported this request recently. Thank you.'


class ReportUnavailableError(ValidationError):
    """The request stopped working (revoked, expired, its owner unusable, storage off) between
    the page being served and the report arriving. Nothing was recorded; the same neutral page
    answers it as for any link that doesn't work."""

    MESSAGE = 'This request is no longer available.'

    def __init__(self) -> None:
        super().__init__(self.MESSAGE)


def create_report(
    request: W9Request,
    *,
    reason: str,
    details: str = '',
    reporter_email: str = '',
    reporter_ip: str | None = None,
) -> W9RequestReport:
    """Record a report against `request`.

    The request's row is locked for the checks and the insert, so two reports from one address
    arriving together can't both pass the repeat check.

    Raises:
        ReportUnavailableError: the link no longer works.
        ValidationError: `reason` isn't one of `W9ReportReason`, `details` is too long, or this is
            an obvious repeat (same normalised address, same request, within
            `REPORT_DEDUPE_WINDOW`).
    """
    if reason not in W9ReportReason.values:
        raise ValidationError('Choose a reason for the report.')
    if len(details) > MAX_REPORT_DETAILS_LENGTH:
        raise ValidationError(f'Details must be at most {MAX_REPORT_DETAILS_LENGTH} characters.')

    with transaction.atomic():
        fresh = (
            W9Request.objects.select_for_update(of=('self',))
            .select_related('user')
            .filter(pk=request.pk)
            .first()
        )
        if fresh is None or not is_available(fresh):
            raise ReportUnavailableError

        if reporter_ip:
            # Compared as *normalised* keys (an IPv6 address collapsed to its /64, an IPv4-mapped
            # one unwrapped: `normalize_ip_for_key`, shared with rate limiting), so a visitor
            # whose IPv6 privacy address rotates between submissions can't dodge the window. Done
            # in Python: the window is ten minutes, so there are only a handful of rows.
            normalized = normalize_ip_for_key(reporter_ip)
            recent = W9RequestReport.objects.filter(
                request=fresh,
                reporter_ip__isnull=False,
                created_at__gte=timezone.now() - REPORT_DEDUPE_WINDOW,
            ).values_list('reporter_ip', flat=True)
            if any(normalize_ip_for_key(ip) == normalized for ip in recent):
                raise ValidationError(REPEAT_MESSAGE)

        return W9RequestReport.objects.create(
            request=fresh,
            reason=reason,
            details=details,
            reporter_email=reporter_email,
            reporter_ip=reporter_ip,
        )


def dismiss_report(report: W9RequestReport, *, by: User, note: str = '') -> bool:
    """Dismiss one pending report: no action needed on its request. Returns whether this call
    dismissed it (False when it had already been reviewed)."""
    now = timezone.now()
    changed = W9RequestReport.objects.filter(pk=report.pk, status=W9ReportStatus.PENDING).update(
        status=W9ReportStatus.DISMISSED, reviewed_by=by, reviewed_at=now, resolution_note=note
    )
    if not changed:
        return False
    report.status = W9ReportStatus.DISMISSED
    report.reviewed_by = by
    report.reviewed_at = now
    report.resolution_note = note
    return True


def revoke_reported(request: W9Request, *, by: User, note: str = '') -> bool:
    """Revoke a reported request (final, like the owner's Revoke) and mark its pending reports
    `actioned`, in one transaction. Returns whether this call revoked it (False: it had already
    been revoked; its pending reports are still marked, since the remedy they asked for is in
    place). No email and no notice to the owner."""
    now = timezone.now()
    with transaction.atomic():
        revoked = revoke_request(request)
        W9RequestReport.objects.filter(request=request, status=W9ReportStatus.PENDING).update(
            status=W9ReportStatus.ACTIONED, reviewed_by=by, reviewed_at=now, resolution_note=note
        )
    return revoked
