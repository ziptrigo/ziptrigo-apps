"""Showing a note's images (issue #407): in the owner's pages and in the shared ones, and every
case in which an image address gives the same neutral answer."""

import uuid
from datetime import timedelta

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from ..services import create_note, images, save_note, trash
from ..services.links import revoke_link
from ..services.versions import Editor
from .factories import make_link, make_note
from .images_support import account_of, add_image, heic_bytes, reference, small_png, start

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def note(funded_user):
    return create_note(funded_user, title='Plan')


def write(note, content):
    save_note(
        note,
        editor=Editor.for_user(note, note.user),
        content=content,
        base_version=note.version,
        coalesce=False,
    )
    note.refresh_from_db()
    return note


@pytest.fixture
def pictured(note):
    """A note whose text shows one image."""
    image = add_image(note)
    write(note, f'Before\n\n{reference(image)}\n\nAfter')
    return note, image


def freeze(user):
    account = account_of(user)
    account.frozen_at = timezone.now()
    account.save(update_fields=['frozen_at'])


def owner_address(note, image):
    return reverse('notes:image', args=[note.pk, image.pk])


class TestOwnerPages:
    def test_the_note_page_shows_the_image(self, web, pictured):
        note, image = pictured

        html = web.get(reverse('notes:note', args=[note.pk])).content.decode()

        body = html.split('id="note-body"')[1].split('id="note-images"')[0]
        assert f'src="{owner_address(note, image)}?v={image.cache_version}"' in body
        assert 'loading="lazy"' in body
        assert 'width="60"' in body and 'height="40"' in body

    def test_the_address_redirects_to_a_signed_inline_url(self, web, pictured, fake_storage):
        note, image = pictured

        response = web.get(owner_address(note, image))

        assert response.status_code == 302
        assert (
            response['Location']
            == f'https://fake-s3.test/{image.object_key}?get&disposition=inline'
        )
        assert response['Cache-Control'] == 'private, max-age=600'
        signed = fake_storage.get_urls[-1]
        assert signed['content_type'] == 'image/png' and signed['disposition'] == 'inline'

    def test_another_users_image_is_a_404(self, web, other_user):
        theirs = make_note(other_user)
        image = add_image(theirs)

        assert web.get(owner_address(theirs, image)).status_code == 404

    def test_an_image_under_another_note_is_a_404(self, web, pictured, funded_user):
        note, image = pictured
        other = create_note(funded_user, title='Other')

        assert web.get(owner_address(other, image)).status_code == 404

    def test_signing_in_is_needed(self, client, pictured):
        note, image = pictured

        assert client.get(owner_address(note, image)).status_code == 302

    def test_paused_storage_signs_nothing(self, web, pictured, fake_storage):
        note, image = pictured
        freeze(note.user)
        fake_storage.get_urls.clear()

        assert web.get(owner_address(note, image)).status_code == 404
        html = web.get(reverse('notes:note', args=[note.pk])).content.decode()

        assert '?v=' not in html  # no <img> of a note image anywhere
        assert 'Storage is paused.' in html and '/billing/credits/?tab=history' in html
        assert image.filename in html
        assert fake_storage.get_urls == []

    def test_the_rate_limit_is_a_json_429(self, web, pictured, settings, ratelimit_clock):
        note, image = pictured
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'NOTES_IMAGE_USER': (1, 60)}

        assert web.get(owner_address(note, image)).status_code == 302
        response = web.get(owner_address(note, image))

        assert response.status_code == 429 and response['Retry-After']

    def test_a_pending_upload_has_no_address(self, web, note):
        image = start(note, small_png()).image

        assert web.get(owner_address(note, image)).status_code == 404

    def test_a_heic_not_converted_yet_shows_its_description(self, web, note):
        image = add_image(note, heic_bytes(), filename='IMG_1.heic')
        write(note, reference(image))

        html = web.get(reverse('notes:note', args=[note.pk])).content.decode()

        assert 'src="/notes/' not in html
        assert web.get(owner_address(note, image)).status_code == 404

    def test_a_reference_to_another_notes_image_renders_as_text(self, web, funded_user, pictured):
        _, image = pictured
        other = create_note(funded_user, title='Other', content=f'![stolen](image:{image.pk})')

        html = web.get(reverse('notes:note', args=[other.pk])).content.decode()

        body = html.split('id="note-body"')[1].split('</div>')[0]
        assert '<img' not in body and 'stolen' in body

    def test_a_made_up_id_and_a_remote_image(self, web, funded_user):
        note = create_note(
            funded_user,
            title='n',
            content=f'![gone](image:{uuid.uuid4()}) ![far](https://example.com/a.png)',
        )

        html = web.get(reverse('notes:note', args=[note.pk])).content.decode()

        body = html.split('id="note-body"')[1].split('</div>')[0]
        assert '<img' not in body
        assert 'href="https://example.com/a.png"' in body

    def test_the_preview_shows_the_notes_images(self, web, pictured):
        note, image = pictured
        url = f'{reverse("notes:preview")}?note={note.pk}'

        html = web.post(url, {'content': reference(image)}).content.decode()

        assert f'src="{owner_address(note, image)}?v=' in html

    def test_the_preview_of_someone_elses_note_shows_no_images(self, web, other_user):
        theirs = make_note(other_user)
        image = add_image(theirs)

        for query in (f'?note={theirs.pk}', '?note=nonsense', ''):
            html = web.post(reverse('notes:preview') + query, {'content': reference(image)})

            assert '<img' not in html.content.decode()

    def test_an_old_version_shows_the_images_that_still_exist(self, web, pictured):
        note, image = pictured
        write(note, 'no pictures now')
        version = note.versions.get(number=2)

        url = reverse('notes:history-version', args=[note.pk, version.pk])

        assert f'src="{owner_address(note, image)}' in web.get(url).content.decode()
        images.delete_image(image)
        assert '<img' not in web.get(url).content.decode().split('note-body')[1].split('</div>')[0]

    def test_ticking_a_box_keeps_the_images(self, web, note):
        image = add_image(note)
        write(note, f'- [ ] task\n\n{reference(image)}')

        response = web.post(
            reverse('notes:checklist', args=[note.pk]),
            {'index': '0', 'checked': 'on'},
            headers={'HX-Request': 'true'},
        )

        assert f'src="{owner_address(note, image)}' in response.content.decode()

    def test_the_raw_download_is_the_markdown_as_it_is(self, web, pictured):
        note, image = pictured

        response = web.get(reverse('notes:download', args=[note.pk]))

        assert f'(image:{image.pk})' in response.content.decode()


class TestImagesSection:
    def section(self, web, note):
        html = web.get(reverse('notes:note', args=[note.pk])).content.decode()
        return html.split('id="note-images"')[1] if 'id="note-images"' in html else ''

    def test_it_lists_every_image_and_marks_the_unused_one(self, web, pictured):
        note, used = pictured
        unused = add_image(note, filename='spare.png')

        section = self.section(web, note)

        assert 'photo.png' in section and 'spare.png' in section
        assert section.count('data-unused') == 1
        assert section.split(f'image-{unused.pk}')[1].count('Not used in the note') == 1
        assert 'Copy reference' in section and f'(image:{used.pk})' in section
        assert reverse('notes:image-download', args=[note.pk, used.pk]) in section

    def test_deleting_a_used_image_says_what_happens(self, web, pictured):
        note, _ = pictured

        section = self.section(web, note)

        assert 'It is used in the note; it will show as its description instead.' in section

    def test_a_note_without_images_has_no_section(self, web, note):
        assert self.section(web, note) == ''

    def test_download_redirects_to_an_attachment(self, web, pictured, fake_storage):
        note, image = pictured

        response = web.get(reverse('notes:image-download', args=[note.pk, image.pk]))

        assert response.status_code == 302 and 'disposition=attachment' in response['Location']

    def test_download_while_paused_says_why(self, web, pictured):
        note, image = pictured
        freeze(note.user)

        response = web.get(reverse('notes:image-download', args=[note.pk, image.pk]), follow=True)

        assert 'Image storage is paused' in response.content.decode()

    def test_query_count_does_not_grow_with_the_images(self, web, note):
        def count():
            with CaptureQueriesContext(connection) as queries:
                assert web.get(reverse('notes:note', args=[note.pk])).status_code == 200
            return len(queries)

        first = add_image(note)
        write(note, reference(first))
        one = count()
        added = [add_image(note) for _ in range(8)]
        write(note, '\n\n'.join(reference(image) for image in [first, *added]))

        assert count() == one


class TestSharedPages:
    @pytest.fixture
    def shared(self, pictured):
        note, image = pictured
        return make_link(note), note, image

    def address(self, link, image_id):
        return reverse('n:image', args=[link.code, str(image_id)])

    def test_the_shared_page_shows_the_image(self, client, shared):
        link, _, image = shared

        html = client.get(reverse('n:page', args=[link.code])).content.decode()

        assert f'src="{self.address(link, image.pk)}?v={image.cache_version}"' in html

    def test_the_address_redirects_with_a_short_lived_url(self, client, shared, fake_storage):
        link, _, image = shared

        response = client.get(self.address(link, image.pk))

        assert response.status_code == 302 and 'fake-s3.test' in response['Location']
        assert response['Cache-Control'] == 'no-store, private'
        assert response['X-Robots-Tag'] == 'noindex, nofollow'
        assert response['Referrer-Policy'] == 'strict-origin'
        assert fake_storage.get_urls[-1]['cache_control'] == 'no-store, private'

    def test_an_editor_of_the_link_sees_it_in_the_preview(self, client, pictured):
        note, image = pictured
        link = make_link(note, mode='edit')

        response = client.post(
            reverse('n:preview', args=[link.code]), {'content': reference(image)}
        )

        assert f'src="{self.address(link, image.pk)}' in response.content.decode()

    def unavailable(self, client, url):
        response = client.get(url)
        assert response.status_code == 404
        return response.content

    def test_every_unavailable_case_is_the_same_page(self, funded_user, pictured, other_user):
        note, image = pictured
        client = Client()
        neutral = self.unavailable(client, reverse('n:page', args=['nosuchcode']))
        link = make_link(note)
        other_note = create_note(funded_user, title='Other')
        other_image = add_image(other_note)
        pending = start(note, small_png()).image
        heic = add_image(note, heic_bytes(), filename='x.heic')

        # A made-up code, a made-up or malformed id, and images that aren't this note's to show.
        addresses = [
            reverse('n:image', args=['nosuchcode', str(image.pk)]),
            self.address(link, uuid.uuid4()),
            self.address(link, 'not-an-id'),
            self.address(link, other_image.pk),
            self.address(link, pending.pk),
            self.address(link, heic.pk),
        ]
        for url in addresses:
            assert self.unavailable(client, url) == neutral, url

    @pytest.mark.parametrize(
        'break_it', ['revoke', 'expire', 'trash', 'lock', 'takedown', 'freeze', 'delete']
    )
    def test_anything_that_stops_the_link_stops_the_images(self, pictured, break_it):
        note, image = pictured
        link = make_link(note)
        client = Client()
        url = self.address(link, image.pk)
        neutral = self.unavailable(client, reverse('n:page', args=['nosuchcode']))
        assert client.get(url).status_code == 302

        now = timezone.now()
        if break_it == 'revoke':
            revoke_link(link)
        elif break_it == 'expire':
            link.expires_at = now - timedelta(minutes=1)
            link.save(update_fields=['expires_at'])
        elif break_it == 'trash':
            trash(note)
        elif break_it == 'lock':
            note.locked_at = now
            note.save(update_fields=['locked_at'])
        elif break_it == 'takedown':
            note.taken_down_at = now
            note.save(update_fields=['taken_down_at'])
        elif break_it == 'freeze':
            freeze(note.user)
        else:
            images.delete_image(image)

        assert self.unavailable(client, url) == neutral

    def test_paused_storage_shows_the_description_on_the_page(self, client, shared):
        link, note, image = shared
        freeze(note.user)

        html = client.get(reverse('n:page', args=[link.code])).content.decode()

        assert '<img src="/n/' not in html and image.filename in html
        assert 'Storage is paused' not in html  # the visitor isn't told why

    def test_without_storage_it_is_the_neutral_page(self, client, shared, unconfigured):
        link, _, image = shared

        assert client.get(self.address(link, image.pk)).status_code == 404
        assert (
            '<img src="/n/' not in client.get(reverse('n:page', args=[link.code])).content.decode()
        )

    def test_the_limit_is_charged_before_the_lookup(
        self, client, shared, settings, ratelimit_clock
    ):
        link, _, image = shared
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'NOTES_IMAGE_IP': (1, 60)}

        assert client.get(reverse('n:image', args=['nosuchcode', str(image.pk)])).status_code == 404
        response = client.get(self.address(link, image.pk))

        assert response.status_code == 429
        assert response['Cache-Control'] == 'no-store, private'

    def test_an_image_costs_none_of_the_view_budget(
        self, client, shared, settings, ratelimit_clock
    ):
        link, _, image = shared
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'NOTES_VIEW_IP': (1, 60)}

        for _ in range(3):
            assert client.get(self.address(link, image.pk)).status_code == 302
