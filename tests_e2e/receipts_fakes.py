"""The in-memory fakes of the Receipts e2e server and the view serving its fake bucket.

Imported lazily (`receipts_e2e.E2EConfig.ready`, the URLconf): it touches models, which are not
loaded yet when `INSTALLED_APPS` is being read."""

import base64
import hashlib
from urllib.parse import quote

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import csrf_exempt

from apps.receipts.services import documents, storage
from apps.receipts.services.ai import (
    ExtractedReceipt,
    ExtractionRequest,
    LocateRequest,
    ReceiptOutline,
)
from apps.receipts.tests.fakes import FakeAIClient, FakeReceiptsStorage, sample_outline

from .site_fakes import bucket_cors

#: The size of the photo auto-crop finds a receipt in (issue #388): the fake model finds the
#: receipt in the middle half of a photo of exactly this size and no receipt in any other, so the
#: other tests' photos are never cropped (and never charged for it).
AUTOCROP_PHOTO_SIZE = (320, 240)


class E2EReceiptsAI(FakeAIClient):
    """Receipts' AI of the e2e server: the canned Staples receipt for anything, except a document
    whose text mentions a W-9, which the model calls "not a receipt" (so a W-9 uploaded to Receipts
    fails as `not_a_receipt`, the file "Move to W-9 Tracker" is for). Auto-crop finds a receipt
    only in a photo of `AUTOCROP_PHOTO_SIZE`."""

    def locate(self, request: LocateRequest) -> ReceiptOutline | None:
        super().locate(request)
        if (request.width, request.height) != AUTOCROP_PHOTO_SIZE:
            return None
        return sample_outline([(0.25, 0.1), (0.75, 0.1), (0.75, 0.9), (0.25, 0.9)])

    def extract(self, request: ExtractionRequest) -> ExtractedReceipt:
        if 'W-9' in request.text:
            self.calls.append(request)
            return ExtractedReceipt(is_receipt=False, receipt_count=0, confidence=0.9)
        return super().extract(request)


class E2EStorage(FakeReceiptsStorage):
    """The in-memory bucket, with URLs that point back at this server's `/__e2e__/s3/` view."""

    def _url(self, key: str, query: str = '') -> str:
        return f'{settings.BASE_URL}/__e2e__/s3/{key}{query}'

    def presigned_put_url(self, key: str, **kwargs) -> str:
        super().presigned_put_url(key, **kwargs)
        return self._url(key)

    def presigned_get_url(self, key: str, filename: str, *args, **kwargs) -> str:
        super().presigned_get_url(key, filename, *args, **kwargs)
        disposition = kwargs.get('disposition', 'attachment')
        return self._url(key, f'?disposition={disposition}&filename={quote(filename or "")}')


@csrf_exempt
@bucket_cors
@xframe_options_sameorigin  # the receipt page previews a PDF in an iframe, like S3 allows
def fake_bucket(request: HttpRequest, key: str) -> HttpResponse:
    """PUT stores the body under `key` after checking the checksum header the way S3 would; GET
    returns it (`disposition=attachment` downloads, anything else shows inline)."""
    fake = storage.get_storage()
    if request.method == 'PUT':
        declared = request.headers.get('x-amz-checksum-sha256', '')
        actual = base64.b64encode(hashlib.sha256(request.body).digest()).decode()
        if declared != actual:
            return HttpResponseBadRequest('BadDigest')
        fake.seed(key, request.body)  # ty: ignore[unresolved-attribute]
        return HttpResponse(status=200)
    if request.method == 'GET':
        data = fake.objects.get(key)  # ty: ignore[unresolved-attribute]
        if data is None:
            return HttpResponse(status=404)
        content_type = (
            documents.sniff_content_type(data, allow_text=True) or 'application/octet-stream'
        )
        response = HttpResponse(data, content_type=content_type)
        if request.GET.get('disposition') == 'attachment':
            filename = request.GET.get('filename')
            response['Content-Disposition'] = (
                f'attachment; filename="{filename}"' if filename else 'attachment'
            )
        return response
    return HttpResponse(status=405)
