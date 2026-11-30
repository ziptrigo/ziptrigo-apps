"""The account menu's registry of extra items (`apps.core.account_menu`, `{% account_menu_items %}`)."""

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.template import Context, Template
from django.test import RequestFactory
from django.urls import reverse

from apps.core import account_menu
from apps.core.account_menu import AccountMenuItem

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

TEMPLATE = Template('{% load account_menu %}{% account_menu_items %}')


@pytest.fixture(autouse=True)
def _empty_registry(monkeypatch):
    """Each test starts with no items (the apps register theirs from `ready()`)."""
    monkeypatch.setattr(account_menu, '_items', {})


def member(**attrs):
    return SimpleNamespace(**{'is_authenticated': True, **attrs})


def render_for(user, *, app_name: str | None = None) -> str:
    request = RequestFactory().get('/')
    request.user = user
    request.resolver_match = SimpleNamespace(app_name=app_name)
    return TEMPLATE.render(Context({'request': request}))


def item(
    *,
    label: str = 'Things',
    url_name: str = 'core:home',
    icon: str = 'fas fa-box',
    visible=lambda user: True,
    active_app_name: str | None = None,
) -> AccountMenuItem:
    return AccountMenuItem(label, url_name, icon, visible, active_app_name)


class TestRegistry:
    def test_items_come_in_registration_order(self):
        account_menu.register(item(label='A', url_name='core:home'))
        account_menu.register(item(label='B', url_name='accounts:account'))

        assert [i.label for i in account_menu.items_for(member())] == ['A', 'B']

    def test_registering_a_url_name_again_replaces_the_item(self):
        account_menu.register(item(label='Old'))
        account_menu.register(item(label='New'))

        assert [i.label for i in account_menu.items_for(member())] == ['New']

    def test_visible_decides_per_user(self):
        account_menu.register(item(visible=lambda user: user.shown))

        assert account_menu.items_for(member(shown=True))
        assert not account_menu.items_for(member(shown=False))

    def test_an_anonymous_visitor_gets_nothing(self):
        account_menu.register(item())

        assert account_menu.items_for(SimpleNamespace(is_authenticated=False)) == []
        assert account_menu.items_for(None) == []

    def test_a_visible_that_raises_is_logged_and_hides_only_that_item(self, caplog):
        def boom(user):
            raise RuntimeError('visible broke')

        account_menu.register(item(label='Broken', url_name='core:home', visible=boom))
        account_menu.register(item(label='Fine', url_name='accounts:account'))

        with caplog.at_level(logging.ERROR):
            shown = account_menu.items_for(member())

        assert [i.label for i in shown] == ['Fine']
        assert 'Account menu item core:home failed' in caplog.text


class TestTag:
    def test_it_renders_a_link_per_visible_item(self):
        account_menu.register(item(label='Things', url_name='core:home', icon='fas fa-box'))

        html = render_for(member())

        assert f'href="{reverse("core:home")}"' in html and 'Things' in html
        assert 'fas fa-box' in html and 'aria-hidden="true"' in html

    def test_the_item_of_the_current_namespace_is_marked(self):
        account_menu.register(item(active_app_name='core'))

        assert 'aria-current="page"' in render_for(member(), app_name='core')
        assert 'aria-current' not in render_for(member(), app_name='accounts')
        assert 'aria-current' not in render_for(member(), app_name=None)

    def test_an_item_without_a_namespace_is_never_current(self):
        account_menu.register(item())

        assert 'aria-current' not in render_for(member(), app_name='core')

    def test_nothing_is_rendered_without_items_or_for_an_anonymous_visitor(self):
        assert render_for(member()).strip() == ''

        account_menu.register(item())
        assert render_for(SimpleNamespace(is_authenticated=False)).strip() == ''

    def test_an_item_whose_url_does_not_resolve_is_skipped(self, caplog):
        account_menu.register(item(label='Lost', url_name='no-such:url'))
        account_menu.register(item(label='Found', url_name='core:home'))

        with caplog.at_level(logging.ERROR):
            html = render_for(member())

        assert 'Found' in html and 'Lost' not in html
        assert 'no-such:url has no URL' in caplog.text

    def test_labels_are_escaped(self):
        account_menu.register(item(label='<script>alert(1)</script>'))

        html = render_for(member())

        assert '<script>' not in html and '&lt;script&gt;' in html

    def test_the_site_layout_renders_the_items_between_settings_and_logout(self, client, user):
        account_menu.register(item(label='Things'))
        client.force_login(user)

        content = client.get(reverse('accounts:account')).content.decode()

        menu = content.split('id="account-menu"')[1].split('</form>')[0]
        assert menu.index('Settings') < menu.index('Things') < menu.index('Logout')


def test_core_does_not_know_the_vendors_app():
    """`core` is a lower layer: it reaches an app only through a registry (this menu, the products,
    the scheduler), never by name, in Python or in a template."""
    root = Path(__file__).resolve().parents[1]
    names = ('apps.vendors', 'vendors_ui', "'vendors:", '"vendors:', 'vendors_menu')
    found = []
    for path in root.rglob('*'):
        if (
            not path.is_file()
            or path.suffix not in {'.py', '.html', '.js', '.md', '.txt'}
            or 'tests' in path.relative_to(root).parts
            or 'migrations' in path.relative_to(root).parts
        ):
            continue
        text = path.read_text(encoding='utf-8')
        found += [f'{path.relative_to(root)}: {name}' for name in names if name in text]
    assert found == []
