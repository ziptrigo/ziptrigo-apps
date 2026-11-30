"""Adding and removing the other names a vendor is known by (issue #381): the services, the section
on a vendor's page and its two views, the merge offer for a clash, and the JWT API."""

import html

import pytest
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.receipts.tests.factories import create_vendor
from apps.vendors.models import Vendor, VendorAlias, VendorAliasSource
from apps.vendors.services import (
    MAX_ALIASES_PER_VENDOR,
    OWN_NAME_MESSAGE,
    AliasTaken,
    VendorNameTaken,
    add_alias,
    match_vendor,
    normalize_key,
    remove_alias,
    rename_vendor,
)

from .api_support import auth, delete, get, other_auth, post  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HX = {'HTTP_HX_REQUEST': 'true'}


@pytest.fixture
def ross(funded_user):
    return create_vendor(funded_user, 'Ross', vetted=True)


def other_names(vendor):
    return sorted(
        VendorAlias.objects.filter(vendor=vendor)
        .exclude(key=normalize_key(vendor.name))
        .values_list('name', flat=True)
    )


class TestAddAlias:
    def test_adds_a_user_alias_that_future_matching_uses(self, funded_user, ross):
        alias, added = add_alias(ross, '  Ross   Dress For Less ')

        assert added is True
        assert (alias.name, alias.source) == ('Ross Dress For Less', VendorAliasSource.USER)
        assert alias.key == normalize_key('Ross Dress For Less')
        matched = match_vendor(funded_user, 'ROSS DRESS FOR LESS')
        assert matched is not None and matched.pk == ross.pk

    def test_a_name_that_differs_only_by_case_punctuation_or_ending_is_already_known(self, ross):
        add_alias(ross, 'Ross Dress For Less')

        _, again = add_alias(ross, 'ross dress for less, inc.')
        _, own = add_alias(ross, 'ROSS, Inc')

        assert (again, own) == (False, False)
        assert other_names(ross) == ['Ross Dress For Less']

    def test_the_vendors_own_name_is_not_added_twice(self, ross):
        _, added = add_alias(ross, 'Ross, Inc')

        assert added is False
        assert VendorAlias.objects.filter(vendor=ross).count() == 1

    def test_another_vendors_alias_key_is_refused_naming_that_vendor(self, funded_user, ross):
        acme = create_vendor(funded_user, 'ACME', aliases=('Acme Industries',))

        with pytest.raises(AliasTaken) as clash:
            add_alias(ross, 'acme industries LLC')

        assert clash.value.other == acme
        assert isinstance(clash.value, VendorNameTaken)  # the API's 409 catches both
        assert 'already belongs to your vendor ACME' in clash.value.messages[0]
        assert other_names(ross) == []

    def test_another_vendors_name_is_refused(self, funded_user, ross):
        acme = create_vendor(funded_user, 'ACME')

        with pytest.raises(AliasTaken) as clash:
            add_alias(ross, 'Acme')

        assert clash.value.other == acme

    def test_the_same_name_can_belong_to_another_users_vendor(self, other_user, ross):
        create_vendor(other_user, 'ACME')

        _, added = add_alias(ross, 'ACME')

        assert added is True

    @pytest.mark.parametrize('name', ['', '   ', '\t'])
    def test_an_empty_name_is_refused(self, ross, name):
        with pytest.raises(ValidationError) as error:
            add_alias(ross, name)

        assert error.value.messages == ['Enter a name.']

    def test_a_too_long_name_is_refused(self, ross):
        with pytest.raises(ValidationError) as error:
            add_alias(ross, 'x' * 256)

        assert 'at most 255 characters' in error.value.messages[0]

    def test_a_vendor_whose_name_has_the_key_but_no_alias_row_is_a_clash(self, funded_user, ross):
        acme = create_vendor(funded_user, 'ACME Inc', vetted=True)
        VendorAlias.objects.filter(vendor=acme).delete()  # an older row with no own-name alias

        with pytest.raises(AliasTaken) as error:
            add_alias(ross, 'Acme')

        assert error.value.other.pk == acme.pk

    def test_rename_detects_the_same_clash(self, funded_user, ross):
        acme = create_vendor(funded_user, 'ACME Inc', vetted=True)
        VendorAlias.objects.filter(vendor=acme).delete()

        with pytest.raises(VendorNameTaken) as error:
            rename_vendor(ross, 'Acme')

        assert error.value.other.pk == acme.pk

    def test_control_characters_are_dropped(self, ross):
        alias, _ = add_alias(ross, 'Ross\x00\x07 Dress')

        assert alias.name == 'Ross Dress'

    def test_there_is_a_cap_on_the_other_names(self, funded_user, ross):
        for number in range(MAX_ALIASES_PER_VENDOR):
            add_alias(ross, f'Name {number}')

        with pytest.raises(ValidationError) as error:
            add_alias(ross, 'One more')
        _, known = add_alias(ross, 'name 0')

        assert f'at most {MAX_ALIASES_PER_VENDOR} other names' in error.value.messages[0]
        assert known is False  # a name it already has is not a new one

    def test_a_vendor_gone_since_it_was_read_does_not_exist(self, ross):
        stale = Vendor.objects.get(pk=ross.pk)
        Vendor.objects.filter(pk=ross.pk).delete()

        with pytest.raises(Vendor.DoesNotExist):
            add_alias(stale, 'Ross Dress')


class TestRemoveAlias:
    def test_removes_it_and_matching_stops(self, funded_user, ross):
        alias, _ = add_alias(ross, 'Ross Dress For Less')

        assert remove_alias(ross, alias.pk) is True

        assert other_names(ross) == []
        matched = match_vendor(funded_user, 'Ross Dress For Less')
        assert matched is None or matched.pk != ross.pk

    def test_any_source_can_be_removed(self, funded_user):
        vendor = create_vendor(funded_user, 'ACME', aliases=('Acme Read',))
        alias = VendorAlias.objects.get(vendor=vendor, name='Acme Read')

        assert alias.source == VendorAliasSource.EXTRACTED
        assert remove_alias(vendor, alias.pk) is True

    def test_the_vendors_own_name_stays(self, ross):
        own = VendorAlias.objects.get(vendor=ross, key=normalize_key('Ross'))

        with pytest.raises(ValidationError) as error:
            remove_alias(ross, own.pk)

        assert error.value.messages == [OWN_NAME_MESSAGE]
        assert VendorAlias.objects.filter(pk=own.pk).exists()

    def test_one_that_is_gone_or_another_vendors_changes_nothing(self, funded_user, ross):
        acme = create_vendor(funded_user, 'ACME', aliases=('Acme One',))
        theirs = VendorAlias.objects.get(vendor=acme, name='Acme One')

        assert remove_alias(ross, 999999) is False
        assert remove_alias(ross, theirs.pk) is False
        assert VendorAlias.objects.filter(pk=theirs.pk).exists()

    def test_a_removed_name_can_be_taken_by_another_vendor(self, funded_user, ross):
        alias, _ = add_alias(ross, 'Shared Name')
        acme = create_vendor(funded_user, 'ACME')
        remove_alias(ross, alias.pk)

        _, added = add_alias(acme, 'Shared Name')

        assert added is True


def detail(web, vendor, **query):
    return web.get(reverse('vendors:detail', args=[vendor.pk]), query)


class TestSection:
    def test_the_page_lists_the_names_with_a_remove_button_and_an_add_box(self, web, ross):
        alias, _ = add_alias(ross, 'Ross Stores')
        alias2, _ = add_alias(ross, 'Ross Dress For Less')

        content = detail(web, ross).content.decode()

        assert 'id="vendor-aliases"' in content
        assert f'data-alias="{alias.pk}"' in content and f'data-alias="{alias2.pk}"' in content
        assert f'data-alias-remove="{alias.pk}"' in content
        assert 'Remove the name Ross Dress For Less' in content
        assert f'action="{reverse("vendors:alias-add", args=[ross.pk])}"' in content
        assert 'id="vendor-alias-name"' in content
        assert content.count('data-alias="') == 2  # not its own name

    def test_a_vendor_with_no_other_names_says_so(self, web, ross):
        assert 'No other names yet.' in detail(web, ross).content.decode()

    def test_the_page_costs_the_same_however_many_names(self, web, ross):
        with CaptureQueriesContext(connection) as few:
            detail(web, ross)
        for number in range(10):
            add_alias(ross, f'Name {number}')
        with CaptureQueriesContext(connection) as many:
            detail(web, ross)

        assert len(many) == len(few)

    def test_a_full_vendor_has_no_add_box(self, web, ross, monkeypatch):
        monkeypatch.setattr('apps.vendors.views.aliases.MAX_ALIASES_PER_VENDOR', 1)
        add_alias(ross, 'Ross Dress')

        content = detail(web, ross).content.decode()

        assert 'at most 1 other names' in content
        assert 'id="vendor-alias-name"' not in content


class TestAddView:
    def url(self, vendor):
        return reverse('vendors:alias-add', args=[vendor.pk])

    def test_needs_a_login_and_post(self, client, web, ross):
        assert client.post(self.url(ross), {'alias': 'x'}).status_code == 302
        assert web.get(self.url(ross)).status_code == 405

    def test_adds_a_name_and_answers_the_section(self, web, ross):
        response = web.post(self.url(ross), {'alias': 'Ross Dress For Less'}, **HX)

        content = response.content.decode()
        assert response.status_code == 200
        assert 'id="vendor-aliases"' in content and '<html' not in content
        assert 'Ross Dress For Less' in content
        assert 'Added &quot;Ross Dress For Less&quot;.' in content
        assert other_names(ross) == ['Ross Dress For Less']

    def test_a_known_name_says_so(self, web, ross):
        add_alias(ross, 'Ross Dress For Less')

        response = web.post(self.url(ross), {'alias': 'ross dress for less'}, **HX)

        assert response.status_code == 200
        assert 'is already known as' in response.content.decode()
        assert other_names(ross) == ['Ross Dress For Less']

    def test_an_empty_name_is_a_422_with_the_message_under_the_box(self, web, ross):
        response = web.post(self.url(ross), {'alias': '  '}, **HX)

        content = response.content.decode()
        assert response.status_code == 422
        assert 'Enter a name.' in content and 'aria-invalid="true"' in content

    def test_a_too_long_name_gets_the_services_wording_and_the_box_a_maxlength(self, web, ross):
        response = web.post(self.url(ross), {'alias': 'x' * 300}, **HX)

        content = response.content.decode()
        assert response.status_code == 422
        assert 'The name can be at most 255 characters.' in content
        assert 'maxlength="510"' in content

    def test_a_clash_is_a_422_that_offers_the_merge(self, web, funded_user, ross):
        acme = create_vendor(funded_user, 'ACME', aliases=('Acme Industries',))

        response = web.post(
            self.url(ross), {'alias': 'Acme Industries Inc', 'from': 'receipts'}, **HX
        )

        content = response.content.decode()
        assert response.status_code == 422
        assert 'already belongs to your vendor ACME' in content
        assert f'data-alias-clash="{acme.pk}"' in content
        assert f'?source={ross.pk}&amp;keep={acme.pk}&amp;next=' in content
        assert 'then=detail' in content
        assert 'value="Acme Industries Inc"' in content  # what was typed is kept
        assert other_names(ross) == []

    def test_the_merge_dialog_preselects_the_vendor_that_has_the_name(self, web, funded_user, ross):
        acme = create_vendor(funded_user, 'ACME')

        response = web.get(
            reverse('vendors:merge'), {'source': ross.pk, 'keep': acme.pk, 'then': 'detail'}, **HX
        )

        assert f'<option value="{acme.pk}" selected>' in response.content.decode()

    def test_another_users_vendor_is_a_404(self, web, other_user):
        theirs = create_vendor(other_user, 'Theirs')

        assert web.post(self.url(theirs), {'alias': 'x'}, **HX).status_code == 404
        assert VendorAlias.objects.filter(vendor=theirs).count() == 1

    def test_without_htmx_it_flashes_and_goes_back(self, web, ross):
        response = web.post(self.url(ross), {'alias': 'Ross Dress'})
        refused = web.post(self.url(ross), {'alias': ''})

        assert response.status_code == 302 and refused.status_code == 302
        assert response['Location'] == reverse('vendors:detail', args=[ross.pk])
        assert [str(m) for m in get_messages(response.wsgi_request)] == ['Added "Ross Dress".']
        assert 'Name: Enter a name.' in [str(m) for m in get_messages(refused.wsgi_request)]


class TestRemoveView:
    def url(self, vendor, alias_id):
        return reverse('vendors:alias-remove', args=[vendor.pk, alias_id])

    def test_removes_a_name_and_answers_the_section(self, web, ross):
        alias, _ = add_alias(ross, 'Ross Dress For Less')

        response = web.post(self.url(ross, alias.pk), {}, **HX)

        content = response.content.decode()
        assert response.status_code == 200
        assert 'Removed &quot;Ross Dress For Less&quot;.' in content
        assert 'data-alias="' not in content
        assert other_names(ross) == []

    def test_one_already_gone_is_fine(self, web, ross):
        assert web.post(self.url(ross, 424242), {}, **HX).status_code == 200

    def test_the_vendors_own_name_is_a_422(self, web, ross):
        own = VendorAlias.objects.get(vendor=ross, key=normalize_key('Ross'))

        response = web.post(self.url(ross, own.pk), {}, **HX)

        assert response.status_code == 422
        assert "own name can't be removed" in html.unescape(response.content.decode())

    def test_another_vendors_name_is_a_404_and_another_users_reads_as_gone(
        self, web, funded_user, other_user, ross
    ):
        acme = create_vendor(funded_user, 'ACME', aliases=('Acme One',))
        mine = VendorAlias.objects.get(vendor=acme, name='Acme One')
        theirs = VendorAlias.objects.filter(user=other_user).first() or VendorAlias.objects.get(
            vendor=create_vendor(other_user, 'Theirs')
        )

        assert web.post(self.url(ross, mine.pk), {}, **HX).status_code == 404
        assert web.post(self.url(ross, theirs.pk), {}, **HX).status_code == 200
        assert VendorAlias.objects.filter(pk__in=[mine.pk, theirs.pk]).count() == 2

    def test_another_users_vendor_is_a_404(self, web, other_user):
        theirs = create_vendor(other_user, 'Theirs')

        assert web.post(self.url(theirs, 1), {}, **HX).status_code == 404

    def test_without_htmx_it_flashes_and_goes_back(self, web, ross):
        alias, _ = add_alias(ross, 'Ross Dress')

        response = web.post(self.url(ross, alias.pk), {})

        assert response.status_code == 302
        assert [str(m) for m in get_messages(response.wsgi_request)] == ['Removed "Ross Dress".']


class TestApi:
    def test_the_vendor_lists_its_alias_ids(self, client, auth, ross):
        alias, _ = add_alias(ross, 'Ross Dress')

        body = get(client, f'/{ross.pk}', auth).json()

        assert body['aliases'] == [{'id': alias.pk, 'name': 'Ross Dress', 'source': 'user'}]

    def test_post_adds_and_returns_the_vendor(self, client, auth, ross):
        response = post(client, f'/{ross.pk}/aliases', auth, {'name': 'Ross Dress For Less'})

        assert response.status_code == 200
        body = response.json()
        assert body['id'] == ross.pk and 'deletable' in body
        assert [a['name'] for a in body['aliases']] == ['Ross Dress For Less']

    def test_post_is_idempotent(self, client, auth, ross):
        post(client, f'/{ross.pk}/aliases', auth, {'name': 'Ross Dress'})

        again = post(client, f'/{ross.pk}/aliases', auth, {'name': 'ROSS DRESS inc'})

        assert again.status_code == 200 and len(again.json()['aliases']) == 1

    def test_a_clash_is_a_409_naming_the_other_vendor(self, client, auth, funded_user, ross):
        acme = create_vendor(funded_user, 'ACME', aliases=('Acme Industries',))

        response = post(client, f'/{ross.pk}/aliases', auth, {'name': 'Acme Industries'})

        assert response.status_code == 409
        assert response.json() == {
            'detail': '"Acme Industries" already belongs to your vendor ACME.',
            'conflicting_vendor_id': acme.pk,
            'conflicting_vendor_name': 'ACME',
        }
        assert other_names(ross) == []

    @pytest.mark.parametrize('name', ['', '   '])
    def test_an_empty_name_is_a_400(self, client, auth, ross, name):
        response = post(client, f'/{ross.pk}/aliases', auth, {'name': name})

        assert response.status_code == 400 and response.json()['detail'] == 'Enter a name.'

    def test_an_unknown_key_is_a_422(self, client, auth, ross):
        assert post(client, f'/{ross.pk}/aliases', auth, {'name': 'x', 'y': 1}).status_code == 422

    def test_another_users_vendor_is_a_404(self, client, auth, other_user):
        theirs = create_vendor(other_user, 'Theirs')

        assert post(client, f'/{theirs.pk}/aliases', auth, {'name': 'x'}).status_code == 404
        assert delete(client, f'/{theirs.pk}/aliases/1', auth).status_code == 404

    def test_delete_removes_a_name(self, client, auth, ross):
        alias, _ = add_alias(ross, 'Ross Dress')

        response = delete(client, f'/{ross.pk}/aliases/{alias.pk}', auth)
        again = delete(client, f'/{ross.pk}/aliases/{alias.pk}', auth)

        assert (response.status_code, again.status_code) == (204, 204)
        assert other_names(ross) == []

    def test_delete_of_the_own_name_is_a_400_and_of_another_vendors_name_a_404(
        self, client, auth, funded_user, ross
    ):
        own = VendorAlias.objects.get(vendor=ross, key=normalize_key('Ross'))
        acme = create_vendor(funded_user, 'ACME', aliases=('Acme One',))
        mine = VendorAlias.objects.get(vendor=acme, name='Acme One')

        refused = delete(client, f'/{ross.pk}/aliases/{own.pk}', auth)
        wrong = delete(client, f'/{ross.pk}/aliases/{mine.pk}', auth)

        assert refused.status_code == 400 and 'own name' in refused.json()['detail']
        assert wrong.status_code == 404

    def test_an_id_of_another_user_reads_as_gone(self, client, auth, other_user, ross):
        theirs = VendorAlias.objects.get(vendor=create_vendor(other_user, 'Theirs'))

        assert delete(client, f'/{ross.pk}/aliases/{theirs.pk}', auth).status_code == 204
        assert VendorAlias.objects.filter(pk=theirs.pk).exists()

    def test_a_token_is_needed(self, client, ross):
        assert client.post(f'/api/vendors/{ross.pk}/aliases').status_code == 401
        assert client.delete(f'/api/vendors/{ross.pk}/aliases/1').status_code == 401
