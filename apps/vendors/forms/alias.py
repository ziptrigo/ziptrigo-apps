from django import forms

from ..models import MAX_VENDOR_NAME_LENGTH


class VendorAliasForm(forms.Form):
    """The "Add a name" box of a vendor's page. The length is the service's call after cleaning
    (`add_alias`), like the rename form's, so the box has no `max_length` of its own."""

    alias = forms.CharField(
        label='Name',
        strip=False,
        error_messages={'required': 'Enter a name.'},
        max_length=MAX_VENDOR_NAME_LENGTH * 2,
    )
