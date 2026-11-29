import pytest

from ..services.marketplaces import detect

pytestmark = [pytest.mark.unit]


class TestDetect:
    @pytest.mark.parametrize(
        'address',
        [
            'transaction@account.etsy.com',
            'Etsy Transactions <transaction@account.etsy.com>',
            'orders@ETSY.com',
            'bounce+abc@mail.etsy.com',
        ],
    )
    def test_an_etsy_sender_is_etsy(self, address):
        assert detect([address]) == 'Etsy'

    @pytest.mark.parametrize(
        'address',
        [
            'no-reply@wolfandbadger.com',
            'me@notetsy.com',
            'etsy@example.com',
            'x@etsy.com.evil.io',
            '',
        ],
    )
    def test_other_senders_are_not(self, address):
        assert detect([address]) is None

    def test_a_forwarded_from_line_counts(self):
        text = (
            'Clarissa\n\n---------- Forwarded message ---------\n'
            'From: Etsy Transactions <transaction@account.etsy.com>\n'
            'Date: Sun, Nov 29, 2026\nSubject: Your Etsy purchase from LainesLondon\n'
            'To: Clarissa <clarissa@example.com>\n\nSold by LainesLondon'
        )

        assert detect(['clarissa@example.com'], text) == 'Etsy'

    @pytest.mark.parametrize(
        'line',
        ['> **From:** Etsy <transaction@account.etsy.com>', 'de: Etsy <transaction@etsy.com>'],
    )
    def test_from_lines_with_markup_or_in_portuguese(self, line):
        assert detect([], f'hello\n{line}\n') == 'Etsy'

    def test_an_etsy_address_outside_a_from_line_does_not_count(self):
        text = 'From: Wolf & Badger <no-reply@wolfandbadger.com>\nQuestions? help@etsy.com'

        assert detect(['me@example.com'], text) is None

    def test_the_display_name_alone_does_not_count(self):
        assert detect(['Etsy <orders@shop.example>'], 'From: Etsy <orders@shop.example>') is None
