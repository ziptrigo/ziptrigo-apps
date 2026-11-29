"""The message box's live preview (issue #356): the text posted, nothing else."""

from django import forms
from django.core.exceptions import ValidationError

from ..services import limits


class MessagePreviewForm(forms.Form):
    """`message` is read like the send and request forms read it (stripped, as stored), so the
    preview shows what the recipient will see. A text over the limit is refused by the service's
    own `validate_message`, with the wording the forms use, so the preview never renders more than
    a transfer can hold."""

    message = forms.CharField(label='Message', required=False)

    def clean_message(self) -> str:
        message = self.cleaned_data['message']
        try:
            limits.validate_message(message)
        except ValidationError as exc:
            raise forms.ValidationError(exc.messages[0]) from None
        return message
