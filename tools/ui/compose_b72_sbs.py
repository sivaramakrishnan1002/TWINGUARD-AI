"""B72: side-by-side WebP of each owner reference tile (3x3 grid image) next to the matching 1920x1080 capture.

Usage: .venv/Scripts/python.exe tools/ui/compose_b72_sbs.py <captures_dir> <out_dir>
  captures_dir holds 01_overview.png ... 09_twin.png from tools/ui/capture_9tabs.mjs
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
REF = ROOT / "docs/ui/reference_images/owner_9tab_reference_20261118.webp"
NAMES = ["overview", "forecast", "simulation", "wards", "routing", "emergency", "what-if", "reservoirs", "twin"]


def tile_edges(ref: Image.Image) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """The reference grid is split by white separator lines (not equal thirds): find them and return the 3 row and
    3 column spans between them."""
    g = ref.convert("L")
    w, h = g.size
    px = g.load()
    def spans(n: int, mean_at) -> list[tuple[int, int]]:
        bright = [i for i in range(n) if mean_at(i) > 200]
        cuts: list[tuple[int, int]] = []
        for i in bright:
            if cuts and i - cuts[-1][1] <= 1:
                cuts[-1] = (cuts[-1][0], i)
            else:
                cuts.append((i, i))
        edges = [0] + [x for a, b in cuts for x in (a, b + 1)] + [n]
        out = [(edges[k], edges[k + 1]) for k in range(0, len(edges), 2)]
        return out if len(out) == 3 else [(round(n * k / 3), round(n * (k + 1) / 3)) for k in range(3)]
    rows = spans(h, lambda y: sum(px[x, y] for x in range(0, w, 4)) / len(range(0, w, 4)))
    cols = spans(w, lambda x: sum(px[x, y] for y in range(0, h, 4)) / len(range(0, h, 4)))
    return rows, cols


def main() -> None:
    cap = Path(sys.argv[1])
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    ref = Image.open(REF).convert("RGB")
    rows, cols = tile_edges(ref)
    for i, name in enumerate(NAMES):
        r, c = divmod(i, 3)
        tile = ref.crop((cols[c][0], rows[r][0], cols[c][1], rows[r][1]))
        shot = Image.open(cap / f"{i + 1:02d}_{name}.png").convert("RGB")
        h = 1080
        tile = tile.resize((round(tile.width * h / tile.height), h), Image.LANCZOS)
        shot = shot.resize((round(shot.width * h / shot.height), h), Image.LANCZOS)
        sbs = Image.new("RGB", (tile.width + shot.width + 24, h + 44), (4, 13, 22))
        sbs.paste(tile, (0, 44))
        sbs.paste(shot, (tile.width + 24, 44))
        d = ImageDraw.Draw(sbs)
        d.text((12, 12), f"Reference (owner, 2026-11-18) - tab {i + 1}", fill=(166, 196, 214))
        d.text((tile.width + 36, 12), f"TwinGuard B72 build - tab {i + 1} ({name}), real /v3 data", fill=(166, 196, 214))
        sbs.save(out / f"{i + 1:02d}_{name}_vs_reference.webp", "WEBP", quality=80)
        shot.save(out / f"{i + 1:02d}_{name}.webp", "WEBP", quality=82)
        print(name, sbs.size)


if __name__ == "__main__":
    main()
