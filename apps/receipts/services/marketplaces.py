"""Marketplaces whose orders are filed under the marketplace, not the shop that sold the item.

An Etsy order confirmation names the shop that sold the item ("Sold by LainesLondon"), and the AI
tends to read that shop as the vendor. The user wants every Etsy order under one vendor, "Etsy".
The AI is told so (`ai._SYSTEM_PROMPT`), and `detect` makes it certain for an email: when the email
came from a marketplace address, or the document's text holds a forwarded `From:` line with one
(a forward by hand, where the email itself comes from the user), the vendor is the marketplace.

Only the domain counts (`transaction@account.etsy.com`), never the display name, which anyone
writes as they like. Getting it wrong costs nothing but a vendor name, so a sender that was not
authenticated still counts.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Marketplace:
    name: str
    #: Email domains of the marketplace; a subdomain counts too (`account.etsy.com`).
    domains: tuple[str, ...]

    def owns(self, domain: str) -> bool:
        return any(domain == own or domain.endswith(f'.{own}') for own in self.domains)


MARKETPLACES: tuple[Marketplace, ...] = (Marketplace('Etsy', ('etsy.com',)),)

#: A forwarded header line: `From: Etsy Transactions <transaction@account.etsy.com>`, possibly
#: with Markdown-like emphasis or a quote marker left by the mail client (`> **From:** ...`).
_FROM_LINE = re.compile(
    r'^[\s>*_]*(?:from|de|von)[*_]*\s*:(?P<rest>.*)$', re.IGNORECASE | re.MULTILINE
)
_ADDRESS = re.compile(r'[\w.+-]+@(?P<domain>[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)')

#: Only the start of the text is scanned for forwarded headers: they come before the message.
_SCAN_CHARS = 20_000


def _domain(address: str) -> str:
    _, _, domain = address.rpartition('@')
    return domain.strip().strip('>').rstrip('.').lower()


def _marketplace_of(domain: str) -> str | None:
    for marketplace in MARKETPLACES:
        if domain and marketplace.owns(domain):
            return marketplace.name
    return None


def detect(addresses: Iterable[str], text: str = '') -> str | None:
    """The marketplace an order came from, or `None`: from the email's own sender `addresses`
    (its From and envelope sender), else from a forwarded `From:` line in `text`."""
    for address in addresses:
        if address and (name := _marketplace_of(_domain(address))):
            return name
    for line in _FROM_LINE.finditer(text[:_SCAN_CHARS]):
        for match in _ADDRESS.finditer(line.group('rest')):
            if name := _marketplace_of(match.group('domain').lower()):
                return name
    return None
