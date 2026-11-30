"""Accounting contacts: the service rules and the settings page."""

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from apps.w9.limits import MAX_CONTACTS_PER_USER
from apps.w9.models import W9Contact
from apps.w9.services import contacts

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


def refused(fn, *args, **kwargs) -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        fn(*args, **kwargs)
    return caught.value


class TestService:
    def test_a_contact_is_added_at_the_end_with_its_domain_lowercased(self, funded_user):
        first = contacts.create_contact(funded_user, '  Sam   Rivera ', 'Sam@HARBOR-CPA.com ')
        second = contacts.create_contact(funded_user, 'Pat', 'pat@x.org')

        assert (first.name, first.email) == ('Sam Rivera', 'Sam@harbor-cpa.com')
        assert [c.pk for c in contacts.list_contacts(funded_user)] == [first.pk, second.pk]
        assert (first.position, second.position) == (0, 1)

    def test_control_and_format_characters_are_dropped_from_a_name(self, funded_user):
        contact = contacts.create_contact(funded_user, 'Sam‮ Rivera​', 'sam@x.org')

        assert contact.name == 'Sam Rivera'

    @pytest.mark.parametrize(
        ('name', 'email', 'field', 'message'),
        [
            ('', 'a@x.org', 'name', 'Give the contact a name.'),
            ('​', 'a@x.org', 'name', 'Give the contact a name.'),
            ('x' * 101, 'a@x.org', 'name', 'Keep the name to 100 characters or fewer.'),
            ('A', '', 'email', "Enter the contact's email address."),
            ('A', 'not-an-address', 'email', 'Enter a valid email address.'),
            ('A', 'a@' + 'x' * 260 + '.org', 'email', 'Enter a valid email address.'),
        ],
    )
    def test_field_refusals(self, funded_user, name, email, field, message):
        error = refused(contacts.create_contact, funded_user, name, email)

        assert error.message_dict == {field: [message]}
        assert not W9Contact.objects.exists()

    def test_the_same_address_ignoring_case_is_refused(self, funded_user):
        contacts.create_contact(funded_user, 'Sam', 'sam@x.org')

        error = refused(contacts.create_contact, funded_user, 'Other', 'SAM@x.org')

        assert error.message_dict == {'email': [contacts.DUPLICATE_MESSAGE]}

    def test_another_user_may_have_the_same_address(self, funded_user, other_user):
        contacts.create_contact(funded_user, 'Sam', 'sam@x.org')

        assert contacts.create_contact(other_user, 'Sam', 'sam@x.org').pk

    def test_at_most_twenty_contacts(self, funded_user):
        for index in range(MAX_CONTACTS_PER_USER):
            contacts.create_contact(funded_user, f'C{index}', f'c{index}@x.org')

        error = refused(contacts.create_contact, funded_user, 'One more', 'more@x.org')

        assert error.message_dict == {'__all__': [contacts.TOO_MANY_MESSAGE]}
        assert W9Contact.objects.count() == MAX_CONTACTS_PER_USER

    def test_a_contact_is_changed_and_its_own_address_is_not_a_clash(self, funded_user):
        mine = contacts.create_contact(funded_user, 'Sam', 'sam@x.org')
        other = contacts.create_contact(funded_user, 'Pat', 'pat@x.org')

        contacts.update_contact(mine, name='Samuel', email='SAM@x.org')
        error = refused(contacts.update_contact, mine, email='pat@x.org')

        mine.refresh_from_db()
        assert (mine.name, mine.email) == ('Samuel', 'SAM@x.org')
        assert error.message_dict == {'email': [contacts.DUPLICATE_MESSAGE]}
        assert other.email == 'pat@x.org'

    def test_updating_a_contact_that_is_gone_is_refused(self, funded_user):
        contact = contacts.create_contact(funded_user, 'Sam', 'sam@x.org')
        W9Contact.objects.filter(pk=contact.pk).delete()

        assert refused(contacts.update_contact, contact, name='Z').message_dict == {
            '__all__': ['This contact no longer exists.']
        }

    def test_delete_is_idempotent_and_only_the_owners(self, funded_user, other_user):
        contact = contacts.create_contact(funded_user, 'Sam', 'sam@x.org')
        contact.user_id = other_user.pk  # a stale or forged object of someone else

        contacts.delete_contact(contact)

        assert W9Contact.objects.filter(pk=contact.pk).exists()
        contact.user_id = funded_user.pk
        contacts.delete_contact(contact)
        contacts.delete_contact(contact)
        assert not W9Contact.objects.exists()

    def test_reorder_swaps_the_places_the_named_contacts_hold(self, funded_user, other_user):
        a, b, c = (contacts.create_contact(funded_user, n, f'{n}@x.org') for n in 'abc')
        foreign = contacts.create_contact(other_user, 'z', 'z@x.org')

        contacts.reorder_contacts(funded_user, [c.pk, foreign.pk, a.pk])

        assert [x.pk for x in contacts.list_contacts(funded_user)] == [c.pk, b.pk, a.pk]
        foreign.refresh_from_db()
        assert foreign.position == 0

    def test_reorder_numbers_tied_positions_first(self, funded_user):
        a, b = (contacts.create_contact(funded_user, n, f'{n}@x.org') for n in 'ab')
        W9Contact.objects.filter(pk__in=[a.pk, b.pk]).update(position=0)

        contacts.reorder_contacts(funded_user, [b.pk, a.pk])

        assert [x.pk for x in contacts.list_contacts(funded_user)] == [b.pk, a.pk]
        assert len({x.position for x in contacts.list_contacts(funded_user)}) == 2

    def test_contacts_by_id_refuses_what_is_not_the_users(self, funded_user, other_user):
        mine = contacts.create_contact(funded_user, 'Sam', 'sam@x.org')
        theirs = contacts.create_contact(other_user, 'Pat', 'pat@x.org')

        assert contacts.contacts_by_id(funded_user, [mine.pk]) == [mine]
        assert contacts.contacts_by_id(funded_user, []) == []
        for bad in ([theirs.pk], ['nope'], [mine.pk, theirs.pk]):
            assert refused(contacts.contacts_by_id, funded_user, bad).message_dict == {
                'contacts': ['Choose your own contacts.']
            }


class TestPage:
    def test_it_needs_a_login(self, client):
        assert client.get(reverse('w9:settings')).status_code == 302
        assert client.post(reverse('w9:settings'), {}).status_code == 302

    def test_the_page_lists_the_contacts(self, web, funded_user):
        contacts.create_contact(funded_user, 'Sam Rivera', 'sam@harbor-cpa.com')

        response = web.get(reverse('w9:settings'))

        text = response.content.decode()
        assert response.status_code == 200
        assert 'Sam Rivera' in text and 'sam@harbor-cpa.com' in text
        assert 'Accounting contacts' in text

    def test_adding_answers_the_list_again(self, web, funded_user):
        response = web.post(reverse('w9:settings'), {'name': 'Sam', 'email': 'sam@x.org'}, **HTMX)

        assert response.status_code == 200
        assert 'sam@x.org' in response.content.decode()
        assert W9Contact.objects.get().user_id == funded_user.pk

    def test_adding_without_htmx_redirects_to_the_page(self, web):
        response = web.post(reverse('w9:settings'), {'name': 'Sam', 'email': 'sam@x.org'})

        assert response.status_code == 302 and response['Location'] == reverse('w9:settings')

    def test_a_refusal_is_a_422_into_the_slot_with_every_problem(self, web):
        response = web.post(reverse('w9:settings'), {'name': '', 'email': 'nope'}, **HTMX)

        text = response.content.decode()
        assert response.status_code == 422
        assert response['HX-Retarget'] == '#w9-contact-msg'
        assert 'Name: Give the contact a name.' in text
        assert 'Email: Enter a valid email address.' in text
        assert 'data-field-error="name"' in text and 'data-field-error="email"' in text
        assert not W9Contact.objects.exists()

    def test_a_clash_and_the_cap_are_refused_the_same_way(self, web, funded_user):
        contacts.create_contact(funded_user, 'Sam', 'sam@x.org')

        response = web.post(reverse('w9:settings'), {'name': 'S', 'email': 'SAM@x.org'}, **HTMX)

        assert response.status_code == 422
        assert contacts.DUPLICATE_MESSAGE in response.content.decode()

    def test_a_refused_form_spends_no_budget(self, web, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'W9_EDIT_USER': (1, 60)}

        for _ in range(3):
            assert (
                web.post(reverse('w9:settings'), {'name': '', 'email': ''}, **HTMX).status_code
                == 422
            )
        first = web.post(reverse('w9:settings'), {'name': 'A', 'email': 'a@x.org'}, **HTMX)
        second = web.post(reverse('w9:settings'), {'name': 'B', 'email': 'b@x.org'}, **HTMX)

        assert (first.status_code, second.status_code) == (200, 429)
        assert W9Contact.objects.count() == 1

    def test_edit_changes_name_and_email(self, web, funded_user):
        contact = contacts.create_contact(funded_user, 'Sam', 'sam@x.org')

        response = web.post(
            reverse('w9:contact-edit', args=[contact.pk]),
            {'name': 'Samuel', 'email': 'samuel@x.org'},
            **HTMX,
        )

        contact.refresh_from_db()
        assert response.status_code == 200
        assert (contact.name, contact.email) == ('Samuel', 'samuel@x.org')

    def test_edit_refusal_is_a_422(self, web, funded_user):
        contact = contacts.create_contact(funded_user, 'Sam', 'sam@x.org')

        response = web.post(
            reverse('w9:contact-edit', args=[contact.pk]), {'name': 'S', 'email': 'bad'}, **HTMX
        )

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#w9-contact-msg'

    def test_delete_flashes_and_redirects(self, web, funded_user):
        contact = contacts.create_contact(funded_user, 'Sam', 'sam@x.org')

        response = web.post(reverse('w9:contact-delete', args=[contact.pk]))

        assert response.status_code == 302 and response['Location'] == reverse('w9:settings')
        assert not W9Contact.objects.exists()
        assert 'Deleted Sam.' in web.get(reverse('w9:settings')).content.decode()

    def test_another_users_contact_is_a_404_everywhere(self, web, other_user):
        theirs = contacts.create_contact(other_user, 'Pat', 'pat@x.org')

        for name in ('contact-edit', 'contact-delete'):
            assert web.post(reverse(f'w9:{name}', args=[theirs.pk]), {}).status_code == 404
        assert W9Contact.objects.filter(pk=theirs.pk).exists()

    def test_reorder_answers_204_and_saves_the_order(self, web, funded_user):
        a, b = (contacts.create_contact(funded_user, n, f'{n}@x.org') for n in 'ab')

        response = web.post(reverse('w9:contact-reorder'), {'ids[]': [str(b.pk), str(a.pk)]})

        assert response.status_code == 204
        assert [c.pk for c in contacts.list_contacts(funded_user)] == [b.pk, a.pk]

    def test_reorder_refuses_unreadable_ids(self, web):
        response = web.post(reverse('w9:contact-reorder'), {'ids[]': ['nope']}, **HTMX)

        assert response.status_code == 422
        assert 'Could not read the new order.' in response.content.decode()

    def test_the_page_makes_a_constant_number_of_queries(
        self, web, funded_user, django_assert_max_num_queries
    ):
        for index in range(10):
            contacts.create_contact(funded_user, f'C{index}', f'c{index}@x.org')

        # (The email section adds the settings, the address and the recent emails: see
        # `test_inbox_settings.py` for its own count.)
        with django_assert_max_num_queries(22):
            assert web.get(reverse('w9:settings')).status_code == 200

    def test_a_logged_out_client_cannot_post(self, funded_user):
        contact = contacts.create_contact(funded_user, 'Sam', 'sam@x.org')

        assert Client().post(reverse('w9:contact-delete', args=[contact.pk])).status_code == 302
        assert W9Contact.objects.filter(pk=contact.pk).exists()
