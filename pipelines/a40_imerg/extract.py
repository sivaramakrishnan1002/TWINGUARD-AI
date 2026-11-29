"""A40: GPM IMERG V07 half-hourly precipitation over the model domain (Earth Engine, twinguard-ee).

Collection NASA/GPM_L3/IMERG_V07, band ``precipitation`` (mm/h, the half-hour mean rate). ``status`` tells the run:
``permanent`` = Final run (in EE up to 2025-09-30 at the time of writing), ``provisional`` = near-real-time run
(from 2025-10-01; replaced by Final when NASA releases it).

Output (git-ignored) data/features/v3/imerg/<name>.npz, one file per window:
  time_start_utc [T] str          half-hour start times (UTC, ISO)
  lon, lat [P] float64           IMERG 0.1 deg lattice points covering the model domain (pixel centres)
  rate_mm_h [T, P] float32       half-hour mean rate at each lattice point (NaN = no data)
  cma_mean_mm_h [T] float64      area-weighted mean over the CMA boundary (EE reduceRegion at native scale)
  status [T] str                 permanent / provisional per image
  meta                           JSON: source_mode OBSERVED_SATELLITE, collection, band, window, run, latency ...
Mapping to model cells: nearest lattice point (as services.flood_engine.forcing.map_to_grid does for Open-Meteo).
Totals: mm = rate_mm_h * 0.5 per half hour.

    python -m pipelines.a40_imerg.extract events      # the 3 canonical event windows (72 h from the event start)
    python -m pipelines.a40_imerg.extract live        # rolling last 72 h ending at the newest image
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/features/v3/imerg"
COLLECTION, BAND = "NASA/GPM_L3/IMERG_V07", "precipitation"
SCALE_M = 11132  # native 0.1 deg
EVENTS = {"2015-12-01": "2015-11-30T00:00:00Z", "2021-11-11": "2021-11-10T00:00:00Z", "2023-12-03": "2023-12-02T00:00:00Z"}
WINDOW_H = 72


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def domain():
    import ee
    meta = json.loads((ROOT / "data/features/live/a25_static_v1/citywide_30m_v2/meta.json").read_text(encoding="utf-8"))
    w, s, e, n = meta["grid"]["bbox_wgs84"]
    bnd = json.loads((ROOT / "data/raw/boundary/chennai_cma_boundary.geojson").read_text(encoding="utf-8"))
    cma = ee.FeatureCollection([ee.Feature(ee.Geometry(f["geometry"])) for f in bnd["features"]]).geometry()
    pad = 0.06  # > half a lattice cell, so every 0.1 deg cell touching the domain is included
    return ee.Geometry.Rectangle([w - pad, s - pad, e + pad, n + pad], None, False), cma, [w, s, e, n]


def extract(t0: datetime, t1: datetime, name: str, project: str, label: str) -> dict:
    import ee
    ee.Initialize(project=project)
    box, cma, bbox = domain()
    col = ee.ImageCollection(COLLECTION).filterDate(t0.isoformat(), t1.isoformat()).select(BAND)
    n = col.size().getInfo()
    if n == 0:
        raise SystemExit(f"{name}: no IMERG images in {t0}..{t1}")
    region = col.getRegion(box, SCALE_M).getInfo()  # [id, lon, lat, time, precipitation]
    hdr, rows = region[0], region[1:]
    i_lon, i_lat, i_t, i_v = (hdr.index(k) for k in ("longitude", "latitude", "time", BAND))
    times = sorted({r[i_t] for r in rows})
    pts = sorted({(round(r[i_lon], 4), round(r[i_lat], 4)) for r in rows})
    ti, pi = {t: k for k, t in enumerate(times)}, {p: k for k, p in enumerate(pts)}
    rate = np.full((len(times), len(pts)), np.nan, np.float32)
    for r in rows:
        if r[i_v] is not None:
            rate[ti[r[i_t]], pi[(round(r[i_lon], 4), round(r[i_lat], 4))]] = r[i_v]
    means = col.map(lambda im: ee.Feature(None, {"t": im.get("system:time_start"), "status": im.get("status"),
                                                 "m": im.reduceRegion(ee.Reducer.mean(), cma, SCALE_M).get(BAND)})).getInfo()["features"]
    mt = {f["properties"]["t"]: f["properties"] for f in means}
    cma_mean = np.array([mt[t]["m"] if mt.get(t, {}).get("m") is not None else np.nan for t in times], np.float64)
    status = np.array([mt.get(t, {}).get("status", "") for t in times])
    newest = ee.ImageCollection(COLLECTION).sort("system:time_start", False).first()
    newest_start = newest.get("system:time_start").getInfo()
    now = datetime.now(timezone.utc)
    meta = {"source_mode": "OBSERVED_SATELLITE", "collection": COLLECTION, "band": BAND, "units": "mm/h (half-hour mean rate)",
            "label": label, "window_utc": [t0.strftime("%Y-%m-%dT%H:%M:%SZ"), t1.strftime("%Y-%m-%dT%H:%M:%SZ")],
            "images": n, "half_hours_with_data": int(np.isfinite(cma_mean).sum()), "lattice_points": len(pts),
            "model_domain_bbox_wgs84": bbox, "status_counts": {s_: int((status == s_).sum()) for s_ in sorted(set(status.tolist()))},
            "run": "Final (permanent)" if set(status.tolist()) == {"permanent"} else "includes provisional near-real-time images",
            "extracted_at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "newest_image_start_utc": _iso(newest_start),
            "newest_image_age_h": round((now - datetime.fromtimestamp(newest_start / 1000, timezone.utc)).total_seconds() / 3600 - 0.5, 1),
            "attribution": "NASA GPM IMERG V07 via Google Earth Engine"}
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT / f"{name}.npz", time_start_utc=np.array([_iso(t) for t in times]), lon=np.array([p[0] for p in pts]),
                        lat=np.array([p[1] for p in pts]), rate_mm_h=rate, cma_mean_mm_h=cma_mean, status=status,
                        meta=np.array(json.dumps(meta)))
    return meta


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["events", "live"])
    ap.add_argument("--project", default="twinguard-ee")
    a = ap.parse_args()
    if a.what == "events":
        for key, start in EVENTS.items():
            t0 = datetime.fromisoformat(start.replace("Z", "+00:00"))
            m = extract(t0, t0 + timedelta(hours=WINDOW_H), f"event_{key}", a.project, f"canonical event {key}")
            print(key, m["images"], m["lattice_points"], m["status_counts"], flush=True)
    else:
        import ee
        ee.Initialize(project=a.project)
        newest = ee.ImageCollection(COLLECTION).sort("system:time_start", False).first().get("system:time_start").getInfo()
        t1 = datetime.fromtimestamp(newest / 1000, timezone.utc) + timedelta(minutes=30)
        t0 = t1 - timedelta(hours=WINDOW_H)
        m = extract(t0, t1, "live_last72h", a.project, "rolling last 72 h ending at the newest image")
        print("live", m["window_utc"], m["images"], m["status_counts"], "newest age h", m["newest_image_age_h"], flush=True)


if __name__ == "__main__":
    main()
