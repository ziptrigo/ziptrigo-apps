"""The Write / Preview switch of the description and comment boxes (issue #436): the two preview
endpoints (`todo:description-preview`, `todo:comment-preview`), and the task page wiring the
shared `markdownField` component (core) to them."""

import re

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from ..models import Comment
from ..services import DESCRIPTION_MAX, add_comment, render_markdown, resolver_for, trash_task
from .factories import make_task, make_user

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HOSTILE = '<script>alert(1)</script>\n\n<img src=x onerror=alert(2)>\n\n[x](javascript:alert(3))'
COMMENT_MAX = 10_000


def description_url() -> str:
    return reverse('todo:description-preview')


def comment_url() -> str:
    return reverse('todo:comment-preview')


def html_of(response) -> str:
    return response.content.decode()


@pytest.fixture(params=['description', 'comment'])
def preview_url(request) -> str:
    """Both endpoints answer alike for everything but the length rule."""
    return description_url() if request.param == 'description' else comment_url()


class TestRendering:
    def test_renders_markdown_in_the_todo_style(self, web, preview_url):
        response = web.post(
            preview_url, {'text': '# Plan\n\nSome **bold** and `code`.\n\n- one\n- two'}
        )

        html = html_of(response)
        assert response.status_code == 200
        assert '<h1>Plan</h1>' in html
        assert '<strong>bold</strong>' in html and '<code>code</code>' in html
        assert '<li>one</li>' in html
        assert 'class="todo-markdown' in html
        assert 'no-store' in response['Cache-Control'] and 'private' in response['Cache-Control']

    def test_checklist_boxes_stay_disabled(self, web, preview_url):
        html = html_of(web.post(preview_url, {'text': '- [ ] one\n- [x] two'}))

        assert html.count('task-list-item-checkbox') == 2
        assert html.count('disabled') >= 2

    def test_raw_html_and_scripts_are_inert(self, web, preview_url):
        html = html_of(web.post(preview_url, {'text': HOSTILE}))

        assert '<script' not in html
        assert '<img' not in html
        assert 'javascript:' not in html

    def test_a_task_reference_links_the_users_own_task(self, web, funded_user, preview_url):
        task = make_task(funded_user, number=1234, title='Pay rent')

        html = html_of(
            web.post(preview_url, {'text': 'See #1234 and ' + 'http://testserver/todo/1234/'})
        )

        link = reverse('todo:task', args=[task.number])
        assert f'<a href="{link}" class="task-ref">#1234</a>' in html

    def test_never_links_or_discloses_another_users_task(self, web, preview_url):
        other = make_user()
        stranger = make_task(other, number=4321, title='Secret plan')

        html = html_of(web.post(preview_url, {'text': f'See #{stranger.number}'}))

        assert f'#{stranger.number}' in html
        assert 'task-ref' not in html
        assert reverse('todo:task', args=[stranger.number]) not in html
        assert 'Secret plan' not in html

    def test_a_task_in_the_trash_is_not_linked(self, web, funded_user, preview_url):
        task = make_task(funded_user, number=1500, title='Gone')
        trash_task(task)

        html = html_of(web.post(preview_url, {'text': '#1500'}))

        assert 'task-ref' not in html

    def test_it_is_what_the_saved_text_shows(self, web, funded_user, preview_url):
        make_task(funded_user, number=1234, title='Pay rent')
        text = 'A *line*\nnext #1234 with [a link](https://example.com)\n\n- [ ] box'

        html = html_of(web.post(preview_url, {'text': text}))

        assert str(render_markdown(text, resolver_for(funded_user))) in html

    def test_the_text_is_stripped_like_the_stored_text(self, web, preview_url):
        html = html_of(web.post(preview_url, {'text': '    **bold**\n\n'}))

        assert '<strong>bold</strong>' in html
        assert '<pre' not in html

    def test_line_breaks_from_a_browser_are_one_line_break(self, web, preview_url):
        html = html_of(web.post(preview_url, {'text': 'a\r\nb'}))

        assert html.count('<br') == 1

    def test_a_blank_text_has_nothing_to_preview(self, web, preview_url):
        for blank in ('', '   ', '\n \n'):
            response = web.post(preview_url, {'text': blank})
            assert response.status_code == 200
            assert 'Nothing to preview yet.' in html_of(response)

    def test_a_missing_text_has_nothing_to_preview(self, web, preview_url):
        assert 'Nothing to preview yet.' in html_of(web.post(preview_url, {}))

    def test_other_form_fields_are_ignored(self, web, preview_url):
        html = html_of(
            web.post(preview_url, {'text': 'hi', 'body': 'wrong', 'description': 'wrong'})
        )

        assert 'hi' in html and 'wrong' not in html

    def test_a_huge_text_is_refused_not_rendered(self, web, preview_url):
        response = web.post(preview_url, {'text': 'x\n' * 60000})

        assert response.status_code == 200
        assert 'too long' in html_of(response)


class TestLengthRules:
    def test_the_description_holds_20000_characters(self, web):
        assert 'too long' not in html_of(
            web.post(description_url(), {'text': 'x' * DESCRIPTION_MAX})
        )
        html = html_of(web.post(description_url(), {'text': 'x' * (DESCRIPTION_MAX + 1)}))
        assert 'Description is too long (at most 20,000 characters).' in html
        assert 'role="alert"' in html and 'todo-markdown' not in html

    def test_a_comment_holds_10000_characters(self, web):
        assert 'too long' not in html_of(web.post(comment_url(), {'text': 'x' * COMMENT_MAX}))
        html = html_of(web.post(comment_url(), {'text': 'x' * (COMMENT_MAX + 1)}))
        assert 'Comment is too long (at most 10,000 characters).' in html
        assert 'role="alert"' in html

    def test_a_browsers_line_breaks_count_once(self, web):
        text = 'a\r\n' * (COMMENT_MAX // 2 - 1) + 'b'

        assert 'too long' not in html_of(web.post(comment_url(), {'text': text}))

    def test_a_page_of_a_comment_over_the_description_limit_is_still_refused_as_a_comment(
        self, web
    ):
        html = html_of(web.post(comment_url(), {'text': 'x' * 15000}))

        assert 'Comment is too long' in html


class TestAccess:
    def test_needs_a_login(self, preview_url):
        response = Client().post(preview_url, {'text': 'hi'})

        assert response.status_code == 302
        assert '/login' in response['Location']

    def test_get_is_not_allowed(self, web, preview_url):
        assert web.get(preview_url).status_code == 405

    def test_csrf_is_enforced(self, funded_user, preview_url):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(funded_user)

        assert strict.post(preview_url, {'text': 'hi'}).status_code == 403

    def test_an_htmx_request_without_a_session_is_sent_to_sign_in(self, preview_url):
        response = Client().post(preview_url, {'text': 'hi'}, HTTP_HX_REQUEST='true')

        assert response.status_code == 200 and response.content == b''
        assert '/login' in response['HX-Redirect']

    def test_nothing_is_stored(self, web, funded_user, preview_url):
        task = make_task(funded_user, number=1700, description='Original')

        web.post(preview_url, {'text': 'Changed'})

        task.refresh_from_db()
        assert task.description == 'Original'
        assert not Comment.objects.exists()

    def test_the_queries_do_not_depend_on_the_text(self, web, funded_user, preview_url):
        for number in range(2000, 2010):
            make_task(funded_user, number=number)
        web.post(preview_url, {'text': 'warm up'})

        with CaptureQueriesContext(connection) as short:
            web.post(preview_url, {'text': '#2000'})
        with CaptureQueriesContext(connection) as long:
            web.post(preview_url, {'text': ' '.join(f'#{n}' for n in range(2000, 2010))})

        assert len(long) == len(short)


class TestRateLimit:
    def test_over_the_limit_answers_204(self, web, preview_url, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'TODO_PREVIEW_USER': (1, 60)}

        first = web.post(preview_url, {'text': 'one'})
        second = web.post(preview_url, {'text': 'two'})

        assert first.status_code == 200
        assert second.status_code == 204 and second.content == b''

    def test_both_endpoints_share_the_budget(self, web, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'TODO_PREVIEW_USER': (1, 60)}

        assert web.post(description_url(), {'text': 'one'}).status_code == 200
        assert web.post(comment_url(), {'text': 'two'}).status_code == 204

    def test_it_is_per_user(self, web, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'TODO_PREVIEW_USER': (1, 60)}
        web.post(description_url(), {'text': 'one'})
        other = Client()
        other.force_login(make_user())

        assert other.post(description_url(), {'text': 'one'}).status_code == 200

    def test_the_rule_is_loose(self, settings):
        assert settings.RATELIMIT_RULES['TODO_PREVIEW_USER'] == (120, 60)


class TestTaskPage:
    def _page(self, web, task) -> str:
        return html_of(web.get(reverse('todo:task', args=[task.number])))

    def test_the_description_editor_has_the_switch(self, web, funded_user):
        task = make_task(funded_user, number=1800, description='Saved text')

        page = self._page(web, task)

        assert 'core/js/markdown_field.js' in page
        assert page.count('x-data="markdownField"') >= 1
        assert f'data-preview-url="{description_url()}"' in page
        assert 'data-preview-param="text"' in page
        assert 'hx-params="text,csrfmiddlewaretoken"' in page
        # The plain textarea is still the field that is saved.
        assert re.search(r'<textarea id="description-text" name="description"', page)
        assert 'aria-label="Description preview"' in page

    def test_the_comment_forms_have_the_switch(self, web, funded_user):
        task = make_task(funded_user, number=1801)
        add_comment(task, funded_user, 'First')
        add_comment(task, funded_user, 'Second')

        page = self._page(web, task)

        # The add box and one edit form per comment, all against the comment endpoint.
        assert page.count(f'data-preview-url="{comment_url()}"') == 3
        assert page.count('aria-label="Comment preview"') == 3
        assert re.search(r'<textarea id="comment-new" name="body"', page)
        # Ctrl/Cmd+Enter is the component's now (it works from the preview too), not the textarea's.
        assert page.count('@keydown.ctrl.enter.prevent="submitForm()"') == 3
        assert '$el.form.requestSubmit()' not in page

    def test_cancel_and_escape_reset_the_form_and_with_it_the_switch(self, web, funded_user):
        task = make_task(funded_user, number=1802, description='Saved text')
        comment = add_comment(task, funded_user, 'First')

        page = self._page(web, task)

        for slot in ('#task-msg', f'#comment-msg-{comment.pk}'):
            assert f"todoCancelEdit($el, '{slot}')" in page
            assert f"todoCancelEdit($el.form, '{slot}')" in page

    def test_nothing_refers_to_a_ref_the_nested_component_would_capture(self, web, funded_user):
        """`x-ref` registers on the nearest component, which is now the switch: the Edit buttons
        look the textareas up by id instead."""
        task = make_task(funded_user, number=1803)
        add_comment(task, funded_user, 'First')

        page = self._page(web, task)

        assert '$refs.text' not in page and '$refs.edit' not in page
        assert "document.getElementById('description-text').focus()" in page

    def test_a_trashed_task_has_no_editors(self, web, funded_user):
        task = make_task(funded_user, number=1804, description='Saved text')
        add_comment(task, funded_user, 'First')
        trash_task(task)

        page = self._page(web, task)

        assert 'x-data="markdownField"' not in page
        assert description_url() not in page and comment_url() not in page
