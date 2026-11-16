"""Export the A31 display mask (Lane A) as a static TGV3 binary for the UI (B60), until B61 serves
/v3/static/display-mask.bin.

Input:  data/features/simulation/a31_deep_cells_v1/display_mask_citywide_30m.npz (cell_class uint8, 1760 x 1370)
        data/features/live/a25_static_v1/citywide_30m/meta.json (its grid)
Output: frontend/public/tiles/a31_display_mask.bin (git-ignored)
Format: 'TGV3', uint8 version 1, uint8 kind 3 (mask), uint16 reserved, uint32 header length H, H bytes of UTF-8 JSON
        header, zero padding to a multiple of 8, then uint8 classes row-major north row first:
        0 plausible flood, 1 permanent water body, 2 river/canal channel, 3 quarry, 4 DEM artefact, 255 outside.
        The UI hides flood depth on classes 1-4.
Usage:  python tools/ui/export_display_mask.py
"""
import json
import struct
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "data/features/simulation/a31_deep_cells_v1/display_mask_citywide_30m.npz"
GRID = ROOT / "data/features/live/a25_static_v1/citywide_30m/meta.json"
OUT = ROOT / "frontend/public/tiles/a31_display_mask.bin"


def main() -> None:
    with np.load(SRC) as z:
        cls = z["cell_class"].astype(np.uint8)
        names = [str(x) for x in z["classes"]]
    grid = json.loads(GRID.read_text(encoding="utf-8"))["grid"]
    if cls.shape != (grid["rows"], grid["cols"]):
        raise SystemExit(f"mask {cls.shape} is not on the citywide_30m lattice {grid['rows']}x{grid['cols']}")
    header = {
        "format": "TGV3", "kind": "mask", "layer": "a31_display_mask", "grid": grid,
        "window": {"row0": 0, "col0": 0, "stride": 1, "rows": grid["rows"], "cols": grid["cols"]},
        "classes": {str(i): n for i, n in enumerate(names)} | {"255": "outside"},
        "hide_classes": [1, 2, 3, 4],
        "encoding": {"dtype": "uint8", "order": "row-major, north row first"},
        "source": str(SRC.relative_to(ROOT)).replace("\\", "/"),
    }
    h = json.dumps(header, separators=(",", ":")).encode("utf-8")
    head = b"TGV3" + struct.pack("<BBHI", 1, 3, 0, len(h)) + h
    head += b"\0" * (-len(head) % 8)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(head + cls.tobytes(order="C"))
    hidden = int(np.isin(cls, [1, 2, 3, 4]).sum())
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size} bytes); hidden cells {hidden} of {int((cls != 255).sum())} active")


if __name__ == "__main__":
    main()
