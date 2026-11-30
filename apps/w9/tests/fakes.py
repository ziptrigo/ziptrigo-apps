"""In-memory fakes of W-9 Tracker's outside world for the tests: no network, deterministic.

`FakeW9Storage` is Receipts' fake (the subset of `S3Storage` the services call; tests may import
across products). `FakeW9Reader` stands in for the OpenAI client: it returns a canned
`ExtractedW9` (or raises a queued error) and records every request, so a test can assert on what
would have been sent.
"""

from dataclasses import dataclass, field
from datetime import date

from apps.core.services.storage import GET_URL_EXPIRES_SECONDS
from apps.receipts.tests.fakes import FakeReceiptsStorage, b64_sha256

from ..services.ai import ExtractedW9, ReadRequest


class FakeW9Storage(FakeReceiptsStorage):
    def presigned_get_url(
        self,
        key: str,
        filename: str,
        expires_in: int = GET_URL_EXPIRES_SECONDS,
        *,
        disposition: str = 'attachment',
        content_type: str | None = None,
        cache_control: str | None = None,
    ) -> str:
        """Receipts' fake, also recording the lifetime and the `Cache-Control` asked for."""
        url = super().presigned_get_url(
            key, filename, expires_in, disposition=disposition, content_type=content_type
        )
        self.get_urls[-1].update(expires_in=expires_in, cache_control=cache_control)
        return url


def sample_reading(**overrides) -> ExtractedW9:
    """A confident reading of an LLC's W-9 (what the AI would say for a clean scan)."""
    values: dict = {
        'is_w9': True,
        'form_count': 1,
        'legal_name': 'Northwind Studio LLC',
        'business_name': 'Northwind Studio',
        'tax_classification': 'llc',
        'llc_tax_class': 's',
        'exempt_payee_code': '',
        'fatca_code': '',
        'address': '12 Oak Street\nAustin, TX 78701-1234',
        'tin_type': 'ein',
        'tin_last4': '4417',
        'signed_on': date(2026, 3, 4),
        'form_revision': 'March 2024',
        'confidence': 0.93,
    }
    values.update(overrides)
    return ExtractedW9.model_validate(values)


@dataclass
class FakeW9Reader:
    """Returns `default` for every call unless `queue` has something: queue results or exceptions
    to be returned/raised in order."""

    default: ExtractedW9 = field(default_factory=sample_reading)
    queue: list[ExtractedW9 | Exception] = field(default_factory=list)
    calls: list[ReadRequest] = field(default_factory=list)

    def read(self, request: ReadRequest) -> ExtractedW9:
        self.calls.append(request)
        item = self.queue.pop(0) if self.queue else self.default
        if isinstance(item, Exception):
            raise item
        return item


__all__ = ['FakeW9Reader', 'FakeW9Storage', 'b64_sha256', 'sample_reading']
