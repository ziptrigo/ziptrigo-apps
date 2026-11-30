from django import forms

from ..models import MAX_VENDOR_NAME_LENGTH

#: What the box's `maxlength` allows: twice the name limit, since the service cleans the text
#: (collapsing white space) before it judges the length. It is only a hint for the browser.
ALIAS_INPUT_MAX = MAX_VENDOR_NAME_LENGTH * 2


class VendorAliasForm(forms.Form):
    """The "Add a name" box of a vendor's page. The length is the service's call after cleaning
    (`add_alias`, "The name can be at most N characters."), like the rename form's, so the field
    has no `max_length` of its own; the box's `maxlength` is only a hint (`ALIAS_INPUT_MAX`)."""

    alias = forms.CharField(
        label='Name',
        strip=False,
        error_messages={'required': 'Enter a name.'},
    )
