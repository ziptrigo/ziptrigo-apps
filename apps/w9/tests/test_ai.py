"""`services.ai`: reading a W-9 with the model. The point of most of these: **a whole taxpayer ID
never reaches a column**, whatever the model says (it is asked for the last 4 digits only), and a
reply is never logged (it is a taxpayer's data)."""

import json
import logging
from datetime import date
from types import SimpleNamespace

import openai
import pytest

from ..models import TaxClassification
from ..services import ai
from ..services.ai import (
    RESPONSE_SCHEMA,
    ExtractedW9,
    ImagePart,
    InvalidAIResponseError,
    PermanentAIError,
    ReadRequest,
    TransientAIError,
    build_messages,
    mask_digit_runs,
    parse_response,
    redact_full_tin,
)

SSN = '123-45-6789'
EIN = '12-3456789'


class TestMasking:
    @pytest.mark.parametrize(
        ('raw', 'masked'),
        [
            (f'Jo Doe {SSN}', 'Jo Doe ••6789'),
            (f'Jo Doe {EIN}', 'Jo Doe ••6789'),
            ('Jo Doe 123456789', 'Jo Doe ••6789'),
            ('Jo Doe 123 45 6789', 'Jo Doe ••6789'),
            ('Jo Doe 123.45.6789', 'Jo Doe ••6789'),
            ('Jo Doe 123/45/6789', 'Jo Doe ••6789'),
            ('Jo Doe 12345', 'Jo Doe ••2345'),
            ('Acme 1099 Services', 'Acme 1099 Services'),  # four digits stay
            ('Jo Doe', 'Jo Doe'),
        ],
    )
    def test_runs_of_five_or_more_digits_keep_only_the_last_four(self, raw, masked):
        assert mask_digit_runs(raw) == masked

    @pytest.mark.parametrize(
        ('raw', 'masked'),
        [
            (SSN, '••6789'),
            (EIN, '••6789'),
            ('123456789', '••6789'),
            ('123.45.6789', '••6789'),
            ('TIN 123 45 6789 here', 'TIN ••6789 here'),
            ('Austin, TX 78701', 'Austin, TX 78701'),  # a ZIP is not a taxpayer ID
            ('Austin, TX 78701-1234', 'Austin, TX 78701-1234'),  # nor is a ZIP+4
            ('Call 512-555-0123', 'Call 512-555-0123'),  # nor a phone number
            ('Rev. 3-2024', 'Rev. 3-2024'),
        ],
    )
    def test_only_text_shaped_like_a_taxpayer_id_is_redacted(self, raw, masked):
        assert redact_full_tin(raw) == masked


class TestExtractedW9:
    def test_a_clean_reading_is_kept(self):
        reading = ExtractedW9.model_validate(
            {
                'is_w9': True,
                'form_count': 1,
                'legal_name': '  Northwind   Studio LLC ',
                'business_name': None,
                'tax_classification': 'llc',
                'llc_tax_class': 'S',
                'other_classification': None,
                'exempt_payee_code': 'a',
                'fatca_code': None,
                'address': '12 Oak St\n\n  Austin, TX 78701-1234 ',
                'tin_type': 'EIN',
                'tin_last4': '4417',
                'signed_on': '2026-03-04',
                'form_revision': 'March 2024',
                'confidence': 0.9,
            }
        )

        assert reading.legal_name == 'Northwind Studio LLC'
        assert reading.tax_classification == TaxClassification.LLC
        assert reading.llc_tax_class == 's'
        assert reading.exempt_payee_code == 'A'
        assert reading.address == '12 Oak St\nAustin, TX 78701-1234'
        assert reading.tin_type == 'ein'
        assert reading.tin_last4 == '4417'
        assert reading.signed_on == date(2026, 3, 4)
        assert reading.form_revision == 'March 2024'

    @pytest.mark.parametrize('field', ['legal_name', 'business_name', 'other_classification'])
    @pytest.mark.parametrize('tin', [SSN, EIN, '123456789', '123 45 6789'])
    def test_a_whole_taxpayer_id_in_a_text_field_is_masked(self, field, tin):
        reading = ExtractedW9.model_validate({field: f'Jo {tin}'})

        assert getattr(reading, field) == 'Jo ••6789'

    @pytest.mark.parametrize('field', ['exempt_payee_code', 'fatca_code'])
    @pytest.mark.parametrize('tin', [SSN, EIN, '123456789', '123 45 6789'])
    def test_a_code_that_held_a_number_is_dropped(self, field, tin):
        # A code is a letter or a short number: one with a taxpayer ID in it is no code at all.
        assert getattr(ExtractedW9.model_validate({field: tin}), field) is None

    @pytest.mark.parametrize('tin', [SSN, EIN, '123456789', '123.45.6789'])
    def test_a_whole_taxpayer_id_in_the_address_or_revision_is_redacted(self, tin):
        reading = ExtractedW9.model_validate(
            {'address': f'12 Oak St\nTIN {tin}\nAustin, TX 78701', 'form_revision': f'Rev {tin}'}
        )

        assert reading.address == '12 Oak St\nTIN ••6789\nAustin, TX 78701'
        assert reading.form_revision == 'Rev ••6789'

    def test_a_zip_code_and_a_dashed_revision_survive(self):
        reading = ExtractedW9.model_validate(
            {'address': 'Austin, TX 78701-1234', 'form_revision': '3-2024'}
        )

        assert reading.address == 'Austin, TX 78701-1234'
        assert reading.form_revision == '3-2024'

    @pytest.mark.parametrize(
        ('given', 'kept'),
        [
            ('4417', '4417'),
            (' 4417 ', '4417'),
            ('••4417', '4417'),
            ('xxx-xx-4417', '4417'),
            (4417, '4417'),
            (SSN, '6789'),  # the whole number sent by mistake: only its last four
            ('123456789', '6789'),
            ('12-3456789', '6789'),
            ('441', None),
            ('44171', None),  # neither four digits nor nine: no usable answer
            ('1234567', None),
            ('', None),
            (None, None),
            ('none', None),
            (True, None),
        ],
    )
    def test_tin_last4_is_exactly_four_digits_and_never_more(self, given, kept):
        assert ExtractedW9.model_validate({'tin_last4': given}).tin_last4 == kept

    def test_nothing_longer_than_four_digits_survives_in_tin_last4(self):
        reading = ExtractedW9.model_validate({'tin_last4': '123456789'})

        assert reading.tin_last4 == '6789'
        assert '12345' not in reading.model_dump_json()

    @pytest.mark.parametrize(
        ('given', 'kept'),
        [
            ('other', 'other'),
            (' LLC ', 'llc'),
            ('c_corp', 'c_corp'),
            ('C Corporation', None),
            ('S corp', None),
            ('', None),
            (None, None),
            (5, None),
        ],
    )
    def test_a_classification_that_is_not_a_choice_is_dropped(self, given, kept):
        assert ExtractedW9.model_validate({'tax_classification': given}).tax_classification == kept

    @pytest.mark.parametrize('given', ['x', 'ssn1', 'tin', '', None])
    def test_a_tin_type_that_is_not_a_choice_is_dropped(self, given):
        assert ExtractedW9.model_validate({'tin_type': given}).tin_type is None

    @pytest.mark.parametrize(
        ('given', 'kept'),
        [('p', 'p'), ('S', 's'), ('c', 'c'), ('x', None), ('PS', None), (None, None)],
    )
    def test_an_llc_class_is_c_s_or_p(self, given, kept):
        assert ExtractedW9.model_validate({'llc_tax_class': given}).llc_tax_class == kept

    def test_a_code_that_is_a_sentence_is_dropped_not_cut(self):
        reading = ExtractedW9.model_validate(
            {'exempt_payee_code': 'not applicable to me', 'fatca_code': 'A'}
        )

        assert reading.exempt_payee_code is None
        assert reading.fatca_code == 'A'

    @pytest.mark.parametrize(
        'given', ['not a date', '2026-13-45', 12, None, '1850-01-01', '2999-01-01']
    )
    def test_an_unusable_signing_date_is_missing(self, given):
        assert ExtractedW9.model_validate({'signed_on': given}).signed_on is None

    def test_text_is_capped_to_the_columns(self):
        reading = ExtractedW9.model_validate(
            {
                'legal_name': 'x' * 400,
                'other_classification': 'y' * 300,
                'form_revision': 'z' * 90,
                'address': 'a' * 900,
            }
        )

        assert len(reading.legal_name or '') == 255
        assert len(reading.other_classification or '') == 100
        assert len(reading.form_revision or '') == 50
        assert len(reading.address or '') == 500

    @pytest.mark.parametrize(('given', 'kept'), [(0.7, 0.7), (7, 1.0), (-1, 0.0), ('x', 0.0)])
    def test_confidence_is_clamped(self, given, kept):
        assert ExtractedW9.model_validate({'confidence': given}).confidence == kept

    def test_a_missing_confidence_counts_as_none(self):
        assert ExtractedW9.model_validate({}).confidence == 0.0

    def test_unknown_keys_are_ignored(self):
        assert ExtractedW9.model_validate({'tin': SSN, 'legal_name': 'X'}).legal_name == 'X'
        assert 'tin' not in ExtractedW9.model_fields

    def test_the_schema_is_strict_and_requires_every_property(self):
        assert RESPONSE_SCHEMA['additionalProperties'] is False
        assert set(RESPONSE_SCHEMA['required']) == set(RESPONSE_SCHEMA['properties'])
        assert set(RESPONSE_SCHEMA['properties']) == set(ExtractedW9.model_fields)

    def test_the_schema_has_no_field_for_a_whole_taxpayer_id(self):
        assert not [name for name in RESPONSE_SCHEMA['properties'] if name in ('tin', 'ssn', 'ein')]
        assert 'last 4' in RESPONSE_SCHEMA['properties']['tin_last4']['description'].lower()


class TestParseResponse:
    def test_a_reply_is_validated(self):
        reading = parse_response(json.dumps({'legal_name': 'Acme', 'confidence': 0.8}))

        assert reading.legal_name == 'Acme'

    def test_a_code_fence_and_a_list_around_the_object_are_undone(self):
        raw = '```json\n[{"legal_name": "Acme"}]\n```'

        assert parse_response(raw).legal_name == 'Acme'

    @pytest.mark.parametrize('raw', [None, '', '   ', 'not json', '[1, 2]', '"text"', '[]'])
    def test_anything_else_is_an_invalid_response(self, raw):
        with pytest.raises(InvalidAIResponseError):
            parse_response(raw)

    def test_an_invalid_response_is_transient(self):
        assert issubclass(InvalidAIResponseError, TransientAIError)

    def test_a_reply_that_does_not_fit_is_logged_by_length_and_hash_never_its_text(self, caplog):
        raw = json.dumps({'legal_name': f'Jo Doe {SSN}', 'form_count': 'many'})

        with caplog.at_level(logging.WARNING), pytest.raises(InvalidAIResponseError) as caught:
            parse_response(raw)

        assert f'{len(raw)} chars' in caplog.text
        assert 'sha256' in caplog.text
        assert 'Jo Doe' not in caplog.text and SSN not in caplog.text
        assert 'Jo Doe' not in str(caught.value) and SSN not in str(caught.value)

    def test_unparseable_text_is_not_logged_either(self, caplog):
        with caplog.at_level(logging.WARNING), pytest.raises(InvalidAIResponseError):
            parse_response(f'My answer is {SSN} for Jo Doe')

        assert SSN not in caplog.text and 'Jo Doe' not in caplog.text


class TestMessages:
    def test_the_request_has_the_prompt_the_text_and_the_images(self):
        request = ReadRequest(images=[ImagePart('image/jpeg', b'\xff\xd8')], text='Form W-9')

        messages = build_messages(request)

        assert messages[0]['role'] == 'system'
        assert 'NEVER' in messages[0]['content']  # the whole number
        content = messages[1]['content']
        assert 'Form W-9' in content[0]['text']
        assert content[-1]['image_url']['url'].startswith('data:image/jpeg;base64,')

    def test_the_prompt_asks_for_the_last_four_digits_only(self):
        prompt = ai._SYSTEM_PROMPT

        assert 'ONLY the last four digits' in prompt
        assert 'NEVER' in prompt and 'whole taxpayer identification number' in prompt


def _completion(content: str | None, refusal: str | None = None):
    message = SimpleNamespace(content=content, refusal=refusal)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def _status_error(status: int) -> openai.APIStatusError:
    import httpx2

    response = httpx2.Response(status, request=httpx2.Request('POST', 'https://x.test/v1'))
    return openai.APIStatusError('boom', response=response, body=None)


class FakeCompletions:
    def __init__(self, result):
        self.result = result
        self.kwargs: dict = {}

    def create(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def openai_client(settings):
    settings.OPENAI_API_KEY = 'sk-test'
    settings.OPENAI_W9_MODEL = 'gpt-w9-test'

    def build(result):
        client = ai.OpenAIW9Client()
        completions = FakeCompletions(result)
        client._client = SimpleNamespace(  # ty: ignore[invalid-assignment]
            chat=SimpleNamespace(completions=completions)
        )
        return client, completions

    return build


REQUEST = ReadRequest(text='Form W-9')


class TestOpenAIClient:
    def test_builds_the_sdk_client_with_timeout_and_bounded_retries(self, settings):
        settings.OPENAI_API_KEY = 'sk-test'
        settings.OPENAI_BASE_URL = 'https://llm.example.test/v1'
        settings.W9_AI_TIMEOUT_SECONDS = 12.5
        settings.W9_AI_MAX_RETRIES = 3

        client = ai.OpenAIW9Client()

        assert str(client._client.base_url).startswith('https://llm.example.test/v1')
        assert client._client.timeout == 12.5
        assert client._client.max_retries == 3

    def test_success_sends_a_strict_json_schema_request_to_the_w9_model(self, openai_client):
        client, completions = openai_client(_completion(json.dumps({'legal_name': 'Acme'})))

        reading = client.read(REQUEST)

        assert reading.legal_name == 'Acme'
        assert completions.kwargs['model'] == 'gpt-w9-test'
        response_format = completions.kwargs['response_format']
        assert response_format['type'] == 'json_schema'
        assert response_format['json_schema']['strict'] is True
        assert response_format['json_schema']['schema'] == ai.RESPONSE_SCHEMA

    @pytest.mark.parametrize('status', [408, 409, 429, 500, 502, 503])
    def test_transient_http_statuses(self, openai_client, status):
        client, _ = openai_client(_status_error(status))

        with pytest.raises(TransientAIError):
            client.read(REQUEST)

    @pytest.mark.parametrize('status', [400, 401, 403, 404, 422])
    def test_permanent_http_statuses(self, openai_client, status):
        client, _ = openai_client(_status_error(status))

        with pytest.raises(PermanentAIError):
            client.read(REQUEST)

    def test_timeouts_and_connection_errors_are_transient(self, openai_client):
        import httpx2

        request = httpx2.Request('POST', 'https://x.test')
        for error in (
            openai.APITimeoutError(request=request),
            openai.APIConnectionError(request=request),
        ):
            client, _ = openai_client(error)
            with pytest.raises(TransientAIError):
                client.read(REQUEST)

    def test_a_refusal_and_an_empty_reply_are_invalid_responses(self, openai_client):
        client, _ = openai_client(_completion(None, refusal="I can't help with that"))
        with pytest.raises(InvalidAIResponseError):
            client.read(REQUEST)

        client, _ = openai_client(SimpleNamespace(choices=[]))
        with pytest.raises(InvalidAIResponseError):
            client.read(REQUEST)


class TestConfiguration:
    def test_off_without_a_key_and_a_model(self, settings):
        settings.OPENAI_API_KEY = ''
        settings.OPENAI_W9_MODEL = ''
        assert not ai.is_configured()
        settings.OPENAI_API_KEY = 'sk-test'
        assert not ai.is_configured()  # a key alone is not enough
        settings.OPENAI_W9_MODEL = 'gpt-w9-test'
        assert ai.is_configured()

    def test_an_installed_client_counts_as_configured(self, reader):
        assert ai.is_configured()
        assert ai.get_client() is reader

    def test_asking_for_a_client_when_off_is_a_permanent_error(self):
        with pytest.raises(PermanentAIError):
            ai.get_client()
