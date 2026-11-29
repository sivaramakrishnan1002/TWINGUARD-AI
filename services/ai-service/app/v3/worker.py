"""Simulation worker: ``python -m app.v3.worker RUN_DIR`` (launched by the run manager in a child process).

Reads RUN_DIR/job.json, writes progress.json while running, then frames.npz, forcing.npz and result.json.
Prints one JSON line {"ok": bool, "error": str|None}. Never prints provider bodies or tracebacks.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

from . import analysis, config, simulate, static, weather
from . import device as device_mod
from . import frames as frames_mod


def _frame_stats(run_dir: Path, grid, req: dict) -> None:
    """B78: full-resolution per-frame max depth and wet area, from the stored frames. A failure (for example a missing
    display mask) leaves the stats absent, so the API reports null; it never fails the run."""
    try:
        frames_mod.write_stats(run_dir, grid, req.get("grid_version"))
    except Exception:  # noqa: BLE001
        (run_dir / frames_mod.STATS_FILE).unlink(missing_ok=True)


def _write(path: Path, doc: dict, best_effort: bool = False) -> None:
    """Atomic write. On Windows os.replace fails while the API process is reading the target, so retry briefly;
    best-effort writes (progress) are skipped instead of failing the run."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, allow_nan=False), encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
    if not best_effort:
        os.replace(tmp, path)


def execute(run_dir: Path) -> dict:
    run_dir = Path(run_dir)
    job = json.loads((run_dir / "job.json").read_text(encoding="utf-8"))
    req = job["request"]
    last = [0.0]

    def progress(pct: float) -> None:
        if pct - last[0] >= 1.0 or pct >= 100:
            last[0] = pct
            _write(run_dir / "progress.json", {"progress_pct": round(min(pct, 99.0), 1)}, best_effort=True)

    progress(0.0)
    if job.get("engine") == "a25":
        return _execute_a25(run_dir, job, progress)
    grid = static.grid(req["resolution"], req.get("focus_area"), req.get("cell_m"), "a06")
    mode = req["mode"]
    extra, tide, reservoir_detail = None, 0.0, {}
    if mode == "event":
        event = next(e for e in static.events() if e["event_key"] == req["event_key"])
        forcing = simulate.event_forcing(event, req["duration_hours"])
    elif mode == "custom":
        forcing = simulate.custom_forcing(req["custom_rainfall"])
    elif mode == "live":  # live cycle: forecast forcing from the cycle's own saved Open-Meteo snapshot
        forcing = simulate.forecast_forcing(grid, weather.load_forecast_snapshot(job["live_snapshot"]))
    elif mode == "forecast":
        snapshot = weather.forecast_snapshot(bool(job.get("fetch_forecast")), static.grid("citywide").bounds_lonlat)
        forcing = simulate.forecast_forcing(grid, snapshot)
    elif mode == "what_if":
        mods = req["what_if"]
        base = simulate.Forcing.load(Path(job["base_run_dir"]) / "forcing.npz")
        forcing = simulate.whatif_forcing(base, mods.get("rainfall_scale_pct", 100.0))
        releases = mods.get("reservoir_release_m3s") or {}
        if releases:
            extra, reservoir_detail = simulate.reservoir_inflow(grid, releases)
            forcing.inputs.append({"name": "reservoir release", "source": "what-if release above assumed bank-full capacity",
                                   "source_mode": "SCENARIO_INPUT", "fetched_at": None, "sha256": None})
        tide = float(mods.get("tide_offset_m", 0.0))
        if tide:
            forcing.inputs.append({"name": "tide offset", "source": f"what-if outfall level +{tide:g} m",
                                   "source_mode": "SCENARIO_INPUT", "fetched_at": None, "sha256": None})
    else:
        raise ValueError(f"unsupported mode {mode}")

    out = simulate.run(grid, forcing, req["duration_hours"], req["frame_interval_minutes"], extra, tide, progress)
    n_frames = out["depth_mean"].shape[0]
    times = analysis.frame_times(out["frame_start"], n_frames, req["frame_interval_minutes"])
    frames_mod.write(run_dir, out["depth_mean"], {k: out[k] for k in ("depth_p05", "depth_p95", "velocity_mps")})
    forcing.save(run_dir / "forcing.npz")
    _frame_stats(run_dir, grid, req)
    try:
        product = static.product()
    except static.StaticUnavailable:
        product = None
    frames = {k: out[k] for k in ("depth_mean",)}
    summary = analysis.summary(grid, product, frames, times)
    inputs = list(forcing.inputs) + [
        {"name": "model grid", "source": f"A06/A23 static grid {grid.directory.name}", "source_mode": "STATIC_REFERENCE",
         "fetched_at": None, "sha256": grid.bundle_sha256},
    ]
    if product:
        inputs.append({"name": "roads, buildings and shelters", "source": "OpenStreetMap via A08 graph and OSM footprints",
                       "source_mode": "STATIC_REFERENCE", "fetched_at": None, "sha256": None})
    result = {
        "grid": grid.grid_spec(),
        "frames": [{"index": k, "valid_time_utc": t, "elapsed_minutes": (k + 1) * req["frame_interval_minutes"]}
                   for k, t in enumerate(times)],
        "summary": summary,
        "provenance": {"engine_version": config.ENGINE_VERSION,
                       "device": {"used": "cpu", "name": None, "fallback_reason": os.environ.get("TWINGUARD_V3_FALLBACK_REASON")},
                       "run_id": job["run_id"], "forcing_sha256": forcing.sha256(),
                       "static_assets_version": product.version if product else None, "inputs": inputs},
        "diagnostics": {"members": out["members"], "runtime_seconds": out["runtime_seconds"], "reservoir": reservoir_detail},
    }
    _write(run_dir / "result.json", result)
    _write(run_dir / "progress.json", {"progress_pct": 100.0}, best_effort=True)
    return result



def _grid_source(grid) -> str:
    """Provenance text of the static grid, with its derivation (e.g. A31-PITFILL-v1 from citywide_30m) when recorded."""
    meta = getattr(grid, "meta", None) or {}
    text = f"A25 static bundle {getattr(grid, 'version', None) or 'a25_static_v1'}/{grid.directory.name}"
    rule = (meta.get("pit_fill") or {}).get("rule_id") if isinstance(meta.get("pit_fill"), dict) else None
    if rule:
        parent = str(meta.get("derived_from_sha256") or "")[:12]
        text += f" ({rule}, from {meta.get('derived_from', '?')}" + (f" {parent}" if parent else "") + ")"
    return text

def _execute_a25(run_dir: Path, job: dict, progress) -> dict:
    """Lane A's A25 engine (services.flood_engine.scenario, read-only): run it, then keep frames in the v3 layout."""
    from services.flood_engine import scenario

    req = job["request"]
    engine_runs = config.runs_dir() / "_a25"
    what_if = None
    if req["mode"] == "what_if":
        what_if = {**req["what_if"], "base_run_id": job["base_engine_run_id"]}
    fetch = None
    if req["mode"] == "what_if":
        # A25 rebuilds a forecast/live base's forcing via fetch_forecast: hand it the base's saved snapshot (or the cache)
        base_snap = job.get("base_snapshot")
        fetch = lambda _bounds: weather.load_forecast_snapshot(base_snap)  # noqa: E731 - no upstream fetch
    if req["mode"] == "live":
        live_path = job["live_snapshot"]
        fetch = lambda _bounds: weather.load_forecast_snapshot(live_path)  # noqa: E731 - fetched by the live cycle
    elif req["mode"] == "forecast":
        fetch_now = bool(job.get("fetch_forecast"))
        bounds = static.grid("citywide").bounds_lonlat
        fetch = lambda _bounds: weather.forecast_snapshot(fetch_now, bounds)  # noqa: E731 - cached, >= 600 s apart
    kwargs = dict(mode="forecast" if req["mode"] == "live" else req["mode"], event_key=req.get("event_key"), custom_rainfall=req.get("custom_rainfall"),
                  what_if=what_if, duration_hours=req["duration_hours"], resolution=req["resolution"], focus_area=req.get("focus_area"),
                  frame_interval_minutes=req["frame_interval_minutes"], members=config.a25_members(),
                  citywide_cell_m=int(req.get("cell_m") or config.a25_citywide_cell_m()), fetch_forecast=fetch, progress=progress)
    if req["resolution"] == "citywide" and req.get("grid_version") == "v2":
        kwargs["citywide_grid"] = config.GRID_30M["v2"]  # part of the engine request key; v1 stays the engine default
    if req["mode"] == "live" and job.get("live_reservoir") is not None:
        import inspect
        params = inspect.signature(scenario.run_scenario).parameters
        if "reservoir_snapshot" in params:  # A28 coupling: storage -> assumed outlet inflow (never an observed release)
            kwargs["reservoir_snapshot"] = job["live_reservoir"]
            if "run_time" in params and job.get("live_run_time"):
                kwargs["run_time"] = datetime.fromisoformat(job["live_run_time"].replace("Z", "+00:00"))
    grid_name = (config.citywide_grid_name(int(req.get("cell_m") or config.a25_citywide_cell_m()), req.get("grid_version"))
                 if req["resolution"] == "citywide" else f"focus_30m_{req.get('focus_area')}")
    engine_root = config.engine_root_for(grid_name)  # A25 root, or A30's own versioned bundle for 30 m citywide (B59)
    accepts = device_mod.engine_accepts_device(scenario.run_scenario)
    dev = device_mod.resolve(accepts)
    forced = os.environ.get("TWINGUARD_V3_FALLBACK_REASON")
    if forced:  # rerun after a persistent-worker crash or CUDA failure: CPU, with the reason recorded
        dev = {**dev, "used": "cpu", "name": None, "reason": forced}
    if accepts:
        kwargs["device"] = dev["used"]
    try:
        doc = scenario.run_scenario(engine_root, engine_runs, **kwargs)
    except Exception as error:  # noqa: BLE001 - CUDA failures (OOM, driver) fall back to CPU once
        if dev["used"] != "cuda":
            raise
        dev = {**dev, "used": "cpu", "name": None, "reason": f"CUDA run failed ({type(error).__name__}); rerun on CPU"}
        kwargs["device"] = "cpu"
        doc = scenario.run_scenario(engine_root, engine_runs, **kwargs)
    engine_dev = (doc.get("provenance") or {}).get("device") or {}
    if isinstance(engine_dev, dict) and str(engine_dev.get("used", "")).startswith(("cpu", "cuda")):
        # Trust the engine's own report (A26 records "cuda:N" and its internal NumPy fallback); C4 v3 enum is cuda|cpu.
        on_gpu = str(engine_dev["used"]).startswith("cuda")
        reason = engine_dev.get("fallback_reason") or (dev["reason"] if dev["reason"] and "rerun on CPU" in dev["reason"] else None)
        dev = {**dev, "used": "cuda" if on_gpu else "cpu", "name": engine_dev.get("name") if on_gpu else None,
               "reason": reason, "engine_fallback": engine_dev.get("fallback_reason")}
    engine_dir = engine_runs / doc["run_id"]
    grid = static.grid(req["resolution"], req.get("focus_area"), req.get("cell_m"), None, req.get("grid_version"))
    with np.load(engine_dir / "frames.npz", allow_pickle=False) as z:
        cm = np.asarray(z["depth_cm"], dtype=np.uint16)  # engine cm frames, 65535 = NoData
    cm[:, ~grid.active] = frames_mod.NODATA_CM
    peak_only = {}
    with np.load(engine_dir / "peak.npz", allow_pickle=False) as z:
        for key in ("depth_p05", "depth_p95", "velocity_mps"):  # peak-only layers in A25
            if key in z.files:
                peak_only[key] = np.where(grid.active, z[key], np.nan).astype(np.float32)[None]
    frames_mod.write(run_dir, cm, peak_only)  # memory-mapped uint16 cm stack (B59: 30 m citywide)
    frames = frames_mod.load(run_dir)
    depth = frames["depth_mean"]
    times = [f["valid_time_utc"] for f in doc["frames"]]
    try:
        product = static.product()
    except static.StaticUnavailable:
        product = None
    summary = analysis.summary(grid, product, {"depth_mean": depth}, times)
    layer_names = sorted(frames)
    del frames, depth, cm  # release the memory-mapped stack before writing results (Windows file locks)
    _frame_stats(run_dir, grid, req)
    provenance = doc.get("provenance") or {}
    inputs = list(provenance.get("inputs") or []) + [
        {"name": "model grid", "source": _grid_source(grid), "source_mode": "STATIC_REFERENCE", "fetched_at": None, "sha256": None}]
    run_grid = {**dict(doc["grid"]), "grid_name": grid.directory.name}
    if req["resolution"] == "citywide" and int(req.get("cell_m") or config.a25_citywide_cell_m()) == 30:
        run_grid["grid_version"] = req.get("grid_version") or "v1"
    result = {
        "grid": run_grid,
        "frames": doc["frames"],
        "summary": summary,
        "provenance": {"engine_version": f"{config.ENGINE_VERSION_A25} ({provenance.get('engine_version', 'A25')})",
                       "device": {"used": dev["used"], "name": dev.get("name") if dev["used"] == "cuda" else None,
                                  "fallback_reason": dev.get("engine_fallback") or (dev["reason"] if dev["reason"] and ("rerun on CPU" in dev["reason"] or forced) else None)},
                       "run_id": job["run_id"], "forcing_sha256": provenance.get("forcing_sha256"),
                       "static_assets_version": grid.version, "inputs": inputs},
        "diagnostics": {"engine_run_id": doc["run_id"], "engine_cached": bool(doc.get("cached")), "layers": layer_names,
                        "device": dev, "engine_timing": doc.get("timing"), "engine_runtime_s": doc.get("runtime_seconds"),
                        "engine_kernel_mode": ((doc.get("diagnostics") or {}).get("central") or {}).get("kernel_mode"),
                        "reservoir_coupling": doc.get("reservoir_coupling"), "forecast_check": doc.get("forecast_check")},
    }
    _write(run_dir / "result.json", result)
    _write(run_dir / "progress.json", {"progress_pct": 100.0}, best_effort=True)
    return result


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--serve":  # persistent engine worker (gpu_worker.PersistentWorker)
        from .gpu_worker import serve
        return serve()
    started = time.time()
    try:
        execute(Path(argv[0]))
    except Exception as error:  # noqa: BLE001 - report a single safe line
        print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {str(error)[:200]}"}))
        return 1
    print(json.dumps({"ok": True, "error": None, "seconds": round(time.time() - started, 1)}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
