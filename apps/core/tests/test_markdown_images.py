"""A document's own uploaded images, `![alt](image:<id>)` (issue #407)."""

from typing import Any

import pytest

from apps.core.markdown import ImageInfo, extract_image_ids, render, search_text, to_plain_text

pytestmark = pytest.mark.unit

ONE = '0b6f9c1e-1111-4222-8333-444455556666'
TWO = '9a7d2f30-aaaa-4bbb-8ccc-ddddeeeeffff'


def resolver(*known, calls=None, **info: Any):
    def resolve(ids):
        if calls is not None:
            calls.append(ids)
        found = {}
        for key in ids:
            if key in known:
                options: dict[str, Any] = {'url': f'/pictures/{key}/', **info}
                found[key] = ImageInfo(**options)
        return found

    return resolve


def show(markdown, **kwargs):
    return str(render(markdown, profile='extended', **kwargs))


def test_a_resolved_image_is_an_img():
    html = show(f'![A board](image:{ONE})', image_resolver=resolver(ONE, width=60, height=40))

    assert f'<img src="/pictures/{ONE}/"' in html
    for attribute in ('alt="A board"', 'loading="lazy"', 'decoding="async"'):
        assert attribute in html
    assert 'width="60"' in html and 'height="40"' in html


def test_without_a_size():
    html = show(f'![x](image:{ONE})', image_resolver=resolver(ONE))

    assert '<img' in html and 'width=' not in html and 'height=' not in html


def test_the_resolver_is_asked_once_with_every_id():
    calls = []
    markdown = f'![a](image:{ONE}) ![b](image:{TWO.upper()}) ![c](image:{ONE})'

    html = show(markdown, image_resolver=resolver(ONE, TWO, calls=calls))

    assert calls == [[ONE, TWO]]
    assert html.count('<img') == 3


def test_an_unknown_id_is_its_alt_text():
    html = show(f'![gone](image:{TWO})', image_resolver=resolver(ONE))

    assert '<img' not in html and 'gone' in html and f'image:{TWO}' not in html


def test_without_a_resolver_nothing_changes():
    html = show(f'![alt text](image:{ONE})')

    assert '<img' not in html and 'alt text' in html


def test_only_the_extended_profile_shows_images():
    html = str(render(f'![a](image:{ONE})', image_resolver=resolver(ONE)))

    assert '<img' not in html


def test_a_remote_image_stays_a_link():
    html = show('![far](https://example.com/p.png)', image_resolver=resolver(ONE))

    assert '<img' not in html and 'href="https://example.com/p.png"' in html


def test_raw_html_images_are_never_rendered():
    html = show(
        f'<img src="https://evil.test/p.png">\n\n![a](image:{ONE})', image_resolver=resolver(ONE)
    )

    assert html.count('<img') == 1
    assert '<img src="https://evil.test' not in html


def test_an_image_in_code_is_text():
    html = show(f'`![a](image:{ONE})`', image_resolver=resolver(ONE))

    assert '<img' not in html


def test_an_image_inside_a_link():
    html = show(f'[![a](image:{ONE})](https://example.com)', image_resolver=resolver(ONE))

    assert '<a href="https://example.com"' in html and '<img' in html


def test_the_alt_text_and_title_are_escaped():
    html = show(f'![" onerror="x](image:{ONE} "t")', image_resolver=resolver(ONE))

    assert 'onerror="x"' not in html and '&quot; onerror=&quot;x' in html


@pytest.mark.parametrize(
    'url',
    [
        'https://evil.test/p.png',
        '//evil.test/p.png',
        '/\\evil.test/p.png',
        'javascript:alert(1)',
        'data:image/png;base64,AAAA',
        'relative/path.png',
    ],
)
def test_a_url_that_is_not_a_site_path_is_not_shown(url):
    html = show(f'![a](image:{ONE})', image_resolver=resolver(ONE, url=url))

    assert '<img' not in html


def test_a_presigned_url_is_shown():
    url = 'https://bucket.example.com/k?X-Amz-Signature=a&b="c'

    html = show(f'![a](image:{ONE})', image_resolver=resolver(ONE, url=url, presigned=True))

    assert '<img src="https://bucket.example.com/k?' in html and 'b="c' not in html


@pytest.mark.parametrize(
    'url',
    [
        'http://localhost:4566/bucket/k?X-Amz-Signature=a',  # Floci
        'http://127.0.0.1:8000/__e2e__/notes-s3/k',
        'http://[::1]:4566/bucket/k',
        'http://bucket.localhost:4566/k',
    ],
)
def test_a_presigned_url_may_be_plain_http_from_this_machine(url):
    html = show(f'![a](image:{ONE})', image_resolver=resolver(ONE, url=url, presigned=True))

    assert '<img src="http://' in html


@pytest.mark.parametrize(
    'url',
    [
        '/path',
        'javascript:alert(1)',
        'data:text/html,x',
        '//host/x',
        'https://',
        'http://[broken/x',
        'http://bucket.example.com/k',
        'http://localhost.evil.test/k',
        'http://localhost@evil.test/k',
        'http://192.168.1.10:4566/k',
    ],
)
def test_a_presigned_url_must_be_https_or_from_this_machine(url):
    html = show(f'![a](image:{ONE})', image_resolver=resolver(ONE, url=url, presigned=True))

    assert '<img' not in html


def test_plain_text_keeps_the_alt_text():
    markdown = f'Before ![The board](image:{ONE}) after'

    assert to_plain_text(markdown, profile='extended').strip() == 'Before The board after'
    assert search_text(markdown, profile='extended') == 'before the board after'


def test_extract_image_ids():
    markdown = (
        f'![a](image:{ONE})\n\n![b](<image:{TWO}>)\n\n![c](image:{ONE.upper()})\n\n'
        f'![r][ref]\n\n[ref]: image:abc\n\n`![no](image:nope)`\n\n'
        '![web](https://example.com/x.png) [link](image:also-no)'
    )

    assert extract_image_ids(markdown, profile='extended') == [ONE, TWO, 'abc']


def test_extract_image_ids_has_the_size_guard():
    with pytest.raises(ValueError):
        extract_image_ids('x' * 50_001)
