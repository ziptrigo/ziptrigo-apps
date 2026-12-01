"""The merge and split dialogs, the dashboard's selection and notice, and the pages of a merged
receipt (`views/merge.py`, issue #383)."""

import re
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from apps.billing.services import get_balance

from ..models import MergeKind, Receipt, ReceiptPage, ReceiptStatus
from ..services import merging
from .merge_support import distinct_jpeg, settled

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}


@pytest.fixture
def top(make_receipt):
    return settled(
        make_receipt,
        vendor="Trader Joe's",
        receipt_date=date(2026, 11, 28),
        minutes_ago=5,
        data=distinct_jpeg(1),
        original_filename='top.jpg',
    )


@pytest.fixture
def bottom(make_receipt):
    return settled(
        make_receipt,
        amount='84.17',
        status=ReceiptStatus.NEEDS_REVIEW,
        minutes_ago=1,
        data=distinct_jpeg(2),
        original_filename='bottom.jpg',
    )


@pytest.fixture
def merged(funded_user, top, bottom):
    return merging.merge_receipts(funded_user, [top.pk, bottom.pk])


def merge_url(*ids, **extra):
    query = '&'.join([*(f'ids={pk}' for pk in ids), *(f'{k}={v}' for k, v in extra.items())])
    return f'{reverse("receipts:merge-new")}?{query}'


def submit_button_attributes(content: str) -> str:
    """The attributes of the dialog's submit button, without its (long) class list."""
    tag = re.search(r'<button type="submit"[^>]*>', content)
    assert tag is not None
    return re.sub(r'class="[^"]*"', '', tag.group(0))


def messages_of(response) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request)]


class TestDashboard:
    def test_every_row_has_a_checkbox_and_the_selection_bar_is_there(self, web, top, all_dates):
        content = web.get(reverse('receipts:dashboard')).content.decode()

        assert f'value="{top.pk}" data-merge-select' in content
        assert 'x-data="receiptSelection"' in content and 'Merge into one receipt' in content
        assert 'id="merge-modal"' in content and 'receipts/js/merge.js' in content

    def test_a_receipt_still_being_read_has_a_disabled_checkbox(self, web, make_receipt, all_dates):
        make_receipt(status=ReceiptStatus.PROCESSING)

        content = web.get(reverse('receipts:dashboard')).content.decode()

        assert re.search(r'data-merge-select\s+disabled', content)

    def test_a_merged_receipt_says_how_many_pages_it_has(self, web, merged, all_dates):
        content = web.get(reverse('receipts:dashboard')).content.decode()

        assert '2 pages' in content and 'merged' in content

    def test_the_notice_of_an_automatic_merge_until_it_is_seen(self, web, merged, all_dates):
        Receipt.objects.filter(pk=merged.pk).update(
            merge_kind=MergeKind.AUTO, merge_seen_at=None, merged_at=timezone.now()
        )

        content = web.get(reverse('receipts:dashboard')).content.decode()
        assert 'Trader Joe&#x27;s' in content and 'looked like one receipt' in content
        assert f'{reverse("receipts:detail", args=[merged.pk])}?split=1' in content

        web.post(reverse('receipts:merge-seen', args=[merged.pk]), **HTMX)
        content = web.get(reverse('receipts:dashboard')).content.decode()
        assert 'looked like one receipt' not in content

    def test_opening_the_merged_receipt_dismisses_the_notice(self, web, merged, all_dates):
        Receipt.objects.filter(pk=merged.pk).update(
            merge_kind=MergeKind.AUTO, merge_seen_at=None, merged_at=timezone.now()
        )

        web.get(reverse('receipts:detail', args=[merged.pk]))

        assert (
            'looked like one receipt' not in web.get(reverse('receipts:dashboard')).content.decode()
        )

    def test_a_manual_merge_makes_no_notice(self, web, merged, all_dates):
        assert (
            'looked like one receipt' not in web.get(reverse('receipts:dashboard')).content.decode()
        )


class TestDialog:
    def test_it_lists_the_pages_oldest_first_and_what_the_merge_will_read(self, web, top, bottom):
        response = web.get(merge_url(bottom.pk, top.pk), **HTMX)

        content = response.content.decode()
        assert response.status_code == 200
        assert content.index('top.jpg') < content.index('bottom.jpg')  # the order they came in
        assert 'Merge 2 receipts into one' in content and 'The merged receipt will read' in content
        assert 'from page 2' in content  # the amount comes from the bottom half
        assert 'Read the merged receipt again with AI' in content and '(1 credit)' in content
        assert re.search(rf'name="keep" value="{top.pk}"\s+checked', content)

    def test_opened_directly_it_goes_to_the_dashboard(self, web, top, bottom):
        response = web.get(merge_url(top.pk, bottom.pk))

        assert response.status_code == 302 and response.url == reverse('receipts:dashboard')

    def test_a_foreign_or_malformed_id_is_a_404(self, web, top, other_user, fake_storage):
        from .factories import create_receipt

        theirs = create_receipt(other_user, fake_storage)

        assert web.get(merge_url(top.pk, theirs.pk), **HTMX).status_code == 404
        assert web.get(merge_url(top.pk, 'nope'), **HTMX).status_code == 404

    def test_a_receipt_in_the_trash_shows_the_reason_and_cannot_be_submitted(
        self, web, top, bottom
    ):
        Receipt.objects.filter(pk=bottom.pk).update(deleted_at=timezone.now())

        content = web.get(merge_url(top.pk, bottom.pk), **HTMX).content.decode()

        assert 'is in the Trash' in content
        # Refused, not "busy": `disabled` is what htmx sets while a request is in flight, and
        # the spinner shows only then.
        attributes = submit_button_attributes(content)
        assert 'aria-disabled="true"' in attributes and 'disabled' not in attributes.split()

    def test_an_allowed_merge_has_an_enabled_button(self, web, top, bottom):
        content = web.get(merge_url(top.pk, bottom.pk), **HTMX).content.decode()

        attributes = submit_button_attributes(content)
        assert 'aria-disabled' not in attributes and 'disabled' not in attributes.split()

    def test_more_receipts_than_can_be_merged_show_the_refusal_in_the_dialog(
        self, web, funded_user, make_receipt
    ):
        many = [
            settled(make_receipt, vendor='A', data=distinct_jpeg(number)) for number in range(21)
        ]

        response = web.get(merge_url(*(r.pk for r in many)), **HTMX)

        assert response.status_code == 200
        content = response.content.decode()
        assert 'at most 20 receipts at a time' in content
        assert 'aria-disabled="true"' in submit_button_attributes(content)

    def test_the_preview_follows_the_order_and_keep(self, web, make_receipt):
        a = settled(make_receipt, vendor='Costco', amount='10.00', data=distinct_jpeg(1))
        b = settled(make_receipt, vendor='Shell', amount='20.00', data=distinct_jpeg(2))

        content = web.get(
            f'{reverse("receipts:merge-preview")}?ids={a.pk}&ids={b.pk}&keep={b.pk}', **HTMX
        ).content.decode()

        assert 'Shell' in content and 'Costco' not in content and '20.00' in content

    def test_the_preview_says_when_the_notes_cannot_be_combined(self, web, make_receipt):
        a = settled(make_receipt, vendor='A', notes='x' * 3000)
        b = settled(make_receipt, vendor='A', notes='y' * 3000, data=distinct_jpeg(2))

        content = web.get(
            f'{reverse("receipts:merge-preview")}?ids={a.pk}&ids={b.pk}', **HTMX
        ).content.decode()

        assert 'too long to combine' in content


class TestConfirm:
    def post(self, web, *ids, **fields):
        return web.post(
            reverse('receipts:merge-new'), {'ids': [str(i) for i in ids], **fields}, **HTMX
        )

    def test_it_merges_and_goes_to_the_merged_receipt(self, web, funded_user, top, bottom):
        response = self.post(web, top.pk, bottom.pk, keep=top.pk)

        assert response.status_code == 200
        assert response['HX-Redirect'] == reverse('receipts:detail', args=[top.pk])
        assert Receipt.objects.get(pk=top.pk).page_count == 2
        assert not Receipt.objects.filter(pk=bottom.pk).exists()
        assert get_balance(funded_user) == 100

    def test_without_htmx_it_redirects_with_a_message(self, web, top, bottom):
        response = web.post(reverse('receipts:merge-new'), {'ids': [str(top.pk), str(bottom.pk)]})

        assert response.status_code == 302
        assert 'Merged 2 receipts into one with 2 pages' in messages_of(response)[0]

    def test_reading_it_again_is_charged_at_the_confirmed_price(
        self, web, funded_user, top, bottom, fake_ai, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = self.post(web, top.pk, bottom.pk, reread='1', confirm_cost='1')

        assert response.status_code == 200
        top.refresh_from_db()
        assert top.status == ReceiptStatus.PROCESSED  # the queued re-run ran
        assert fake_ai.calls[-1].pages == 2
        assert get_balance(funded_user) == 99  # the claim charged the re-run

    def test_a_changed_price_asks_again_and_changes_nothing(self, web, funded_user, top, bottom):
        response = self.post(web, top.pk, bottom.pk, reread='1', confirm_cost='9')

        assert response.status_code == 422
        assert response['HX-Retarget'] == '#merge-form'
        assert 'now costs 1 credit' in response.content.decode()
        assert Receipt.objects.filter(pk=bottom.pk).exists() and get_balance(funded_user) == 100

    def test_more_than_twenty_receipts_are_refused_in_the_dialogs_slot(self, web, make_receipt):
        many = [
            settled(make_receipt, vendor='A', data=distinct_jpeg(number)) for number in range(21)
        ]

        response = self.post(web, *(r.pk for r in many))

        assert response.status_code == 422 and response['HX-Retarget'] == '#merge-msg'
        assert 'at most 20 receipts at a time' in response.content.decode()
        assert Receipt.objects.count() == 21

    def test_a_reread_without_a_confirmed_price_is_refused(self, web, top, bottom):
        response = self.post(web, top.pk, bottom.pk, reread='1')

        assert response.status_code == 422 and 'Confirm the cost' in response.content.decode()
        assert Receipt.objects.filter(pk=bottom.pk).exists()

    def test_a_refusal_goes_to_the_dialogs_slot(self, web, top, bottom):
        Receipt.objects.filter(pk=bottom.pk).update(status=ReceiptStatus.PROCESSING)

        response = self.post(web, top.pk, bottom.pk)

        assert response.status_code == 422 and response['HX-Retarget'] == '#merge-msg'
        assert 'still being read' in response.content.decode()

    def test_a_frozen_account_cannot_read_again(self, web, top, bottom, freeze):
        response = self.post(web, top.pk, bottom.pk, reread='1', confirm_cost='1')

        assert response.status_code == 422 and 'Top up' in response.content.decode()
        assert Receipt.objects.filter(pk=bottom.pk).exists()

    def test_too_few_credits(self, web, funded_user, top, bottom):
        from apps.billing.services import spend_credits

        spend_credits(funded_user, 100, description='all', source='test')

        response = self.post(web, top.pk, bottom.pk, reread='1', confirm_cost='1')

        assert response.status_code == 422 and 'enough credits' in response.content.decode()

    def test_the_rate_limit_is_charged_after_the_checks(self, web, settings, top, bottom):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'RECEIPTS_MERGE_USER': (1, 3600)}
        Receipt.objects.filter(pk=bottom.pk).update(deleted_at=timezone.now())
        assert self.post(web, top.pk, bottom.pk).status_code == 422  # a refusal spends none of it
        Receipt.objects.filter(pk=bottom.pk).update(deleted_at=None)

        assert self.post(web, top.pk, bottom.pk).status_code == 200

    def test_over_the_limit(self, web, settings, make_receipt, top, bottom):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'RECEIPTS_MERGE_USER': (1, 3600)}
        third = settled(make_receipt, vendor="Trader Joe's", data=distinct_jpeg(3))
        fourth = settled(make_receipt, vendor="Trader Joe's", data=distinct_jpeg(4))
        assert self.post(web, top.pk, bottom.pk).status_code == 200

        response = self.post(web, third.pk, fourth.pk)

        assert response.status_code == 429
        assert Receipt.objects.filter(pk__in=[third.pk, fourth.pk]).count() == 2

    def test_another_users_receipt_is_a_404(self, web, top, other_user, fake_storage):
        from .factories import create_receipt

        theirs = create_receipt(other_user, fake_storage, status=ReceiptStatus.PROCESSED)

        assert self.post(web, top.pk, theirs.pk).status_code == 404


class TestViewRateLimit:
    """The preview and the picker are read-only: they spend only the loose view budget."""

    @pytest.fixture
    def limited(self, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'RECEIPTS_MERGE_VIEW_USER': (2, 60)}

    def test_the_preview(self, web, limited, top, bottom):
        url = f'{reverse("receipts:merge-preview")}?ids={top.pk}&ids={bottom.pk}'

        assert web.get(url, **HTMX).status_code == 200
        assert web.get(url, **HTMX).status_code == 200
        assert web.get(url, **HTMX).status_code == 429

    def test_the_picker(self, web, limited, top):
        url = reverse('receipts:merge-pick', args=[top.pk])

        assert web.get(url, **HTMX).status_code == 200
        assert web.get(url, **HTMX).status_code == 200
        assert web.get(url, **HTMX).status_code == 429

    def test_a_refused_request_spends_none_of_it(self, web, limited, top):
        url = f'{reverse("receipts:merge-preview")}?ids=nope'

        for _ in range(4):
            assert web.get(url, **HTMX).status_code == 404

        assert web.get(reverse('receipts:merge-pick', args=[top.pk]), **HTMX).status_code == 200


class TestPicker:
    def test_it_lists_the_likely_ones_first(self, web, top, bottom, make_receipt):
        far = settled(
            make_receipt,
            vendor='Shell',
            amount='1.00',
            minutes_ago=60 * 24 * 20,
            data=distinct_jpeg(3),
        )

        content = web.get(reverse('receipts:merge-pick', args=[top.pk]), **HTMX).content.decode()

        assert 'Likely' in content
        assert content.index(f'value="{bottom.pk}"') < content.index(f'value="{far.pk}"')
        assert 'Receipts added within 2 days' in content

    def test_the_search_answers_the_list_alone(self, web, top, make_receipt):
        shell = settled(make_receipt, vendor='Shell', data=distinct_jpeg(2))
        settled(make_receipt, vendor='Costco', data=distinct_jpeg(3))

        response = web.get(
            reverse('receipts:merge-pick', args=[top.pk]),
            {'q': 'shell'},
            **HTMX,
            HTTP_HX_TARGET='merge-pick-list',
        )

        content = response.content.decode()
        assert f'value="{shell.pk}"' in content and 'Costco' not in content
        assert '<form' not in content

    def test_a_receipt_in_the_trash_has_no_picker(self, web, top):
        Receipt.objects.filter(pk=top.pk).update(deleted_at=timezone.now())

        assert web.get(reverse('receipts:merge-pick', args=[top.pk]), **HTMX).status_code == 404

    def test_another_users_receipt_is_a_404(self, web, other_user, fake_storage):
        from .factories import create_receipt

        theirs = create_receipt(other_user, fake_storage)

        assert web.get(reverse('receipts:merge-pick', args=[theirs.pk]), **HTMX).status_code == 404


class TestSplit:
    def test_the_dialog_lists_the_pages_and_page_one_stays(self, web, merged):
        content = web.get(reverse('receipts:split', args=[merged.pk]), **HTMX).content.decode()

        assert (
            'Page 1 stays in this receipt' in content
            and 'Page 2 becomes its own receipt' in content
        )
        assert re.search(r'name="pages" value="1" disabled', content)

    def test_a_receipt_of_one_page_has_nothing_to_split(self, web, top):
        assert web.get(reverse('receipts:split', args=[top.pk]), **HTMX).status_code == 404

    def test_splitting(self, web, merged, bottom):
        response = web.post(reverse('receipts:split', args=[merged.pk]), {'pages': ['2']}, **HTMX)

        assert response['HX-Redirect'] == reverse('receipts:detail', args=[merged.pk])
        assert Receipt.objects.get(pk=merged.pk).page_count == 1
        assert Receipt.objects.filter(pk=bottom.pk, merge_blocked=True).exists()

    def test_the_flash_message_counts_the_pages(self, web, make_receipt, funded_user):
        receipts = [settled(make_receipt, vendor='X', data=distinct_jpeg(n)) for n in (1, 2, 3)]
        merged = merging.merge_receipts(funded_user, [r.pk for r in receipts])
        url = reverse('receipts:split', args=[merged.pk])

        two = web.post(url, {'pages': ['2', '3']})

        assert messages_of(two) == ['Split 2 pages into receipts of their own.']
        merged = merging.merge_receipts(funded_user, [receipts[0].pk, receipts[1].pk])
        one = web.post(reverse('receipts:split', args=[merged.pk]), {'pages': ['2']})
        assert messages_of(one)[-1] == 'Split 1 page into a receipt of its own.'

    def test_nothing_ticked_and_page_one_are_refusals(self, web, merged):
        url = reverse('receipts:split', args=[merged.pk])

        empty = web.post(url, {}, **HTMX)
        first = web.post(url, {'pages': ['1']}, **HTMX)

        assert empty.status_code == 422 and 'at least one page' in empty.content.decode()
        assert first.status_code == 422 and 'Page 1 stays' in first.content.decode()
        assert Receipt.objects.get(pk=merged.pk).page_count == 2

    def test_another_users_receipt_is_a_404(self, web, other_user, fake_storage):
        from .factories import create_receipt

        theirs = create_receipt(other_user, fake_storage)

        assert (
            web.post(reverse('receipts:split', args=[theirs.pk]), {'pages': ['2']}).status_code
            == 404
        )


class TestMergedReceiptPage:
    def test_the_page_strip_the_banner_and_the_buttons(self, web, merged):
        content = web.get(reverse('receipts:detail', args=[merged.pk])).content.decode()

        assert 'Page 1 of 2' in content and 'data-pages' in content
        assert 'id="merge-banner"' in content and 'id="split-button"' in content
        assert 'Merge with another receipt' in content
        assert 'Download page 1' in content
        assert f'{reverse("receipts:detail", args=[merged.pk])}?page=2' in content

    def test_a_single_page_receipt_has_none_of_it(self, web, top):
        content = web.get(reverse('receipts:detail', args=[top.pk])).content.decode()

        assert 'data-pages' not in content and 'id="merge-banner"' not in content
        assert 'Merge with another receipt' in content and 'Download original' in content

    def test_the_second_page_is_previewed_and_downloaded(self, web, merged, fake_storage):
        page = ReceiptPage.objects.get(receipt=merged)

        content = web.get(
            reverse('receipts:detail', args=[merged.pk]), {'page': 2}
        ).content.decode()
        assert 'Page 2 of 2' in content and 'Download page 2' in content
        assert page.file_key in str(fake_storage.get_urls)

        response = web.get(reverse('receipts:download', args=[merged.pk]), {'page': 2})
        assert response.status_code == 302 and page.file_key in response.url
        assert fake_storage.get_urls[-1]['filename'] == 'bottom.jpg'

    def test_a_page_the_receipt_has_not_is_a_404(self, web, merged, make_receipt):
        single = settled(make_receipt, vendor='Shell', data=distinct_jpeg(9))

        assert web.get(reverse('receipts:detail', args=[merged.pk]), {'page': 9}).status_code == 404
        assert (
            web.get(reverse('receipts:download', args=[single.pk]), {'page': 2}).status_code == 404
        )
        assert (
            web.get(reverse('receipts:detail', args=[single.pk]), {'page': 'x'}).status_code == 200
        )

    def test_the_rename_box_is_only_for_the_first_page(self, web, merged):
        url = reverse('receipts:detail', args=[merged.pk])

        assert 'receipt-file-name-input' in web.get(url).content.decode()
        assert 'receipt-file-name-input' not in web.get(url, {'page': 2}).content.decode()

    def test_the_split_dialog_opens_by_itself_from_the_notice_link(self, web, merged):
        content = web.get(
            reverse('receipts:detail', args=[merged.pk]), {'split': 1}
        ).content.decode()

        assert (
            f'hx-get="{reverse("receipts:split", args=[merged.pk])}" hx-trigger="load"' in content
        )

    def test_an_email_body_page_is_shown_by_its_own_view(self, web, funded_user, fake_storage, top):
        body = b'<html><body>Total 9.00</body></html>'
        key = f'receipts/users/{funded_user.pk}/files/body-page'
        fake_storage.seed(key, body)
        page = ReceiptPage.objects.create(
            receipt=top, number=2, file_key=key, content_type='text/html', size_bytes=len(body)
        )
        Receipt.objects.filter(pk=top.pk).update(page_count=2)

        shown = web.get(reverse('receipts:body', args=[top.pk]), {'page': page.number})

        assert shown.status_code == 200 and b'Total 9.00' in shown.content
        assert (
            web.get(reverse('receipts:body', args=[top.pk])).status_code == 404
        )  # page 1 is a JPEG

    def test_a_merged_receipt_in_the_trash_cannot_be_merged_or_split(self, web, merged):
        Receipt.objects.filter(pk=merged.pk).update(deleted_at=timezone.now())

        content = web.get(reverse('receipts:detail', args=[merged.pk])).content.decode()

        assert 'id="split-button"' not in content and 'Merge with another receipt' not in content
        assert 'Page 1 of 2' in content

    def test_a_merged_receipt_is_not_offered_to_move_to_another_product(self, web, merged):
        from ..services.move import refusal

        assert refusal(merged) == 'This receipt has several pages. Split them apart to move one.'


def test_an_amount_the_merge_filled_in_shows_on_the_form(web, merged):
    content = web.get(reverse('receipts:detail', args=[merged.pk])).content.decode()

    assert '84.17' in content
    assert Decimal('84.17') == Receipt.objects.get(pk=merged.pk).amount


class TestFoldedReceipts:
    def test_a_link_to_a_receipt_that_was_folded_in_goes_to_the_one_that_took_it(
        self, web, merged, bottom
    ):
        response = web.get(reverse('receipts:detail', args=[bottom.pk]))

        assert response.status_code == 302
        assert response.url == reverse('receipts:detail', args=[merged.pk])

    def test_a_receipt_that_never_existed_is_still_a_404(self, web, merged):
        from uuid import uuid4

        assert web.get(reverse('receipts:detail', args=[uuid4()])).status_code == 404

    def test_another_users_folded_receipt_is_a_404(self, client, other_user, merged, bottom):
        client.force_login(other_user)

        assert client.get(reverse('receipts:detail', args=[bottom.pk])).status_code == 404

    def test_a_split_receipt_is_found_at_its_own_id_again(self, web, merged, bottom):
        merging.split_receipt(merged, [2])

        assert web.get(reverse('receipts:detail', args=[bottom.pk])).status_code == 200

    def test_an_upload_that_was_merged_before_it_finished_answers_the_receipt_it_joined(
        self, funded_user, make_receipt, top
    ):
        from ..services.uploads import complete_upload

        folded = settled(make_receipt, amount='84.17', data=distinct_jpeg(2), minutes_ago=1)
        Receipt.objects.filter(pk=folded.pk).update(uploaded=False)
        folded.refresh_from_db()
        merging_ids = [top.pk, folded.pk]
        Receipt.objects.filter(pk=folded.pk).update(uploaded=True)
        merging.merge_receipts(funded_user, merging_ids)
        folded.uploaded = False  # the stale instance the view holds

        answered = complete_upload(folded)

        assert answered.pk == top.pk
