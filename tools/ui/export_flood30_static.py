"""Export an A25 run's depth frames as raw little-endian uint16 (cm) files for the Mapbox 3D prototype.

Input:  data/features/simulation/a25_runs_v1/<run_id>/{frames.npz, run.json}
Output: <out>/meta.json (grid, frames, run summary), <out>/wetmax.bin (uint8: 1 where the cell is ever wet),
        <out>/f_<index>.bin (uint16 depth cm, north row first) for every --every-th frame plus the last frame.
Usage:  python tools/ui/export_flood30_static.py --run evt-20261114T163242Z-9ddd951d --out frontend/src/proto/generated/flood30
"""
import argparse, json
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[2]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--every", type=int, default=2)
    ap.add_argument("--wet-cm", type=int, default=4)
    a = ap.parse_args()
    d = ROOT / "data/features/simulation/a25_runs_v1" / a.run
    run = json.loads((d / "run.json").read_text())
    z = np.load(d / "frames.npz", mmap_mode="r")
    stack = z["depth_cm"]
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    n = stack.shape[0]
    idx = sorted(set(list(range(0, n, a.every)) + [n - 1]))
    wet = np.zeros(stack.shape[1:], dtype=np.uint8)
    for i in idx:
        f = np.ascontiguousarray(stack[i]).astype("<u2")
        f[f == 65535] = 0  # outside the model domain (no-data marker) -> dry
        wet |= (f >= a.wet_cm).astype(np.uint8)
        (out / f"f_{i:03d}.bin").write_bytes(f.tobytes())
    (out / "wetmax.bin").write_bytes(wet.tobytes())
    meta = {"run_id": a.run, "label": run.get("label"), "grid": run["grid"], "summary": run.get("summary"),
            "frames": [{"index": i, "valid_time_utc": run["frames"][i]["valid_time_utc"]} for i in idx], "unit": "cm", "wet_cm": a.wet_cm}
    (out / "meta.json").write_text(json.dumps(meta))
    print(f"exported {len(idx)} frames, wet cells {int(wet.sum()):,} of {wet.size:,}")


if __name__ == "__main__":
    main()
