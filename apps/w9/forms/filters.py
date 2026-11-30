"""The dashboard's query string: the tab, the search, and (for the "Missing W-9" tab) the year and
whether only vetted vendors are listed. Read leniently, like the other products' dashboards: a value
that doesn't validate is dropped and the default applies. `ParsedFilters.params` is the canonical
query string (defaults left out) the links are built from."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlencode

from django import forms

from ..services.listing import DEFAULT_TAB, TABS

PAGE_SIZE = 50
MIN_YEAR = 2000
MAX_YEAR = 2100


class FilterForm(forms.Form):
    status = forms.CharField(required=False, max_length=40)
    q = forms.CharField(required=False, max_length=200)
    year = forms.IntegerField(required=False, min_value=MIN_YEAR, max_value=MAX_YEAR)
    # The checkbox's own value: an unticked one posts nothing, so `filters_posted` says it was there.
    vetted = forms.CharField(required=False, max_length=5)
    filters_posted = forms.CharField(required=False, max_length=5)


@dataclass(slots=True)
class ParsedFilters:
    tab: str = DEFAULT_TAB
    q: str = ''
    year: int | None = None
    """The year asked for (`None`: the current one)."""
    vetted_only: bool = True
    params: dict[str, str] = field(default_factory=dict)

    def query(self, **overrides: str | int | None) -> str:
        merged: dict[str, str | int] = dict(self.params)
        for key, value in overrides.items():
            if value is None or value == '':
                merged.pop(key, None)
            else:
                merged[key] = value
        return urlencode(merged)

    @property
    def is_filtered(self) -> bool:
        return bool(self.q)


def parse_filters(data: Mapping, *, current_year: int) -> ParsedFilters:
    form = FilterForm(data)
    form.is_valid()  # leniently: `cleaned_data` keeps the valid fields
    cleaned = form.cleaned_data
    tab = cleaned.get('status') or DEFAULT_TAB
    if tab not in dict(TABS):
        tab = DEFAULT_TAB
    q = (cleaned.get('q') or '').strip()
    year = cleaned.get('year')
    posted = bool(cleaned.get('filters_posted'))
    # A posted form with the box unticked means "off"; without the form the default (on) applies.
    vetted = cleaned.get('vetted') or ''
    vetted_only = (vetted not in ('', '0')) if posted else vetted != '0'

    params: dict[str, str] = {}
    if tab != DEFAULT_TAB:
        params['status'] = tab
    if q:
        params['q'] = q
    if year is not None and year != current_year:
        params['year'] = str(year)
    if not vetted_only:
        params['vetted'] = '0'
    return ParsedFilters(
        tab=tab,
        q=q,
        year=year if year is not None else None,
        vetted_only=vetted_only,
        params=params,
    )
