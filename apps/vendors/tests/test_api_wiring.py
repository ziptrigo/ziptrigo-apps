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
    assert len(found) == 8  # a new endpoint is a deliberate change here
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


def test_the_receipts_vendor_endpoints_are_still_there():
    paths = api.get_openapi_schema()['paths']
    assert '/api/receipts/vendors' in paths and '/api/receipts/vendors/merge' in paths
