"""How the vendors API is wired into the site: mounted, tagged, behind the JWT login on every
route, and its schema names do not clash with another app's (the OpenAPI document keys them by
class name alone, so two with one name would silently replace each other)."""

import re
import uuid
from collections import defaultdict

import pytest
from ninja import Schema

from config.api import TAGS, api

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def operations() -> list[tuple[str, str]]:
    schema = api.get_openapi_schema()
    return [
        (method.upper(), path)
        for path, methods in schema['paths'].items()
        if path.startswith('/api/vendors')
        for method in methods
    ]


def test_the_tag_is_documented():
    description = next(tag['description'] for tag in TAGS if tag['name'] == 'Vendors')
    assert 'shared' in description and '409' in description


def test_every_operation_is_tagged():
    schema = api.get_openapi_schema()
    for path, methods in schema['paths'].items():
        if path.startswith('/api/vendors'):
            for operation in methods.values():
                assert operation['tags'] == ['Vendors'], path


def test_every_route_needs_a_token(client):
    found = operations()
    assert len(found) == 10  # a new endpoint is a deliberate change here
    for method, path in found:
        url = re.sub(r'\{(?:[a-z_]+)\}', str(uuid.uuid4().int % 1000), path)
        response = client.generic(method, url, data='{}', content_type='application/json')
        assert response.status_code == 401, (method, path)


def test_a_malformed_token_is_a_401(client):
    assert client.get('/api/vendors/', HTTP_AUTHORIZATION='Bearer nonsense').status_code == 401


def test_a_deactivated_account_is_a_401(client, funded_user):
    from apps.accounts.tokens import CustomAccessToken

    headers = {'HTTP_AUTHORIZATION': f'Bearer {CustomAccessToken.for_user(funded_user)}'}
    funded_user.status = type(funded_user).STATUS_INACTIVE
    funded_user.save()

    assert client.get('/api/vendors/', **headers).status_code == 401


def test_every_schema_is_prefixed_and_the_names_are_unique_across_the_apis():
    seen: dict[str, set[str]] = defaultdict(set)

    def walk(parent: type) -> None:
        for child in parent.__subclasses__():
            if child.__module__.startswith('apps.'):
                seen[child.__name__].add(f'{child.__module__}.{child.__qualname__}')
            walk(child)

    walk(Schema)
    mine = {name for name, where in seen.items() if any('.vendors.' in item for item in where)}
    assert mine, 'no vendors schemas found'
    assert all(name.startswith('Vendors') for name in mine), mine
    assert not {name: sorted(seen[name]) for name in mine if len(seen[name]) > 1}


def test_the_receipts_vendor_endpoints_are_still_there_but_deprecated():
    paths = api.get_openapi_schema()['paths']
    assert '/api/receipts/vendors' in paths and '/api/receipts/vendors/merge' in paths
    operations = [
        (path, method, operation)
        for path, methods in paths.items()
        if path.startswith('/api/receipts/vendors')
        for method, operation in methods.items()
    ]
    assert len(operations) == 5  # list, merge, get, patch, delete
    for path, method, operation in operations:
        assert operation['deprecated'] is True, (method, path)
        assert '/api/vendors' in operation['description'], (method, path)


def test_the_shared_vendor_endpoints_are_not_deprecated():
    for path, methods in api.get_openapi_schema()['paths'].items():
        if path.startswith('/api/vendors'):
            for method, operation in methods.items():
                assert not operation.get('deprecated'), (method, path)


def test_the_list_is_in_the_spec_once_and_served_both_ways(client, funded_user):
    from apps.accounts.tokens import CustomAccessToken

    paths = api.get_openapi_schema()['paths']
    assert '/api/vendors/' in paths and '/api/vendors' not in paths
    headers = {'HTTP_AUTHORIZATION': f'Bearer {CustomAccessToken.for_user(funded_user)}'}
    assert client.get('/api/vendors', **headers).status_code == 200
    assert client.get('/api/vendors/', **headers).status_code == 200
    assert client.get('/api/vendors').status_code == 401


def test_every_alias_source_is_in_the_schema():
    """`VendorsAliasSchema.source` is generated from the model's choices, so a new source is in
    the spec as soon as it is added."""
    from apps.vendors.models import VendorAliasSource

    spec = api.get_openapi_schema()['components']['schemas']['VendorsAliasSchema']
    assert set(spec['properties']['source']['enum']) == {c.value for c in VendorAliasSource}
