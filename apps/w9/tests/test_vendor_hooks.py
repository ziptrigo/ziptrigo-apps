"""What `apps.vendors` asks of W-9 Tracker, and what W-9 Tracker shows on the vendor pages."""

from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.vendors import registry
from apps.vendors.models import Vendor
from apps.vendors.services import delete_vendor, drop_if_orphan, merge_vendors, rename_vendor

from ..models import Decision, W9Decision, W9Form, W9Status
from ..services import current_tax_year, set_decision
from ..services.vendors import (
    VENDOR_USE,
    annotate_w9_count,
    cell_state,
    count_by_vendor,
    exists_for_vendor,
    no_w9_tabs,
    vendor_column,
    vendor_section,
)
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def decision(user, vendor, year, value, note=''):
    return W9Decision.objects.create(
        user=user, vendor=vendor, tax_year=year, decision=value, note=note
    )


class TestRegistration:
    def test_w9_is_registered_by_its_app_config(self):
        use = next(use for use in registry.uses() if use.label == 'w9')

        assert use is VENDOR_USE
        assert (use.noun, use.singular) == ('W-9 records', 'W-9 record')
        assert use.count_field == 'w9_count'
        assert None not in (use.column, use.section, use.tabs, use.annotate, use.exists)
        assert use.activity is None  # W-9 Tracker has no receipts of its own

    def test_it_is_a_product_with_a_cost_section(self):
        from apps.core.products import get_products

        product = next(p for p in get_products() if p.label == 'w9')

        assert product.name == 'W-9 Tracker'
        assert product.url_name == 'w9:dashboard'
        assert product.costs is not None


class TestGuards:
    def test_count_covers_forms_of_any_state_and_decisions(self, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        make_w9(vendor=vendor)
        make_w9(vendor=vendor, deleted_at=timezone.now())
        make_w9(vendor=vendor, uploaded=False)
        decision(funded_user, vendor, 2025, Decision.NEEDED)
        unused = make_vendor(funded_user, 'Unused')

        counts = count_by_vendor(funded_user.pk, [vendor.pk, unused.pk])

        assert counts == {vendor.pk: 4}

    def test_a_vendor_with_only_a_decision_is_in_use(self, funded_user):
        vendor = make_vendor(funded_user, 'ACME')
        assert exists_for_vendor(funded_user.pk, vendor.pk) is False

        decision(funded_user, vendor, 2025, Decision.NEEDED)

        assert exists_for_vendor(funded_user.pk, vendor.pk) is True

    def test_other_users_rows_are_not_counted(self, funded_user, other_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        make_w9(vendor=vendor)

        assert count_by_vendor(other_user.pk, [vendor.pk]) == {}
        assert exists_for_vendor(other_user.pk, vendor.pk) is False

    def test_the_display_count_is_finished_uploads_not_in_the_trash(self, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        make_w9(vendor=vendor)
        make_w9(vendor=vendor)
        make_w9(vendor=vendor, deleted_at=timezone.now())
        make_w9(vendor=vendor, uploaded=False)
        decision(funded_user, vendor, 2025, Decision.NEEDED)
        empty = make_vendor(funded_user, 'Empty')

        rows = {
            v.pk: v.w9_count for v in annotate_w9_count(Vendor.objects.filter(user=funded_user))
        }

        assert rows == {vendor.pk: 2, empty.pk: 0}

    def test_delete_is_refused_while_a_w9_or_a_decision_exists(self, funded_user, make_w9):
        with_form = make_vendor(funded_user, 'WithForm')
        make_w9(vendor=with_form)
        with_decision = make_vendor(funded_user, 'WithDecision')
        decision(funded_user, with_decision, 2025, Decision.NEEDED)

        with pytest.raises(ValidationError, match='still has W-9 records'):
            delete_vendor(with_form)
        with pytest.raises(ValidationError, match='still has W-9 records'):
            delete_vendor(with_decision)

        assert Vendor.objects.filter(pk__in=[with_form.pk, with_decision.pk]).count() == 2

    def test_a_trashed_w9_still_blocks_deleting_the_vendor(self, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        make_w9(vendor=vendor, deleted_at=timezone.now())

        with pytest.raises(ValidationError, match='still has W-9 records'):
            delete_vendor(vendor)

    def test_an_unvetted_vendor_with_a_w9_is_not_dropped_as_an_orphan(self, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        make_w9(vendor=vendor)

        assert drop_if_orphan(vendor.pk) is False
        assert Vendor.objects.filter(pk=vendor.pk).exists()


class TestMerge:
    def test_w9s_move_to_the_vendor_kept(self, funded_user, make_w9):
        keep, other = make_vendor(funded_user, 'ACME'), make_vendor(funded_user, 'Acme Supplies')
        mine, theirs = make_w9(vendor=keep), make_w9(vendor=other)

        merge_vendors(keep, [other])

        assert not Vendor.objects.filter(pk=other.pk).exists()
        assert W9Form.objects.get(pk=theirs.pk).vendor_id == keep.pk
        assert W9Form.objects.get(pk=mine.pk).vendor_id == keep.pk

    def test_trashed_forms_move_too(self, funded_user, make_w9):
        keep, other = make_vendor(funded_user, 'ACME'), make_vendor(funded_user, 'Acme Supplies')
        trashed = make_w9(vendor=other, deleted_at=timezone.now())

        merge_vendors(keep, [other])

        assert W9Form.objects.get(pk=trashed.pk).vendor_id == keep.pk

    def test_decisions_of_other_years_move(self, funded_user):
        keep, other = make_vendor(funded_user, 'ACME'), make_vendor(funded_user, 'Acme Supplies')
        decision(funded_user, keep, 2025, Decision.NEEDED)
        decision(funded_user, other, 2024, Decision.NOT_NEEDED)

        merge_vendors(keep, [other])

        rows = {d.tax_year: d.decision for d in W9Decision.objects.filter(vendor=keep)}
        assert rows == {2025: 'needed', 2024: 'not_needed'}
        assert W9Decision.objects.count() == 2

    def test_a_clash_keeps_the_kept_vendors_decision(self, funded_user):
        keep, other = make_vendor(funded_user, 'ACME'), make_vendor(funded_user, 'Acme Supplies')
        decision(funded_user, keep, 2025, Decision.NEEDED)
        decision(funded_user, other, 2025, Decision.NOT_NEEDED)

        merge_vendors(keep, [other])

        assert [d.decision for d in W9Decision.objects.all()] == ['needed']

    def test_a_clash_takes_the_decided_one_over_an_undecided(self, funded_user):
        keep, other = make_vendor(funded_user, 'ACME'), make_vendor(funded_user, 'Acme Supplies')
        decision(funded_user, keep, 2025, Decision.UNDECIDED, 'ask')
        decision(funded_user, other, 2025, Decision.NOT_NEEDED)

        merge_vendors(keep, [other])

        row = W9Decision.objects.get()
        assert (row.vendor_id, row.decision) == (keep.pk, 'not_needed')

    def test_a_clash_of_two_undecided_keeps_one(self, funded_user):
        keep, other = make_vendor(funded_user, 'ACME'), make_vendor(funded_user, 'Acme Supplies')
        decision(funded_user, keep, 2025, Decision.UNDECIDED, 'a')
        decision(funded_user, other, 2025, Decision.UNDECIDED, 'b')

        merge_vendors(keep, [other])

        row = W9Decision.objects.get()
        assert (row.vendor_id, row.note) == (keep.pk, 'a\n\nb')

    def test_merging_several_at_once(self, funded_user, make_w9):
        keep = make_vendor(funded_user, 'ACME')
        a, b = make_vendor(funded_user, 'A'), make_vendor(funded_user, 'B')
        make_w9(vendor=a)
        make_w9(vendor=b)
        decision(funded_user, a, 2025, Decision.NEEDED)
        decision(funded_user, b, 2025, Decision.NOT_NEEDED)

        merge_vendors(keep, [a, b])

        assert W9Form.objects.filter(vendor=keep).count() == 2
        # Two merged vendors that disagree about a year: the one decided last wins.
        row = W9Decision.objects.get()
        assert (row.vendor_id, row.decision) == (keep.pk, 'not_needed')

    def test_a_rename_needs_nothing_from_w9(self, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        form = make_w9(vendor=vendor, legal_name='ACME Inc.')

        rename_vendor(vendor, 'ACME Corporation')

        form.refresh_from_db()
        assert form.legal_name == 'ACME Inc.'
        assert form.vendor_id == vendor.pk


class TestColumn:
    def cells(self, user, vendors):
        return vendor_column(user, vendors).cells

    def test_the_states(self, funded_user, make_w9, make_receipt):
        year = current_tax_year(funded_user)
        sent = make_vendor(funded_user, 'Sent')
        to_send = make_vendor(funded_user, 'ToSend')
        review = make_vendor(funded_user, 'Review')
        missing = make_vendor(funded_user, 'Missing')
        nothing = make_vendor(funded_user, 'Nothing')
        make_w9(vendor=sent, status=W9Status.READY, sent_at=timezone.now())
        make_w9(vendor=to_send, status=W9Status.READY)
        make_w9(vendor=review)
        make_receipt(missing, day=date(year, 1, 5))
        vendors = [sent, to_send, review, missing, nothing]

        cells = self.cells(funded_user, vendors)

        assert {v.name: cells[v.pk]['state'] for v in vendors} == {
            'Sent': 'sent',
            'ToSend': 'to_send',
            'Review': 'needs_review',
            'Missing': 'missing',
            'Nothing': 'none',
        }

    def test_a_vendor_with_only_last_years_receipts_is_not_missing(self, funded_user, make_receipt):
        vendor = make_vendor(funded_user, 'ACME')
        make_receipt(vendor, day=date(current_tax_year(funded_user) - 1, 5, 5))

        assert self.cells(funded_user, [vendor])[vendor.pk]['state'] == 'none'

    def test_the_current_w9_is_the_one_signed_last(self, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        old = make_w9(
            vendor=vendor, status=W9Status.READY, signed_on=date(2023, 2, 3), sent_at=timezone.now()
        )
        new = make_w9(vendor=vendor, status=W9Status.READY, signed_on=date(2026, 2, 3))

        cell = self.cells(funded_user, [vendor])[vendor.pk]

        assert cell['form_id'] == new.pk
        assert cell['state'] == 'to_send'
        assert old.pk != new.pk

    def test_trashed_and_unfinished_forms_do_not_count(self, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        make_w9(vendor=vendor, deleted_at=timezone.now())
        make_w9(vendor=vendor, uploaded=False)

        assert self.cells(funded_user, [vendor])[vendor.pk]['state'] == 'none'

    def test_a_few_queries_whatever_the_number_of_vendors(self, funded_user, make_w9, make_receipt):
        vendors = [make_vendor(funded_user, f'Vendor {n}') for n in range(30)]
        for vendor in vendors[:10]:
            make_w9(vendor=vendor, status=W9Status.READY)
        for vendor in vendors[10:20]:
            make_receipt(vendor, day=date(current_tax_year(funded_user), 2, 2))

        with CaptureQueriesContext(connection) as queries:
            vendor_column(funded_user, vendors)

        assert len(queries) <= 3

    def test_cell_state_function(self, make_w9):
        assert cell_state(None, has_activity=True) == 'missing'
        assert cell_state(None, has_activity=False) == 'none'
        assert cell_state(make_w9(status=W9Status.READY), has_activity=False) == 'to_send'

    def test_the_cell_renders_each_state(self, funded_user, make_w9):
        from django.template.loader import render_to_string

        vendor = make_vendor(funded_user, 'ACME')
        form = make_w9(vendor=vendor, status=W9Status.READY)
        for state, text in [
            ('sent', 'On file, sent'),
            ('to_send', 'On file, to send'),
            ('needs_review', 'needs review'),
            ('missing', 'Missing'),
            ('none', '&mdash;'),
        ]:
            html = render_to_string(
                'w9/partials/vendor_cell.html',
                {'cell': {'state': state, 'form_id': form.pk}, 'vendor': vendor},
            )
            assert text in html


class TestTab:
    def test_no_w9_lists_vendors_without_one_on_file(self, funded_user, make_w9):
        has = make_vendor(funded_user, 'Has')
        trashed = make_vendor(funded_user, 'Trashed')
        unfinished = make_vendor(funded_user, 'Unfinished')
        none = make_vendor(funded_user, 'None')
        make_w9(vendor=has)
        make_w9(vendor=trashed, deleted_at=timezone.now())
        make_w9(vendor=unfinished, uploaded=False)

        tab, _marked = no_w9_tabs(funded_user)
        names = set(
            tab.narrow(Vendor.objects.filter(user=funded_user)).values_list('name', flat=True)
        )

        assert (tab.key, tab.label) == ('no_w9', 'No W-9')
        assert names == {'Trashed', 'Unfinished', 'None'}
        assert none.name in names


class TestSection:
    def test_the_current_w9_and_the_earlier_ones(self, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'ACME')
        old = make_w9(vendor=vendor, signed_on=date(2023, 2, 3))
        new = make_w9(vendor=vendor, signed_on=date(2026, 2, 3))
        make_w9(vendor=vendor, deleted_at=timezone.now())

        section = vendor_section(funded_user, vendor)

        assert section.context['current'].pk == new.pk
        assert [f.pk for f in section.context['earlier']] == [old.pk]
        assert section.link_label == 'Upload a new one'
        assert section.link_url.endswith(f'/w9/upload/?vendor={vendor.pk}')

    def test_without_a_w9(self, funded_user):
        vendor = make_vendor(funded_user, 'ACME')

        section = vendor_section(funded_user, vendor)

        assert section.context['current'] is None
        assert section.link_label == 'Upload a W-9'

    def test_decisions_are_listed_for_five_years(self, funded_user):
        vendor = make_vendor(funded_user, 'ACME')
        year = current_tax_year(funded_user)
        set_decision(funded_user, vendor, year - 1, Decision.NEEDED)

        rows = vendor_section(funded_user, vendor).context['decisions']

        assert [r['year'] for r in rows] == [year - n for n in range(5)]
        assert {r['year']: r['decision'] for r in rows}[year - 1] == 'needed'
        assert {r['year']: r['decision'] for r in rows}[year] == 'undecided'
