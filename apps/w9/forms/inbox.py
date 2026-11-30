from django import forms

from apps.core.services.mail.addresses import parse_allowlist

SENDER_MODES = (('any', 'Anyone'), ('only', 'Only these'))


class InboxSettingsForm(forms.Form):
    """Accepted senders of the W-9 email intake (issue #360, phase 5a). Validation is the shared
    `addresses.parse_allowlist`, so a typo shows the same friendly message as it would through the
    API."""

    sender_mode = forms.ChoiceField(
        label='Accepted senders',
        choices=SENDER_MODES,
        error_messages={'invalid_choice': 'Choose anyone or only these senders.'},
    )
    sender_allowlist = forms.CharField(label='Accepted senders', required=False, strip=False)

    def clean_sender_allowlist(self) -> str:
        return self.cleaned_data['sender_allowlist'].strip()

    def clean(self) -> dict:
        cleaned = super().clean() or {}
        if cleaned.get('sender_mode') != 'only':
            cleaned['sender_allowlist'] = ''
        elif 'sender_allowlist' in cleaned:
            try:
                entries = parse_allowlist(cleaned['sender_allowlist'])
            except forms.ValidationError as exc:
                self.add_error('sender_allowlist', exc)
            else:
                if not entries:
                    self.add_error(
                        'sender_allowlist',
                        'Enter at least one address, or choose Anyone to accept all senders.',
                    )
        return cleaned
