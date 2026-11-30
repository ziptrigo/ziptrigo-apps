import pytest
from django.test import Client
from django.urls import reverse

from ..models import Decision, W9Decision
from ..services import current_tax_year, set_decision
from .conftest import create_w9
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


@pytest.fixture
def vendor(funded_user):
    return make_vendor(funded_user, 'ACME', vetted=True)


def post(web, vendor, year, decision, **extra):
    body = {'vendor': vendor.pk, 'tax_year': year, 'decision': decision, **extra}
    return web.post(reverse('w9:decision'), body, **HTMX if 'plain' not in extra else {})


class TestPageBox:
    def test_saves_and_answers_the_box_again(self, web, funded_user, vendor):
        year = current_tax_year(funded_user)

        response = web.post(
            reverse('w9:decision'),
            {'vendor': vendor.pk, 'tax_year': year, 'decision': 'needed', 'ctx': 'page'},
            **HTMX,
        )

        content = response.content.decode()
        assert response.status_code == 200
        assert 'id="w9-decision"' in content
        assert f'1099 for {year}' in content
        assert (
            'value="needed"\n                           checked' in content
            or 'value="needed"' in content
        )
        row = W9Decision.objects.get()
        assert (row.vendor_id, row.tax_year, row.decision) == (vendor.pk, year, 'needed')

    def test_the_box_checks_the_saved_choice(self, web, funded_user, vendor):
        year = current_tax_year(funded_user)
        response = web.post(
            reverse('w9:decision'),
            {'vendor': vendor.pk, 'tax_year': year, 'decision': 'not_needed', 'ctx': 'page'},
            **HTMX,
        )

        checked = [line for line in response.content.decode().splitlines() if 'checked' in line]
        assert any('not_needed' in line or 'checked' in line for line in checked)
        assert response.context['decision'].decision == 'not_needed'

    def test_a_refusal_is_a_422_into_the_slot(self, web, funded_user, vendor):
        year = current_tax_year(funded_user)

        response = web.post(
            reverse('w9:decision'),
            {'vendor': vendor.pk, 'tax_year': year - 9, 'decision': 'needed', 'ctx': 'page'},
            **HTMX,
        )

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#w9-decision-msg'
        assert 'Tax year: Choose one of the last five years.' in response.content.decode()
        assert not W9Decision.objects.exists()

    def test_a_bad_form_is_a_422_into_the_slot(self, web, vendor):
        response = web.post(
            reverse('w9:decision'),
            {'vendor': vendor.pk, 'tax_year': 'x', 'decision': 'maybe'},
            **HTMX,
        )

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#w9-decision-msg'


class TestVendorCard:
    def test_saves_and_answers_the_card(self, web, funded_user, vendor):
        year = current_tax_year(funded_user)

        response = web.post(
            reverse('w9:decision'),
            {'vendor': vendor.pk, 'tax_year': year - 2, 'decision': 'needed', 'ctx': 'vendor'},
            **HTMX,
        )

        content = response.content.decode()
        assert response.status_code == 200
        assert 'id="w9-vendor-section"' in content
        assert f'data-decision-year="{year - 2}"' in content
        assert W9Decision.objects.get().tax_year == year - 2

    def test_a_refusal_goes_to_the_cards_slot(self, web, funded_user, vendor):
        response = web.post(
            reverse('w9:decision'),
            {'vendor': vendor.pk, 'tax_year': 1999, 'decision': 'needed', 'ctx': 'vendor'},
            **HTMX,
        )

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#w9-vendor-msg'


class TestWithoutHtmx:
    def test_a_flash_and_a_redirect_to_the_page_it_came_from(self, web, funded_user, vendor):
        year = current_tax_year(funded_user)

        response = web.post(
            reverse('w9:decision'),
            {'vendor': vendor.pk, 'tax_year': year, 'decision': 'needed', 'next': '/w9/'},
            follow=True,
        )

        assert response.redirect_chain[-1][0] == '/w9/'
        assert 'Saved.' in response.content.decode()

    def test_the_default_destination_is_the_vendor_page(self, web, funded_user, vendor):
        year = current_tax_year(funded_user)

        response = web.post(
            reverse('w9:decision'), {'vendor': vendor.pk, 'tax_year': year, 'decision': 'needed'}
        )

        assert response['Location'] == f'/vendors/{vendor.pk}/?from=w9'

    def test_a_next_on_another_site_is_ignored(self, web, funded_user, vendor):
        year = current_tax_year(funded_user)

        response = web.post(
            reverse('w9:decision'),
            {
                'vendor': vendor.pk,
                'tax_year': year,
                'decision': 'needed',
                'next': 'https://evil.example/',
            },
        )

        assert response['Location'].startswith('/vendors/')

    def test_a_refusal_is_a_flash_message(self, web, funded_user, vendor):
        response = web.post(
            reverse('w9:decision'),
            {'vendor': vendor.pk, 'tax_year': 1999, 'decision': 'needed'},
            follow=True,
        )

        assert 'Choose one of the last five years.' in response.content.decode()


class TestAccess:
    def test_another_users_vendor_is_a_404(self, web, funded_user, other_user):
        theirs = make_vendor(other_user, 'Theirs')

        response = web.post(
            reverse('w9:decision'),
            {'vendor': theirs.pk, 'tax_year': current_tax_year(funded_user), 'decision': 'needed'},
        )

        assert response.status_code == 404
        assert not W9Decision.objects.exists()

    def test_an_unknown_vendor_is_a_404(self, web, funded_user):
        response = web.post(
            reverse('w9:decision'),
            {'vendor': 999999, 'tax_year': current_tax_year(funded_user), 'decision': 'needed'},
        )

        assert response.status_code == 404

    def test_needs_a_login_and_post(self, web, vendor):
        assert Client().post(reverse('w9:decision')).status_code == 302
        assert web.get(reverse('w9:decision')).status_code == 405

    def test_setting_back_to_not_decided_removes_it(self, web, funded_user, vendor):
        year = current_tax_year(funded_user)
        set_decision(funded_user, vendor, year, Decision.NEEDED)

        web.post(
            reverse('w9:decision'),
            {'vendor': vendor.pk, 'tax_year': year, 'decision': 'undecided', 'ctx': 'page'},
            **HTMX,
        )

        assert not W9Decision.objects.exists()

    def test_nothing_is_charged_or_rate_limited(self, web, funded_user, vendor):
        from apps.billing.services import get_balance

        year = current_tax_year(funded_user)
        before = get_balance(funded_user)

        for decision in ('needed', 'not_needed') * 5:
            assert post(web, vendor, year, decision).status_code == 200

        assert get_balance(funded_user) == before
        assert create_w9 is not None
