from django import forms

from apps.accounts.models import User

from ..models import (
    MAX_ADDRESS_LENGTH,
    MAX_NAME_LENGTH,
    MAX_NOTES_LENGTH,
    Decision,
    LlcTaxClass,
    TaxClassification,
    TinType,
)
from ..services.actions import clean_fields, resolve_vendor


class W9Form(forms.Form):
    """The W-9 page's form. Every rule lives in `services.actions` (`clean_fields`,
    `resolve_vendor`, what `update_w9` applies again); this only gathers the fields and turns a
    service's `ValidationError` into per-field form errors, so the page shows the same messages.
    Values stay the text the user typed; the service normalizes them.

    The vendor is the typed name, plus the `vendor_id` of one the user picked from the field's list
    (the page clears it as soon as the text is edited, and the service double checks that the
    text still is that vendor's name)."""

    vendor = forms.CharField(label='Vendor', required=False, strip=False)
    vendor_id = forms.CharField(label='Vendor', required=False)
    legal_name = forms.CharField(
        label='Legal name', required=False, strip=False, max_length=MAX_NAME_LENGTH * 2
    )
    business_name = forms.CharField(
        label='Business name', required=False, strip=False, max_length=MAX_NAME_LENGTH * 2
    )
    tax_classification = forms.ChoiceField(
        label='Tax classification', required=False, choices=[('', ''), *TaxClassification.choices]
    )
    llc_tax_class = forms.ChoiceField(
        label='LLC tax class', required=False, choices=[('', ''), *LlcTaxClass.choices]
    )
    other_classification = forms.CharField(
        label='Other classification', required=False, strip=False
    )
    exempt_payee_code = forms.CharField(label='Exempt payee code', required=False, strip=False)
    fatca_code = forms.CharField(label='FATCA code', required=False, strip=False)
    address = forms.CharField(
        label='Address',
        required=False,
        strip=False,
        widget=forms.Textarea(attrs={'maxlength': MAX_ADDRESS_LENGTH}),
    )
    tin_type = forms.ChoiceField(
        label='Taxpayer ID type', required=False, choices=[('', ''), *TinType.choices]
    )
    tin_last4 = forms.CharField(label='Last 4 digits', required=False, strip=False, max_length=64)
    # ISO only (what the date field sends): `09/10/2026` would be read as September, silently.
    signed_on = forms.DateField(label='Signed on', required=False, input_formats=['%Y-%m-%d'])
    form_revision = forms.CharField(label='Form revision', required=False, strip=False)
    notes = forms.CharField(
        label='Notes',
        required=False,
        strip=False,
        widget=forms.Textarea(attrs={'maxlength': MAX_NOTES_LENGTH}),
    )

    def __init__(self, *args, user: User, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        cleaned = super().clean()
        # Check the fields that parsed, so every problem is reported in one go.
        valid = {name: value for name, value in cleaned.items() if name not in self.errors}
        fields = {k: v for k, v in valid.items() if k not in ('vendor', 'vendor_id')}
        try:
            clean_fields(fields)
        except forms.ValidationError as exc:
            self.add_error(None, exc)
        if 'vendor' in valid and 'vendor' not in self.errors:
            try:
                resolve_vendor(self.user, valid.get('vendor'), valid.get('vendor_id'))
            except forms.ValidationError as exc:
                self.add_error(None, exc if hasattr(exc, 'error_dict') else {'vendor': exc})
        return cleaned


class DecisionForm(forms.Form):
    """The 1099 decision of a vendor for a tax year (the W-9 page and the vendor page post it)."""

    vendor = forms.IntegerField(label='Vendor', min_value=1)
    # (Which years can be set is the service's call: `Choose one of the last five years.`)
    tax_year = forms.IntegerField(label='Tax year', min_value=1, max_value=9999)
    decision = forms.ChoiceField(label='Decision', choices=Decision.choices)
    note = forms.CharField(label='Note', required=False, strip=False)
