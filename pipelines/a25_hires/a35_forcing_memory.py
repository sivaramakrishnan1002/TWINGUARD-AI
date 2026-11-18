"""A35: host-memory measurement of the forecast-forcing phase on the citywide 30 m v2 grid (CPU only, no network).

Compares the pre-A35 path (one float64 [hours x grid] field per model, then select) with forcing.grid_fields
(lazy LatticeRain: [hours x lattice points] table + per-cell index). Each variant runs in its own subprocess; peak private commit and
peak working set come from Windows GetProcessMemoryInfo (exact peaks, no sampling). The forcing is the cached
Open-Meteo snapshot replicated into three models, as in a live cycle (ECMWF, UKMO, ICON); only memory and output
identity are measured, no science output is produced.

    python pipelines/a25_hires/a35_forcing_memory.py [--out docs/.../A35_FORCING_MEMORY.json]
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import subprocess
import sys
import time
import warnings
from ctypes import wintypes
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
STATIC = ROOT / "data/features/live/a25_static_v1"
SNAPSHOT = ROOT / "data/features/v3/runs/_weather/forecast_snapshot.npz"
GRID = "citywide_30m_v2"


class _PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


def mem_mb() -> dict:
    c = _PMC()
    c.cb = ctypes.sizeof(c)
    k32 = ctypes.WinDLL("kernel32")
    psapi = ctypes.WinDLL("psapi")
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
    psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    mb = lambda v: round(v / 2**20, 1)  # noqa: E731
    return {"private_mb": mb(c.PrivateUsage), "peak_private_mb": mb(c.PeakPagefileUsage),
            "ws_mb": mb(c.WorkingSetSize), "peak_ws_mb": mb(c.PeakWorkingSetSize)}


def _models(n: int = 3):
    from services.flood_engine import forcing as fm
    with np.load(SNAPSHOT, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        base = dict(times_utc=[str(t) for t in z["times_utc"]], point_lat=z["point_lat"], point_lon=z["point_lon"],
                    native_lat=z["native_lat"], native_lon=z["native_lon"], values_mm=np.asarray(z["values_mm"], np.float64))
    out = []
    for i, name in enumerate(("ecmwf_ifs", "ukmo_seamless", "icon_seamless")[:n]):
        out.append(fm.ModelForcing(name, name, 9.0, "", f"{meta.get('response_sha256', '')}-{i}",
                                   **{**base, "values_mm": base["values_mm"] * (1.0 + 0.1 * i)}))
    return out, meta.get("fetched_at")


def child(variant: str, n_models: int) -> dict:
    from services.flood_engine import forcing as fm
    from services.flood_engine.scenario import StaticBundle
    bundle = StaticBundle(STATIC, GRID)
    a = bundle.a
    mask = a["active"] | a["boundary"]
    models, _ = _models(n_models)
    lat, lon = a["cell_lat"].astype(float), a["cell_lon"].astype(float)
    before = mem_mb()
    t = time.perf_counter()
    if variant == "old":
        fields, stats = [], []
        for m in models:
            fld = fm.map_to_grid(m, lat, lon, mask)[fm.PAST_HOURS:]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                stats.append((float(np.isfinite(fld[:, a["active"]]).all(axis=0).mean()),
                              float(np.nanmean(np.nansum(fld, axis=0)[a["active"]]))))
            fields.append(fld)
        field = fields[0]
        field = np.where(np.isfinite(field), field, 0.0)
        rain = field.astype(np.float32)
        digest = hashlib.sha256(np.ascontiguousarray(rain, np.float32).tobytes()).hexdigest()
    else:
        rain, stats, _ = fm.grid_fields(models, lat, lon, mask, a["active"], fm.PAST_HOURS, 0)
        h = hashlib.sha256()  # frame by frame: same bytes as the dense field, never materialised
        for fr in rain.iter_frames():
            h.update(memoryview(fr).cast("B"))
        digest = h.hexdigest()
    after = mem_mb()
    return {"variant": variant, "seconds": round(time.perf_counter() - t, 1), "grid_shape": list(mask.shape),
            "hours": int(rain.shape[0]), "models": len(models), "before": before, "after": after,
            "phase_peak_private_increase_mb": round(after["peak_private_mb"] - before["private_mb"], 1),
            "rain_field_mb": round(rain.nbytes / 2**20, 1), "rain_sha256": digest,
            "stats": [[c, s] for c, s in stats]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--child")
    ap.add_argument("--models", type=int, default=3)
    ap.add_argument("--out", default=str(ROOT / "pipelines/a25_hires/A35_FORCING_MEMORY.json"))
    args = ap.parse_args()
    if args.child:
        print(json.dumps(child(args.child, args.models)))
        return
    _, fetched = _models()
    doc = {"task": "A35", "phase": "forecast forcing build (scenario.build_forcing, mode=forecast)", "grid": GRID,
           "forcing": f"cached Open-Meteo snapshot {SNAPSHOT.relative_to(ROOT).as_posix()} (fetched_at {fetched}); "
                      "1 model = the live cycle (its saved snapshot holds the headline model); 3 = replicated, as a 3-model request",
           "method": "Windows GetProcessMemoryInfo peaks, one subprocess per variant; CPU only, no network, no science output",
           "cases": {}}
    for n in (1, 3):
        res = {}
        for v in ("old", "new"):
            p = subprocess.run([sys.executable, __file__, "--child", v, "--models", str(n)], capture_output=True, text=True, check=True)
            res[v] = json.loads(p.stdout.strip().splitlines()[-1])
        doc["cases"][f"{n}_model"] = {
            "old": res["old"], "new": res["new"],
            "identical_rain_field": res["old"]["rain_sha256"] == res["new"]["rain_sha256"],
            "identical_model_stats": res["old"]["stats"] == res["new"]["stats"],
            "phase_peak_private_increase_mb": {"old": res["old"]["phase_peak_private_increase_mb"], "new": res["new"]["phase_peak_private_increase_mb"]},
            "seconds": {"old": res["old"]["seconds"], "new": res["new"]["seconds"]}}
        c = doc["cases"][f"{n}_model"]
        print(n, c["identical_rain_field"], c["identical_model_stats"], c["phase_peak_private_increase_mb"], c["seconds"])
    Path(args.out).write_text(json.dumps(doc, indent=2), encoding="utf-8")

if __name__ == "__main__":
    main()
