"""The registry of products that can take in a document (`apps.core.document_targets`)."""

import logging
from types import SimpleNamespace

import pytest

from apps.core import document_targets, products
from apps.core.document_targets import DocumentTarget, DocumentTargetRefused
from apps.core.products import ProductApp

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    """No registered targets and a registry of three fake products (the real apps register theirs
    from `ready()`)."""
    monkeypatch.setattr(document_targets, '_targets', {})
    monkeypatch.setattr(
        products,
        '_registry',
        {
            label: ProductApp(label, label.title(), '', 'core:home', 'fas fa-box')
            for label in ('alpha', 'beta', 'gamma')
        },
    )


def member(**attrs):
    return SimpleNamespace(**{'is_authenticated': True, **attrs})


def target(label='alpha', *, accepts=lambda ct, size: True, available=lambda user: True, **kw):
    return DocumentTarget(
        label=label,
        name=label.title(),
        icon='fas fa-box',
        accepts=accepts,
        available=available,
        quote=kw.pop('quote', lambda user: 0),
        receive=kw.pop('receive', lambda user, **kwargs: f'/{label}/1/'),
    )


def labels(user, content_type='application/pdf', size=10):
    return [t.label for t in document_targets.targets_for(user, content_type, size)]


class TestHint:
    def test_a_target_has_no_hint_unless_it_gives_one(self):
        assert target('alpha').hint == ''

    def test_a_target_carries_its_own_wording(self):
        t = DocumentTarget(
            'alpha',
            'Alpha',
            'x',
            lambda c, s: True,
            lambda u: True,
            lambda u: 0,
            lambda u: '/',
            hint="If it's an alpha, move it to Alpha.",
        )

        assert t.hint == "If it's an alpha, move it to Alpha."


class TestRegistry:
    def test_get_returns_the_target_or_none(self):
        document_targets.register(target('alpha'))

        found = document_targets.get('alpha')
        assert found is not None and found.name == 'Alpha'
        assert document_targets.get('nope') is None

    def test_registering_a_label_again_replaces_it(self):
        document_targets.register(target('alpha'))
        document_targets.register(
            DocumentTarget(
                'alpha',
                'New',
                'x',
                lambda c, s: True,
                lambda u: True,
                lambda u: 0,
                lambda u, **k: '/',
            )
        )

        assert [t.name for t in document_targets.get_targets()] == ['New']

    def test_a_refusal_is_a_validation_error_with_its_message(self):
        refused = DocumentTargetRefused('Nope.')

        assert refused.message == 'Nope.'
        assert refused.messages == ['Nope.']


class TestTargetsFor:
    def test_only_targets_that_accept_the_file_and_are_available(self):
        document_targets.register(target('alpha', accepts=lambda ct, size: ct == 'application/pdf'))
        document_targets.register(target('beta', available=lambda user: False))
        document_targets.register(target('gamma', accepts=lambda ct, size: size < 5))

        assert labels(member(), 'application/pdf', 10) == ['alpha']
        assert labels(member(), 'application/pdf', 1) == ['alpha', 'gamma']
        assert labels(member(), 'image/png', 1) == ['gamma']

    def test_the_hooks_get_the_arguments(self):
        seen = []
        document_targets.register(
            target(
                accepts=lambda ct, size: seen.append(('accepts', ct, size)) or True,
                available=lambda user: seen.append(('available', user)) or True,
            )
        )
        user = member()

        document_targets.targets_for(user, 'image/png', 42)

        assert ('accepts', 'image/png', 42) in seen
        assert ('available', user) in seen

    def test_follows_the_users_app_order(self):
        for label in ('alpha', 'beta', 'gamma'):
            document_targets.register(target(label))

        assert labels(member()) == ['alpha', 'beta', 'gamma']
        assert labels(member(app_order=['gamma', 'alpha', 'beta'])) == ['gamma', 'alpha', 'beta']

    def test_leaves_out_an_app_the_user_switched_off(self):
        for label in ('alpha', 'beta', 'gamma'):
            document_targets.register(target(label))

        assert labels(member(hidden_apps=['beta'])) == ['alpha', 'gamma']

    def test_a_target_that_is_no_product_goes_last(self):
        document_targets.register(target('orphan'))
        document_targets.register(target('beta'))

        assert labels(member(app_order=['gamma', 'beta'])) == ['beta', 'orphan']

    def test_a_hook_that_raises_is_logged_and_left_out(self, caplog):
        def boom(user):
            raise RuntimeError('broken')

        document_targets.register(target('alpha', available=boom))
        document_targets.register(target('beta', accepts=lambda ct, size: 1 / 0))
        document_targets.register(target('gamma'))

        with caplog.at_level(logging.ERROR):
            assert labels(member()) == ['gamma']
        assert 'alpha' in caplog.text and 'beta' in caplog.text

    def test_nobody_gets_a_target_when_none_is_registered(self):
        assert labels(member()) == []


class TestQuote:
    def test_is_what_the_hook_says(self):
        assert document_targets.quote(target(quote=lambda user: 3), member()) == 3

    def test_is_never_negative(self):
        assert document_targets.quote(target(quote=lambda user: -2), member()) == 0

    def test_a_hook_that_raises_is_none_and_logged(self, caplog):
        def boom(user):
            raise RuntimeError('broken')

        with caplog.at_level(logging.ERROR):
            assert document_targets.quote(target(quote=boom), member()) is None
        assert 'quoting' in caplog.text


def test_core_knows_no_product():
    import pathlib

    text = pathlib.Path(document_targets.__file__).read_text()
    for name in ('receipts', 'w9', 'file_transfer', 'todo'):
        assert f'apps.{name}' not in text
