"""The public request page's "Report this request" form. No login: reporting must work for anyone
who merely has the link. A copy of QR code sharing's."""

from django import forms

from ..limits import MAX_REPORT_DETAILS_LENGTH
from ..models import W9ReportReason

_INPUT = (
    'mt-1 w-full rounded-lg border border-gray-300 dark:border-gray-600 bg-white '
    'dark:bg-gray-800 px-3 py-2 text-sm'
)


class RequestReportForm(forms.Form):
    reason = forms.ChoiceField(
        choices=[('', 'Choose a reason'), *W9ReportReason.choices],
        label='Reason',
        widget=forms.Select(attrs={'class': _INPUT}),
    )
    details = forms.CharField(
        label='Details (optional)',
        required=False,
        max_length=MAX_REPORT_DETAILS_LENGTH,
        widget=forms.Textarea(attrs={'rows': 3, 'class': _INPUT}),
    )
    reporter_email = forms.EmailField(
        label='Your email (optional)',
        required=False,
        help_text="In case we need to follow up. We won't share it with the person who made "
        'the request.',
        widget=forms.EmailInput(attrs={'class': _INPUT, 'autocomplete': 'email'}),
    )
