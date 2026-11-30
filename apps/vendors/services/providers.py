"""What the apps that use vendors put on the vendor pages: the list's columns and the vendor
page's sections (`VendorUse.column` and `.section`, see `apps.vendors.registry`).

Both are read-only and **never raise**: a provider that fails is logged with its label and shown
as "Not available right now" in its own column or card, and the page stays up, like the account
page's App actions. Each app is shown with its product's name and icon (`apps.core.products`); an
app that is not a product is shown under its label.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from django.http import HttpRequest
from django.template.loader import get_template, render_to_string
from django.utils.safestring import SafeString, mark_safe

from apps.accounts.models import User
from apps.core.products import get_products

from .. import registry
from ..models import Vendor

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ListColumn:
    """One column of the vendors list, ready to render: `column` is None when the provider failed."""

    label: str
    heading: str
    icon: str
    numeric: bool
    width: str
    template: str
    cells: dict[int, dict[str, Any]]
    failed: bool = False


@dataclass(slots=True)
class PageSection:
    """One card of a vendor's page: `html` is None when the provider failed."""

    label: str
    name: str
    icon: str
    html: SafeString | None
    scripts: tuple[str, ...] = ()
    link_url: str = ''
    link_label: str = ''


def _product(label: str):
    return next((product for product in get_products() if product.label == label), None)


def list_columns(user: User, vendors: Sequence[Vendor]) -> list[ListColumn]:
    """The columns of the list for this page of `vendors`, in the user's app order. An app without
    a `column` hook has none."""
    columns: list[ListColumn] = []
    for use in registry.ordered_uses(user):
        if use.column is None:
            continue
        product = _product(use.label)
        name = product.name if product else use.label
        icon = product.icon if product else ''
        try:
            column = use.column(user, vendors)
        except Exception:
            logger.exception('Vendor column of %s failed', use.label)
            columns.append(ListColumn(use.label, name, icon, False, '9rem', '', {}, failed=True))
            continue
        if column is None:
            continue
        columns.append(
            ListColumn(
                label=use.label,
                heading=column.heading,
                icon=column.icon or icon,
                numeric=column.numeric,
                width=column.width,
                template=column.template,
                cells={key: dict(value) for key, value in column.cells.items()},
            )
        )
    return columns


def attach_cells(vendors: Sequence[Vendor], columns: Sequence[ListColumn]) -> None:
    """Set `cells` on each vendor: `[{'column': ListColumn, 'cell': dict, 'html': SafeString |
    None}]`, one per column. Each cell is rendered here, in a `try` like a section: a column whose
    template can't be loaded fails as a whole, one whose template raises for a vendor fails for that
    cell, and the page stays up ("Not available right now": `html` is None). A cell is rendered
    with `cell` and `vendor` only, with no request: it is done up to 50 times a page, and a context
    processor would run each time."""
    templates: dict[str, Any] = {}
    for column in columns:
        if column.failed:
            continue
        try:
            templates[column.label] = get_template(column.template)
        except Exception:
            logger.exception('Vendor column template of %s failed', column.label)
            column.failed = True
    for vendor in vendors:
        entries = []
        for column in columns:
            cell = column.cells.get(vendor.pk, {})
            html: SafeString | None = None
            if not column.failed:
                try:
                    html = mark_safe(
                        templates[column.label].render({'cell': cell, 'vendor': vendor})
                    )
                except Exception:
                    logger.exception('Vendor cell of %s failed', column.label)
            entries.append({'column': column, 'cell': cell, 'html': html})
        setattr(vendor, 'cells', entries)


def grid_template(columns: Sequence[ListColumn]) -> str:
    """The Tailwind arbitrary value of the list's grid columns on a wide screen: the checkbox, the
    vendor, each app's column and the menu."""
    return '_'.join(['1.5rem', 'minmax(0,1fr)', *(column.width for column in columns), '2.5rem'])


def page_sections(request: HttpRequest, user: User, vendor: Vendor) -> list[PageSection]:
    """The cards of the vendor's page, in the user's app order."""
    sections: list[PageSection] = []
    for use in registry.ordered_uses(user):
        if use.section is None:
            continue
        product = _product(use.label)
        name = product.name if product else use.label
        icon = product.icon if product else ''
        try:
            section = use.section(user, vendor)
            if section is None:
                continue
            html: SafeString | None = mark_safe(
                render_to_string(section.template, section.context, request=request)
            )
            scripts, link_url, link_label = section.scripts, section.link_url, section.link_label
        except Exception:
            logger.exception('Vendor section of %s failed', use.label)
            html, scripts, link_url, link_label = None, (), '', ''
        sections.append(PageSection(use.label, name, icon, html, scripts, link_url, link_label))
    return sections
