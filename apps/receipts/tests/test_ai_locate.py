"""Locating the receipt in a photo (auto-crop, issue #388): the reply of `ai.AIClient.locate` is
validated into a `ReceiptOutline` or `None`, and a reply that fails is logged by its length and a
hash, never its text."""

import json
import logging
from types import SimpleNamespace

import pytest

from ..services import ai

pytestmark = [pytest.mark.unit]

SQUARE = [{'x': 0.2, 'y': 0.1}, {'x': 0.8, 'y': 0.1}, {'x': 0.8, 'y': 0.9}, {'x': 0.2, 'y': 0.9}]


def reply(**overrides) -> str:
    payload = {
        'found': True,
        'corners': SQUARE,
        'orientation': 0,
        'touches_edge': {'top': False, 'right': False, 'bottom': False, 'left': False},
        'confidence': 0.9,
    }
    payload.update(overrides)
    return json.dumps(payload)


class TestTheOutline:
    def test_a_good_reply_is_an_outline(self):
        outline = ai.parse_locate_response(reply())

        assert outline is not None
        assert [(c.x, c.y) for c in outline.corners] == [
            (0.2, 0.1),
            (0.8, 0.1),
            (0.8, 0.9),
            (0.2, 0.9),
        ]
        assert outline.orientation == 0 and outline.confidence == 0.9

    def test_no_receipt_is_none_whatever_else_it_says(self):
        assert ai.parse_locate_response(reply(found=False)) is None
        assert ai.parse_locate_response(reply(found=False, corners=[])) is None
        assert ai.parse_locate_response(reply(found=False, corners=[{'x': 9, 'y': 9}])) is None

    @pytest.mark.parametrize('confidence', [0.0, 0.3, 0.59])
    def test_a_doubtful_answer_is_none(self, confidence):
        assert ai.parse_locate_response(reply(confidence=confidence)) is None

    def test_the_threshold_itself_is_enough(self):
        assert ai.parse_locate_response(reply(confidence=ai.MIN_CONFIDENCE)) is not None
        assert ai.MIN_CONFIDENCE == 0.6

    def test_a_corner_a_little_outside_is_clamped(self):
        corners = [
            {'x': -0.01, 'y': -0.015},
            {'x': 1.02, 'y': 0.0},
            {'x': 1.0, 'y': 1.01},
            {'x': 0.0, 'y': 1.0},
        ]

        outline = ai.parse_locate_response(reply(corners=corners))

        assert outline is not None
        assert all(0 <= c.x <= 1 and 0 <= c.y <= 1 for c in outline.corners)
        assert (outline.corners[0].x, outline.corners[0].y) == (0.0, 0.0)

    @pytest.mark.parametrize(
        'corner',
        [{'x': -0.5, 'y': 0.1}, {'x': 1.2, 'y': 0.1}, {'x': 0.1, 'y': 2}, {'x': 0.1, 'y': -1}],
    )
    def test_a_corner_far_outside_is_refused(self, corner):
        assert ai.parse_locate_response(reply(corners=[corner, *SQUARE[1:]])) is None

    @pytest.mark.parametrize('value', ['NaN', 'Infinity', '-Infinity'])
    def test_a_corner_that_is_not_finite_is_refused(self, value):
        raw = reply().replace('0.2', value, 1)

        assert ai.parse_locate_response(raw) is None

    def test_the_wrong_number_of_corners_is_refused(self):
        assert ai.parse_locate_response(reply(corners=SQUARE[:3])) is None
        assert ai.parse_locate_response(reply(corners=[*SQUARE, SQUARE[0]])) is None

    def test_a_bow_tie_is_not_convex(self):
        crossed = [SQUARE[0], SQUARE[2], SQUARE[1], SQUARE[3]]

        assert ai.parse_locate_response(reply(corners=crossed)) is None

    def test_a_dent_is_not_convex(self):
        dented = [
            {'x': 0.1, 'y': 0.1},
            {'x': 0.9, 'y': 0.1},
            {'x': 0.5, 'y': 0.3},
            {'x': 0.1, 'y': 0.9},
        ]
        # 4 points where one turns the other way.
        assert ai.parse_locate_response(reply(corners=dented)) is None

    def test_corners_listed_the_other_way_round_are_refused(self):
        # Top-left, bottom-left, bottom-right, top-right: a mirrored reading order.
        mirrored = [SQUARE[0], SQUARE[3], SQUARE[2], SQUARE[1]]

        assert ai.parse_locate_response(reply(corners=mirrored)) is None

    def test_three_corners_on_a_line_are_refused(self):
        flat = [
            {'x': 0.1, 'y': 0.1},
            {'x': 0.5, 'y': 0.1},
            {'x': 0.9, 'y': 0.1},
            {'x': 0.5, 'y': 0.9},
        ]

        assert ai.parse_locate_response(reply(corners=flat)) is None

    def test_an_outline_under_three_percent_of_the_image_is_too_small(self):
        small = [
            {'x': 0.4, 'y': 0.4},
            {'x': 0.5, 'y': 0.4},
            {'x': 0.5, 'y': 0.5},
            {'x': 0.4, 'y': 0.5},
        ]
        enough = [
            {'x': 0.4, 'y': 0.4},
            {'x': 0.6, 'y': 0.4},
            {'x': 0.6, 'y': 0.55},
            {'x': 0.4, 'y': 0.55},
        ]

        assert ai.parse_locate_response(reply(corners=small)) is None  # 1% of the image
        assert ai.parse_locate_response(reply(corners=enough)) is not None  # 3%

    @pytest.mark.parametrize('orientation', [45, 360, -90, 1.5, 'up'])
    def test_an_orientation_that_is_not_a_quarter_turn_is_refused(self, orientation):
        assert ai.parse_locate_response(reply(orientation=orientation)) is None

    @pytest.mark.parametrize('orientation', [0, 90, 180, 270])
    def test_every_quarter_turn_is_fine(self, orientation):
        outline = ai.parse_locate_response(reply(orientation=orientation))

        assert outline is not None and outline.orientation == orientation

    def test_the_edges_it_touches_are_kept(self):
        touches = {'top': True, 'right': False, 'bottom': True, 'left': False}

        outline = ai.parse_locate_response(reply(touches_edge=touches))

        assert outline is not None and outline.touches_edge.top and outline.touches_edge.bottom
        assert not outline.touches_edge.left

    def test_a_confidence_outside_zero_to_one_is_refused(self):
        assert ai.parse_locate_response(reply(confidence=1.5)) is None
        assert ai.parse_locate_response(reply(confidence=-0.2)) is None

    def test_a_missing_field_is_refused(self):
        payload = json.loads(reply())
        del payload['corners']

        assert ai.parse_locate_response(json.dumps(payload)) is None


class TestUnwrapping:
    def test_a_code_fence_is_tolerated(self):
        assert ai.parse_locate_response(f'```json\n{reply()}\n```') is not None

    def test_a_one_item_list_is_tolerated(self):
        assert ai.parse_locate_response(f'[{reply()}]') is not None

    def test_a_json_string_is_tolerated(self):
        assert ai.parse_locate_response(json.dumps(reply())) is not None

    @pytest.mark.parametrize('raw', [None, '', '   ', 'not json', '[1, 2]', '"text"', '42', 'null'])
    def test_anything_else_is_none(self, raw):
        assert ai.parse_locate_response(raw) is None


class TestLogging:
    def test_a_failing_reply_is_logged_by_length_and_hash_never_its_text(self, caplog):
        secret = 'PAYLOAD-WITH-A-CARD-4111-1111-1111-1111 and a vendor name'
        raw = '{"found": true, "corners": "' + secret + '"}'

        with caplog.at_level(logging.DEBUG, logger='apps.receipts.services.ai'):
            assert ai.parse_locate_response(raw) is None

        text = '\n'.join(record.getMessage() for record in caplog.records)
        assert str(len(raw)) in text
        assert secret not in text and '4111' not in text and 'vendor name' not in text
        assert 'corners' not in text

    def test_a_reply_that_is_not_json_is_not_echoed(self, caplog):
        raw = 'I could not do it. The receipt says TOTAL 99.99 to Acme'

        with caplog.at_level(logging.DEBUG, logger='apps.receipts.services.ai'):
            ai.parse_locate_response(raw)

        assert 'Acme' not in '\n'.join(record.getMessage() for record in caplog.records)


class TestTheClient:
    """`OpenAIReceiptClient.locate` with the SDK replaced: the schema, the prompt and the image go
    out, and every failure is `None`."""

    def make(self, monkeypatch, settings, create):
        settings.OPENAI_API_KEY = 'key'
        settings.OPENAI_RECEIPTS_MODEL = 'reader'
        settings.OPENAI_RECEIPTS_CROP_MODEL = 'cropper'
        settings.RECEIPTS_CROP_AI_TIMEOUT_SECONDS = 7
        built: list[dict] = []

        def build(**kwargs):
            built.append(kwargs)
            completions = SimpleNamespace(create=create)
            return SimpleNamespace(chat=SimpleNamespace(completions=completions))

        monkeypatch.setattr(ai, 'build_openai_client', build)
        return ai.OpenAIReceiptClient(), built

    def request(self):
        return ai.LocateRequest(ai.ImagePart('image/jpeg', b'\xff\xd8\xff'), 800, 600)

    def completion(self, content, refusal=None):
        message = SimpleNamespace(content=content, refusal=refusal)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    def test_it_asks_for_the_schema_with_the_prompt_and_the_image(self, monkeypatch, settings):
        sent = {}

        def create(**kwargs):
            sent.update(kwargs)
            return self.completion(reply())

        client, built = self.make(monkeypatch, settings, create)

        outline = client.locate(self.request())

        assert outline is not None
        assert sent['model'] == 'cropper'
        assert sent['response_format']['json_schema']['strict'] is True
        assert sent['response_format']['json_schema']['schema'] == ai.LOCATE_SCHEMA
        system, user = sent['messages']
        assert system == {'role': 'system', 'content': ai.LOCATE_PROMPT}
        assert user['content'][0]['image_url']['url'].startswith('data:image/jpeg;base64,')
        # Its own short timeout and no retries (the second client built).
        assert built[-1] == {'timeout': 7, 'max_retries': 0}

    def test_a_timeout_on_the_request_is_passed_to_the_call_only_when_given(
        self, monkeypatch, settings
    ):
        calls = []

        def create(**kwargs):
            calls.append(kwargs)
            return self.completion(reply())

        client, _ = self.make(monkeypatch, settings, create)

        client.locate(self.request())
        client.locate(
            ai.LocateRequest(ai.ImagePart('image/jpeg', b'\xff\xd8\xff'), 800, 600, timeout=4)
        )

        assert 'timeout' not in calls[0]  # `None` would switch the SDK's timeout off
        assert calls[1]['timeout'] == 4

    def test_the_prompt_is_the_one_in_the_issue(self):
        assert ai.LOCATE_PROMPT.startswith('You are given one photo that contains a paper receipt')
        assert 'Never cut off any part of the receipt.' in ai.LOCATE_PROMPT
        assert ai.LOCATE_PROMPT.rstrip().endswith('found: false.')
        assert 'the receipt' in ai.LOCATE_PROMPT and 'Do not read or transcribe' in ai.LOCATE_PROMPT

    def test_the_schema_requires_every_property(self):
        assert ai.LOCATE_SCHEMA['required'] == [
            'found',
            'corners',
            'orientation',
            'touches_edge',
            'confidence',
        ]
        assert ai.LOCATE_SCHEMA['additionalProperties'] is False
        assert ai.LOCATE_SCHEMA['properties']['orientation']['enum'] == [0, 90, 180, 270]

    def test_the_crop_model_falls_back_to_the_reading_model(self, settings):
        settings.OPENAI_RECEIPTS_MODEL = 'reader'
        settings.OPENAI_RECEIPTS_CROP_MODEL = ''

        assert ai.crop_model() == 'reader'

    def test_an_error_of_the_sdk_is_none(self, monkeypatch, settings):
        import httpx2
        import openai

        def create(**kwargs):
            raise openai.APIConnectionError(request=httpx2.Request('POST', 'https://x.test'))

        client, _ = self.make(monkeypatch, settings, create)

        assert client.locate(self.request()) is None

    def test_a_refusal_is_none(self, monkeypatch, settings):
        client, _ = self.make(
            monkeypatch, settings, lambda **kw: self.completion(None, refusal='no')
        )

        assert client.locate(self.request()) is None

    def test_no_choices_is_none(self, monkeypatch, settings):
        client, _ = self.make(monkeypatch, settings, lambda **kw: SimpleNamespace(choices=[]))

        assert client.locate(self.request()) is None

    def test_a_garbled_reply_is_none(self, monkeypatch, settings):
        client, _ = self.make(monkeypatch, settings, lambda **kw: self.completion('garbled'))

        assert client.locate(self.request()) is None


class TestAvailability:
    def test_a_configured_ai_is_available(self, settings, monkeypatch):
        monkeypatch.setattr(ai, '_client', None)
        settings.OPENAI_API_KEY = 'key'
        settings.OPENAI_RECEIPTS_MODEL = 'model'

        assert ai.autocrop_available()

    def test_an_installed_client_is_available(self, settings):
        # The autouse fake client of the test suite.
        settings.OPENAI_API_KEY = ''

        assert ai.autocrop_available()

    def test_without_the_ai_it_is_off(self, settings, monkeypatch):
        monkeypatch.setattr(ai, '_client', None)
        settings.OPENAI_API_KEY = ''
        settings.OPENAI_RECEIPTS_MODEL = ''

        assert not ai.autocrop_available()
