"""In-memory fakes for the Receipts tests: no network, deterministic.

`FakeReceiptsStorage` implements the subset of `S3Storage` the receipts services call.
`FakeAIClient` stands in for the OpenAI client: it returns a canned `ExtractedReceipt` (or raises a
queued error) and records every request, so a test can assert on what would have been sent.
"""

import base64
import hashlib
import io
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from botocore.exceptions import ClientError

from apps.core.services.storage import GET_URL_EXPIRES_SECONDS, ObjectInfo, ObjectTooLargeError

from ..services.ai import (
    ExtractedReceipt,
    ExtractionRequest,
    LocateRequest,
    ReceiptOutline,
)


def b64_sha256(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode()


@dataclass
class FakeReceiptsStorage:
    bucket: str = 'fake-bucket'
    objects: dict[str, bytes] = field(default_factory=dict)
    content_types: dict[str, str] = field(default_factory=dict)
    put_urls: list[dict] = field(default_factory=list)
    get_urls: list[dict] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    #: Keys whose `delete_object` should fail, to test retry behaviour.
    failing_deletes: set[str] = field(default_factory=set)
    #: Multipart uploads in progress (the exports' zip writer): upload id -> key, and the parts
    #: written so far (upload id -> part number -> bytes).
    uploads: dict[str, str] = field(default_factory=dict)
    upload_parts: dict[str, dict[int, bytes]] = field(default_factory=dict)
    aborted_uploads: list[str] = field(default_factory=list)
    #: Keys whose `get_object_stream` should fail with a server error (not "missing").
    failing_reads: set[str] = field(default_factory=set)

    def seed(self, key: str, data: bytes) -> None:
        """Test helper: stand in for the client's direct PUT (or SES writing an inbound object)."""
        self.objects[key] = data

    def put_object(self, key: str, body: bytes, *, content_type: str | None = None) -> None:
        self.objects[key] = bytes(body)
        if content_type:
            self.content_types[key] = content_type

    def get_object_bytes(self, key: str, *, max_bytes: int | None = None) -> bytes:
        if key not in self.objects:
            raise ClientError({'Error': {'Code': 'NoSuchKey', 'Message': 'missing'}}, 'GetObject')
        data = self.objects[key]
        if max_bytes is not None and len(data) > max_bytes:
            raise ObjectTooLargeError(f'{key} is over the {max_bytes} byte limit')
        return data

    def get_object_stream(self, key: str) -> io.BytesIO:
        if key in self.failing_reads:
            raise ClientError({'Error': {'Code': 'InternalError', 'Message': 'x'}}, 'GetObject')
        if key not in self.objects:
            raise ClientError({'Error': {'Code': 'NoSuchKey', 'Message': 'missing'}}, 'GetObject')
        return io.BytesIO(self.objects[key])

    def create_multipart_upload(
        self, key: str, *, checksum_algorithm: str | None = 'SHA256'
    ) -> str:
        upload_id = f'upload-{len(self.uploads)}'
        self.uploads[upload_id] = key
        self.upload_parts[upload_id] = {}
        return upload_id

    def upload_part(self, key: str, upload_id: str, part_number: int, body: bytes) -> str:
        self.upload_parts[upload_id][part_number] = bytes(body)
        return f'etag-{upload_id}-{part_number}'

    def complete_multipart_upload(self, key: str, upload_id: str, parts: list[dict]) -> None:
        recorded = self.upload_parts.pop(upload_id)
        self.uploads.pop(upload_id, None)
        numbers = sorted(recorded)
        for number in numbers[:-1]:  # real S3: every part but the last is at least 5 MB
            if len(recorded[number]) < 5 * 1024 * 1024:
                raise ClientError(
                    {'Error': {'Code': 'EntityTooSmall', 'Message': 'too small'}},
                    'CompleteMultipartUpload',
                )
        self.objects[key] = b''.join(recorded[number] for number in numbers)

    def abort_multipart_upload(self, key: str, upload_id: str) -> None:
        self.uploads.pop(upload_id, None)
        self.upload_parts.pop(upload_id, None)
        self.aborted_uploads.append(upload_id)

    def head_object(self, key: str) -> ObjectInfo:
        if key not in self.objects:
            raise ClientError({'Error': {'Code': '404', 'Message': 'Not Found'}}, 'HeadObject')
        return ObjectInfo(
            size=len(self.objects[key]), checksum_sha256=b64_sha256(self.objects[key])
        )

    def object_exists(self, key: str) -> bool:
        return key in self.objects

    def list_keys(self, prefix: str, *, max_keys: int | None = 1000) -> list[str]:
        keys = sorted(k for k in self.objects if k.startswith(prefix))
        return keys if max_keys is None else keys[:max_keys]

    def copy_object(self, src_key: str, dst_key: str) -> None:
        if src_key not in self.objects:
            raise ClientError({'Error': {'Code': 'NoSuchKey', 'Message': 'missing'}}, 'CopyObject')
        self.objects[dst_key] = self.objects[src_key]

    def presigned_put_url(
        self,
        key: str,
        *,
        content_length: int,
        checksum_sha256: str | None = None,
        content_type: str | None = None,
        expires_in: int = 3600,
    ) -> str:
        self.put_urls.append(
            {
                'key': key,
                'content_length': content_length,
                'checksum_sha256': checksum_sha256,
                'content_type': content_type,
            }
        )
        return f'https://fake-s3.test/{key}?put'

    def presigned_get_url(
        self,
        key: str,
        filename: str,
        expires_in: int = GET_URL_EXPIRES_SECONDS,
        *,
        disposition: str = 'attachment',
        content_type: str | None = None,
    ) -> str:
        self.get_urls.append(
            {
                'key': key,
                'filename': filename,
                'disposition': disposition,
                'content_type': content_type,
            }
        )
        return f'https://fake-s3.test/{key}?get&disposition={disposition}'

    def delete_object(self, key: str) -> None:
        if key in self.failing_deletes:
            raise ClientError({'Error': {'Code': 'InternalError', 'Message': 'x'}}, 'DeleteObject')
        self.objects.pop(key, None)
        self.deleted.append(key)

    def delete_objects(self, keys) -> int:
        """Like `S3Storage.delete_objects`: the rest of the batch goes, then a failure raises."""
        key_list = list(keys)
        failed = [key for key in key_list if key in self.failing_deletes]
        for key in key_list:
            if key not in self.failing_deletes:
                self.objects.pop(key, None)
                self.deleted.append(key)
        if failed:
            raise RuntimeError(f'S3 could not delete {len(failed)} object(s)')
        return len(key_list)

    def delete_prefix(self, prefix: str) -> int:
        """Like `S3Storage.delete_prefix`: the rest goes, then a failure raises."""
        keys = [k for k in self.objects if k.startswith(prefix)]
        failed = [key for key in keys if key in self.failing_deletes]
        for key in keys:
            if key not in self.failing_deletes:
                del self.objects[key]
        if failed:
            raise RuntimeError(f'S3 could not delete {len(failed)} object(s)')
        return len(keys)


def sample_extraction(**overrides) -> ExtractedReceipt:
    values = {
        'receipt_count': 1,
        'is_receipt': True,
        'vendor': 'Staples',
        'amount': Decimal('42.10'),
        'currency': 'USD',
        'receipt_date': date(2026, 10, 9),
        'document_type': 'receipt',
        'document_number': 'R-55102',
        'payment_method': 'Visa ••4242',
        'category': 'Office supplies',
        'confidence': 0.95,
    }
    values.update(overrides)
    return ExtractedReceipt.model_validate(values)


def sample_outline(corners=None, **overrides) -> ReceiptOutline:
    """A receipt outline (auto-crop): `corners` are four `(x, y)` fractions of the image in the
    receipt's reading order (top-left, top-right, bottom-right, bottom-left); by default an upright
    receipt that fills the middle of the photo."""
    corners = corners or [(0.2, 0.1), (0.8, 0.1), (0.8, 0.9), (0.2, 0.9)]
    values = {
        'found': True,
        'corners': [{'x': x, 'y': y} for x, y in corners],
        'orientation': 0,
        'touches_edge': {'top': False, 'right': False, 'bottom': False, 'left': False},
        'confidence': 0.9,
    }
    values.update(overrides)
    return ReceiptOutline.model_validate(values)


@dataclass
class FakeAIClient:
    """Returns `default` for every call unless `queue` has something: queue results or
    exceptions to be returned/raised in order. `locate` (auto-crop) answers `outline` (`None`:
    no receipt found, the default, so a test that is not about auto-crop never crops) unless
    `locate_queue` has something."""

    default: ExtractedReceipt = field(default_factory=sample_extraction)
    queue: list[ExtractedReceipt | Exception] = field(default_factory=list)
    calls: list[ExtractionRequest] = field(default_factory=list)
    outline: ReceiptOutline | None = None
    locate_queue: list[ReceiptOutline | Exception | None] = field(default_factory=list)
    locate_calls: list[LocateRequest] = field(default_factory=list)

    def locate(self, request: LocateRequest) -> ReceiptOutline | None:
        self.locate_calls.append(request)
        item = self.locate_queue.pop(0) if self.locate_queue else self.outline
        if isinstance(item, Exception):
            raise item
        return item

    def extract(self, request: ExtractionRequest) -> ExtractedReceipt:
        self.calls.append(request)
        item = self.queue.pop(0) if self.queue else self.default
        if isinstance(item, Exception):
            raise item
        return item
