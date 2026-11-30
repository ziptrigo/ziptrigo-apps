"""In-memory fake of W-9 storage for the tests: no network, deterministic. It is Receipts' fake
(the subset of `S3Storage` the services call); tests may import across products."""

from apps.receipts.tests.fakes import FakeReceiptsStorage, b64_sha256


class FakeW9Storage(FakeReceiptsStorage):
    pass


__all__ = ['FakeW9Storage', 'b64_sha256']
