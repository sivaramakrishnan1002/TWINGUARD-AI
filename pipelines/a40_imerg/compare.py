"""A40: compare IMERG V07 (CMA area mean) with the canonical event forcing (shared/events.json: IMERG daily CMA mean
with an ERA5 hourly shape, A06 method), and summarise the live-window latency. Writes A40_IMERG_EVIDENCE.json.

    python -m pipelines.a40_imerg.compare
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
IM = ROOT / "data/features/v3/imerg"
EVENTS_JSON = ROOT / "data/features/live/a25_static_v1/shared/events.json"


def hourly_from_halfhour(rate_mm_h: np.ndarray) -> np.ndarray:
    """Half-hour mean rates (mm/h) -> hourly totals (mm): each half hour contributes rate * 0.5."""
    mm = np.nan_to_num(rate_mm_h, nan=0.0) * 0.5
    return mm.reshape(-1, 2).sum(axis=1)


def compare_event(key: str, ev: dict) -> dict:
    with np.load(IM / f"event_{key}.npz", allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        cm, rate, t = z["cma_mean_mm_h"], z["rate_mm_h"], z["time_start_utc"]
    assert str(t[0]).startswith(ev["start_utc"][:19]), (t[0], ev["start_utc"])
    im_h = hourly_from_halfhour(cm)
    inp = np.asarray(ev["values_mm"], float)
    n = min(len(im_h), len(inp))
    im_h, inp = im_h[:n], inp[:n]
    days = [{"day": d, "imerg_v07_mm": round(float(im_h[24 * d:24 * d + 24].sum()), 1), "event_input_mm": round(float(inp[24 * d:24 * d + 24].sum()), 1)}
            for d in range(n // 24)]
    pts_total = np.nansum(rate * 0.5, axis=0)
    return {"window_utc": meta["window_utc"], "run": meta["run"], "status_counts": meta["status_counts"],
            "half_hours_with_data": meta["half_hours_with_data"], "lattice_points": meta["lattice_points"],
            "total_72h_mm": {"imerg_v07_cma_mean": round(float(im_h.sum()), 1), "event_input": round(float(inp.sum()), 1),
                             "ratio_imerg_to_input": round(float(im_h.sum() / inp.sum()), 3) if inp.sum() else None},
            "first_48h_mm (model window)": {"imerg_v07": round(float(im_h[:48].sum()), 1), "event_input": round(float(inp[:48].sum()), 1)},
            "daily": days,
            "hourly_correlation": round(float(np.corrcoef(im_h, inp)[0, 1]), 3),
            "peak_hour_index": {"imerg_v07": int(im_h.argmax()), "event_input": int(inp.argmax())},
            "peak_hour_mm": {"imerg_v07": round(float(im_h.max()), 1), "event_input": round(float(inp.max()), 1)},
            "lattice_72h_total_mm": {"min": round(float(pts_total.min()), 1), "max": round(float(pts_total.max()), 1)},
            "file": f"data/features/v3/imerg/event_{key}.npz",
            "sha256": hashlib.sha256((IM / f"event_{key}.npz").read_bytes()).hexdigest()}


def main() -> None:
    raw = json.loads(EVENTS_JSON.read_text(encoding="utf-8"))
    evs = {e["event_key"]: e for e in (raw["events"] if isinstance(raw, dict) and "events" in raw else raw)}
    out = {"task": "A40", "source_mode": "OBSERVED_SATELLITE", "collection": "NASA/GPM_L3/IMERG_V07", "band": "precipitation (mm/h half-hour mean)",
           "comparison_target": "shared/events.json values_mm: IMERG daily CMA mean with ERA5 hourly shape (A06 method), hourly mm",
           "imerg_area_mean": "EE reduceRegion mean over the CMA boundary at native 0.1 deg (area-weighted)", "events": {}}
    for key in ("2015-12-01", "2021-11-11", "2023-12-03"):
        out["events"][key] = compare_event(key, evs[key])
    with np.load(IM / "live_last72h.npz", allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        cm = z["cma_mean_mm_h"]
    out["live_last72h"] = {**{k: meta[k] for k in ("window_utc", "images", "half_hours_with_data", "status_counts", "run",
                                                   "extracted_at_utc", "newest_image_start_utc", "newest_image_age_h")},
                           "expected_half_hours": 144, "missing_half_hours": 144 - meta["images"],
                           "total_mm_cma_mean": round(float(np.nansum(cm) * 0.5), 1),
                           "file": "data/features/v3/imerg/live_last72h.npz",
                           "sha256": hashlib.sha256((IM / "live_last72h.npz").read_bytes()).hexdigest()}
    out["ee_runs"] = {"permanent": "IMERG Final run; in EE up to 2025-09-30T23:30Z (checked 2026-11-29)",
                      "provisional": "near-real-time images from 2025-10-01; the newest found was ingested about 20 h after its start time"}
    (Path(__file__).parent / "A40_IMERG_EVIDENCE.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    for k, e in out["events"].items():
        print(k, e["total_72h_mm"], e["first_48h_mm (model window)"], "r", e["hourly_correlation"], "peak", e["peak_hour_index"], e["peak_hour_mm"])
        print("   daily", e["daily"])
    print("live", out["live_last72h"])


if __name__ == "__main__":
    main()
