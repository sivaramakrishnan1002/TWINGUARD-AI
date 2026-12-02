"""A41: calibration of the drainage sink (A41-DRAIN-LC-v1) against the A39 Sentinel-1 extents.

Each experiment run drives the engine solver directly (scenario.run_scenario caps events at 72 h, and these are
experiment runs with no products):
  * forcing   = the canonical event forcing (scenario.build_forcing, event mode: 72 hourly CMA-mean values, dry after)
  * grid      = citywide_60m (calibration sweep) or citywide_30m_v2 (confirmation, the canonical grid)
  * duration  = 144.5 h from the event start, so the last frame is at the SAR pass (2015-12-06 00:31Z, 2021-11-16
                00:26Z; within 5 min), frames every 4.25 h, no flow output
  * drainage  = drainage.apply(grid, landcover, {urban_mm_h, rural_mm_h}) (0/0 = the extended baseline engine)
Scoring = A39's own scores() on the citywide_30m_v2 grid with A39's SAR rasters and masks (main score: outside
built-up land); a 60 m depth is read onto the 30 m cells it covers (row // 2, col // 2; both grids share the origin).
Each run appends one JSON line to pipelines/a41_drainage/A41_RUNS.jsonl and keeps its final-frame depth (uint16 cm)
under data/features/simulation/a41_drainage_v1/ for maps. Canonical runs are only read.

    python -m pipelines.a41_drainage.calibrate run --event 2015-12-01 --grid citywide_60m --urban 20 --rural 4
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).parent
STATIC = ROOT / "data/features/live/a25_static_v1"
CACHE = ROOT / "data/features/simulation/a41_drainage_v1"
RUNS_LOG = HERE / "A41_RUNS.jsonl"
DURATION_H, FRAME_H = 144.5, 4.25
SAR = {"2015-12-01": "2015-12-06T00:31:20Z", "2021-11-11": "2021-11-16T00:26:43Z"}


def score_on_30m(depth_cm: np.ndarray, grid_name: str, key: str) -> dict:
    from pipelines.a39_sar_validation import run as a39
    with np.load(a39.STATIC / a39.GRID / "static.npz", allow_pickle=False) as z:
        active = z["active"].astype(bool)
    with np.load(a39.MASK_V2, allow_pickle=False) as z:
        mask_v2 = z["cell_class"]
    with np.load(a39.CACHE / f"sar_{key}.npz", allow_pickle=False) as z:
        code, urban = z["code"], z["urban"].astype(bool)
    if grid_name == "citywide_60m":
        r, c = np.indices(active.shape)
        depth_cm = depth_cm[r // 2, c // 2]
    elif depth_cm.shape != active.shape:
        raise ValueError(f"cannot score grid {grid_name}")
    wet = (depth_cm != 65535) & (depth_cm >= int(round(a39.FLOOD_M * 100)))
    sar_flood = code == a39.SAR_FLOOD
    base = active & np.isin(code, [a39.SAR_DRY, a39.SAR_FLOOD]) & ~np.isin(mask_v2, [1, 2])
    return {"main_excluding_built_up": a39.scores(wet, sar_flood, base & ~urban), "including_built_up_indicative": a39.scores(wet, sar_flood, base)}


def run_one(key: str, grid_name: str, urban: float, rural: float, device: str = "cuda:0") -> dict:
    from services.flood_engine import drainage, hires_torch, scenario
    bundle = scenario.StaticBundle(STATIC, grid_name)
    forcing = scenario.build_forcing({"mode": "event", "event_key": key, "duration_hours": 72}, STATIC, bundle, CACHE / "_runs")
    p = drainage.params({"urban_mm_h": urban, "rural_mm_h": rural}) if (urban or rural) else None
    grid = drainage.apply(bundle.hires_grid(), bundle.a["landcover"], p)
    tag = f"{key}_{grid_name}_u{urban:g}_r{rural:g}"
    spill = CACHE / "_spill" / tag
    t = time.perf_counter()
    r = hires_torch.run(grid, forcing["rain_mm"], forcing["interval_s"], DURATION_H * 3600, FRAME_H * 3600, stage_m=forcing["stage_m"],
                        inflows=[], record_flow=False, device=device, spill_dir=spill)
    wall = time.perf_counter() - t
    last = np.array(r.frames_cm[-1])
    sc = score_on_30m(last, grid_name, key)
    CACHE.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(CACHE / f"last_{tag}.npz", depth_cm=last)
    import gc
    mm = getattr(r.frames_cm, "_mmap", None)
    r = None
    gc.collect()
    if mm is not None:
        try:
            mm.close()
        except (BufferError, ValueError):
            pass
    import shutil
    shutil.rmtree(spill, ignore_errors=True)  # this run's own scratch frames
    start = forcing["start"]
    rec = {"event": key, "grid": grid_name, "urban_mm_h": urban, "rural_mm_h": rural, "rule_id": drainage.RULE_ID,
           "start_utc": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "duration_h": DURATION_H, "sar_time_utc": SAR[key],
           "rain_total_mm": round(float(np.asarray(forcing["rain_mm"]).sum()), 1), "wall_s": round(wall, 1), **sc,
           "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    with open(RUNS_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    m = sc["main_excluding_built_up"]
    print(f"{tag}: CSI {m['csi']} POD {m['pod']} FAR {m['far']} bias {m['bias']} model {m['model_wet_km2']} km2 SAR {m['sar_flood_km2']} km2 ({wall:.0f} s)", flush=True)
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["run"])
    ap.add_argument("--event", required=True, choices=sorted(SAR))
    ap.add_argument("--grid", default="citywide_60m", choices=["citywide_60m", "citywide_30m_v2"])
    ap.add_argument("--urban", type=float, nargs="+", default=[0.0])
    ap.add_argument("--rural", type=float, nargs="+", default=[0.0])
    a = ap.parse_args()
    for u in a.urban:
        for rr in a.rural:
            run_one(a.event, a.grid, u, rr)


if __name__ == "__main__":
    main()
