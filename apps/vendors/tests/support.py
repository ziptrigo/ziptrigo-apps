"""A second app that uses vendors, for the registry tests: rows are kept in memory, as
`{row id: vendor id}`, and every hook call is recorded."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from django.db.models import Case, IntegerField, QuerySet, Value, When
from django.utils import timezone

from apps.accounts.models import User
from apps.vendors.models import Vendor, VendorAlias, VendorAliasSource
from apps.vendors.registry import VendorUse
from apps.vendors.services import normalize_key


def make_vendor(user: User, name: str, *, vetted: bool = False) -> Vendor:
    vendor = Vendor.objects.create(
        user=user, name=name, vetted_at=timezone.now() if vetted else None
    )
    VendorAlias.objects.create(
        user=user,
        vendor=vendor,
        key=normalize_key(name),
        name=name,
        source=VendorAliasSource.USER,
    )
    return vendor


@dataclass
class FakeApp:
    """What a W-9 Tracker-like app does with vendors."""

    label: str = 'fake'
    rows: dict[int, int] = field(default_factory=dict)  # row id -> vendor id
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    fail_on: str | None = None  # the hook that raises
    with_annotate: bool = True  # whether it gives the admin its counts in one query
    exists_calls: int = 0

    def use(self) -> VendorUse:
        return VendorUse(
            label=self.label,
            noun='forms',
            singular='form',
            count=self.count,
            exists=self.exists,
            annotate=self.annotate if self.with_annotate else None,
            reassign=self.reassign,
            renamed=self.renamed,
            merged=self.merged,
        )

    def _maybe_fail(self, hook: str) -> None:
        if self.fail_on == hook:
            raise RuntimeError(f'{hook} failed')

    def count(self, user_id: UUID, vendor_ids: Sequence[int]) -> dict[int, int]:
        self._maybe_fail('count')
        found: dict[int, int] = {}
        for vendor_id in self.rows.values():
            if vendor_id in vendor_ids:
                found[vendor_id] = found.get(vendor_id, 0) + 1
        return found

    def exists(self, user_id: UUID, vendor_id: int) -> bool:
        self.exists_calls += 1
        self._maybe_fail('exists')
        return vendor_id in self.rows.values()

    def annotate(self, queryset: QuerySet) -> QuerySet:
        self._maybe_fail('annotate')
        counts = self.count(UUID(int=0), list(set(self.rows.values())))
        whens = [When(pk=vendor_id, then=Value(n)) for vendor_id, n in counts.items()]
        expression = Case(*whens, default=Value(0), output_field=IntegerField())
        return queryset.annotate(**{f'{self.label}_count': expression})

    def reassign(self, keep: Vendor, others: Sequence[Vendor]) -> list[Any]:
        self.calls.append(('reassign', keep.pk, sorted(other.pk for other in others)))
        other_ids = {other.pk for other in others}
        moved = [row for row, vendor_id in self.rows.items() if vendor_id in other_ids]
        for row in moved:
            self.rows[row] = keep.pk
        self._maybe_fail('reassign')
        return moved

    def renamed(self, vendor: Vendor, old_name: str) -> None:
        self.calls.append(('renamed', vendor.pk, vendor.name, old_name))
        self._maybe_fail('renamed')

    def merged(self, keep: Vendor, moved: list[Any]) -> None:
        self.calls.append(('merged', keep.pk, sorted(moved)))
        self._maybe_fail('merged')


@dataclass
class DbApp(FakeApp):
    """An app with no `annotate` whose `count` reads the database (one query per call), like an
    app that counts its own table: it costs one query per page, whatever the number of vendors."""

    label: str = 'dbapp'
    with_annotate: bool = False

    def count(self, user_id: UUID, vendor_ids: Sequence[int]) -> dict[int, int]:
        list(Vendor.objects.filter(pk__in=list(vendor_ids)).values_list('pk', flat=True))
        return super().count(user_id, vendor_ids)


def fake_product(monkeypatch, label: str = 'fake', name: str = 'Forms', icon: str = 'fas fa-file'):
    """Register a product called `label` (so the app's column and section have a name, an icon and
    a place in the user's app order) for the duration of the test."""
    from apps.core import products

    monkeypatch.setitem(
        products._registry,
        label,
        products.ProductApp(
            label=label,
            name=name,
            description='A fake product.',
            url_name='vendors:list',
            icon=icon,
        ),
    )
