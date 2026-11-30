"""The W-9 reader the e2e server uses (issue #360, phase 3b): the AI of W-9 Tracker, scripted by
what the uploaded file says, so a browser test or an AI-agent plan can get any outcome with a PDF
made of one line of text (`apps.receipts.tests.samples.text_pdf_bytes(<line>)`):

- a line containing `READABLE W-9`: a confident reading of a clean W-9 of "Northwind Design LLC";
- `NOT A W-9`: the model says it is not a W-9 (`failed`, not refunded);
- `TWO FORMS`: two forms in one file (`failed`, not refunded);
- `BUSY`: a transient failure, **once** per process (the retry then reads it);
- `WHOLE TIN`: a reading that stuffs a whole taxpayer ID into the names (one with en dashes) and the address (the masks
  keep only ``6789``; it is otherwise the readable one);
- **anything else** (an image, a PDF with other text): a *blank* reading -- the model found nothing
  it could read, confidence 0 -- so the W-9 is left to fill in by hand, as before reading existed.
  (A file is still *read*, and charged: only what comes out is empty.)

Everything that touches models is imported inside `install_w9_reader` (called from
`receipts_e2e.E2EConfig.ready`, when the apps are loaded), so the constants can be imported by a
test module that has no configured Django."""

NORTHWIND = 'Northwind Design LLC'
READABLE_MARKER = 'READABLE W-9'
NOT_A_W9_MARKER = 'NOT A W-9'
TWO_FORMS_MARKER = 'TWO FORMS'
BUSY_MARKER = 'BUSY'
WHOLE_TIN_MARKER = 'WHOLE TIN'


def install_w9_reader() -> None:
    from datetime import date

    from apps.w9.services import ai

    busy_seen: set[str] = set()

    class E2EW9Reader:
        def read(self, request: ai.ReadRequest) -> ai.ExtractedW9:
            text = request.text
            if NOT_A_W9_MARKER in text:
                return ai.ExtractedW9(is_w9=False, confidence=0.9)
            if TWO_FORMS_MARKER in text:
                return ai.ExtractedW9(form_count=2, legal_name=NORTHWIND, confidence=0.9)
            if BUSY_MARKER in text and text not in busy_seen:
                busy_seen.add(text)
                raise ai.TransientAIError('The e2e reader is busy.')
            if READABLE_MARKER not in text and WHOLE_TIN_MARKER not in text:
                return ai.ExtractedW9(confidence=0.0)  # nothing it could read
            values: dict = {
                'legal_name': NORTHWIND,
                'business_name': 'Northwind Studio',
                'tax_classification': 'llc',
                'llc_tax_class': 's',
                'address': '410 Harbor St\nPortland, OR 97201',
                'tin_type': 'ein',
                'tin_last4': '4417',
                'signed_on': date(2026, 3, 4),
                'form_revision': 'March 2024',
                'confidence': 0.95,
            }
            if WHOLE_TIN_MARKER in text:
                values.update(
                    legal_name=f'{NORTHWIND} 12-3456789',
                    business_name='Northwind Studio 123\u201345\u20136789',  # en dashes
                    address='410 Harbor St\n123-45-6789\nPortland, OR 97201',
                    tin_last4='12-3456789',
                )
            return ai.ExtractedW9.model_validate(values)

    ai.set_client(E2EW9Reader())
