"""B61 (CR-022 condition a): one measured 72 h live cycle at 30 m citywide on CUDA, in an isolated run store.

    .venv/Scripts/python.exe tests/e2e/b61_live_30m_cycle.py [--snapshot PATH]

- Runs the real LiveScheduler cycle (fetch -> reservoir -> engine -> publish) in-process with the inline worker, so
  it is the only GPU job; check that the GPU is idle first (no :8000 live cycle, no Lane A run).
- Makes no upstream call: the forecast is the newest Open-Meteo snapshot the :8000 live store already holds, and the
  reservoir snapshot is that store's (under 24 h old at the snapshot's time). The clock is pinned to the snapshot's
  fetch time so valid_from/valid_to match it.
- Records wall time, engine timing, mass balance, peak VRAM (engine + nvidia-smi samples), on-disk sizes, and the
  C4 v3 schema check of every /v3 output of the run; writes docs/trackb/B61_LIVE_30M_EVIDENCE.json.

Not collected by pytest.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN_STORE = ROOT / "data/features/v3/runs"
STORE = ROOT / "data/features/v3/runs_b61"
OUT_DIR = ROOT / "docs/trackb"
FORBIDDEN = (b"AIza", b"VITE_GOOGLE", b"GOOGLE_MAPS")


def gpu_used_mib() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout
        return int(out.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def dir_bytes(path: Path) -> dict:
    files = {p.name: p.stat().st_size for p in sorted(path.iterdir()) if p.is_file()} if path.exists() else {}
    return {"total_bytes": sum(files.values()), "files": files}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", type=Path, default=None)
    ap.add_argument("--grid", choices=("v1", "v2"), default="v2", help="30 m grid version of the live cycle (default v2)")
    args = ap.parse_args()
    out = OUT_DIR / f"B61_LIVE_30M_EVIDENCE_{args.grid}.json"
    snap = args.snapshot or sorted((MAIN_STORE / "_live").glob("forecast_*.npz"))[-1]
    main_state = json.loads((MAIN_STORE / "_live" / "state.json").read_text(encoding="utf-8"))

    if STORE.exists():
        shutil.rmtree(STORE)
    (STORE / "_live").mkdir(parents=True)
    src = STORE / "_input_forecast.npz"
    shutil.copy2(snap, src)
    (STORE / "_live" / "state.json").write_text(json.dumps(
        {"runs": [], "calls": {}, "sources": {"open_meteo": {}, "cfm_dss": {}}, "reservoir": main_state.get("reservoir")}),
        encoding="utf-8")

    os.environ.update({"TWINGUARD_V3_RUNS": str(STORE), "TWINGUARD_V3_INLINE_WORKER": "1", "TWINGUARD_V3_DEVICE": "cuda",
                       "TWINGUARD_V3_LIVE": "1", "TWINGUARD_V3_LIVE_CELL_M": "30", "TWINGUARD_V3_RUN_MIN_INTERVAL_S": "0",
                       "TWINGUARD_V3_LIVE_GRID_30M": args.grid})
    sys.path[:0] = [str(ROOT / "services" / "ai-service"), str(ROOT), str(ROOT / "tests" / "ai_service")]
    from run_local import DEFAULTS  # the same static bundles as the :8000 service
    for key, value in DEFAULTS.items():
        os.environ.setdefault(key, str(value))
    from fastapi.testclient import TestClient
    from v3_support import response_schema, validate

    from app import main as app_main
    from app.v3 import live, weather
    from app.v3.runs import MANAGER

    snapshot = weather.load_forecast_snapshot(src)
    fetched = datetime.fromisoformat(snapshot.fetched_at.replace("Z", "+00:00")).astimezone(timezone.utc)

    def no_reservoir_call():
        raise RuntimeError("B61 measurement makes no CFM-DSS call")

    sched = live.LiveScheduler(clock=lambda: fetched, fetch_forecast=lambda bounds: snapshot,
                               fetch_reservoir=no_reservoir_call, forecast_calls=lambda bounds: 0, reservoir_calls=0)
    live.SCHEDULER = sched
    assert live._cycle_cell_m("a25") == 30, "live cycle would not run at 30 m (CUDA unavailable?)"

    samples: list[int] = []
    stop = threading.Event()
    baseline = gpu_used_mib()

    def sample():
        while not stop.is_set():
            value = gpu_used_mib()
            if value is not None:
                samples.append(value)
            stop.wait(1.0)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    started = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    run_id = sched.run_cycle("manual")
    wall_s = round(time.perf_counter() - t0, 1)
    stop.set()
    sampler.join(5)
    st = sched.load()
    if not run_id:
        out.write_text(json.dumps({"task": "B61", "result": "FAILED", "last_error": st.get("last_error")}, indent=2), encoding="utf-8")
        print("cycle failed:", st.get("last_error"))
        return 1

    doc = MANAGER.get(run_id)
    result = json.loads((MANAGER.run_dir(run_id) / "result.json").read_text(encoding="utf-8"))
    diag = result.get("diagnostics") or {}
    engine_dir = MANAGER.run_dir("_a25") / str(diag.get("engine_run_id"))
    engine_run = json.loads((engine_dir / "run.json").read_text(encoding="utf-8"))
    central = (engine_run.get("diagnostics") or {}).get("central") or {}

    client = TestClient(app_main.app)
    checks: list[dict] = []
    scanned: list[bytes] = []

    def call(path: str, spec: str, params: dict | None = None, binary: bool = False) -> dict:
        t = time.perf_counter()
        r = client.get("/v3" + path, params=params)
        scanned.append(r.content)
        row = {"path": path, "params": params, "status": r.status_code, "bytes": len(r.content),
               "seconds": round(time.perf_counter() - t, 3), "content_type": r.headers.get("content-type")}
        if binary:
            row["magic_ok"] = r.content[:4] == b"TGV3" if r.status_code == 200 else None
        else:
            try:
                row["schema_errors"] = validate(r.json(), response_schema(spec, "get", r.status_code))[:10]
            except (KeyError, ValueError) as error:
                row["schema_errors"] = [f"not checkable: {type(error).__name__} {error}"[:200]]
        checks.append(row)
        return r

    last = len(doc["frames"]) - 1
    rid = run_id
    call("/live/status", "/v3/live/status")
    call("/live/latest", "/v3/live/latest")
    call("/overview", "/v3/overview")
    call("/status", "/v3/status")
    call(f"/simulations/{rid}", "/v3/simulations/{run_id}")
    tiles = call(f"/simulations/{rid}/tiles", "/v3/simulations/{run_id}/tiles").json()
    call(f"/simulations/{rid}/wards", "/v3/simulations/{run_id}/wards")
    call(f"/simulations/{rid}/buildings", "/v3/simulations/{run_id}/buildings")
    call(f"/simulations/{rid}/roads", "/v3/simulations/{run_id}/roads")
    call(f"/simulations/{rid}/shelters", "/v3/simulations/{run_id}/shelters")
    call(f"/simulations/{rid}/incidents", "/v3/simulations/{run_id}/incidents")
    call(f"/simulations/{rid}/emergency-plan", "/v3/simulations/{run_id}/emergency-plan")
    call(f"/simulations/{rid}/depth", "/v3/simulations/{run_id}/depth", {"frame_index": last})
    call(f"/simulations/{rid}/flow", "/v3/simulations/{run_id}/flow", {"frame_index": last})
    for params in ({"frame_index": last, "stride": 2}, {"stride": 1}):  # one frame; the peak (no frame_index)
        call(f"/simulations/{rid}/depth.bin", "", params, binary=True)
    call(f"/simulations/{rid}/flow.bin", "", {"frame_index": last, "stride": 2}, binary=True)
    tile_rows = 0  # peak tile index: wet tiles at level 0 (first 4) and level 4 (first 1), depth and flow
    for level in (tiles.get("levels") or [])[:1] + (tiles.get("levels") or [])[-1:]:
        for ty, tx in level["wet_tiles"][: 4 if level["level"] == 0 else 1]:
            call(f"/simulations/{rid}/depth-tiles/{level['level']}/{ty}/{tx}", "", None, binary=True)
            call(f"/simulations/{rid}/flow-tiles/{level['level']}/{ty}/{tx}", "", {"frame_index": last}, binary=True)
            tile_rows += 2

    schema_bad = [c for c in checks if c.get("schema_errors")]
    status_bad = [c for c in checks if c["status"] not in (200, 204)]
    magic_bad = [c for c in checks if c.get("magic_ok") is False]
    key_leak = any(f in b for b in scanned for f in FORBIDDEN)
    mb = central.get("mass_balance_relative_error")
    vram_engine = (engine_run.get("provenance") or {}).get("device", {}).get("peak_vram_mb")
    peak_sample = max(samples) if samples else None
    sizes = {"v3_run_dir": dir_bytes(MANAGER.run_dir(run_id)), "engine_run_dir": dir_bytes(engine_dir)}
    sizes["total_bytes"] = sizes["v3_run_dir"]["total_bytes"] + sizes["engine_run_dir"]["total_bytes"]
    gates = {
        "within_3h_cycle": wall_s < 3 * 3600,
        "mass_balance_le_1pct": mb is not None and abs(mb) <= 0.01,
        "vram_within_4gb": (vram_engine or 0) <= 4096 and (peak_sample or 0) <= 4096,
        "all_v3_outputs_schema_valid": not schema_bad and not status_bad and not magic_bad,
        "no_google_key": not key_leak,
    }
    evidence = {
        "task": "B61", "condition": "CR-022 (a): measured 72 h 30 m live run", "measured_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_store": str(STORE.relative_to(ROOT)).replace("\\", "/"), "run_id": run_id, "engine_run_id": diag.get("engine_run_id"),
        "forecast_snapshot": {"file": snap.name, "sha256": hashlib.sha256(snap.read_bytes()).hexdigest(), "fetched_at": snapshot.fetched_at,
                              "upstream_calls_made": 0},
        "request": doc["request"], "grid": {k: doc["grid"].get(k) for k in ("grid_name", "grid_version", "cell_size_m", "rows", "cols") if k in doc["grid"]},
        "model_grid_input": next((i["source"] for i in (doc.get("provenance") or {}).get("inputs", []) if i["name"] == "model grid"), None),
        "frames": len(doc["frames"]), "device": diag.get("device"), "kernel_mode": diag.get("engine_kernel_mode"),
        "timing": {"cycle_wall_s": wall_s, "engine": diag.get("engine_timing"), "engine_runtime_s": diag.get("engine_runtime_s")},
        "mass_balance_relative_error": mb, "steps": central.get("steps"),
        "vram": {"engine_peak_mb": vram_engine, "nvidia_smi_baseline_mib": baseline, "nvidia_smi_peak_mib": peak_sample,
                 "note": "nvidia-smi is whole-GPU (includes the idle :8000 worker); engine_peak_mb is the run's own allocator peak"},
        "summary": doc.get("summary"), "live": doc.get("live"), "sizes": sizes,
        "outputs": {"checked": len(checks), "tiles_checked": tile_rows, "schema_failures": schema_bad, "status_failures": status_bad,
                    "rows": checks},
        "gates": gates, "result": "PASS" if all(gates.values()) else "FAIL",
    }
    out.write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: evidence[k] for k in ("run_id", "result", "gates", "timing", "mass_balance_relative_error", "vram")}, indent=1))
    print("sizes MB:", round(sizes["total_bytes"] / 1e6, 1), "| outputs checked:", len(checks))
    return 0 if evidence["result"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
