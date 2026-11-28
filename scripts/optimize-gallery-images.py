#!/usr/bin/env python3
"""Generate browser-sized WebP derivatives while retaining original PNGs."""
from pathlib import Path
import hashlib
import json
import os
import tempfile

from PIL import Image, features, __version__ as pillow_version


ROOT = Path(__file__).resolve().parents[1]
QUALITY = int(os.environ.get('GALLERY_WEBP_QUALITY', '88'))
MANIFEST = ROOT / 'assets' / 'gallery-webp-manifest.json'


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    if not features.check('webp'):
        raise SystemExit('Pillow with WebP support is required.')
    sources = sorted((ROOT / 'assets' / 'templates').glob('*.png'))
    sources += sorted((ROOT / 'assets' / 'scenes').glob('*.png'))
    with tempfile.TemporaryDirectory(prefix='xiannow-gallery-webp-') as temporary:
        staging = Path(temporary)
        rendered = []
        for source in sources:
            target = staging / source.parent.name / f'{source.stem}.webp'
            target.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(source) as image:
                image.save(target, 'WEBP', quality=QUALITY, method=6, exact=True)
                with Image.open(target) as check:
                    if check.size != image.size:
                        raise RuntimeError(f'Dimension mismatch: {source}')
                    if 'A' in image.getbands() and 'A' not in check.getbands():
                        raise RuntimeError(f'Alpha channel lost: {source}')
            rendered.append((target, source.with_suffix('.webp')))
        for staged, destination in rendered:
            destination.write_bytes(staged.read_bytes())
    records = [
        {
            'source': source.relative_to(ROOT).as_posix(),
            'source_sha256': sha256(source),
            'output': source.with_suffix('.webp').relative_to(ROOT).as_posix(),
            'output_sha256': sha256(source.with_suffix('.webp')),
        }
        for source in sources
    ]
    manifest = {
        'quality': QUALITY,
        'method': 6,
        'exact_alpha': True,
        'encoder': f'Pillow {pillow_version}',
        'assets': records,
    }
    temporary_manifest = MANIFEST.with_suffix('.json.tmp')
    temporary_manifest.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    temporary_manifest.replace(MANIFEST)
    original_bytes = sum(path.stat().st_size for path in sources)
    webp_bytes = sum(destination.stat().st_size for _, destination in rendered)
    saved = 100 * (1 - webp_bytes / original_bytes)
    print(f'Generated {len(rendered)} WebP files at quality {QUALITY}: '
          f'{original_bytes / 1_000_000:.2f} MB -> {webp_bytes / 1_000_000:.2f} MB ({saved:.1f}% smaller)')


if __name__ == '__main__':
    main()
