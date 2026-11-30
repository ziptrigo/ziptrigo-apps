"""The names `apps.vendors.services` exports: a function must not share its name with a submodule
(`from .matching import ...` binds the module on the package, which once hid a queryset filter)."""

import types

import pytest

from apps.vendors import services
from apps.vendors.models import Vendor

from .support import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def test_no_exported_name_is_a_submodule():
    modules = [
        name for name in services.__all__ if isinstance(getattr(services, name), types.ModuleType)
    ]

    assert modules == []


def test_every_exported_name_exists():
    assert [name for name in services.__all__ if not hasattr(services, name)] == []


def test_the_name_filter_imported_from_the_package_filters(user):
    from apps.vendors.services import filter_by_name

    acme, _ = make_vendor(user, 'ACME'), make_vendor(user, 'Staples')

    assert list(filter_by_name(Vendor.objects.all(), 'acm')) == [acme]
    assert list(filter_by_name(Vendor.objects.all(), '')) == list(Vendor.objects.all())


def test_the_matching_module_is_still_the_module():
    from apps.vendors.services import matching

    assert isinstance(matching, types.ModuleType)
    assert callable(matching.find_vendor)
