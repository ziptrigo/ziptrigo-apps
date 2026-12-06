"""Try auto-crop (issue #388) on local photos: the tuning tool for the prompt, the confidence
threshold and the margin.

    ./manage.py receipts_autocrop_try photo1.jpg photo2.heic --out ./crops

For each image it runs the real thing -- the sandboxed child prepares the picture the AI is shown,
the AI is asked for the receipt's four corners (`ai.AIClient.locate`) and
`image_edit.edit_from_outline` turns them into an edit -- and writes, next to nothing else:

- `<name>.crop.jpg`: the image as the AI is sent it for the reading once the edit is applied
  (`documents._normalize_image`, the same code the pipeline runs);
- `<name>.json`: the corners the model answered (as fractions of the located image), its
  orientation, confidence and the edit that was made of them.

It needs the AI configured (`OPENAI_API_KEY`, `OPENAI_RECEIPTS_MODEL`, optionally
`OPENAI_RECEIPTS_CROP_MODEL`) and **spends model calls but no credits**: it touches no account,
database row or storage. It is never used by the tests.
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.receipts.services import ai, documents, image_edit


class Command(BaseCommand):
    help = 'Run auto-crop on local image files and write the cropped result and a JSON report.'

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            'images', nargs='+', type=Path, help='Image files (JPEG, PNG, WebP, HEIC).'
        )
        parser.add_argument('--out', type=Path, required=True, help='Folder for the results.')

    def handle(self, *args, **options) -> None:
        if not ai.is_configured():
            raise CommandError(
                'The AI is not configured (OPENAI_API_KEY and OPENAI_RECEIPTS_MODEL).'
            )
        out: Path = options['out']
        out.mkdir(parents=True, exist_ok=True)
        client = ai.get_client()
        for path in options['images']:
            self._try(client, path, out)

    def _try(self, client, path: Path, out: Path) -> None:
        data = path.read_bytes()
        content_type = documents.sniff_content_type(data)
        if content_type not in documents.IMAGE_TYPES:
            self.stderr.write(f'{path.name}: not an image Receipts reads; skipped.')
            return
        located = documents.prepare_input(data, content_type, locate=True)
        jpeg = located.images[0]
        size = documents.image_dimensions(jpeg)
        if size is None:
            self.stderr.write(f'{path.name}: the image could not be read; skipped.')
            return
        width, height = size
        outline = client.locate(ai.LocateRequest(ai.ImagePart('image/jpeg', jpeg), width, height))
        report: dict = {
            'file': path.name,
            'located_size': [width, height],
            'found': outline is not None,
        }
        edit: dict | None = None
        if outline is not None:
            report['corners'] = [[corner.x, corner.y] for corner in outline.corners]
            report['orientation'] = outline.orientation
            report['touches_edge'] = outline.touches_edge.model_dump()
            report['confidence'] = outline.confidence
            edit = image_edit.edit_from_outline(width, height, outline)
        report['edit'] = edit
        (out / f'{path.stem}.json').write_text(json.dumps(report, indent=2) + '\n')
        if edit:
            (out / f'{path.stem}.crop.jpg').write_bytes(documents._normalize_image(data, edit))
            self.stdout.write(f'{path.name}: cropped ({image_edit.describe(edit)}).')
        elif outline is None:
            self.stdout.write(f'{path.name}: no receipt found (or not sure enough); left as it is.')
        elif edit is None:
            self.stdout.write(f'{path.name}: the outline was unusable; left as it is.')
        else:
            self.stdout.write(f'{path.name}: the receipt already fills the photo; left as it is.')
