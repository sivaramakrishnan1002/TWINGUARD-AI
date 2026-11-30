"""A47 (OD-2026-11-29c): evidence for the 72 h Dec 2023 (Michaung) replay beside the 48 h canonical run.

Reads the service run documents (API GET /v3/simulations/{id} and the run folders, read-only), the engine run
documents, B78 frame stats and the event forcing; writes A47_EVIDENCE.json.

    python -m pipelines.a47_2023_72h.evidence <new_run_id> [--old evt-20261124T125827Z-2ea578e2] [--api http://127.0.0.1:8000]
"""
from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "data/features/v3/runs"
EVENTS = ROOT / "data/features/live/a25_static_v1/shared/events.json"
OLD = "evt-20261124T125827Z-2ea578e2"


def api(base: str, path: str) -> dict:
    with urllib.request.urlopen(base + path, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def describe(run_id: str, base: str, rain: list[float]) -> dict:
    doc = api(base, f"/v3/simulations/{run_id}")
    svc = json.loads((RUNS / run_id / "run.json").read_text(encoding="utf-8"))
    eng_id = svc["_engine_run_id"]
    eng = json.loads((RUNS / "_a25" / eng_id / "run.json").read_text(encoding="utf-8"))
    fs_path = RUNS / run_id / "frame_stats.json"
    fs = json.loads(fs_path.read_text(encoding="utf-8")) if fs_path.exists() else None
    hours = int(svc["request"]["duration_hours"])
    diag = eng.get("diagnostics") or {}
    out = {"run_id": run_id, "engine_run_id": eng_id, "request": svc["request"], "state": svc["state"],
           "created_at": svc.get("created_at"), "completed_at": svc.get("completed_at"),
           "window_utc": [svc["frames"][0]["valid_time_utc"], svc["frames"][-1]["valid_time_utc"]], "frames": len(svc["frames"]),
           "rain_in_window_mm": round(sum(rain[:hours]), 1), "event_rain_mm": round(sum(rain), 1),
           "rain_share": round(sum(rain[:hours]) / sum(rain), 3),
           "summary": svc["summary"], "frames_available": doc.get("frames_available"),
           "device": eng["provenance"]["device"], "runtime_seconds": eng.get("runtime_seconds"), "timing": eng.get("timing"),
           "mass_balance_relative_error": (diag.get("central") or {}).get("mass_balance_relative_error") if isinstance(diag, dict) else None,
           "steps": (diag.get("central") or {}).get("steps") if isinstance(diag, dict) else None,
           "diagnostics": {k: v for k, v in diag.items() if not isinstance(v, (list, dict))} if isinstance(diag, dict) else diag}
    if fs:
        fr = fs["frames"]
        pk = max(fr, key=lambda f: f["wet_area_km2"])
        out["frame_stats_b78"] = {"present": True, "version": fs.get("version"), "frames": len(fr), "cells_counted": fs.get("cells_counted"),
                                  "max_wet_area_frame": pk, "last_frame": fr[-1]}
    else:
        out["frame_stats_b78"] = {"present": False}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("new")
    ap.add_argument("--old", default=OLD)
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    a = ap.parse_args()
    raw = json.loads(EVENTS.read_text(encoding="utf-8"))
    ev = {e["event_key"]: e for e in (raw["events"] if isinstance(raw, dict) and "events" in raw else raw)}["2023-12-03"]
    rain = [float(x) for x in ev["values_mm"]]
    new, old = describe(a.new, a.api, rain), describe(a.old, a.api, rain)
    doc = {"task": "A47", "decision": "OD-2026-11-29c (72 h Dec 2023 replay, switched in as canonical by Lane B, B99)",
           "event": {"event_key": "2023-12-03", "start_utc": ev["start_utc"], "hours_in_input": len(rain), "total_mm": round(sum(rain), 1),
                     "daily_mm": [round(sum(rain[24 * d:24 * d + 24]), 1) for d in range(len(rain) // 24)], "source": ev.get("rainfall_source")},
           "new_72h": new, "old_48h": old,
           "sar": "Not re-scored: no Sentinel-1 scene over the CMA between 2023-12-01 and 2024-01-15 (A39), so none falls in the 72 h window."}
    (Path(__file__).parent / "A47_EVIDENCE.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
    for k in ("new_72h", "old_48h"):
        r = doc[k]
        print(k, r["run_id"], r["window_utc"], r["rain_in_window_mm"], r["rain_share"], r["summary"], r["runtime_seconds"],
              r["device"].get("peak_vram_mb"), r["mass_balance_relative_error"], r["frames_available"], r["frame_stats_b78"].get("present"))


if __name__ == "__main__":
    main()
