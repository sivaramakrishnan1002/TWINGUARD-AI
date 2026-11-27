"""A36: memory and latency of products.flow_frame on a real flow sidecar, whole-array cache vs per-frame streaming.

Each variant runs in its own subprocess (Windows GetProcessMemoryInfo peaks). Read-only on the run directory.

    python pipelines/a25_hires/a36_flow_memory.py <runs_root> <run_id> [--out pipelines/a25_hires/A36_FLOW_MEMORY.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def child(runs_root: str, run_id: str, variant: str) -> dict:
    from pipelines.a25_hires.a35_forcing_memory import mem_mb
    from services.flood_engine import products
    if variant == "cached":
        products.FLOW_CACHE_MAX_BYTES = 1 << 62  # pre-A36 behaviour: always decompress the whole sidecar
    else:
        products.FLOW_CACHE_MAX_BYTES = 0
    n = len(products._run(Path(runs_root), run_id)["frames"])
    before = mem_mb()
    out, h = [], hashlib.sha256()
    for k in (0, n // 2, n - 1, n - 1):
        t = time.perf_counter()
        body = products.flow_frame(Path(runs_root), run_id, k, stride=1)
        out.append({"frame": k, "seconds": round(time.perf_counter() - t, 2)})
        h.update(json.dumps(body, sort_keys=True).encode())
    after = mem_mb()
    return {"variant": variant, "frames_total": n, "requests": out, "body_sha256": h.hexdigest(),
            "private_increase_mb": round(after["private_mb"] - before["private_mb"], 1),
            "peak_private_increase_mb": round(after["peak_private_mb"] - before["private_mb"], 1),
            "peak_ws_mb": after["peak_ws_mb"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs_root")
    ap.add_argument("run_id")
    ap.add_argument("--child")
    ap.add_argument("--out", default=str(ROOT / "pipelines/a25_hires/A36_FLOW_MEMORY.json"))
    a = ap.parse_args()
    if a.child:
        print("RESULT " + json.dumps(child(a.runs_root, a.run_id, a.child)))
        return
    res = {}
    for v in ("cached", "streamed"):
        p = subprocess.run([sys.executable, __file__, a.runs_root, a.run_id, "--child", v], capture_output=True, text=True, check=True)
        res[v] = json.loads(next(x for x in p.stdout.splitlines() if x.startswith("RESULT "))[7:])
    from services.flood_engine import products
    path = Path(a.runs_root) / a.run_id / "flow.npz"
    st = path.stat()
    doc = {"task": "A36", "run_id": a.run_id, "flow_npz_bytes": st.st_size,
           "decompressed_uvw_bytes": products._flow_decompressed_bytes(str(path), st.st_mtime_ns, st.st_size),
           "requests": "flow_frame stride 1: first, middle, last, last again (cache hit)", **res,
           "identical_bodies": res["cached"]["body_sha256"] == res["streamed"]["body_sha256"]}
    Path(a.out).write_text(json.dumps(doc, indent=2), encoding="utf-8")
    print(json.dumps({k: doc[k] for k in ("decompressed_uvw_bytes", "identical_bodies")}),
          {v: (res[v]["peak_private_increase_mb"], res[v]["private_increase_mb"], [r["seconds"] for r in res[v]["requests"]]) for v in res})


if __name__ == "__main__":
    main()
