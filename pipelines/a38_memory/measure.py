"""A38: host memory and time of one live-like 30 m v2 72 h GPU forecast run, in-process vs the GPU child (A38 switch).

Each variant runs in a fresh process like the worker (OPENBLAS_NUM_THREADS=1): scenario.run_scenario(mode=forecast,
72 h, citywide_30m_v2, cuda), forcing from the cached Open-Meteo snapshot (no network). A sampler thread keeps the
parent's private / working-set maximum per phase; the child's own peak comes from its GetProcessMemoryInfo. Output
digests (frames / flow / peak arrays) show the two variants are byte-identical. Scratch runs root, deleted after.

    python -m pipelines.a38_memory.measure [--hours 72] [--out pipelines/a38_memory/A38_MEMORY_EVIDENCE.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
SNAPSHOT = ROOT / "data/features/v3/runs/_weather/forecast_snapshot.npz"


def child(runs_root: Path, hours: int) -> dict:
    import numpy as np
    from pipelines.a25_hires.a35_forcing_memory import mem_mb
    from services.flood_engine import forcing as fm, gpu_runtime, scenario
    phase, peaks, stop = ["setup"], {}, threading.Event()

    def sample():
        while not stop.is_set():
            m = mem_mb()
            p = peaks.setdefault(phase[0], {"private_mb": 0.0, "ws_mb": 0.0})
            p["private_mb"], p["ws_mb"] = max(p["private_mb"], m["private_mb"]), max(p["ws_mb"], m["ws_mb"])
            time.sleep(0.1)
    threading.Thread(target=sample, daemon=True).start()
    child_diag = {}

    def wrap(mod, name, label, after):
        orig = getattr(mod, name)

        def w(*a, **k):
            phase[0] = label
            try:
                r = orig(*a, **k)
                if label == "solve" and hasattr(r, "diagnostics"):
                    child_diag.update(r.diagnostics.get("gpu_subprocess") or {})
                return r
            finally:
                phase[0] = after
        setattr(mod, name, w)
    from services.flood_engine import hires_torch
    wrap(scenario, "build_forcing", "forcing", "pre_solve")
    wrap(hires_torch, "warmup", "device_init", "pre_solve")
    wrap(hires_torch, "run", "solve", "post")
    wrap(gpu_runtime, "run", "solve", "post")

    def fetch(_b):
        with np.load(SNAPSHOT, allow_pickle=False) as z:
            meta = json.loads(str(z["meta"]))
            m = fm.ModelForcing(meta["model"], meta.get("label", meta["model"]), float(meta.get("nominal_km", 9.0)), meta.get("url", fm.ENDPOINT),
                                meta.get("response_sha256", ""), [str(t) for t in z["times_utc"]], z["point_lat"], z["point_lon"],
                                z["native_lat"], z["native_lon"], z["values_mm"])
        return fm.ForcingSnapshot(fetched_at=meta["fetched_at"], lattice_deg=float(meta.get("lattice_deg", fm.LATTICE_DEG)), models=[m])
    idle = mem_mb()
    t = time.perf_counter()
    doc = scenario.run_scenario(ROOT / "data/features/live/a25_static_v1", runs_root, mode="forecast", duration_hours=hours, resolution="citywide",
                                citywide_cell_m=30, citywide_grid="citywide_30m_v2", device="cuda", fetch_forecast=fetch, use_cache=False)
    wall = time.perf_counter() - t
    phase[0] = "after"
    time.sleep(0.5)
    stop.set()
    rd = runs_root / doc["run_id"]
    dig = {}
    for name in ("frames.npz", "flow.npz", "peak.npz"):
        with np.load(rd / name, allow_pickle=False) as z:
            h = hashlib.sha256()
            for k in sorted(z.files):
                h.update(k.encode())
                h.update(np.ascontiguousarray(z[k]).tobytes())
            dig[name] = h.hexdigest()
    end = mem_mb()
    return {"wall_s": round(wall, 1), "torch_in_parent": "torch" in sys.modules, "device": doc["provenance"]["device"],
            "summary": doc["summary"], "digests": dig, "parent_idle_before": idle, "parent_end": end,
            "parent_peak_private_mb": end["peak_private_mb"], "parent_phases": peaks, "child": child_diag}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=72)
    ap.add_argument("--child", choices=["0", "1"])
    ap.add_argument("--runs")
    ap.add_argument("--out", default=str(Path(__file__).parent / "A38_MEMORY_EVIDENCE.json"))
    a = ap.parse_args()
    if a.child:
        print("RESULT " + json.dumps(child(Path(a.runs), a.hours), default=str))
        return
    res = {}
    for mode in ("0", "1"):
        tmp = Path(tempfile.mkdtemp(prefix=f"a38_{mode}_", dir=str(ROOT / "data/features/simulation")))
        env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "TWINGUARD_GPU_SUBPROCESS": mode,
               "PYTHONPATH": os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")])}
        p = subprocess.run([sys.executable, "-m", "pipelines.a38_memory.measure", "--child", mode, "--runs", str(tmp), "--hours", str(a.hours)],
                           cwd=str(ROOT), env=env, capture_output=True, text=True)
        line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT ")), None)
        if not line:
            raise SystemExit(p.stderr[-3000:])
        res["in_process" if mode == "0" else "gpu_child"] = json.loads(line[7:])
        shutil.rmtree(tmp, ignore_errors=True)  # scratch runs of this measurement only
        r = res["in_process" if mode == "0" else "gpu_child"]
        print(mode, r["wall_s"], "parent peak", r["parent_peak_private_mb"], "child peak", (r["child"] or {}).get("peak_private_mb"),
              {k: v["private_mb"] for k, v in r["parent_phases"].items()}, flush=True)
    a_, b_ = res["in_process"], res["gpu_child"]
    solve_parent = b_["parent_phases"].get("solve", {}).get("private_mb", 0.0)
    doc = {"task": "A38", "run": f"scenario forecast {a.hours} h, citywide_30m_v2, cuda, cached Open-Meteo snapshot "
                                  "data/features/v3/runs/_weather/forecast_snapshot.npz, OPENBLAS_NUM_THREADS=1, fresh process each",
           "in_process": a_, "gpu_child": b_,
           "identical_outputs": a_["digests"] == b_["digests"] and a_["summary"] == b_["summary"],
           "parent_peak_private_mb": {"in_process": a_["parent_peak_private_mb"], "gpu_child": b_["parent_peak_private_mb"]},
           "child_peak_private_mb": (b_["child"] or {}).get("peak_private_mb"),
           "concurrent_upper_bound_mb": round(solve_parent + ((b_["child"] or {}).get("peak_private_mb") or 0.0), 1),
           "wall_change_pct": round(100.0 * (b_["wall_s"] - a_["wall_s"]) / a_["wall_s"], 1)}
    Path(a.out).write_text(json.dumps(doc, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: doc[k] for k in ("identical_outputs", "parent_peak_private_mb", "child_peak_private_mb", "concurrent_upper_bound_mb", "wall_change_pct")}))


if __name__ == "__main__":
    main()
