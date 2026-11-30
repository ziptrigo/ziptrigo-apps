from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.vendors.models import Vendor, VendorAlias
from apps.vendors.services import normalize_key

from ..models import W9Form, W9Status
from ..services import actions
from ..services.actions import clean_tin_last4, update_w9

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def make_vendor(user, name, *, vetted=False):
    from apps.receipts.tests.factories import create_vendor

    return create_vendor(user, name, vetted=vetted)


class TestCleanTin:
    @pytest.mark.parametrize(
        ('typed', 'kept'),
        [
            ('', ''),
            ('   ', ''),
            ('4417', '4417'),
            (' 4417 ', '4417'),
            ('••4417', '4417'),
            ('xx4417', '4417'),
            ('***-4417', '4417'),
            ('XX-4417', '4417'),
        ],
    )
    def test_four_digits_with_the_masks_people_copy(self, typed, kept):
        assert clean_tin_last4(typed) == kept

    @pytest.mark.parametrize('typed', ['12-3454417', '123456789', '12345', '123-45-6789', '4417 4'])
    def test_a_longer_number_is_refused_and_never_echoed(self, typed):
        with pytest.raises(ValidationError) as caught:
            clean_tin_last4(typed)

        assert caught.value.message_dict == {'tin_last4': ['Only the last 4 digits are kept.']}
        assert typed not in str(caught.value)

    @pytest.mark.parametrize('typed', ['123', '44', 'abcd', '44a7'])
    def test_anything_that_is_not_four_digits(self, typed):
        with pytest.raises(ValidationError) as caught:
            clean_tin_last4(typed)

        assert caught.value.message_dict == {
            'tin_last4': ['Enter the last 4 digits of the number.']
        }


class TestCleanFields:
    def test_normalizes_text(self):
        cleaned = actions.clean_fields(
            {
                'legal_name': '  Northwind   Design LLC ',
                'exempt_payee_code': ' 5 ',
                'address': ' 410 Harbor St \r\n\n  Portland,  OR\n',
                'notes': ' hi \r\nthere ',
            }
        )

        assert cleaned == {
            'legal_name': 'Northwind Design LLC',
            'exempt_payee_code': '5',
            'address': '410 Harbor St\nPortland, OR',
            'notes': 'hi \nthere',
        }

    def test_only_the_keys_given_are_returned(self):
        assert actions.clean_fields({'legal_name': 'X'}) == {'legal_name': 'X'}

    def test_a_classification_clears_what_does_not_belong_to_it(self):
        cleaned = actions.clean_fields(
            {'tax_classification': 'c_corp', 'llc_tax_class': 's', 'other_classification': 'Coop'}
        )

        assert cleaned['llc_tax_class'] == ''
        assert cleaned['other_classification'] == ''

    def test_an_llc_keeps_its_class_and_other_its_text(self):
        llc = actions.clean_fields({'tax_classification': 'llc', 'llc_tax_class': 'S'})
        other = actions.clean_fields(
            {'tax_classification': 'other', 'other_classification': 'Coop'}
        )

        assert llc['llc_tax_class'] == 's'
        assert other['other_classification'] == 'Coop'

    @pytest.mark.parametrize(
        ('data', 'field'),
        [
            ({'tax_classification': 'wizard'}, 'tax_classification'),
            ({'llc_tax_class': 'x'}, 'llc_tax_class'),
            ({'tin_type': 'itin'}, 'tin_type'),
            ({'legal_name': 'x' * 256}, 'legal_name'),
            ({'address': 'x' * 501}, 'address'),
            ({'notes': 'x' * 5001}, 'notes'),
            ({'signed_on': 'tomorrow'}, 'signed_on'),
            ({'form_revision': 'x' * 51}, 'form_revision'),
        ],
    )
    def test_refusals_are_keyed_by_field(self, data, field):
        with pytest.raises(ValidationError) as caught:
            actions.clean_fields(data)

        assert field in caught.value.message_dict


class TestUpdateW9:
    def fields(self, **extra):
        return {
            'legal_name': 'Northwind Design LLC',
            'business_name': 'Northwind Studio',
            'tax_classification': 'llc',
            'llc_tax_class': 's',
            'tin_type': 'ein',
            'tin_last4': '4417',
            'signed_on': date(2026, 11, 18),
            'form_revision': 'March 2024',
            'address': '410 Harbor St, Suite 2\nPortland, OR 97204',
            **extra,
        }

    def test_a_new_vendor_name_creates_a_vetted_vendor_and_makes_it_ready(self, make_w9):
        form = make_w9()

        saved = update_w9(form, self.fields(vendor='Northwind Design'))

        assert saved.status == W9Status.READY
        assert saved.vendor is not None
        assert saved.vendor.name == 'Northwind Design'
        assert saved.vendor.vetted is True
        assert saved.legal_name == 'Northwind Design LLC'
        assert saved.tin_text == 'EIN ••4417'
        assert saved.classification_text == 'LLC (S corp)'

    def test_the_legal_and_business_names_become_aliases_from_the_w9(self, make_w9):
        form = make_w9()

        saved = update_w9(form, self.fields(vendor='Northwind Design'))

        aliases = {
            alias.key: alias.source for alias in VendorAlias.objects.filter(vendor=saved.vendor)
        }
        assert aliases[normalize_key('Northwind Studio')] == 'w9'
        # "Northwind Design LLC" reads as the vendor's own name (legal forms are dropped).
        assert normalize_key('Northwind Design LLC') == normalize_key('Northwind Design')

    def test_a_name_another_vendor_holds_is_never_taken(self, funded_user, make_w9):
        other = make_vendor(funded_user, 'Northwind Studio', vetted=True)
        form = make_w9()

        saved = update_w9(form, self.fields(vendor='Northwind Design'))

        held = VendorAlias.objects.get(user=funded_user, key=normalize_key('Northwind Studio'))
        assert held.vendor_id == other.pk
        assert saved.vendor_id != other.pk

    def test_an_existing_vendor_typed_by_name_is_used_and_vetted(self, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'Staples')
        assert vendor.vetted is False
        form = make_w9()

        saved = update_w9(form, self.fields(vendor='staples'))

        assert saved.vendor_id == vendor.pk
        vendor.refresh_from_db()
        assert vendor.vetted is True
        assert Vendor.objects.filter(user=funded_user).count() == 1

    def test_a_picked_vendor_id_counts_while_the_text_is_its_name(self, funded_user, make_w9):
        vendor = make_vendor(funded_user, 'Staples', vetted=True)
        form = make_w9()

        saved = update_w9(form, self.fields(vendor='Staples', vendor_id=str(vendor.pk)))

        assert saved.vendor_id == vendor.pk

    def test_a_foreign_vendor_id_is_refused(self, funded_user, other_user, make_w9):
        theirs = make_vendor(other_user, 'Staples', vetted=True)
        form = make_w9()

        with pytest.raises(ValidationError) as caught:
            update_w9(form, self.fields(vendor='Staples', vendor_id=str(theirs.pk)))

        assert caught.value.message_dict == {'vendor_id': ['Unknown vendor.']}

    def test_no_vendor_or_no_legal_name_needs_review(self, make_w9):
        no_vendor = update_w9(make_w9(), self.fields(vendor=''))
        no_name = update_w9(make_w9(), self.fields(vendor='ACME', legal_name=''))

        assert no_vendor.status == W9Status.NEEDS_REVIEW
        assert no_vendor.vendor_id is None
        assert no_name.status == W9Status.NEEDS_REVIEW

    def test_clearing_a_required_field_moves_a_ready_w9_back(self, make_w9):
        form = update_w9(make_w9(), self.fields(vendor='ACME'))
        assert form.status == W9Status.READY

        again = update_w9(form, {'legal_name': ''})

        assert again.status == W9Status.NEEDS_REVIEW
        assert again.vendor_id is not None  # a key that is not sent is left alone

    def test_the_vendor_it_leaves_goes_when_unvetted_and_unused(self, funded_user, make_w9):
        old = make_vendor(funded_user, 'Old Name')
        form = make_w9(vendor=old)

        update_w9(form, self.fields(vendor='New Name'))

        assert not Vendor.objects.filter(pk=old.pk).exists()

    def test_a_vetted_vendor_it_leaves_stays(self, funded_user, make_w9):
        old = make_vendor(funded_user, 'Old Name', vetted=True)
        form = make_w9(vendor=old)

        update_w9(form, self.fields(vendor='New Name'))

        assert Vendor.objects.filter(pk=old.pk).exists()

    def test_the_edited_fields_are_remembered(self, make_w9):
        form = make_w9()

        first = list(update_w9(form, {'legal_name': 'ACME', 'address': ''}).user_edited_fields)
        again = update_w9(form, {'legal_name': 'ACME', 'business_name': 'Acme Co'})

        assert first == ['legal_name']  # the address did not change
        assert again.user_edited_fields == ['legal_name', 'business_name']

    def test_a_trashed_w9_cannot_be_changed(self, make_w9):
        from django.utils import timezone

        form = make_w9(deleted_at=timezone.now())

        with pytest.raises(ValidationError, match='Restore the W-9'):
            update_w9(form, {'legal_name': 'ACME'})

    def test_an_unfinished_upload_cannot_be_changed(self, make_w9):
        form = make_w9(uploaded=False)

        with pytest.raises(ValidationError, match='finished uploading'):
            update_w9(form, {'legal_name': 'ACME'})

    def test_a_w9_that_is_being_read_keeps_its_status(self, make_w9):
        form = make_w9(status=W9Status.PROCESSING)

        saved = update_w9(form, {'vendor': 'ACME', 'notes': 'asked for a new one'})

        assert saved.status == W9Status.PROCESSING
        assert saved.vendor is not None and saved.vendor.name == 'ACME'
        assert saved.notes == 'asked for a new one'

    @pytest.mark.parametrize('status', [W9Status.RECEIVED, W9Status.PROCESSING])
    def test_the_fields_of_a_w9_being_read_are_not_editable(self, make_w9, reader, status):
        form = make_w9(status=status, processing_started_at=timezone.now())

        with pytest.raises(ValidationError, match='is being read'):
            update_w9(form, {'legal_name': 'ACME'})

        form.refresh_from_db()
        assert form.legal_name == ''

    def test_a_long_taxpayer_number_is_refused_and_nothing_is_saved(self, make_w9):
        form = make_w9()

        with pytest.raises(ValidationError):
            update_w9(form, self.fields(vendor='ACME', tin_last4='12-3454417'))

        form.refresh_from_db()
        assert form.tin_last4 == ''
        assert form.vendor_id is None
        assert not Vendor.objects.exists()

    def test_the_whole_number_is_never_stored(self, make_w9):
        form = make_w9()
        for typed in ('12-3454417', '123-45-6789'):
            with pytest.raises(ValidationError):
                update_w9(form, {'tin_last4': typed})

        values = ' '.join(str(value) for row in W9Form.objects.values() for value in row.values())
        assert '3454417' not in values
        assert '6789' not in values


class TestSent:
    def test_marks_with_a_note_once(self, make_w9):
        form = make_w9(status=W9Status.READY)

        assert actions.mark_sent(form, '  emailed  to Sam ') is True
        again = actions.mark_sent(form, 'later')

        form.refresh_from_db()
        assert again is False
        assert form.sent_at is not None
        assert form.sent_note == 'emailed to Sam'

    def test_a_w9_that_is_not_ready_cannot_be_marked(self, make_w9):
        form = make_w9()  # needs review: no vendor and legal name yet

        with pytest.raises(ValidationError, match='Finish the W-9'):
            actions.mark_sent(form)

        form.refresh_from_db()
        assert form.sent_at is None

    def test_a_w9_that_stopped_being_ready_since_it_was_read_is_refused(self, make_w9):
        form = make_w9(status=W9Status.READY)
        W9Form.objects.filter(pk=form.pk).update(status=W9Status.NEEDS_REVIEW)

        with pytest.raises(ValidationError, match='Finish the W-9'):
            actions.mark_sent(form)  # `form` still says ready

        assert W9Form.objects.get(pk=form.pk).sent_at is None

    def test_many_at_once_ignores_a_w9_that_is_not_ready(self, funded_user, make_w9):
        ready, review = make_w9(status=W9Status.READY), make_w9()

        assert actions.mark_many_sent(funded_user, [ready.pk, review.pk]) == 1
        assert W9Form.objects.get(pk=review.pk).sent_at is None

    def test_the_note_is_limited(self, make_w9):
        with pytest.raises(ValidationError) as caught:
            actions.mark_sent(make_w9(status=W9Status.READY), 'x' * 256)

        assert 'sent_note' in caught.value.message_dict

    def test_a_trashed_one_is_refused(self, make_w9):
        from django.utils import timezone

        form = make_w9(deleted_at=timezone.now())

        with pytest.raises(ValidationError, match='Restore the W-9'):
            actions.mark_sent(form)
        with pytest.raises(ValidationError, match='Restore the W-9'):
            actions.mark_unsent(form)

    def test_marking_not_sent(self, make_w9):
        form = make_w9(status=W9Status.READY)
        actions.mark_sent(form, 'x')

        assert actions.mark_unsent(form) is True
        assert actions.mark_unsent(form) is False

        form.refresh_from_db()
        assert form.sent_at is None
        assert form.sent_note == ''

    def test_many_at_once_ignores_what_is_not_the_users_or_already_sent(
        self, funded_user, other_user, make_w9, fake_storage
    ):
        from django.utils import timezone

        from .conftest import create_w9

        ready = {'status': W9Status.READY}
        a, b = make_w9(**ready), make_w9(**ready)
        trashed = make_w9(deleted_at=timezone.now(), **ready)
        done = make_w9(**ready)
        actions.mark_sent(done)
        theirs = create_w9(other_user, fake_storage, status=W9Status.READY)
        pending = make_w9(uploaded=False, **ready)

        count = actions.mark_many_sent(
            funded_user,
            [a.pk, str(b.pk), trashed.pk, done.pk, theirs.pk, pending.pk, 'junk', '', None],
        )

        assert count == 2
        assert W9Form.objects.get(pk=theirs.pk).sent_at is None
        assert W9Form.objects.get(pk=trashed.pk).sent_at is None
        assert W9Form.objects.get(pk=pending.pk).sent_at is None

    def test_many_is_one_query_for_the_write(self, funded_user, make_w9):
        forms = [make_w9(status=W9Status.READY) for _ in range(5)]

        with CaptureQueriesContext(connection) as queries:
            actions.mark_many_sent(funded_user, [f.pk for f in forms])

        assert len(queries) == 1


class TestTrash:
    def test_trash_and_restore(self, make_w9):
        form = make_w9()

        assert actions.trash(form) is True
        assert actions.trash(form) is False
        form.refresh_from_db()
        assert form.deleted_at is not None

        assert actions.restore(form) is True
        assert actions.restore(form) is False
        form.refresh_from_db()
        assert form.deleted_at is None

    def test_only_the_owners_w9_is_touched(self, other_user, make_w9):
        form = make_w9()
        stranger = form.__class__.objects.get(pk=form.pk)
        stranger.user_id = other_user.pk  # a stale or forged instance

        assert actions.trash(stranger) is False
        form.refresh_from_db()
        assert form.deleted_at is None
