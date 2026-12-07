"""Try shrinking (issue #391) on local files: the tuning tool for the black-and-white thresholds.

    ./manage.py receipts_shrink_try scans/ photo.jpg invoice.pdf --out ./shrunk

For every image or PDF given (folders are walked), it runs the real shrink -- the sandboxed child
and `shrink_engine`, exactly what a stored receipt goes through, without a crop -- and writes the
result into `--out`, **never touching the inputs**. Then it prints one line per file: the output
path, what was done (black and white, grayscale, color, scanned PDF re-encoded, PDF optimized, or
kept as it was), the old and new size, and the legibility numbers the black-and-white decision
read (ink coverage and the paper-ink gap). Files it could not read are listed with the error and
skipped. It touches no account, database row or storage.

The legibility check is a heuristic: run this on 20-30 real scans, faint thermal prints included,
look at every output, and tune the constants of `apps/receipts/services/shrink_engine.py`
(`MIN_PAPER_INK_GAP`, `ADAPTIVE_OFFSET`, `INK_COVER_MAX`, `DARK_INK_FRACTION` first).
"""

from pathlib import Path

from django.core.management.base import BaseCommand

from apps.receipts.services import documents, shrink_engine

_WHAT = {
    shrink_engine.BW: 'bw',
    shrink_engine.GRAY: 'gray',
    shrink_engine.COLOUR: 'color',
    shrink_engine.PDF_REENCODED: 'reencoded pdf',
    shrink_engine.PDF_LOSSLESS: 'lossless pdf',
    shrink_engine.KEPT: 'kept original',
}
_EXTENSIONS = {shrink_engine.PNG: '.png', shrink_engine.JPEG: '.jpg', shrink_engine.PDF: '.pdf'}


def _files(paths: list[Path]) -> list[Path]:
    found: list[Path] = []
    for path in paths:
        if path.is_dir():
            found.extend(sorted(p for p in path.rglob('*') if p.is_file()))
        else:
            found.append(path)
    return found


class Command(BaseCommand):
    help = 'Shrink local images and PDFs into a separate folder and report what was done.'

    def add_arguments(self, parser) -> None:
        parser.add_argument('paths', nargs='+', type=Path, help='Files or folders.')
        parser.add_argument('--out', type=Path, required=True, help='Folder for the results.')

    def handle(self, *args, **options) -> None:
        out: Path = options['out'].resolve()
        out.mkdir(parents=True, exist_ok=True)
        total_before = total_after = 0
        for path in _files(options['paths']):
            if path.resolve().parent == out:
                continue  # never read what an earlier run wrote
            before, after = self._try(path, out)
            total_before += before
            total_after += after
        if total_before:
            saved = 1 - total_after / total_before
            self.stdout.write(
                f'Total: {total_before:,} -> {total_after:,} bytes ({saved:.0%} saved)'
            )

    def _try(self, path: Path, out: Path) -> tuple[int, int]:
        data = path.read_bytes()
        content_type = documents.sniff_content_type(data)
        if content_type not in documents.IMAGE_TYPES | {documents.PDF}:
            self.stderr.write(f'{path}: not an image or a PDF; skipped.')
            return 0, 0
        try:
            prepared = documents.prepare_input(data, content_type, shrink=True)
        except documents.DocumentError as exc:
            self.stderr.write(f'{path}: {type(exc).__name__}: {exc}; kept the original.')
            return len(data), len(data)
        meta = prepared.shrunk or {}
        kind = meta.get('kind', shrink_engine.KEPT)
        metrics = meta.get('metrics') or {}
        if prepared.images:
            target = out / f'{path.stem}{_EXTENSIONS.get(meta.get("content_type"), "")}'
            target.write_bytes(prepared.images[0])
            new_size = len(prepared.images[0])
        else:
            target = path
            new_size = len(data)
        numbers = ''
        if 'ink_cover' in metrics:
            gap = metrics.get('gap')
            numbers = f'  ink {metrics["ink_cover"]:.1%}, gap {gap if gap is not None else "-"}'
        self.stdout.write(
            f'{target}  {_WHAT.get(kind, kind)}  {len(data):,} -> {new_size:,} bytes{numbers}'
        )
        return len(data), new_size
