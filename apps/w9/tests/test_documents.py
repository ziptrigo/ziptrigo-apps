"""`services.documents`: preparing a W-9 for the AI, in-process (what the unit tests run) and in the
child process under a resource budget (a few real children, a few tenths of a second each). The
module is a trimmed copy of Receipts', so this covers what a W-9 needs of it: images (HEIC
included), PDFs (text *and* pages), and the two kinds of failure."""

import logging
import subprocess
import sys

import pytest

from apps.receipts.tests import samples

from ..services import documents


class TestImages:
    def test_a_jpeg_becomes_one_jpeg_with_no_preview(self):
        prepared = documents.prepare_input(samples.jpeg_bytes(), documents.JPEG)

        assert len(prepared.images) == 1
        assert prepared.preview_jpeg is None
        assert prepared.text == ''

    def test_a_heic_is_converted_and_the_jpeg_is_also_the_preview(self):
        prepared = documents.prepare_input(samples.heic_bytes(), documents.HEIC)

        assert prepared.preview_jpeg is not None
        assert prepared.images == [prepared.preview_jpeg]
        assert prepared.preview_jpeg.startswith(b'\xff\xd8\xff')

    def test_a_large_image_is_downscaled(self):
        import io

        from PIL import Image

        prepared = documents.prepare_input(samples.jpeg_bytes((5000, 3000)), documents.JPEG)

        with Image.open(io.BytesIO(prepared.images[0])) as image:
            assert max(image.size) <= documents.MAX_IMAGE_SIDE_PX

    def test_a_corrupt_image_is_unreadable(self):
        with pytest.raises(documents.UnreadableDocumentError):
            documents.prepare_input(b'\xff\xd8\xff garbage', documents.JPEG)

    def test_an_image_claiming_too_many_pixels_is_refused_before_decoding(self, monkeypatch):
        monkeypatch.setattr(documents, 'MAX_IMAGE_PIXELS', 100)

        with pytest.raises(documents.DocumentTooComplexError):
            documents.prepare_input(samples.jpeg_bytes(), documents.JPEG)


class TestAnImageEditInTheRequestIsIgnored:
    """The child's request is shared with Receipts' copy of the runner, whose requests may carry a
    crop and a rotation of an image; W-9 Tracker never sends one, and one that arrives is not
    applied (a W-9 is read as it was uploaded)."""

    @staticmethod
    def reply(**extra) -> dict:
        import json

        header = {
            'content_type': documents.JPEG,
            'max_pdf_pages': 3,
            'memory_mb': 1000,
            'cpu_seconds': 10,
        } | extra
        return documents._handle_request(
            json.dumps(header).encode() + b'\n' + samples.jpeg_bytes((200, 100))
        )

    @staticmethod
    def size(reply: dict):
        import base64
        import io

        from PIL import Image

        return Image.open(io.BytesIO(base64.b64decode(reply['ok']['images'][0]))).size

    def test_a_request_with_an_image_edit_gives_the_plain_image(self):
        edit = {'quarter': 1, 'fine': 12.0, 'crop': [0, 0, 0.5, 0.5]}

        assert self.size(self.reply(image_edit=edit)) == self.size(self.reply()) == (200, 100)

    def test_in_process_too(self):
        prepared = documents._prepare_guarded(
            samples.jpeg_bytes((200, 100)),
            documents.JPEG,
            image_edit={'quarter': 1, 'fine': 0, 'crop': [0, 0, 1, 1]},
        )

        assert prepared == documents._prepare_unsandboxed(
            samples.jpeg_bytes((200, 100)), documents.JPEG
        )


class TestPdf:
    def test_a_pdf_sends_its_text_and_its_pages(self):
        prepared = documents.prepare_input(
            samples.text_pdf_bytes('Form W-9 Request for Taxpayer Identification Number'),
            documents.PDF,
        )

        # Not "text or scan": a W-9's checkboxes and handwriting are not text.
        assert 'Request for Taxpayer' in prepared.text
        assert len(prepared.images) == 1
        assert prepared.preview_jpeg is None

    def test_a_scanned_pdf_is_rendered_to_images(self):
        prepared = documents.prepare_input(samples.scanned_pdf_bytes(), documents.PDF)

        assert prepared.text == ''
        assert len(prepared.images) == 1

    def test_only_the_first_pages_are_rendered(self):
        import io

        from PIL import Image

        pages = [Image.new('RGB', (200, 300), 'white') for _ in range(5)]
        buffer = io.BytesIO()
        pages[0].save(buffer, 'PDF', save_all=True, append_images=pages[1:])

        assert len(documents.prepare_input(buffer.getvalue(), documents.PDF).images) == 3
        assert (
            len(documents.prepare_input(buffer.getvalue(), documents.PDF, max_pdf_pages=2).images)
            == 2
        )

    def test_a_broken_pdf_is_unreadable(self):
        with pytest.raises(documents.UnreadableDocumentError):
            documents.prepare_input(b'%PDF-1.4\nthis is not a pdf', documents.PDF)

    def test_a_stream_that_inflates_far_beyond_a_form_is_too_complex(self):
        with pytest.raises(documents.DocumentTooComplexError):
            documents.prepare_input(samples.inflating_pdf_bytes(8_000_000), documents.PDF)

    def test_an_absurd_page_size_is_refused(self):
        with pytest.raises(documents.DocumentTooComplexError):
            documents._render_scale(20_000, 100)


def test_an_unsupported_type_is_refused():
    with pytest.raises(documents.UnsupportedDocumentError):
        documents.prepare_input(b'PK\x03\x04', 'application/zip')
    with pytest.raises(documents.UnsupportedDocumentError):
        documents.prepare_input(b'<html></html>', 'text/html')  # an email body is not a W-9


class TestMapping:
    """`_prepare_guarded` decides, in one place, what a library throwing means (in the child and in
    process alike)."""

    def test_a_memory_error_is_over_the_budget(self, monkeypatch):
        def boom(*args, **kwargs):
            raise MemoryError

        monkeypatch.setattr(documents, '_prepare_unsandboxed', boom)

        with pytest.raises(documents.DocumentTooComplexError):
            documents.prepare_input(b'x', documents.PDF)

    def test_an_error_caused_by_a_memory_error_is_over_the_budget(self, monkeypatch):
        def boom(*args, **kwargs):
            try:
                raise MemoryError
            except MemoryError as exc:
                raise documents.UnreadableDocumentError('could not be read') from exc

        monkeypatch.setattr(documents, '_prepare_unsandboxed', boom)

        with pytest.raises(documents.DocumentTooComplexError):
            documents.prepare_input(b'x', documents.PDF)

    def test_a_library_that_cannot_be_imported_is_not_the_files_fault(self, monkeypatch):
        def boom(*args, **kwargs):
            raise ImportError('no pdfium')

        monkeypatch.setattr(documents, '_prepare_unsandboxed', boom)

        with pytest.raises(documents.DocumentChildError) as caught:
            documents.prepare_input(b'x', documents.PDF)
        assert not isinstance(caught.value, documents.UnreadableDocumentError)

    def test_an_unforeseen_error_is_taken_to_be_the_files(self, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError('who knows')

        monkeypatch.setattr(documents, '_prepare_unsandboxed', boom)

        with pytest.raises(documents.UnreadableDocumentError) as caught:
            documents.prepare_input(b'x', documents.PDF)
        assert not isinstance(caught.value, documents.DocumentTooComplexError)


class TestChildProcess:
    @pytest.fixture
    def sandbox(self, settings):
        settings.W9_DOCUMENT_SANDBOX = True
        return settings

    @staticmethod
    def run_command(code: str, *, timeout: float = 20):
        """`_prepare_in_child` with the child replaced by `python -c <code>`."""
        return documents._prepare_in_child(
            b'data',
            documents.PDF,
            max_pdf_pages=3,
            memory_mb=64,
            cpu_seconds=10,
            timeout=timeout,
            command=[sys.executable, '-c', code],
        )

    @pytest.mark.parametrize(
        ('data', 'content_type'),
        [
            (samples.text_pdf_bytes(), documents.PDF),
            (samples.scanned_pdf_bytes(), documents.PDF),
            (samples.jpeg_bytes(), documents.JPEG),
            (samples.heic_bytes(), documents.HEIC),
        ],
        ids=['text pdf', 'scanned pdf', 'jpeg', 'heic'],
    )
    def test_the_child_answers_what_the_work_in_process_gives(self, sandbox, data, content_type):
        expected = documents._prepare_unsandboxed(data, content_type)

        prepared = documents.prepare_input(data, content_type)

        assert prepared == expected
        assert (prepared.preview_jpeg is not None) == (content_type == documents.HEIC)

    def test_the_sandbox_is_off_when_the_setting_says_so(self, settings, monkeypatch):
        settings.W9_DOCUMENT_SANDBOX = False
        monkeypatch.setattr(
            subprocess, 'run', lambda *a, **k: pytest.fail('should not start a process')
        )

        assert len(documents.prepare_input(samples.jpeg_bytes(), documents.JPEG).images) == 1

    def test_an_unsupported_type_is_refused_without_starting_a_child(self, sandbox, monkeypatch):
        monkeypatch.setattr(
            subprocess, 'run', lambda *a, **k: pytest.fail('should not start a process')
        )

        with pytest.raises(documents.UnsupportedDocumentError):
            documents.prepare_input(b'PK\x03\x04', 'application/zip')

    def test_a_files_own_errors_come_back_as_the_same_errors(self, sandbox):
        with pytest.raises(documents.UnreadableDocumentError) as caught:
            documents.prepare_input(b'%PDF-1.4\nthis is not a pdf', documents.PDF)
        assert not isinstance(caught.value, documents.DocumentTooComplexError)

    def test_the_per_stream_cap_comes_back_as_too_complex(self, sandbox):
        with pytest.raises(documents.DocumentTooComplexError):
            documents.prepare_input(samples.inflating_pdf_bytes(8_000_000), documents.PDF)

    def test_the_child_gets_no_secrets(self, monkeypatch):
        monkeypatch.setenv('OPENAI_API_KEY', 'sk-secret')
        monkeypatch.setenv('SECRET_KEY', 'django-secret')
        seen = {}

        def fake_run(command, **kwargs):
            seen.update(kwargs['env'])
            raise OSError('stop here')

        monkeypatch.setattr(subprocess, 'run', fake_run)

        with pytest.raises(documents.DocumentChildError):
            self.run_command('pass')

        assert 'OPENAI_API_KEY' not in seen
        assert 'SECRET_KEY' not in seen

    @pytest.mark.parametrize(
        'code',
        [
            'import os, signal; os.kill(os.getpid(), signal.SIGABRT)',
            'import os, signal; os.kill(os.getpid(), signal.SIGSEGV)',
            'import os, signal; os.kill(os.getpid(), signal.SIGXCPU)',
            'import json; print(json.dumps({"error": "too_complex", "message": "big"}))',
            # exit 127 *after* announcing it started: the loader giving up on a full address space
            'import os, sys; sys.stdout.write("#started\\n"); sys.stdout.flush(); os._exit(127)',
        ],
        ids=['SIGABRT', 'SIGSEGV', 'SIGXCPU', 'says too_complex', 'exit 127 once started'],
    )
    def test_a_child_that_ends_over_its_budget_is_too_complex(self, code, caplog):
        with caplog.at_level(logging.WARNING), pytest.raises(documents.DocumentTooComplexError):
            self.run_command(code)

        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    @pytest.mark.parametrize(
        'code',
        [
            'import os; os._exit(3)',
            'import os; os._exit(127)',  # before the marker: a broken install
            'import os, signal; os.kill(os.getpid(), signal.SIGKILL)',  # the OOM killer
            'import os, signal; os.kill(os.getpid(), signal.SIGTERM)',
            'pass',  # no answer at all
            'print("not json")',
            'print(\'{"ok": {"text": 1}}\')',
            'import json; print(json.dumps({"error": "failed", "message": "ImportError"}))',
        ],
        ids=[
            'exit 3',
            'exit 127 not started',
            'SIGKILL (OOM killer)',
            'SIGTERM',
            'no output',
            'not json',
            'bad ok',
            'says failed',
        ],
    )
    def test_a_child_that_says_nothing_about_the_file_is_retried(self, code, caplog):
        with (
            caplog.at_level(logging.WARNING),
            pytest.raises(documents.DocumentChildError) as caught,
        ):
            self.run_command(code)

        assert not isinstance(caught.value, documents.UnreadableDocumentError)
        [record] = [r for r in caplog.records if r.name == documents.logger.name]
        assert record.levelno == logging.ERROR

    def test_a_child_still_running_at_the_deadline_is_killed_and_retried(self):
        with pytest.raises(documents.DocumentChildError, match='too long'):
            self.run_command('import time; time.sleep(30)', timeout=1)

    def test_the_log_never_holds_what_the_child_wrote(self, caplog):
        code = (
            'import os, signal, sys\n'
            'sys.stderr.write("FILE-DERIVED SECRET TEXT " * 100)\n'
            'sys.stderr.flush()\n'
            'os.kill(os.getpid(), signal.SIGSEGV)\n'
        )
        with caplog.at_level(logging.DEBUG), pytest.raises(documents.DocumentTooComplexError):
            self.run_command(code)

        assert 'FILE-DERIVED' not in caplog.text
