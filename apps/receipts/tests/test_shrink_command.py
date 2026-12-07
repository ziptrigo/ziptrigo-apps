"""`./manage.py receipts_shrink_try` (issue #391): the tuning tool writes into its own folder,
never touches the inputs, and reports every file."""

import io

from django.core.management import call_command

from . import shrink_samples


def test_it_writes_results_apart_and_reports_each_file(tmp_path):
    inputs = tmp_path / 'scans'
    inputs.mkdir()
    (inputs / 'clean.jpg').write_bytes(shrink_samples.clean_photo())
    (inputs / 'bilevel.png').write_bytes(shrink_samples.bilevel_png())
    (inputs / 'scan.pdf').write_bytes(shrink_samples.colour_scan_pdf())
    (inputs / 'notes.txt').write_text('not a receipt')
    before = {path.name: path.read_bytes() for path in inputs.iterdir()}
    out = tmp_path / 'out'

    stdout, stderr = io.StringIO(), io.StringIO()
    call_command(
        'receipts_shrink_try', str(inputs), '--out', str(out), stdout=stdout, stderr=stderr
    )

    assert {path.name: path.read_bytes() for path in inputs.iterdir()} == before
    assert sorted(path.name for path in out.iterdir()) == ['clean.png', 'scan.pdf']
    report = stdout.getvalue()
    assert 'clean.png  bw' in report
    assert 'scan.pdf  reencoded pdf' in report
    assert 'bilevel.png  kept original' in report
    assert 'ink ' in report and 'gap ' in report
    assert 'Total:' in report
    assert 'notes.txt: not an image or a PDF; skipped.' in stderr.getvalue()
