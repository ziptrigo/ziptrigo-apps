"""Cutting and turning the image of a receipt page (issue #385): the edit's rules
(`services.image_edit`), the endpoint on a receipt's page, how the page shows it, what merging and
splitting do with it, and that the AI reads the edit while every download stays the original."""

import io
import json
import re
from datetime import date
from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.http import Http404
from django.urls import reverse
from PIL import Image

from ..models import Receipt, ReceiptPage, ReceiptStatus
from ..services import image_edit, merging, processing, trash
from ..services.pages import list_pages, page_file
from . import samples
from .merge_support import distinct_jpeg, settled

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

EDIT: dict[str, Any] = {'quarter': 1, 'fine': 3.5, 'crop': [0.25, 0.1, 0.5, 0.8]}
HTMX = {'HTTP_HX_REQUEST': 'true'}


def url(receipt) -> str:
    return reverse('receipts:image-edit', args=[receipt.pk])


def post_data(edit: dict[str, Any] = EDIT, receipt=None, **extra) -> dict:
    """The dialog's form for `edit`. With `receipt`, `page_token` names the file that is now at
    `page` (the dialog's hidden input); without, none is sent."""
    x, y, w, h = edit.get('crop', [0, 0, 1, 1])
    data = {
        'quarter': edit.get('quarter', 0),
        'fine': edit.get('fine', 0),
        'crop_x': x,
        'crop_y': y,
        'crop_w': w,
        'crop_h': h,
    }
    if receipt is not None:
        number = int(extra.get('page', 1))
        data['page_token'] = image_edit.page_token(page_file(receipt, number))
    return data | extra


class TestCleanEdit:
    def test_a_full_edit_is_kept(self):
        assert image_edit.clean_edit(EDIT) == EDIT

    def test_what_changes_nothing_is_no_edit(self):
        assert image_edit.clean_edit({}) == {}
        assert image_edit.clean_edit({'quarter': 0, 'fine': 0, 'crop': [0, 0, 1, 1]}) == {}
        assert image_edit.clean_edit({'quarter': 4, 'fine': -0.0}) == {}

    def test_the_parts_may_be_left_out(self):
        assert image_edit.clean_edit({'quarter': 2}) == {
            'quarter': 2,
            'fine': 0.0,
            'crop': [0.0, 0.0, 1.0, 1.0],
        }

    def test_the_turns_count_modulo_four(self):
        assert image_edit.clean_edit({'quarter': -1})['quarter'] == 3
        assert image_edit.clean_edit({'quarter': 5})['quarter'] == 1

    def test_numbers_may_be_text_as_in_a_form(self):
        edit = image_edit.clean_edit(
            {'quarter': '1', 'fine': '-12.5', 'crop': ['0.1', '0.2', '0.3', '0.4']}
        )

        assert edit == {'quarter': 1, 'fine': -12.5, 'crop': [0.1, 0.2, 0.3, 0.4]}

    @pytest.mark.parametrize('value', [45, -45, 0.5, -0.5, 12.5])
    def test_straightening_in_half_degrees_within_45_is_fine(self, value):
        assert image_edit.clean_edit({'fine': value})['fine'] == value

    @pytest.mark.parametrize('value', [45.5, -46, 90, 0.3, 'x', None, float('nan'), True])
    def test_other_straightening_is_refused(self, value):
        with pytest.raises(ValidationError) as caught:
            image_edit.clean_edit({'fine': value})

        assert 'fine' in caught.value.message_dict
        assert 'between -45 and 45 degrees' in caught.value.messages[0]

    @pytest.mark.parametrize('value', [1.5, 'half', None, True])
    def test_turns_must_be_whole_numbers(self, value):
        with pytest.raises(ValidationError) as caught:
            image_edit.clean_edit({'quarter': value})

        assert caught.value.message_dict['quarter'] == [
            'The number of turns must be a whole number.'
        ]

    @pytest.mark.parametrize(
        'crop',
        [
            [0, 0, 1.2, 1],
            [0.5, 0, 0.6, 1],
            [0, 0.9, 1, 0.2],
            [-0.1, 0, 0.5, 0.5],
            [0, 0, 0.01, 1],
            [0, 0, 1, 0],
            [0, 0, 1],
            [0, 0, 1, 1, 1],
            'all',
            None,
            [0, 0, 'wide', 1],
            [0, 0, float('inf'), 1],
        ],
    )
    def test_a_crop_must_lie_inside_the_image_and_have_some_size(self, crop):
        with pytest.raises(ValidationError) as caught:
            image_edit.clean_edit({'crop': crop})

        assert caught.value.message_dict['crop'] == ['The crop area must lie inside the image.']

    def test_the_crop_is_rounded_and_never_passes_the_edge(self):
        edit = image_edit.clean_edit({'crop': [0.333349999, 0, 0.666650001, 1.0000001]})

        x, _, w, h = edit['crop']
        assert (x, w, h) == (0.3333, 0.6667, 1.0)
        assert x + w <= 1

    def test_something_that_is_not_an_object_is_refused(self):
        with pytest.raises(ValidationError):
            image_edit.clean_edit('quarter=1')

    def test_a_stored_value_that_is_damaged_reads_as_no_edit(self):
        assert image_edit.stored({'quarter': 1, 'fine': 99, 'crop': [0, 0, 1, 1]}) == {}
        assert image_edit.stored('nonsense') == {}
        assert image_edit.stored(None) == {}
        assert image_edit.stored(EDIT) == EDIT
        assert not image_edit.is_edited({}) and image_edit.is_edited(EDIT)


class TestDescribe:
    def test_it_says_what_the_edit_does(self):
        assert image_edit.describe(EDIT) == (
            'turned 90° right, straightened 3.5°, cropped to 50% × 80%'
        )

    def test_each_part_on_its_own(self):
        assert image_edit.describe({'quarter': 3}) == 'turned 90° left'
        assert image_edit.describe({'quarter': 2}) == 'turned 180°'
        assert image_edit.describe({'fine': -2}) == 'straightened -2°'
        assert image_edit.describe({'crop': [0, 0, 0.5, 1]}) == 'cropped to 50% × 100%'

    def test_no_edit_says_nothing(self):
        assert image_edit.describe({}) == ''

    def test_the_rerun_question_names_the_edited_pages(self):
        assert image_edit.edited_note([], 3) == ''
        assert image_edit.edited_note([1], 1) == 'The image is read as you cropped and rotated it.'
        assert image_edit.edited_note([2], 2) == 'Page 2 is read as you cropped and rotated it.'
        assert image_edit.edited_note([1, 3], 3) == (
            'Pages 1 and 3 are read as you cropped and rotated them.'
        )
        assert image_edit.edited_note([1, 2, 4], 4) == (
            'Pages 1, 2 and 4 are read as you cropped and rotated them.'
        )


class TestSaveEdit:
    def test_it_stores_the_edit_on_the_receipt_for_page_one(self, make_receipt):
        receipt = make_receipt()
        before = receipt.updated_at

        stored = image_edit.save_edit(receipt, 1, EDIT)

        receipt.refresh_from_db()
        assert stored == EDIT and receipt.image_edit == EDIT
        assert receipt.updated_at > before

    def test_the_file_and_everything_else_are_untouched(self, make_receipt, fake_storage):
        receipt = make_receipt(vendor='Acme')
        fields = Receipt.objects.filter(pk=receipt.pk).values().get()
        data = fake_storage.objects[receipt.file_key]

        image_edit.save_edit(receipt, 1, EDIT)

        after = Receipt.objects.filter(pk=receipt.pk).values().get()
        changed = {name for name in fields if fields[name] != after[name]}
        assert changed == {'image_edit', 'updated_at'}
        assert fake_storage.objects[receipt.file_key] == data

    def test_an_edit_that_changes_nothing_removes_the_earlier_one(self, make_receipt):
        receipt = make_receipt(image_edit=EDIT)

        stored = image_edit.save_edit(receipt, 1, {'quarter': 0, 'fine': 0})

        receipt.refresh_from_db()
        assert stored == {} and receipt.image_edit == {}

    def test_it_replaces_the_earlier_edit(self, make_receipt):
        receipt = make_receipt(image_edit=EDIT)

        image_edit.save_edit(receipt, 1, {'quarter': 2})

        receipt.refresh_from_db()
        assert receipt.image_edit['quarter'] == 2 and receipt.image_edit['crop'] == [0, 0, 1, 1]

    @pytest.mark.parametrize(
        ('data', 'content_type'),
        [
            (samples.jpeg_bytes(), 'image/jpeg'),
            (samples.png_bytes(), 'image/png'),
            (samples.webp_bytes(), 'image/webp'),
        ],
    )
    def test_every_image_type_can_be_edited(self, make_receipt, data, content_type):
        receipt = make_receipt(data=data, content_type=content_type)

        assert image_edit.save_edit(receipt, 1, EDIT) == EDIT

    def test_a_heic_can_be_edited_through_its_stored_preview(self, make_receipt):
        receipt = make_receipt(
            data=samples.heic_bytes(), content_type='image/heic', preview_key='previews/x.jpg'
        )

        assert image_edit.save_edit(receipt, 1, EDIT) == EDIT

    def test_a_heic_with_no_preview_yet_cannot(self, make_receipt):
        receipt = make_receipt(data=samples.heic_bytes(), content_type='image/heic')

        with pytest.raises(ValidationError, match='Only an image'):
            image_edit.save_edit(receipt, 1, EDIT)

    def test_a_pdf_and_an_email_body_cannot(self, make_receipt):
        pdf = make_receipt(data=samples.text_pdf_bytes(), content_type='application/pdf')
        body = make_receipt(
            data=b'<html><body>Total 4.20 paid</body></html>',
            content_type='text/html',
            original_filename='',
        )

        for receipt in (pdf, body):
            with pytest.raises(ValidationError) as caught:
                image_edit.save_edit(receipt, 1, EDIT)
            assert caught.value.messages == [image_edit.NOT_AN_IMAGE_MESSAGE]
            receipt.refresh_from_db()
            assert receipt.image_edit == {}

    def test_a_receipt_in_the_trash_is_refused(self, make_receipt):
        receipt = make_receipt()
        trash(receipt)

        with pytest.raises(ValidationError, match='Restore the receipt'):
            image_edit.save_edit(receipt, 1, EDIT)

    def test_a_token_of_another_file_is_refused_and_the_right_one_accepted(
        self, make_receipt, funded_user
    ):
        one = make_receipt(data=distinct_jpeg(1))
        other = make_receipt(data=distinct_jpeg(2))

        with pytest.raises(ValidationError, match='changed since you opened it'):
            image_edit.save_edit(one, 1, EDIT, image_edit.page_token(page_file(other, 1)))
        assert image_edit.save_edit(one, 1, EDIT, image_edit.page_token(page_file(one, 1))) == EDIT

    def test_the_token_follows_a_file_through_a_merge_and_a_split(self, funded_user, make_receipt):
        top = settled(make_receipt, vendor='Acme', data=distinct_jpeg(1), minutes_ago=5)
        bottom = settled(make_receipt, amount='9.00', data=distinct_jpeg(2), minutes_ago=1)
        before = image_edit.page_token(page_file(bottom, 1))

        merged_receipt = merging.merge_receipts(funded_user, [top.pk, bottom.pk])

        assert image_edit.page_token(page_file(merged_receipt, 2)) == before
        assert image_edit.page_token(page_file(merged_receipt, 1)) != before

    def test_a_bad_edit_changes_nothing(self, make_receipt):
        receipt = make_receipt(image_edit=EDIT)

        with pytest.raises(ValidationError):
            image_edit.save_edit(receipt, 1, {'fine': 80})

        receipt.refresh_from_db()
        assert receipt.image_edit == EDIT

    def test_a_receipt_that_is_gone_is_a_404(self, make_receipt):
        receipt = make_receipt()
        Receipt.objects.filter(pk=receipt.pk).delete()

        with pytest.raises(Http404):
            image_edit.save_edit(receipt, 1, EDIT)

    def test_the_row_is_locked_first_like_a_merge_does(self, make_receipt, monkeypatch):
        receipt = make_receipt()
        asked = []
        original = Receipt.objects.select_for_update

        def spy(*args, **kwargs):
            asked.append(kwargs)
            return original(*args, **kwargs)

        monkeypatch.setattr(Receipt.objects, 'select_for_update', spy)

        image_edit.save_edit(receipt, 1, EDIT)

        assert asked == [{'of': ('self',)}]


@pytest.fixture
def merged(funded_user, make_receipt):
    top = settled(make_receipt, vendor='Acme', data=distinct_jpeg(1), minutes_ago=5)
    bottom = settled(
        make_receipt, amount='9.00', data=distinct_jpeg(2), minutes_ago=1, original_filename='b.jpg'
    )
    return merging.merge_receipts(funded_user, [top.pk, bottom.pk])


class TestSaveEditOnAMergedReceipt:
    def test_a_page_after_the_first_keeps_its_edit_on_its_own_row(self, merged):
        image_edit.save_edit(merged, 2, EDIT)

        merged.refresh_from_db()
        assert merged.image_edit == {}
        assert ReceiptPage.objects.get(receipt=merged, number=2).image_edit == EDIT
        assert [image_edit.stored(page.image_edit) for page in list_pages(merged)] == [{}, EDIT]

    def test_page_one_and_page_two_are_independent(self, merged):
        image_edit.save_edit(merged, 1, {'quarter': 1})
        image_edit.save_edit(merged, 2, {'quarter': 3})

        merged.refresh_from_db()
        edits = [image_edit.stored(page.image_edit) for page in list_pages(merged)]
        assert [edit['quarter'] for edit in edits] == [1, 3]

    def test_a_page_the_receipt_does_not_have_is_refused(self, merged):
        with pytest.raises(ValidationError, match='no longer exists'):
            image_edit.save_edit(merged, 3, EDIT)

    def test_a_pdf_page_cannot_be_edited(self, funded_user, make_receipt):
        image = settled(make_receipt, vendor='Acme', data=distinct_jpeg(1), minutes_ago=5)
        pdf = settled(
            make_receipt,
            amount='9.00',
            data=samples.text_pdf_bytes(),
            content_type='application/pdf',
            minutes_ago=1,
        )
        merged_pdf = merging.merge_receipts(funded_user, [image.pk, pdf.pk])

        with pytest.raises(ValidationError, match='Only an image'):
            image_edit.save_edit(merged_pdf, 2, EDIT)


class TestMergeAndSplitCarryTheEdit:
    def test_a_folded_receipts_own_edit_becomes_its_pages(self, funded_user, make_receipt):
        top = settled(make_receipt, vendor='Acme', data=distinct_jpeg(1), minutes_ago=5)
        bottom = settled(
            make_receipt,
            amount='9.00',
            data=distinct_jpeg(2),
            minutes_ago=1,
            image_edit={'quarter': 2, 'fine': 0.0, 'crop': [0, 0, 1, 1]},
        )
        top.image_edit = {'quarter': 1, 'fine': 0.0, 'crop': [0, 0, 1, 1]}
        top.save(update_fields=['image_edit'])

        merged = merging.merge_receipts(funded_user, [top.pk, bottom.pk])

        assert merged.image_edit['quarter'] == 1  # the survivor keeps its own
        assert ReceiptPage.objects.get(receipt=merged, number=2).image_edit['quarter'] == 2

    def test_the_pages_a_folded_receipt_already_had_keep_theirs_and_their_places(
        self, funded_user, make_receipt
    ):
        a = settled(make_receipt, vendor='Acme', data=distinct_jpeg(1), minutes_ago=9)
        b = settled(make_receipt, amount='9.00', data=distinct_jpeg(2), minutes_ago=8)
        c = settled(make_receipt, data=distinct_jpeg(3), minutes_ago=2)
        pair = merging.merge_receipts(funded_user, [b.pk, c.pk])
        image_edit.save_edit(pair, 1, {'quarter': 1})
        image_edit.save_edit(pair, 2, {'quarter': 2})
        pair.refresh_from_db()

        merged = merging.merge_receipts(funded_user, [a.pk, pair.pk])

        quarters = [
            image_edit.stored(page.image_edit).get('quarter') for page in list_pages(merged)
        ]
        assert quarters == [None, 1, 2]

    def test_a_page_taken_out_brings_its_edit_to_its_new_receipt(self, funded_user, merged):
        image_edit.save_edit(merged, 2, EDIT)
        merged.refresh_from_db()

        result = merging.split_receipt(merged, [2])

        (created,) = result.created
        assert created.image_edit == EDIT
        assert merged.image_edit == {}

    def test_what_is_left_keeps_each_edit_with_its_page_through_the_renumbering(
        self, funded_user, make_receipt
    ):
        receipts = [
            settled(make_receipt, vendor='Acme', data=distinct_jpeg(n), minutes_ago=10 - n)
            for n in range(1, 5)
        ]
        merged_four = merging.merge_receipts(funded_user, [r.pk for r in receipts])
        for number, quarter in ((2, 1), (3, 2), (4, 3)):
            image_edit.save_edit(merged_four, number, {'quarter': quarter})
        merged_four.refresh_from_db()

        result = merging.split_receipt(merged_four, [2])

        quarters = {
            page.number: image_edit.stored(page.image_edit)['quarter']
            for page in ReceiptPage.objects.filter(receipt=result.receipt)
        }
        assert quarters == {2: 2, 3: 3}  # the old pages 3 and 4, now 2 and 3
        assert image_edit.stored(result.created[0].image_edit)['quarter'] == 1

    def test_a_page_with_no_edit_comes_out_with_none(self, funded_user, merged):
        (created,) = merging.split_receipt(merged, [2]).created

        assert created.image_edit == {}


class TestReorderingPagesKeepsEachEditWithItsFile:
    """Putting the pages in another order (issue #383 follow-up) moves files between the receipt's
    own columns (page 1) and the page rows: the edit and the page token move with the file."""

    @staticmethod
    def edits(receipt) -> list[dict]:
        receipt.refresh_from_db()
        return [image_edit.stored(page.image_edit) for page in list_pages(receipt)]

    def test_each_edit_follows_its_file_to_the_front_and_back(self, merged):
        from ..services import page_order

        image_edit.save_edit(merged, 1, {'quarter': 1})
        image_edit.save_edit(merged, 2, {'quarter': 3, 'fine': 5})
        files = [page.file_key for page in list_pages(merged)]
        tokens = [image_edit.page_token(page) for page in list_pages(merged)]

        page_order.reorder_pages(merged, [2, 1])

        merged.refresh_from_db()
        assert [page.file_key for page in list_pages(merged)] == files[::-1]
        assert self.edits(merged) == [
            {'quarter': 3, 'fine': 5.0, 'crop': [0.0, 0.0, 1.0, 1.0]},
            {'quarter': 1, 'fine': 0.0, 'crop': [0.0, 0.0, 1.0, 1.0]},
        ]
        assert [image_edit.page_token(page) for page in list_pages(merged)] == tokens[::-1]
        page_order.reorder_pages(merged, [2, 1])
        assert [e['quarter'] for e in self.edits(merged)] == [1, 3]

    def test_a_file_with_no_edit_leaves_none_behind_in_the_place_it_left(self, merged):
        from ..services import page_order

        image_edit.save_edit(merged, 2, {'quarter': 2})

        page_order.reorder_pages(merged, [2, 1])

        assert [bool(e) for e in self.edits(merged)] == [True, False]
        merged.refresh_from_db()
        assert image_edit.stored(merged.image_edit)['quarter'] == 2  # page 1's own columns

    def test_a_split_after_a_reorder_gives_each_file_its_edit(self, funded_user, merged):
        from ..services import page_order

        image_edit.save_edit(merged, 1, {'quarter': 1})
        page_order.reorder_pages(merged, [2, 1])  # the edited file is now page 2

        merging.split_receipt(merged, [2])
        split = Receipt.objects.filter(user=funded_user).exclude(pk=merged.pk).get()

        assert image_edit.stored(split.image_edit)['quarter'] == 1
        merged.refresh_from_db()
        assert merged.image_edit == {}

    def test_a_token_from_before_the_reorder_is_refused_not_stored_on_another_file(
        self, web, merged
    ):
        from ..services import page_order

        before = post_data(receipt=merged, page=1)  # the dialog opened on the file at page 1
        page_order.reorder_pages(merged, [2, 1])

        response = web.post(url(merged), before, **HTMX)

        assert response.status_code == 422
        assert image_edit.CHANGED_MESSAGE in response.content.decode()
        assert self.edits(merged) == [{}, {}]
        merged.refresh_from_db()
        # The file that was page 1 is page 2 now, and its token is accepted there.
        moved = post_data(receipt=merged, page=2)
        assert moved['page_token'] == before['page_token']
        assert web.post(url(merged), moved, **HTMX).status_code == 200
        assert [bool(e) for e in self.edits(merged)] == [False, True]

    def test_the_order_and_the_edit_lock_the_receipt_row_first(self, merged, monkeypatch):
        """Both take the receipt's own row before anything else, so they take turns."""
        from django.db.models.query import QuerySet

        from ..services import page_order

        order = []
        real = QuerySet.select_for_update

        def spy(self, *args, **kwargs):
            order.append(self.model.__name__)
            return real(self, *args, **kwargs)

        monkeypatch.setattr(QuerySet, 'select_for_update', spy)
        page_order.reorder_pages(merged, [2, 1])
        reordering, order[:] = list(order), []
        image_edit.save_edit(merged, 1, EDIT)

        assert reordering[0] == 'Receipt' and order[0] == 'Receipt'


class TestThePage:
    def edited(self, make_receipt, **fields):
        return make_receipt(
            status=ReceiptStatus.PROCESSED,
            vendor='Acme',
            amount='4.20',
            receipt_date=date(2026, 11, 28),
            **fields,
        )

    def test_an_image_page_offers_the_button_and_the_dialog(self, web, make_receipt):
        receipt = self.edited(make_receipt)

        content = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()

        assert 'data-image-edit-open' in content and 'Crop &amp; rotate' in content
        assert 'id="image-edit-dialog"' in content
        assert f'action="{url(receipt)}"' in content
        assert 'receipts/js/image_edit.js' in content and 'receipts/css/image_edit.css' in content
        assert 'data-edit-line' not in content  # no edit yet: no "shown cropped" line
        assert 'Edit crop &amp; rotation' not in content
        assert 'always the original file' in content

    def test_an_edited_page_says_so_and_carries_the_edit_to_the_script(self, web, make_receipt):
        receipt = self.edited(make_receipt, image_edit=EDIT)

        content = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()

        assert 'Edit crop &amp; rotation' in content
        assert 'data-edit-line' in content and 'Show original' in content
        assert 'Shown cropped and rotated. The original file is unchanged.' in content
        img = re.search(r'<img[^>]*data-edit-source[^>]*>', content)
        assert img is not None
        attribute = re.search(r'data-edit="([^"]*)"', img.group(0))
        assert attribute is not None
        assert json.loads(attribute.group(1).replace('&quot;', '"')) == EDIT
        # The original is still what the image's own address serves, and the download is the original.
        assert 'src="' in img.group(0) and 'data-edit-size="1600"' in img.group(0)
        assert reverse('receipts:download', args=[receipt.pk]) in content

    def test_the_dialog_holds_the_saved_edit(self, web, make_receipt):
        receipt = self.edited(make_receipt, image_edit=EDIT)

        content = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()

        dialog = re.search(r'<div id="image-edit-dialog"[^>]*>', content)
        assert dialog is not None
        assert 'data-page-label="The image"' in dialog.group(0)
        saved = re.search(r'data-edit="([^"]*)"', dialog.group(0))
        assert saved is not None and json.loads(saved.group(1).replace('&quot;', '"')) == EDIT

    def test_an_unedited_page_has_an_empty_edit_in_the_dialog(self, web, make_receipt):
        receipt = self.edited(make_receipt)

        content = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()

        assert 'data-edit="{}"' in content

    def test_a_pdf_and_an_email_body_have_no_controls(self, web, make_receipt):
        pdf = self.edited(
            make_receipt, data=samples.text_pdf_bytes(), content_type='application/pdf'
        )
        body = self.edited(
            make_receipt,
            data=b'<html><body>Total 4.20 paid</body></html>',
            content_type='text/html',
            original_filename='',
        )

        for receipt in (pdf, body):
            content = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()
            assert 'data-image-edit-open' not in content and 'image-edit-dialog' not in content

    def test_a_receipt_in_the_trash_shows_the_edit_but_has_no_button(self, web, make_receipt):
        receipt = self.edited(make_receipt, image_edit=EDIT)
        trash(receipt)

        content = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()

        assert 'data-edit-line' in content and 'data-image-edit-open' not in content

    def test_a_paused_account_has_no_preview_and_no_button(self, web, make_receipt, freeze):
        receipt = self.edited(make_receipt, image_edit=EDIT)

        content = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()

        assert 'data-image-edit-open' not in content

    def test_a_heic_is_edited_through_its_preview(self, web, make_receipt):
        receipt = self.edited(
            make_receipt,
            data=samples.heic_bytes(),
            content_type='image/heic',
            preview_key='previews/x.jpg',
            image_edit=EDIT,
        )

        content = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()

        assert 'data-image-edit-open' in content and 'data-edit-line' in content

    def test_a_heic_still_being_converted_gets_the_editor_when_its_preview_arrives(
        self, web, make_receipt
    ):
        """The progress panel polls and swaps the preview in; the button, the note and the dialog
        come with it (they are in elements of their own that are swapped too)."""
        receipt = make_receipt(
            data=samples.heic_bytes(),
            content_type='image/heic',
            status=ReceiptStatus.RECEIVED,
        )

        waiting = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()

        assert 'data-image-edit-open' not in waiting
        oob = re.search(r'hx-select-oob="([^"]*)"', waiting)
        assert oob is not None
        for wanted in ('#receipt-preview', '#receipt-image-tools', '#receipt-image-dialog'):
            assert wanted in oob.group(1)
        for wrapper in ('receipt-image-tools', 'receipt-image-note', 'receipt-image-dialog'):
            assert f'id="{wrapper}"' in waiting  # there to be replaced, empty for now

        Receipt.objects.filter(pk=receipt.pk).update(
            status=ReceiptStatus.PROCESSED, preview_key='previews/x.jpg'
        )
        ready = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()

        assert 'data-image-edit-open' in ready and 'id="image-edit-dialog"' in ready

    def test_each_page_of_a_merged_receipt_has_its_own_edit(self, web, merged):
        image_edit.save_edit(merged, 2, EDIT)
        base = reverse('receipts:detail', args=[merged.pk])

        first = web.get(base).content.decode()
        second = web.get(f'{base}?page=2').content.decode()

        assert 'data-edit-line' not in first and 'data-edit-line' in second
        assert 'data-page-label="Page 1"' in first and 'data-page-label="Page 2"' in second
        assert 'Crop &amp; rotate page 2' in second
        assert 'name="page" value="2"' in second
        # The page strip: page 2's picture carries its edit, page 1's does not.
        pictures = re.findall(r'<img[^>]*data-edit-size="160"[^>]*>', first)
        assert len(pictures) == 1 and '(cropped and rotated)' in first

    def test_the_rerun_question_says_edited_pages_are_read_as_edited(self, web, merged):
        image_edit.save_edit(merged, 2, EDIT)
        merged.refresh_from_db()

        content = web.get(reverse('receipts:detail', args=[merged.pk])).content.decode()

        assert 'Page 2 is read as you cropped and rotated it.' in content

    def test_without_an_edit_the_rerun_question_is_as_it_was(self, web, make_receipt):
        receipt = self.edited(make_receipt)

        content = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()

        assert 'read as you cropped' not in content and 'Re-run extraction' in content


class TestTheEndpoint:
    def test_it_saves_and_goes_back_with_a_message(self, web, make_receipt):
        receipt = make_receipt()

        response = web.post(url(receipt), post_data(receipt=receipt))

        assert response.status_code == 302
        assert response['Location'] == reverse('receipts:detail', args=[receipt.pk])
        receipt.refresh_from_db()
        assert receipt.image_edit == EDIT
        messages = [str(m) for m in response.wsgi_request._messages]
        assert messages == ['Crop and rotation saved.']

    def test_htmx_is_redirected_by_header(self, web, make_receipt):
        receipt = make_receipt()

        response = web.post(url(receipt), post_data(receipt=receipt), **HTMX)

        assert response.status_code == 200
        assert response['HX-Redirect'] == reverse('receipts:detail', args=[receipt.pk])

    def test_a_page_after_the_first_goes_back_to_that_page(self, web, merged):
        response = web.post(url(merged), post_data(receipt=merged, page=2), **HTMX)

        assert response['HX-Redirect'] == f'{reverse("receipts:detail", args=[merged.pk])}?page=2'
        assert ReceiptPage.objects.get(receipt=merged, number=2).image_edit == EDIT
        merged.refresh_from_db()
        assert merged.image_edit == {}

    def test_an_edit_that_changes_nothing_removes_it(self, web, make_receipt):
        receipt = make_receipt(image_edit=EDIT)

        response = web.post(url(receipt), post_data({}, receipt=receipt), **HTMX)

        assert response.status_code == 200
        receipt.refresh_from_db()
        assert receipt.image_edit == {}
        messages = [str(m) for m in response.wsgi_request._messages]
        assert messages == ['Crop and rotation removed.']

    def test_a_refused_edit_is_a_422_into_the_dialogs_slot(self, web, make_receipt):
        receipt = make_receipt()

        response = web.post(url(receipt), post_data(receipt=receipt, fine=80), **HTMX)

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#image-edit-msg'
        assert 'between -45 and 45 degrees' in response.content.decode()
        receipt.refresh_from_db()
        assert receipt.image_edit == {}

    def test_a_crop_outside_the_image_is_refused(self, web, make_receipt):
        receipt = make_receipt()

        response = web.post(url(receipt), post_data(receipt=receipt, crop_w=1.5), **HTMX)

        assert response.status_code == 422
        assert 'The crop area must lie inside the image.' in response.content.decode()

    def test_without_htmx_a_refusal_is_a_flash_and_a_redirect(self, web, make_receipt):
        receipt = make_receipt()

        response = web.post(url(receipt), post_data(receipt=receipt, fine=80))

        assert response.status_code == 302
        assert [str(m) for m in response.wsgi_request._messages][0].startswith('Straighten must be')

    def test_a_receipt_in_the_trash_is_refused(self, web, make_receipt):
        receipt = make_receipt()
        trash(receipt)

        response = web.post(url(receipt), post_data(receipt=receipt), **HTMX)

        assert response.status_code == 422
        assert 'Restore the receipt before changing it.' in response.content.decode()

    def test_a_file_that_is_not_an_image_is_refused(self, web, make_receipt):
        receipt = make_receipt(data=samples.text_pdf_bytes(), content_type='application/pdf')

        response = web.post(url(receipt), post_data(receipt=receipt), **HTMX)

        assert response.status_code == 422
        assert image_edit.NOT_AN_IMAGE_MESSAGE in response.content.decode()

    def test_another_users_receipt_is_a_404(self, web, other_user, fake_storage):
        from .factories import create_receipt

        theirs = create_receipt(other_user, fake_storage)

        response = web.post(url(theirs), post_data(receipt=theirs), **HTMX)

        assert response.status_code == 404
        theirs.refresh_from_db()
        assert theirs.image_edit == {}

    @pytest.mark.parametrize('page', ['2', '0', '-1', '0x', 'abc'])
    def test_a_page_the_receipt_does_not_have_is_a_404(self, web, make_receipt, page):
        receipt = make_receipt()

        response = web.post(url(receipt), post_data(page=page), **HTMX)

        assert response.status_code == 404

    def test_a_page_that_became_another_file_since_the_dialog_opened_is_refused(
        self, web, funded_user, make_receipt
    ):
        """Another tab split page 2 out: page 2 is now the file that was page 3."""
        a = settled(make_receipt, vendor='Acme', data=distinct_jpeg(1), minutes_ago=9)
        b = settled(make_receipt, amount='9.00', data=distinct_jpeg(2), minutes_ago=5)
        c = settled(make_receipt, data=distinct_jpeg(3), minutes_ago=2)
        three = merging.merge_receipts(funded_user, [a.pk, b.pk, c.pk])
        opened_on_page_two = post_data(receipt=three, page=2)
        merging.split_receipt(three, [2])
        three.refresh_from_db()

        response = web.post(url(three), opened_on_page_two, **HTMX)

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#image-edit-msg'
        assert image_edit.CHANGED_MESSAGE in response.content.decode()
        assert ReceiptPage.objects.get(receipt=three, number=2).image_edit == {}
        three.refresh_from_db()
        assert three.image_edit == {}

    def test_without_the_token_nothing_is_stored(self, web, make_receipt):
        receipt = make_receipt()

        response = web.post(url(receipt), post_data(), **HTMX)

        assert response.status_code == 422
        assert image_edit.CHANGED_MESSAGE in response.content.decode()
        receipt.refresh_from_db()
        assert receipt.image_edit == {}

    def test_the_dialog_posts_the_token_of_the_file_it_shows(self, web, make_receipt):
        receipt = make_receipt()

        content = web.get(reverse('receipts:detail', args=[receipt.pk])).content.decode()

        token = re.search(r'name="page_token" value="([0-9a-f]+)"', content)
        assert token is not None
        assert token.group(1) == image_edit.page_token(page_file(receipt, 1))

    def test_an_unknown_receipt_is_a_404(self, web):
        import uuid

        assert web.post(reverse('receipts:image-edit', args=[uuid.uuid4()]), {}).status_code == 404

    def test_it_needs_a_login_and_a_post(self, client, web, make_receipt):
        receipt = make_receipt()

        assert web.get(url(receipt)).status_code == 405
        client.logout()
        response = client.post(url(receipt), post_data(receipt=receipt))
        assert response.status_code == 302 and '/login' in response['Location']

    def test_it_needs_the_csrf_token(self, funded_user, make_receipt):
        from django.test import Client

        receipt = make_receipt()
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(funded_user)

        assert strict.post(url(receipt), post_data(receipt=receipt)).status_code == 403

    def test_the_other_fields_of_the_receipt_do_not_change(self, web, make_receipt, fake_storage):
        receipt = make_receipt(vendor='Acme', notes='keep me')
        data = fake_storage.objects[receipt.file_key]

        web.post(url(receipt), post_data(receipt=receipt), **HTMX)

        receipt.refresh_from_db()
        assert (receipt.vendor, receipt.notes) == ('Acme', 'keep me')
        assert fake_storage.objects[receipt.file_key] == data


class TestTheAIReadsTheEdit:
    """The prepared images the fake AI is sent: dimensions tell what was cut and turned."""

    @staticmethod
    def sent_sizes(fake_ai) -> list[tuple[int, int]]:
        request = fake_ai.calls[-1]
        return [Image.open(io.BytesIO(image.data)).size for image in request.images]

    def test_an_edited_image_is_sent_turned_and_cut(self, make_receipt, fake_ai):
        receipt = make_receipt(
            data=samples.jpeg_bytes((400, 200)),
            image_edit={'quarter': 1, 'fine': 0.0, 'crop': [0, 0, 1, 0.5]},
        )

        processing.process(str(receipt.pk))

        # Turned: 200 x 400; then the top half of that: 200 x 200.
        assert self.sent_sizes(fake_ai) == [(200, 200)]

    def test_without_an_edit_it_is_sent_as_it_is(self, make_receipt, fake_ai):
        receipt = make_receipt(data=samples.jpeg_bytes((400, 200)))

        processing.process(str(receipt.pk))

        assert self.sent_sizes(fake_ai) == [(400, 200)]

    def test_every_pages_edit_is_applied_to_that_page(self, funded_user, make_receipt, fake_ai):
        first = settled(
            make_receipt, vendor='Acme', data=samples.jpeg_bytes((400, 200)), minutes_ago=9
        )
        second = settled(
            make_receipt, amount='9.00', data=samples.jpeg_bytes((300, 100)), minutes_ago=5
        )
        third = settled(make_receipt, data=samples.jpeg_bytes((120, 60)), minutes_ago=2)
        merged_three = merging.merge_receipts(funded_user, [first.pk, second.pk, third.pk])
        image_edit.save_edit(merged_three, 1, {'quarter': 1})
        image_edit.save_edit(merged_three, 2, {'crop': [0, 0, 0.5, 1]})
        merged_three.refresh_from_db()
        Receipt.objects.filter(pk=merged_three.pk).update(
            status=ReceiptStatus.RECEIVED, uploaded=True
        )

        processing.process(str(merged_three.pk))

        # Page 1 turned (200 x 400), page 2 cut to its left half (150 x 100), page 3 as it is.
        assert self.sent_sizes(fake_ai) == [(200, 400), (150, 100), (120, 60)]

    def test_a_heic_is_read_as_edited_and_its_stored_preview_is_left_alone(
        self, make_receipt, fake_ai, fake_storage
    ):
        """An edit exists only once the HEIC has its preview, which is never replaced."""
        receipt = make_receipt(
            data=samples.heic_bytes((200, 100)),
            content_type='image/heic',
            preview_key='previews/x.jpg',
            image_edit={'quarter': 1, 'fine': 0.0, 'crop': [0, 0, 1, 1]},
        )
        fake_storage.objects['previews/x.jpg'] = b'the stored preview'

        processing.process(str(receipt.pk))

        receipt.refresh_from_db()
        assert self.sent_sizes(fake_ai) == [(100, 200)]
        assert receipt.preview_key == 'previews/x.jpg'
        assert fake_storage.objects['previews/x.jpg'] == b'the stored preview'

    def test_a_heic_with_an_edit_but_no_preview_is_read_plain_and_gets_its_preview(
        self, make_receipt, fake_ai, fake_storage
    ):
        """Not reachable through `save_edit` (a HEIC needs its preview first); read plain so that
        the preview the page needs is made."""
        receipt = make_receipt(
            data=samples.heic_bytes((200, 100)),
            content_type='image/heic',
            image_edit={'quarter': 1, 'fine': 0.0, 'crop': [0, 0, 1, 1]},
        )

        processing.process(str(receipt.pk))

        receipt.refresh_from_db()
        assert self.sent_sizes(fake_ai) == [(200, 100)]
        preview = Image.open(io.BytesIO(fake_storage.objects[receipt.preview_key]))
        assert preview.size == (200, 100)

    def test_an_edited_image_is_prepared_with_the_edit_and_a_plain_one_with_none(
        self, make_receipt, fake_ai, monkeypatch
    ):
        from ..services import documents

        seen = []
        real = documents.prepare_input

        def spy(*args, **kwargs):
            seen.append(kwargs.get('image_edit'))
            return real(*args, **kwargs)

        monkeypatch.setattr(documents, 'prepare_input', spy)
        plain = make_receipt(data=samples.jpeg_bytes((400, 200)))
        edited = make_receipt(data=samples.jpeg_bytes((401, 200)), image_edit=EDIT)

        processing.process(str(plain.pk))
        processing.process(str(edited.pk))

        assert seen == [None, EDIT]

    def test_the_stored_file_is_not_touched_by_reading_it_as_edited(
        self, make_receipt, fake_storage
    ):
        data = samples.jpeg_bytes((400, 200))
        receipt = make_receipt(data=data, image_edit=EDIT)

        processing.process(str(receipt.pk))

        assert fake_storage.objects[receipt.file_key] == data

    def test_a_damaged_stored_edit_is_read_as_no_edit(self, make_receipt, fake_ai):
        receipt = make_receipt(
            data=samples.jpeg_bytes((400, 200)), image_edit={'quarter': 1, 'fine': 500}
        )

        processing.process(str(receipt.pk))

        assert self.sent_sizes(fake_ai) == [(400, 200)]

    def test_an_edit_on_a_pdf_page_is_ignored(self, make_receipt, fake_ai):
        receipt = make_receipt(
            data=samples.text_pdf_bytes(), content_type='application/pdf', image_edit=EDIT
        )

        processing.process(str(receipt.pk))

        assert fake_ai.calls[-1].text


class TestDownloadsAreTheOriginal:
    def test_the_download_and_the_open_link_are_the_stored_file(
        self, web, make_receipt, fake_storage
    ):
        receipt = make_receipt(image_edit=EDIT)

        response = web.get(reverse('receipts:download', args=[receipt.pk]))

        assert response.status_code == 302
        served = fake_storage.get_urls[-1]
        assert served['key'] == receipt.file_key and served['disposition'] == 'attachment'

    def test_the_zip_export_has_the_original_bytes(self, funded_user, make_receipt, fake_storage):
        import zipfile

        from ..services import exports as svc
        from .test_exports import build_all

        data = samples.jpeg_bytes((321, 123))
        edited = make_receipt(
            data=data,
            status=ReceiptStatus.PROCESSED,
            vendor='Acme',
            receipt_date=date(2026, 11, 28),
            original_filename='one.jpg',
            image_edit=EDIT,
        )
        export = svc.create_export(funded_user, None, 'year_vendor')

        build_all(export)

        export.refresh_from_db()
        part = export.parts.get(number=1)
        archive = zipfile.ZipFile(io.BytesIO(fake_storage.objects[part.key]))
        assert archive.read('2026/Acme/one.jpg') == data == fake_storage.objects[edited.file_key]
