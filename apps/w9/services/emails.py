"""The emails W-9 Tracker sends: "storage paused", to the account owner only and only to a
*confirmed* address. A `django.tasks` task taking a plain id and re-reading the row; the HTML part
is autoescaped (built with `format_html`) and nothing user-controlled goes into the subject. Links
are absolute (`settings.BASE_URL` + `reverse()`)."""

from uuid import UUID

from django.conf import settings
from django.tasks import task
from django.urls import reverse
from django.utils.html import format_html

from apps.accounts.models import User
from apps.billing.services import credits_url
from apps.core.services.email import send_email

STORAGE_PAUSED_SUBJECT = 'Your W-9 Tracker storage is paused'


def w9_url() -> str:
    return f'{settings.BASE_URL}{reverse("w9:dashboard")}'


@task
def send_storage_paused_email(user_id: str) -> None:
    """ "Storage is paused" -- to the owner, when the daily storage charge couldn't be paid."""
    try:
        user = User.objects.get(pk=UUID(user_id))
    except User.DoesNotExist, ValueError:
        return
    if not user.email or not user.email_confirmed or not user.is_active:
        return
    top_up = credits_url('history', absolute=True)
    lines = [
        "Your credit balance couldn't cover the storage for your W-9s.",
        'Your W-9s are safe, nothing was deleted. Until you add credits, uploads and downloads '
        'are paused.',
        '',
        f'Add credits: {top_up}',
        f'Your W-9s: {w9_url()}',
    ]
    html_body = format_html(
        "<p>Your credit balance couldn't cover the storage for your W-9s.</p>"
        '<p>Your W-9s are safe, nothing was deleted. Until you add credits, uploads and '
        'downloads are paused.</p>'
        '<p><a href="{}">Add credits</a> · <a href="{}">Your W-9s</a></p>',
        top_up,
        w9_url(),
    )
    send_email(
        to=user.email,
        subject=STORAGE_PAUSED_SUBJECT,
        text_body='\n'.join(lines),
        html_body=str(html_body),
    )
