"""A38 probe: host private memory of a fresh process at each stage of a short 30 m v2 GPU solve.

Stages: python+numpy -> import torch -> CUDA context -> static bundle -> solve 1 -> solve 2 -> empty_cache.
Variant through the environment (set by the caller): CUDA_MODULE_LOADING, TWINGUARD_CUDA_GRAPH, OPENBLAS_NUM_THREADS.
Prints one JSON line. A memory measurement only: the 2 h solves are not science runs and nothing is written.

    python -m pipelines.a38_memory.probe [--hours 2]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main() -> None:
    from pipelines.a25_hires.a35_forcing_memory import mem_mb
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=2.0)
    a = ap.parse_args()
    out = {"env": {k: os.environ.get(k) for k in ("CUDA_MODULE_LOADING", "TWINGUARD_CUDA_GRAPH", "OPENBLAS_NUM_THREADS")}, "stages": []}

    def mark(name, **extra):
        m = mem_mb()
        out["stages"].append({"stage": name, "private_mb": m["private_mb"], "ws_mb": m["ws_mb"], **extra})

    import numpy as np
    mark("python+numpy")
    import torch
    mark("import torch")
    from services.flood_engine import hires_torch, scenario
    hires_torch.warmup("cuda")
    mark("cuda context")
    b = scenario.StaticBundle(ROOT / "data/features/live/a25_static_v1", "citywide_30m_v2")
    g = b.hires_grid()
    mark("bundle")
    for i in (1, 2):
        t = time.perf_counter()
        r = hires_torch.run(g, np.array([5.0, 3.0, 1.0]), 3600, a.hours * 3600, 1800)
        mark(f"solve {i}", seconds=round(time.perf_counter() - t, 1), kernel_mode=r.diagnostics.get("kernel_mode"),
             frames_sha256=__import__("hashlib").sha256(np.ascontiguousarray(r.frames_cm).tobytes()).hexdigest()[:16])
        del r
    torch.cuda.empty_cache()
    mark("empty_cache")
    out["peak_private_mb"] = mem_mb()["peak_private_mb"]
    print("RESULT " + json.dumps(out))


if __name__ == "__main__":
    main()
