"""The message box's live preview (issue #356): the text posted, nothing else."""

from django import forms

from ..services.limits import MAX_MESSAGE_LENGTH


class MessagePreviewForm(forms.Form):
    """`message` is read as typed (`strip=False`): the preview shows what the recipient will see.
    A text over the message limit is refused with the message the send form would show, so the
    preview never renders more than a transfer can hold."""

    message = forms.CharField(
        label='Message', required=False, strip=False, max_length=MAX_MESSAGE_LENGTH
    )
