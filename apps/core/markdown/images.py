"""A document's own uploaded images: `![alt](image:<id>)` (issue #407).

`image:<id>` names a file the caller stores for this document. What the ids mean, and whether a
reader may see them, is the caller's knowledge: `render` takes an `image_resolver` that is given
every id the document mentions and answers the ones to show. Anything else stays what it always
was: an image is never loaded from the web (`![x](https://...)` is a link with its alt text, so a
shared page can't carry a tracking pixel), and an `image:` reference nobody resolves is its alt
text.

Only the `extended` profile shows images, and only through a resolver, so `render` without one (a
To-do description, a file transfer message, the `markdown` filter) never writes an `<img>`.
"""

import ipaddress
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from markdown_it.token import Token

from .links import LinkKind, classify_href

#: `image:<id>`: the id is letters, digits and hyphens (a UUID is what Notes uses).
_REFERENCE = re.compile(r'image:([A-Za-z0-9-]{1,64})', re.IGNORECASE)

#: `env` key holding `{id: ImageInfo}` from the caller's image resolver.
IMAGES = 'images'


@dataclass(frozen=True, slots=True)
class ImageInfo:
    """Where one image is shown from, and its size in pixels when known.

    `url` must be a path on this site (one leading `/`), unless the caller marks it `presigned`: a
    short-lived absolute URL it signed itself (a client with no session can't follow a site path).
    That one must be `https`; plain `http` is taken only from this machine (`localhost`,
    `*.localhost`, a loopback address: the S3 emulator of local development). Anything else is not
    shown.
    """

    url: str
    width: int | None = None
    height: int | None = None
    presigned: bool = False


#: Given every image id a document mentions (once each, lower-cased, in order of appearance), the
#: ones the caller recognises mapped to what to show. Called once per render.
ImageResolver = Callable[[list[str]], dict[str, ImageInfo]]


def image_id_of(src: str) -> str | None:
    """The id of an `image:<id>` destination, lower-cased, else None."""
    match = _REFERENCE.fullmatch(src)
    return match.group(1).lower() if match else None


def referenced_image_ids(tokens: Sequence[Token]) -> list[str]:
    """Every image id the parsed document mentions in an image, once each, in order of appearance."""
    ids: dict[str, None] = {}

    def walk(children: Sequence[Token]) -> None:
        for token in children:
            if token.type == 'image':
                src = token.attrGet('src')
                if isinstance(src, str) and (found := image_id_of(src)) is not None:
                    ids.setdefault(found)
            if token.children:
                walk(token.children)

    walk(tokens)
    return list(ids)


def is_showable(info: ImageInfo) -> bool:
    """Whether `info.url` may be the `src` of an `<img>` (see `ImageInfo`)."""
    kind = classify_href(info.url)
    if not info.presigned:
        return kind is LinkKind.RELATIVE
    if kind not in (LinkKind.EXTERNAL, LinkKind.SAME_SITE):
        return False
    try:
        parts = urlsplit(info.url)
        host = parts.hostname
    except ValueError:
        return False
    if not host:
        return False
    return parts.scheme.lower() == 'https' or _is_loopback(host)


def _is_loopback(host: str) -> bool:
    """Whether `host` (lower-cased, without port or brackets) names this machine."""
    if host == 'localhost' or host.endswith('.localhost'):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
