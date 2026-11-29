"""The message of a transfer or request is Markdown (issue #356): the live preview endpoints, the
formatted message on the recipient's pages, the invite email, the sender's forms."""

import pytest
from django.test import Client
from django.urls import reverse

from ..models import TransferStatus
from ..templatetags.ft_ui import render_message
from .test_rate_limiting import _enable

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

MESSAGE = '# Hello\n\nSome **bold** text, a [link](https://example.com) and `code`.\n\n- one\n- two'
HOSTILE = '<script>alert(1)</script>\n\n<img src=x onerror=alert(2)>\n\n[x](javascript:alert(3))'


def _active(transfer, **fields):
    transfer.status = TransferStatus.ACTIVE
    for key, value in fields.items():
        setattr(transfer, key, value)
    transfer.save()
    return transfer


class TestRenderMessage:
    def test_formats_markdown(self):
        html = render_message(MESSAGE)
        assert '<h1>Hello</h1>' in html
        assert '<strong>bold</strong>' in html
        assert '<li>one</li>' in html
        assert 'href="https://example.com"' in html

    def test_tables_and_coloured_code_use_the_extended_profile(self):
        html = render_message('| a | b |\n|---|---|\n| 1 | 2 |\n\n```python\nx = 1\n```')
        assert '<table>' in html
        assert 'class="hl"' in html

    def test_raw_html_and_scripts_are_not_rendered(self):
        html = render_message(HOSTILE)
        assert '<script' not in html
        assert '<img' not in html
        assert 'javascript:' not in html

    def test_a_text_over_the_markdown_guard_is_shown_escaped_not_a_500(self):
        html = render_message('<b>x</b>' + 'a\n' * 30000)
        assert '&lt;b&gt;x&lt;/b&gt;' in html
        assert '<b>' not in html

    def test_none_and_empty(self):
        assert render_message('') == ''
        assert render_message(None) == ''


class TestUserPreview:
    url = staticmethod(lambda: reverse('file_transfer:message-preview'))

    def test_renders_the_posted_message(self, client, funded_user):
        client.force_login(funded_user)
        response = client.post(self.url(), {'message': MESSAGE})
        assert response.status_code == 200
        html = response.content.decode()
        assert '<strong>bold</strong>' in html
        assert 'class="ft-message"' in html
        assert 'no-store' in response['Cache-Control']

    def test_hostile_text_is_inert(self, client, funded_user):
        client.force_login(funded_user)
        html = client.post(self.url(), {'message': HOSTILE}).content.decode()
        assert '<script' not in html
        assert 'javascript:' not in html

    def test_empty_message(self, client, funded_user):
        client.force_login(funded_user)
        html = client.post(self.url(), {'message': '  '}).content.decode()
        assert 'Nothing to preview yet.' in html

    def test_too_long_message_says_so_instead_of_rendering(self, client, funded_user):
        client.force_login(funded_user)
        response = client.post(self.url(), {'message': 'x' * 2001})
        assert response.status_code == 200
        assert '2000' in response.content.decode()

    def test_a_huge_message_does_not_500(self, client, funded_user):
        client.force_login(funded_user)
        assert client.post(self.url(), {'message': 'x\n' * 60000}).status_code == 200

    def test_needs_a_login(self, client):
        response = client.post(self.url(), {'message': 'hi'})
        assert response.status_code == 302
        assert '/login' in response['Location']

    def test_get_is_not_allowed(self, client, funded_user):
        client.force_login(funded_user)
        assert client.get(self.url()).status_code == 405

    def test_csrf_is_enforced(self, funded_user):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(funded_user)
        assert strict.post(self.url(), {'message': 'hi'}).status_code == 403

    def test_over_the_limit_answers_204(self, client, funded_user, settings, ratelimit_clock):
        _enable(settings, 'FT_PREVIEW_USER', limit=1)
        client.force_login(funded_user)
        assert client.post(self.url(), {'message': 'one'}).status_code == 200
        assert client.post(self.url(), {'message': 'two'}).status_code == 204


class TestAnonymousPreview:
    url = staticmethod(lambda: reverse('file_transfer:anon-message-preview'))

    def test_renders_without_an_account(self, client, anon_enabled):
        response = client.post(self.url(), {'message': MESSAGE})
        assert response.status_code == 200
        assert '<strong>bold</strong>' in response.content.decode()

    def test_hostile_text_is_inert(self, client, anon_enabled):
        html = client.post(self.url(), {'message': HOSTILE}).content.decode()
        assert '<script' not in html

    def test_404_while_anonymous_sending_is_off(self, client, ft_settings):
        assert client.post(self.url(), {'message': 'hi'}).status_code == 404

    def test_csrf_is_enforced(self, anon_enabled):
        assert (
            Client(enforce_csrf_checks=True).post(self.url(), {'message': 'hi'}).status_code == 403
        )

    def test_over_the_ip_limit_answers_204(self, client, anon_enabled, settings, ratelimit_clock):
        _enable(settings, 'FT_PREVIEW_ANON_IP', limit=1)
        assert client.post(self.url(), {'message': 'one'}).status_code == 200
        assert client.post(self.url(), {'message': 'two'}).status_code == 204

    def test_get_is_not_allowed(self, client, anon_enabled):
        assert client.get(self.url()).status_code == 405


class TestRecipientPages:
    def test_the_download_page_shows_the_formatted_message(
        self, client, draft_transfer, uploaded_file
    ):
        _active(draft_transfer, message=MESSAGE)
        html = client.get(reverse('t:download', args=[draft_transfer.slug])).content.decode()
        assert '<strong>bold</strong>' in html
        assert '<li>two</li>' in html
        assert 'data-transfer-message' in html
        assert 'file_transfer/css/message.css' in html

    def test_the_download_page_has_no_raw_text_toggle(self, client, draft_transfer, uploaded_file):
        _active(draft_transfer, message=MESSAGE)
        html = client.get(reverse('t:download', args=[draft_transfer.slug])).content.decode()
        assert 'Raw' not in html
        assert 'Plain text' not in html
        assert 'whitespace-pre-line' not in html

    def test_the_download_page_escapes_hostile_markup(self, client, draft_transfer, uploaded_file):
        _active(draft_transfer, message=HOSTILE)
        html = client.get(reverse('t:download', args=[draft_transfer.slug])).content.decode()
        assert '<script>alert(1)' not in html
        assert '<img src=x' not in html
        assert 'javascript:alert' not in html

    def test_an_over_long_stored_message_does_not_500(self, client, draft_transfer, uploaded_file):
        _active(draft_transfer, message='a\n' * 30000)
        response = client.get(reverse('t:download', args=[draft_transfer.slug]))
        assert response.status_code == 200

    def test_no_message_no_block(self, client, draft_transfer, uploaded_file):
        _active(draft_transfer, message='')
        html = client.get(reverse('t:download', args=[draft_transfer.slug])).content.decode()
        assert 'data-transfer-message' not in html

    def test_the_request_upload_page_shows_the_formatted_message(self, client, make_request):
        transfer = make_request(message=MESSAGE)
        html = client.get(reverse('t:download', args=[transfer.slug])).content.decode()
        assert '<strong>bold</strong>' in html
        assert 'data-transfer-message' in html
        assert 'whitespace-pre-line' not in html

    def test_the_request_upload_page_escapes_hostile_markup(self, client, make_request):
        transfer = make_request(message=HOSTILE)
        html = client.get(reverse('t:download', args=[transfer.slug])).content.decode()
        assert '<script>alert(1)' not in html
        assert 'javascript:alert' not in html


class TestSenderForms:
    def test_the_send_page_has_the_preview_switch(self, client, funded_user):
        client.force_login(funded_user)
        html = client.get(reverse('file_transfer:send')).content.decode()
        assert 'ftMessageField' in html
        assert f'data-preview-url="{reverse("file_transfer:message-preview")}"' in html
        assert 'file_transfer/js/message_field.js' in html
        assert 'Markdown' in html
        # The plain textarea is still there, for no-JavaScript browsers.
        assert 'name="message"' in html

    def test_the_anonymous_send_page_uses_the_anonymous_endpoint(self, client, anon_enabled):
        html = client.get(reverse('file_transfer:anon-send')).content.decode()
        assert f'data-preview-url="{reverse("file_transfer:anon-message-preview")}"' in html
        assert 'ftMessageField' in html

    def test_the_request_page_has_the_preview_switch(self, client, funded_user):
        client.force_login(funded_user)
        html = client.get(reverse('file_transfer:request-new')).content.decode()
        assert 'ftMessageField' in html
        assert 'file_transfer/js/message_field.js' in html

    def test_the_dashboard_request_settings_have_the_preview_switch(
        self, client, funded_user, make_request
    ):
        transfer = make_request(message='**hi**')
        client.force_login(funded_user)
        html = client.get(reverse('file_transfer:dashboard') + '?kind=request').content.decode()
        assert f'id="message-{transfer.id}"' in html
        assert 'ftMessageField' in html
        assert 'file_transfer/js/message_field.js' in html

    def test_the_preview_request_sends_only_the_message(self, client, funded_user):
        """`hx-params` keeps the rest of the form (the transfer's password) out of the preview."""
        client.force_login(funded_user)
        html = client.get(reverse('file_transfer:send')).content.decode()
        assert 'hx-params="message,csrfmiddlewaretoken"' in html


class TestInviteEmail:
    def test_html_part_is_formatted_and_text_part_is_raw(self, make_request, sent_emails):
        from ..services.emails import send_request_invite

        transfer = make_request(
            upload_audience='selected', emails=['ann@example.com'], message=MESSAGE
        )
        send_request_invite.call(str(transfer.id), 'ann@example.com')
        email = sent_emails[0]
        assert '<strong>bold</strong>' in email['html_body']
        assert '<li>one</li>' in email['html_body']
        assert MESSAGE in email['text_body']
        assert 'Hello' not in email['subject']

    def test_hostile_markup_is_inert_in_the_html_part(self, make_request, sent_emails):
        from ..services.emails import send_request_invite

        transfer = make_request(
            upload_audience='selected', emails=['ann@example.com'], message=HOSTILE
        )
        send_request_invite.call(str(transfer.id), 'ann@example.com')
        html = sent_emails[0]['html_body']
        assert '<script' not in html
        assert 'javascript:' not in html

    def test_the_recipient_email_carries_the_message_as_typed(
        self, funded_user, draft_transfer, uploaded_file, sent_emails
    ):
        from ..services.emails import send_transfer_notification

        _active(draft_transfer, message=MESSAGE)
        send_transfer_notification.call(str(draft_transfer.id), 'to@example.com')
        assert MESSAGE in sent_emails[0]['text_body']
        assert MESSAGE not in sent_emails[0]['subject']
