"""The Vendors page's query string (tab, search and where the user came from) and the forms its
dialogs post."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from urllib.parse import urlencode

from django import forms

from ..models import MAX_VENDOR_NAME_LENGTH

#: Vendors per page, like the receipts dashboard's list.
VENDOR_PAGE_SIZE = 50

DEFAULT_VENDOR_TAB = 'all'

#: The tabs every user has; the apps may add more (`VendorUse.tabs`).
VENDOR_TABS = (
    ('all', 'All'),
    ('to_vet', 'To vet'),
    ('vetted', 'Vetted'),
)

#: The query parameter that says which app the user came from (its label), for the back link.
FROM_PARAM = 'from'


class VendorFilterForm(forms.Form):
    status = forms.CharField(required=False, max_length=40)
    q = forms.CharField(required=False, max_length=200)


@dataclass(slots=True)
class ParsedVendorFilters:
    """The Vendors page's tab and search, plus the canonical query-string `params` (defaults left
    out) for building links, like `ParsedFilters` on the receipts dashboard. `from_label` is the
    app the user came from: it is carried through every link (`query`) but is not a filter."""

    status: str = DEFAULT_VENDOR_TAB
    q: str = ''
    from_label: str = ''
    params: dict[str, str] = field(default_factory=dict)

    def query(self, **overrides: str | int | None) -> str:
        merged: dict[str, str | int] = dict(self.params)
        for key, value in overrides.items():
            if value is None or value == '':
                merged.pop(key, None)
            else:
                merged[key] = value
        if self.from_label:
            merged[FROM_PARAM] = self.from_label
        return urlencode(merged)

    def reset_status(self) -> None:
        """Back to the default tab (the one that was asked for turned out to be unavailable)."""
        self.status = DEFAULT_VENDOR_TAB
        self.params.pop('status', None)

    @property
    def is_filtered(self) -> bool:
        return bool(self.params)


def parse_vendor_filters(
    data: Mapping, *, tabs: Collection[str] = (), from_labels: Collection[str] = ()
) -> ParsedVendorFilters:
    """Read `status`, `q` and `from` leniently from a query string (or a POST that carries them
    along): a value that doesn't validate is dropped and the default applies. `tabs` are the keys
    of the apps' extra tabs, and `from_labels` the apps a `from` may name."""
    form = VendorFilterForm(data)
    form.is_valid()  # leniently: `cleaned_data` keeps the valid fields
    allowed = {key for key, _ in VENDOR_TABS} | set(tabs)
    status = form.cleaned_data.get('status') or DEFAULT_VENDOR_TAB
    if status not in allowed:
        status = DEFAULT_VENDOR_TAB
    q = (form.cleaned_data.get('q') or '').strip()
    from_label = str(data.get(FROM_PARAM) or '')
    params: dict[str, str] = {}
    if status != DEFAULT_VENDOR_TAB:
        params['status'] = status
    if q:
        params['q'] = q
    return ParsedVendorFilters(
        status=status,
        q=q,
        from_label=from_label if from_label in from_labels else '',
        params=params,
    )


class VendorNameForm(forms.Form):
    """The rename modal: the new name, and whether the vendor is vetted afterwards."""

    name = forms.CharField(
        label='Name',
        strip=False,
        max_length=MAX_VENDOR_NAME_LENGTH,
        error_messages={'required': 'Enter a vendor name.'},
    )
    vetted = forms.BooleanField(label='Vetted', required=False)
