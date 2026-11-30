"""The accounting contact endpoints of the API (`/api/w9/contacts`)."""

import pytest

from ..limits import MAX_CONTACTS_PER_USER
from ..models import W9Contact
from .api_support import auth, delete, get, limit_rule, other_auth, patch, post  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def add(client, auth, name='Pat Ledger', email='pat@harbor-cpa.com'):
    return post(client, '/contacts', auth, {'name': name, 'email': email})


class TestCreateAndList:
    def test_adds_at_the_end_and_lists_in_order(self, client, auth):
        first = add(client, auth, 'Pat', 'pat@harbor-cpa.com')
        second = add(client, auth, 'Sam', 'Sam@Harbor-CPA.com')

        assert first.status_code == 201
        assert set(first.json()) == {'id', 'name', 'email', 'position'}
        assert second.json()['email'] == 'Sam@harbor-cpa.com'  # the domain lower-cased
        listed = get(client, '/contacts', auth).json()
        assert [c['name'] for c in listed] == ['Pat', 'Sam']
        assert [c['position'] for c in listed] == [0, 1]

    def test_refusals_by_field_spend_nothing(self, client, auth, settings):
        limit_rule(settings, 'W9_EDIT_USER', 1)

        blank = add(client, auth, '  ', 'a@b.org')
        bad = add(client, auth, 'Pat', 'not-an-email')
        both = add(client, auth, '', '')

        assert blank.status_code == 400 and blank.json()['detail'].startswith('name:')
        assert (
            bad.status_code == 400 and bad.json()['detail'] == 'email: Enter a valid email address.'
        )
        assert 'name:' in both.json()['detail'] and 'email:' in both.json()['detail']
        assert add(client, auth).status_code == 201  # the budget is still whole
        assert add(client, auth, 'Sam', 'sam@x.org').status_code == 429

    def test_a_duplicate_address_and_the_cap_are_400s(self, client, auth):
        add(client, auth)

        duplicate = add(client, auth, 'Other Pat', 'PAT@harbor-cpa.com')
        assert duplicate.status_code == 400
        assert duplicate.json() == {
            'detail': 'email: You already have a contact with this email address.'
        }
        for index in range(MAX_CONTACTS_PER_USER - 1):
            assert add(client, auth, f'C{index}', f'c{index}@x.org').status_code == 201
        full = add(client, auth, 'One more', 'more@x.org')
        assert full.status_code == 400
        assert full.json() == {'detail': 'You have too many contacts. Delete one first.'}

    def test_a_duplicate_address_and_the_cap_are_refused_before_the_budget_is_charged(
        self, client, auth, settings
    ):
        add(client, auth, 'Pat', 'pat@harbor-cpa.com')
        for index in range(MAX_CONTACTS_PER_USER - 1):
            add(client, auth, f'C{index}', f'c{index}@x.org')
        limit_rule(settings, 'W9_EDIT_USER', 1)

        assert add(client, auth, 'Dup', 'PAT@harbor-cpa.com').status_code == 400
        assert add(client, auth, 'One more', 'more@x.org').status_code == 400  # the cap
        # The one hit of the budget is still whole: a change that can be made spends it.
        first = get(client, '/contacts', auth).json()[0]
        assert (
            patch(client, f'/contacts/{first["id"]}', auth, {'name': 'Renamed'}).status_code == 200
        )
        assert patch(client, f'/contacts/{first["id"]}', auth, {'name': 'Again'}).status_code == 429

    def test_unknown_keys_are_a_422(self, client, auth):
        assert (
            post(client, '/contacts', auth, {'name': 'a', 'email': 'a@b.org', 'x': 1}).status_code
            == 422
        )

    def test_only_the_callers_are_listed(self, client, auth, other_auth):
        add(client, other_auth, 'Theirs', 'theirs@x.org')

        assert get(client, '/contacts', auth).json() == []


class TestChange:
    def test_patch_changes_what_is_sent_and_nothing_else(self, client, auth):
        contact = add(client, auth).json()

        renamed = patch(client, f'/contacts/{contact["id"]}', auth, {'name': 'Patricia'})
        moved = patch(client, f'/contacts/{contact["id"]}', auth, {'email': 'pat@new.org'})

        assert (
            renamed.json()['name'] == 'Patricia' and renamed.json()['email'] == 'pat@harbor-cpa.com'
        )
        assert moved.json()['email'] == 'pat@new.org' and moved.json()['name'] == 'Patricia'

    def test_a_body_that_changes_nothing_spends_nothing(self, client, auth, settings):
        contact = add(client, auth).json()
        limit_rule(settings, 'W9_EDIT_USER', 1)

        assert patch(client, f'/contacts/{contact["id"]}', auth, {}).status_code == 200
        assert patch(client, f'/contacts/{contact["id"]}', auth, {'name': None}).status_code == 200
        assert patch(client, f'/contacts/{contact["id"]}', auth, {'name': 'x'}).status_code == 200
        assert patch(client, f'/contacts/{contact["id"]}', auth, {'name': 'y'}).status_code == 429

    def test_sending_the_values_already_stored_spends_nothing(self, client, auth, settings):
        contact = add(client, auth, 'Pat Ledger', 'pat@harbor-cpa.com').json()
        limit_rule(settings, 'W9_EDIT_USER', 1)
        path = f'/contacts/{contact["id"]}'

        same = patch(client, path, auth, {'name': ' Pat  Ledger ', 'email': 'pat@Harbor-CPA.com'})
        assert same.status_code == 200 and same.json()['name'] == 'Pat Ledger'
        assert patch(client, path, auth, {'name': 'Pat Ledger'}).status_code == 200
        # A real change still spends the hit, once.
        assert patch(client, path, auth, {'name': 'Patricia'}).status_code == 200
        assert patch(client, path, auth, {'name': 'Pat'}).status_code == 429

    def test_a_clash_is_refused_before_the_budget_is_charged(self, client, auth, settings):
        first = add(client, auth, 'Pat', 'pat@x.org').json()
        add(client, auth, 'Sam', 'sam@x.org')
        limit_rule(settings, 'W9_EDIT_USER', 1)

        assert (
            patch(client, f'/contacts/{first["id"]}', auth, {'email': 'SAM@x.org'}).status_code
            == 400
        )
        assert patch(client, f'/contacts/{first["id"]}', auth, {'name': 'Patty'}).status_code == 200

    def test_a_refused_change_is_a_400_and_a_clash_too(self, client, auth):
        first = add(client, auth, 'Pat', 'pat@x.org').json()
        add(client, auth, 'Sam', 'sam@x.org')

        assert patch(client, f'/contacts/{first["id"]}', auth, {'email': 'bad'}).status_code == 400
        clash = patch(client, f'/contacts/{first["id"]}', auth, {'email': 'SAM@x.org'})
        assert clash.status_code == 400 and clash.json()['detail'].startswith('email:')

    def test_delete(self, client, auth):
        contact = add(client, auth).json()

        assert delete(client, f'/contacts/{contact["id"]}', auth).status_code == 204
        assert W9Contact.objects.count() == 0
        assert delete(client, f'/contacts/{contact["id"]}', auth).status_code == 404

    def test_another_users_contact_is_a_404(self, client, auth, other_auth):
        contact = add(client, auth).json()

        assert (
            patch(client, f'/contacts/{contact["id"]}', other_auth, {'name': 'x'}).status_code
            == 404
        )
        assert delete(client, f'/contacts/{contact["id"]}', other_auth).status_code == 404
        assert W9Contact.objects.count() == 1


class TestReorder:
    def test_the_named_contacts_swap_places_and_the_new_order_is_answered(self, client, auth):
        ids = [add(client, auth, f'C{i}', f'c{i}@x.org').json()['id'] for i in range(3)]

        response = post(client, '/contacts/reorder', auth, {'ids': [ids[2], ids[0], ids[1]]})

        assert response.status_code == 200
        assert [c['id'] for c in response.json()] == [ids[2], ids[0], ids[1]]
        assert [c['id'] for c in get(client, '/contacts', auth).json()] == [ids[2], ids[0], ids[1]]

    def test_an_empty_list_spends_nothing_and_foreign_ids_are_ignored(
        self, client, auth, other_auth, settings
    ):
        mine = add(client, auth).json()
        theirs = add(client, other_auth, 'T', 't@x.org').json()
        limit_rule(settings, 'W9_EDIT_USER', 1)

        assert post(client, '/contacts/reorder', auth, {'ids': []}).status_code == 200
        done = post(client, '/contacts/reorder', auth, {'ids': [theirs['id'], mine['id']]})
        assert [c['id'] for c in done.json()] == [mine['id']]
        assert get(client, '/contacts', other_auth).json()[0]['id'] == theirs['id']
        assert post(client, '/contacts/reorder', auth, {'ids': [mine['id']]}).status_code == 429

    def test_malformed_and_too_many_ids_are_a_422(self, client, auth):
        assert post(client, '/contacts/reorder', auth, {'ids': ['nope']}).status_code == 422
        too_many = ['00000000-0000-0000-0000-000000000000'] * (MAX_CONTACTS_PER_USER + 1)
        assert post(client, '/contacts/reorder', auth, {'ids': too_many}).status_code == 422
