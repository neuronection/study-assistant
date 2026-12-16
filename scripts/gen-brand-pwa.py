#!/usr/bin/env python3
"""Derive deterministic brand raster icons from the approved canonical 512 px render.

Canonical source: assets/icon-512.png (approved study-assistant study-512.png).
Outputs:
  assets/icon-192.png                    LANCZOS resize to 192x192
  frontend/public/icon-maskable-512.png  512x512 opaque RGB, approved mark
                                         scaled to 0.64 and centered on the
                                         approved study navy #172f44

Requires Python 3 and Pillow (install with `pip install Pillow`; the repo
`.venv` or the system interpreter both work). Run via scripts/sync-brand.sh,
or directly:

  python3 scripts/gen-brand-pwa.py           # write derived icons
  python3 scripts/gen-brand-pwa.py --check   # verify without writing
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "assets" / "icon-512.png"
OUT_DIR = ROOT / "frontend" / "public"
ICON_192 = ROOT / "assets" / "icon-192.png"
ICON_MASKABLE_512 = OUT_DIR / "icon-maskable-512.png"

# Approved study palette / PWA maskable recipe.
MASKABLE_BACKGROUND = (0x17, 0x2F, 0x44)  # #172f44
MASKABLE_SCALE = 0.64
MASKABLE_SIZE = 512
LANCZOS = Image.Resampling.LANCZOS


def _load_source() -> Image.Image:
    if not SOURCE.is_file():
        raise SystemExit(f"gen-brand-pwa: missing canonical source {SOURCE.relative_to(ROOT)}")
    with Image.open(SOURCE) as image:
        if image.size != (512, 512):
            raise SystemExit(
                f"gen-brand-pwa: {SOURCE.relative_to(ROOT)} must be 512x512, "
                f"got {image.size[0]}x{image.size[1]}"
            )
        return image.convert("RGBA")


def render_icon_192(source: Image.Image) -> Image.Image:
    return source.resize((192, 192), LANCZOS)


def render_maskable_512(source: Image.Image) -> Image.Image:
    mark_size = round(MASKABLE_SIZE * MASKABLE_SCALE)
    offset = (MASKABLE_SIZE - mark_size) // 2
    canvas = Image.new("RGBA", (MASKABLE_SIZE, MASKABLE_SIZE), (*MASKABLE_BACKGROUND, 255))
    mark = source.resize((mark_size, mark_size), LANCZOS)
    canvas.alpha_composite(mark, (offset, offset))
    return canvas.convert("RGB")


def _encode_png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def expected_outputs() -> dict[Path, tuple[bytes, tuple[int, int], str]]:
    source = _load_source()
    return {
        ICON_192: (_encode_png(render_icon_192(source)), (192, 192), "RGBA"),
        ICON_MASKABLE_512: (
            _encode_png(render_maskable_512(source)),
            (512, 512),
            "RGB",
        ),
    }


def _check_outputs() -> int:
    failures: list[str] = []
    for path, (expected_bytes, expected_size, expected_mode) in expected_outputs().items():
        rel = path.relative_to(ROOT)
        if not path.is_file():
            failures.append(f"missing {rel}")
            continue
        actual_bytes = path.read_bytes()
        if actual_bytes != expected_bytes:
            failures.append(f"out of date {rel} (run scripts/sync-brand.sh)")
            continue
        with Image.open(path) as image:
            if image.size != expected_size:
                failures.append(f"wrong dimensions {rel}: {image.size}")
            elif image.mode != expected_mode:
                failures.append(f"wrong mode {rel}: {image.mode}")
            else:
                print(f"sync-brand: OK {rel}")
    if failures:
        for failure in failures:
            print(f"sync-brand: {failure}", file=sys.stderr)
        return 1
    return 0


def _write_outputs() -> int:
    for path, (data, _size, _mode) in expected_outputs().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        print(f"sync-brand: assets/icon-512.png -> {path.relative_to(ROOT)} (derived)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic PWA brand icons.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify derived files match the deterministic output without writing",
    )
    args = parser.parse_args()
    return _check_outputs() if args.check else _write_outputs()


if __name__ == "__main__":
    raise SystemExit(main())
