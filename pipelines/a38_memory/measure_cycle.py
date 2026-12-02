"""A38 (OD-2026-11-30): child-process startup overhead at 60 m / 120 m and worker memory over a whole live cycle.

overhead: in one fresh process, run each case first through the GPU child (cold: torch import + CUDA init inside the
          child), then warm torch in this process and run it in-process. Overhead = child wall - warm in-process wall.
          Cases: a 60 m 72 h forecast (a live member) and a 6 h 120 m custom-rain run (stands in for a short what-if).
cycle:    a live-like cycle in a fresh process: 30 m v2 72 h headline (child, as adopted) + two 60 m 72 h members,
          with the members either warm in-process (option A) or in the child (option B). The sampler records this
          process's private / working set over the whole cycle; the child's own peaks come from its diagnostics.
Forcing: cached Open-Meteo snapshot (no network). Scratch runs root, deleted after. Memory measurement only.

    python -m pipelines.a38_memory.measure_cycle overhead|cycle [--out pipelines/a38_memory/A38_CYCLE_EVIDENCE.json]
"""
from __future__ import annotations

import argparse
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
STATIC = ROOT / "data/features/live/a25_static_v1"
OUT = Path(__file__).parent / "A38_CYCLE_EVIDENCE.json"


def _fetch(_b):
    import numpy as np
    from services.flood_engine import forcing as fm
    with np.load(SNAPSHOT, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        m = fm.ModelForcing(meta["model"], meta.get("label", meta["model"]), float(meta.get("nominal_km", 9.0)), meta.get("url", fm.ENDPOINT),
                            meta.get("response_sha256", ""), [str(t) for t in z["times_utc"]], z["point_lat"], z["point_lon"],
                            z["native_lat"], z["native_lon"], z["values_mm"])
    return fm.ForcingSnapshot(fetched_at=meta["fetched_at"], lattice_deg=float(meta.get("lattice_deg", fm.LATTICE_DEG)), models=[m])


def _run(runs: Path, kind: str, child: bool) -> dict:
    from services.flood_engine import scenario
    os.environ["TWINGUARD_GPU_SUBPROCESS"] = "1" if child else "0"
    t = time.perf_counter()
    if kind == "m60_72h":
        doc = scenario.run_scenario(STATIC, runs, mode="forecast", duration_hours=72, resolution="citywide", citywide_cell_m=60,
                                    device="cuda", fetch_forecast=_fetch, use_cache=False)
    elif kind == "h30_72h":
        doc = scenario.run_scenario(STATIC, runs, mode="forecast", duration_hours=72, resolution="citywide", citywide_cell_m=30,
                                    citywide_grid="citywide_30m_v2", device="cuda", fetch_forecast=_fetch, use_cache=False)
    else:  # c120_6h
        doc = scenario.run_scenario(STATIC, runs, mode="custom", duration_hours=6, resolution="citywide", citywide_cell_m=120, device="cuda",
                                    custom_rainfall={"start_time_utc": "2026-11-30T00:00:00Z", "interval_minutes": 60,
                                                     "values_mm": [20.0, 35.0, 15.0, 5.0, 0.0, 0.0]}, use_cache=False)
    wall = time.perf_counter() - t
    dev = doc["provenance"]["device"]
    assert str(dev["used"]).startswith("cuda") and not dev.get("fallback_reason"), dev
    return {"kind": kind, "child": child, "wall_s": round(wall, 2), "run_id": doc["run_id"], "device_used": dev["used"]}


def overhead(runs: Path) -> dict:
    from services.flood_engine import hires_torch
    out = {"cases": {}}
    for kind in ("c120_6h", "m60_72h"):
        cold_child = _run(runs, kind, True)  # the child pays torch import + CUDA init every run
        out["cases"][kind] = {"child": cold_child}
    t = time.perf_counter()
    hires_torch.warmup("cuda:0")
    out["parent_warmup_s"] = round(time.perf_counter() - t, 2)
    for kind in ("c120_6h", "m60_72h"):
        warm = _run(runs, kind, False)
        c = out["cases"][kind]
        c["warm_in_process"] = warm
        c["overhead_s"] = round(c["child"]["wall_s"] - warm["wall_s"], 2)
        c["overhead_pct"] = round(100.0 * c["overhead_s"] / warm["wall_s"], 1)
    return out


def cycle(runs: Path, members_child: bool) -> dict:
    from pipelines.a25_hires.a35_forcing_memory import mem_mb
    phase, peaks, stop, series = ["idle"], {}, threading.Event(), []

    def sample():
        t0 = time.perf_counter()
        while not stop.is_set():
            m = mem_mb()
            p = peaks.setdefault(phase[0], {"private_mb": 0.0, "ws_mb": 0.0})
            p["private_mb"], p["ws_mb"] = max(p["private_mb"], m["private_mb"]), max(p["ws_mb"], m["ws_mb"])
            series.append([round(time.perf_counter() - t0, 1), m["private_mb"], m["ws_mb"]])
            time.sleep(0.5)
    threading.Thread(target=sample, daemon=True).start()
    time.sleep(1.0)
    steps = []
    phase[0] = "headline_30m_child"
    steps.append(_run(runs, "h30_72h", True))
    for i in (1, 2):
        phase[0] = f"member{i}_60m_{'child' if members_child else 'warm_in_process'}"
        steps.append(_run(runs, "m60_72h", members_child))
    phase[0] = "after_cycle"
    time.sleep(3.0)
    stop.set()
    end = mem_mb()
    return {"members_child": members_child, "steps": steps, "cycle_wall_s": round(sum(s["wall_s"] for s in steps), 1),
            "phases": peaks, "peak_private_mb": end["peak_private_mb"], "resident_after_cycle": end,
            "torch_in_process": "torch" in sys.modules, "series_every_10s": series[::20]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["overhead", "cycle"])
    ap.add_argument("--child-mode")
    ap.add_argument("--runs")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    if a.child_mode:
        runs = Path(a.runs)
        res = overhead(runs) if a.child_mode == "overhead" else cycle(runs, a.child_mode == "cycle_child")
        print("RESULT " + json.dumps(res, default=str))
        return
    doc = json.loads(Path(a.out).read_text(encoding="utf-8")) if Path(a.out).exists() else {"task": "A38", "decision": "OD-2026-11-30"}
    modes = ["overhead"] if a.what == "overhead" else ["cycle_warm", "cycle_child"]
    for mode in modes:
        tmp = Path(tempfile.mkdtemp(prefix=f"a38_{mode}_", dir=str(ROOT / "data/features/simulation")))
        env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "PYTHONPATH": os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")])}
        p = subprocess.run([sys.executable, "-m", "pipelines.a38_memory.measure_cycle", a.what, "--child-mode", mode, "--runs", str(tmp)],
                           cwd=str(ROOT), env=env, capture_output=True, text=True)
        shutil.rmtree(tmp, ignore_errors=True)  # scratch runs of this measurement only
        line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT ")), None)
        if not line:
            raise SystemExit(p.stderr[-3000:])
        doc[mode] = json.loads(line[7:])
        print(mode, json.dumps({k: v for k, v in doc[mode].items() if k != "series_every_10s"})[:1500], flush=True)
    Path(a.out).write_text(json.dumps(doc, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
