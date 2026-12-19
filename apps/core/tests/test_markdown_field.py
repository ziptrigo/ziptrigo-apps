"""The shared Markdown box with a Write / Preview switch (issue #436): `{% markdown_field %}`, its
markup and the answer of a preview endpoint (`apps.core.markdown_preview`)."""

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.template import Context, Template
from django.test import RequestFactory
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from apps.core.markdown_preview import markdown_preview

pytestmark = pytest.mark.unit

STATIC = Path(__file__).resolve().parents[1] / 'static' / 'core' / 'js' / 'markdown_field.js'


def _render(extra: str = '', **context) -> str:
    template = Template(
        '{% load markdown_field %}'
        "{% markdown_field preview_url=url param='message' view_label='Message view' "
        "preview_label='Message preview'" + extra + ' %}'
        '<textarea name="message">{{ text }}</textarea>'
        '{% end_markdown_field %}'
    )
    return template.render(Context({'url': '/p/preview/', 'text': 'hi', **context}))


class TestTemplateTag:
    def test_wraps_the_textarea_in_the_component(self):
        html = _render()

        assert 'x-data="markdownField"' in html
        assert 'data-preview-url="/p/preview/"' in html
        assert 'data-preview-param="message"' in html
        assert '<textarea name="message">hi</textarea>' in html
        # The textarea is on the Write side, the pane on the Preview side.
        assert re.search(r'x-show="tab === \'write\'">\s*<textarea', html)
        assert 'x-ref="pane"' in html and 'data-markdown-pane' in html

    def test_the_request_carries_only_the_text_and_the_csrf_token(self):
        assert 'hx-params="message,csrfmiddlewaretoken"' in _render()

    def test_the_param_defaults_to_text(self):
        html = Template(
            "{% load markdown_field %}{% markdown_field preview_url='/x/' %}<textarea></textarea>"
            '{% end_markdown_field %}'
        ).render(Context())

        assert 'data-preview-param="text"' in html
        assert 'hx-params="text,csrfmiddlewaretoken"' in html

    def test_the_switch_is_hidden_without_javascript_and_accessible(self):
        html = _render()

        assert 'style="display: none" x-show="true"' in html
        assert 'role="group" aria-label="Message view"' in html
        assert html.count(':aria-pressed=') == 2
        assert 'aria-live="polite" aria-label="Message preview"' in html

    def test_the_content_is_not_escaped_twice_but_its_variables_are(self):
        html = _render(text='<script>x</script>')

        assert '&lt;script&gt;x&lt;/script&gt;' in html
        assert '<script>' not in html

    def test_the_url_is_escaped(self):
        html = _render(url='/p/?a="b"&c=<d>')

        assert 'data-preview-url="/p/?a=&quot;b&quot;&amp;c=&lt;d&gt;"' in html

    def test_ctrl_enter_submits_only_when_asked(self):
        assert '@keydown.ctrl.enter' not in _render()
        with_shortcut = _render(' submit_shortcut=True')
        assert '@keydown.ctrl.enter.prevent="submitForm()"' in with_shortcut
        assert '@keydown.meta.enter.prevent="submitForm()"' in with_shortcut

    def test_the_component_name_matches_the_script(self):
        assert "Alpine.data('markdownField'" in STATIC.read_text()


class TestMarkdownPreview:
    def _call(
        self,
        *,
        allowed: bool = True,
        text: str = 'hello',
        render: Callable[[str], object] = lambda text: format_html('<p>{}</p>', text),
        validate: Callable[[str], str] | None = None,
    ) -> HttpResponse:
        return markdown_preview(
            RequestFactory().post('/preview/'),
            allowed=allowed,
            text=text,
            render=render,
            validate=validate,
            css_class='box',
        )

    def test_renders_the_text_in_the_given_class(self):
        response = self._call(text='  *x*  ')

        assert response.status_code == 200
        assert '<div class="box"><p>*x*</p></div>' in response.content.decode()

    def test_the_text_is_stripped_before_it_is_rendered(self):
        seen = []

        def render(text):
            seen.append(text)
            return mark_safe('<p>ok</p>')

        self._call(text='   \n  body  \n', render=render)

        assert seen == ['body']

    def test_never_cached(self):
        assert 'no-store' in self._call()['Cache-Control']
        assert 'private' in self._call()['Cache-Control']

    def test_over_the_limit_it_answers_204_and_renders_nothing(self):
        def render(text):
            raise AssertionError('must not be called')

        response = self._call(allowed=False, render=render)

        assert response.status_code == 204
        assert response.content == b''

    def test_blank_text_has_nothing_to_preview(self):
        def render(text):
            raise AssertionError('must not be called')

        for blank in ('', '   ', '\n\t'):
            html = self._call(text=blank, render=render).content.decode()
            assert 'Nothing to preview yet.' in html

    def test_a_validation_error_is_shown_instead_of_a_preview(self):
        def validate(text):
            raise ValidationError('Too long <b>.')

        def render(text):
            raise AssertionError('must not be called')

        html = self._call(validate=validate, render=render).content.decode()

        assert 'role="alert"' in html
        assert 'Too long &lt;b&gt;.' in html

    def test_validate_gives_the_text_that_is_rendered(self):
        html = self._call(validate=lambda text: text.upper()).content.decode()

        assert '<p>HELLO</p>' in html

    def test_validate_may_return_blank(self):
        html = self._call(validate=lambda text: '').content.decode()

        assert 'Nothing to preview yet.' in html
