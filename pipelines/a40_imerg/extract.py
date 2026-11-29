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

A48 archive: data/features/v3/imerg/archive/YYYY-MM-DD.npz (one per UTC day, same format and lattice) plus
archive/index.json (coverage and run per day). ``window`` only fetches half-hours a day file does not hold yet.

    python -m pipelines.a40_imerg.extract events      # the 3 canonical event windows (72 h from the event start)
    python -m pipelines.a40_imerg.extract live        # rolling last 72 h ending at the newest image
    python -m pipelines.a40_imerg.extract window --start 2026-11-17 [--end ISO] [--refresh-provisional]
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/features/v3/imerg"
ARCHIVE = OUT / "archive"
COLLECTION, BAND = "NASA/GPM_L3/IMERG_V07", "precipitation"
SCALE_M = 11132  # native 0.1 deg
EVENTS = {"2015-12-01": "2015-11-30T00:00:00Z", "2021-11-11": "2021-11-10T00:00:00Z", "2023-12-03": "2023-12-02T00:00:00Z"}
WINDOW_H = 72
HALF_HOUR_MS = 30 * 60 * 1000


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ms(t: datetime) -> int:
    return int(round(t.timestamp() * 1000))


def domain():
    import ee
    meta = json.loads((ROOT / "data/features/live/a25_static_v1/citywide_30m_v2/meta.json").read_text(encoding="utf-8"))
    w, s, e, n = meta["grid"]["bbox_wgs84"]
    bnd = json.loads((ROOT / "data/raw/boundary/chennai_cma_boundary.geojson").read_text(encoding="utf-8"))
    cma = ee.FeatureCollection([ee.Feature(ee.Geometry(f["geometry"])) for f in bnd["features"]]).geometry()
    pad = 0.06  # > half a lattice cell, so every 0.1 deg cell touching the domain is included
    return ee.Geometry.Rectangle([w - pad, s - pad, e + pad, n + pad], None, False), cma, [w, s, e, n]


def fetch(t0: datetime, t1: datetime, box, cma) -> dict:
    """IMERG half-hours starting in [t0, t1): lattice values (getRegion at native scale) and the CMA area mean."""
    import ee
    col = ee.ImageCollection(COLLECTION).filterDate(t0.isoformat(), t1.isoformat()).select(BAND)
    n = col.size().getInfo()
    if n == 0:
        return {"n": 0, "times": [], "pts": [], "rate": np.zeros((0, 0), np.float32), "cma_mean": np.zeros(0), "status": np.array([], dtype=str)}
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
    return {"n": n, "times": times, "pts": pts, "rate": rate, "cma_mean": cma_mean, "status": status}


def newest_info() -> tuple[int, float]:
    import ee
    newest_start = ee.ImageCollection(COLLECTION).sort("system:time_start", False).first().get("system:time_start").getInfo()
    age = (datetime.now(timezone.utc) - datetime.fromtimestamp(newest_start / 1000, timezone.utc)).total_seconds() / 3600 - 0.5
    return newest_start, round(age, 1)


def _meta(label: str, t0: datetime, t1: datetime, n: int, cma_mean, status, pts, bbox) -> dict:
    newest_start, age = newest_info()
    st = [str(x) for x in np.asarray(status).tolist()]
    run = "none" if not st else ("Final (permanent)" if set(st) == {"permanent"} else "includes provisional near-real-time images")
    return {"source_mode": "OBSERVED_SATELLITE", "collection": COLLECTION, "band": BAND, "units": "mm/h (half-hour mean rate)",
            "label": label, "window_utc": [t0.strftime("%Y-%m-%dT%H:%M:%SZ"), t1.strftime("%Y-%m-%dT%H:%M:%SZ")],
            "images": n, "half_hours_with_data": int(np.isfinite(np.asarray(cma_mean, float)).sum()), "lattice_points": len(pts),
            "model_domain_bbox_wgs84": bbox, "status_counts": {s_: st.count(s_) for s_ in sorted(set(st))}, "run": run,
            "extracted_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "newest_image_start_utc": _iso(newest_start), "newest_image_age_h": age,
            "attribution": "NASA GPM IMERG V07 via Google Earth Engine"}


def _save(path: Path, times, pts, rate, cma_mean, status, meta: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / (path.stem + ".tmp.npz")
    np.savez_compressed(tmp, time_start_utc=np.array([_iso(t) for t in times]), lon=np.array([p[0] for p in pts]),
                        lat=np.array([p[1] for p in pts]), rate_mm_h=rate, cma_mean_mm_h=cma_mean, status=np.asarray(status),
                        meta=np.array(json.dumps(meta)))
    tmp.replace(path)


def extract(t0: datetime, t1: datetime, name: str, project: str, label: str) -> dict:
    import ee
    ee.Initialize(project=project)
    box, cma, bbox = domain()
    f = fetch(t0, t1, box, cma)
    if f["n"] == 0:
        raise SystemExit(f"{name}: no IMERG images in {t0}..{t1}")
    meta = _meta(label, t0, t1, f["n"], f["cma_mean"], f["status"], f["pts"], bbox)
    _save(OUT / f"{name}.npz", f["times"], f["pts"], f["rate"], f["cma_mean"], f["status"], meta)
    return meta


def _load_day(path: Path):
    have, pts = {}, None
    if path.exists():
        with np.load(path, allow_pickle=False) as z:
            pts = [(float(a), float(b)) for a, b in zip(z["lon"].tolist(), z["lat"].tolist())]
            for k, t in enumerate(z["time_start_utc"].tolist()):
                have[_ms(datetime.fromisoformat(str(t).replace("Z", "+00:00")))] = (z["rate_mm_h"][k].copy(), float(z["cma_mean_mm_h"][k]), str(z["status"][k]))
    return have, pts


def window(t0: datetime, t1: datetime, project: str, refresh_provisional: bool = False, log=print, fetcher=None) -> dict:
    """A48: fill the daily archive for half-hours starting in [t0, t1). Idempotent: only half-hours a day file does not
    hold yet are fetched (plus its provisional ones with ``refresh_provisional``; NASA later replaces them with the Final
    run). ``fetcher(t0, t1)`` replaces the EE fetch in tests. Returns the per-day index entries written."""
    if fetcher is None:
        import ee
        ee.Initialize(project=project)
        box, cma, bbox = domain()
        fetcher = lambda a, b: fetch(a, b, box, cma)  # noqa: E731
        meta_fn = lambda *x: _meta(*x, bbox)  # noqa: E731
    else:
        meta_fn = lambda label, a, b, n, cm, st, pts: {"label": label, "window_utc": [str(a), str(b)], "images": n,  # noqa: E731
                                                       "run": "test", "status_counts": {}}
    day = datetime(t0.year, t0.month, t0.day, tzinfo=timezone.utc)
    index = {}
    while day < t1:
        d1 = day + timedelta(days=1)
        key = f"{day:%Y-%m-%d}"
        path = ARCHIVE / f"{key}.npz"
        have, pts = _load_day(path)
        slots = list(range(_ms(max(t0, day)), _ms(min(t1, d1)), HALF_HOUR_MS))
        want = [t for t in slots if t not in have or (refresh_provisional and have[t][2] == "provisional")]
        fetched = 0
        if want:
            f = fetcher(datetime.fromtimestamp(min(want) / 1000, timezone.utc), datetime.fromtimestamp((max(want) + HALF_HOUR_MS) / 1000, timezone.utc))
            if f["n"]:
                new_pts = [(float(a), float(b)) for a, b in f["pts"]]
                if pts is not None and pts != new_pts:
                    raise SystemExit(f"{path.name}: lattice differs from the archived file")
                pts = new_pts
                wanted = set(want)
                for k, t in enumerate(f["times"]):
                    if t in wanted:
                        have[t] = (np.asarray(f["rate"][k], np.float32), float(f["cma_mean"][k]), str(f["status"][k]))
                        fetched += 1
        if have:
            times = sorted(have)
            rate = np.stack([have[t][0] for t in times]).astype(np.float32)
            cm = np.array([have[t][1] for t in times], np.float64)
            st = np.array([have[t][2] for t in times])
            meta = meta_fn(f"archive day {key}", day, d1, len(times), cm, st, pts)
            meta.update(expected_half_hours=48, coverage=round(len(times) / 48, 4))
            if fetched or not path.exists():
                _save(path, times, pts, rate, cm, st, meta)
            sc = {s_: int((st == s_).sum()) for s_ in sorted(set(st.tolist()))}
            index[key] = {"file": f"archive/{path.name}", "half_hours": len(times), "coverage": meta["coverage"],
                          "run": "Final (permanent)" if set(sc) == {"permanent"} else "includes provisional near-real-time images",
                          "status_counts": sc, "fetched_now": fetched, "first_utc": _iso(times[0]), "last_utc": _iso(times[-1])}
        else:
            index[key] = {"file": None, "half_hours": 0, "coverage": 0.0, "run": "none", "status_counts": {}, "fetched_now": 0}
        log(f"{key}: {index[key]['half_hours']}/48, fetched {fetched}")
        day = d1
    ip = ARCHIVE / "index.json"
    full = json.loads(ip.read_text(encoding="utf-8")) if ip.exists() else {"days": {}}
    full["days"].update(index)
    full["updated_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    full["format"] = "one npz per UTC day, A40 format (time_start_utc, lon, lat, rate_mm_h [T,P], cma_mean_mm_h, status, meta)"
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    ip.write_text(json.dumps(full, indent=1, sort_keys=True), encoding="utf-8")
    return index


def _parse(v: str) -> datetime:
    t = datetime.fromisoformat(v.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["events", "live", "window"])
    ap.add_argument("--project", default="twinguard-ee")
    ap.add_argument("--start", help="window: first half-hour start (UTC; ISO time or date)")
    ap.add_argument("--end", help="window: end, exclusive (UTC); default = just after the newest image")
    ap.add_argument("--refresh-provisional", action="store_true")
    a = ap.parse_args()
    if a.what == "window":
        import ee
        ee.Initialize(project=a.project)
        t0 = _parse(a.start)
        t1 = _parse(a.end) if a.end else datetime.fromtimestamp(newest_info()[0] / 1000, timezone.utc) + timedelta(minutes=30)
        idx = window(t0, t1, a.project, a.refresh_provisional, log=lambda m: print(m, flush=True))
        print(f"window {t0:%Y-%m-%dT%H:%MZ} .. {t1:%Y-%m-%dT%H:%MZ}: {sum(v['half_hours'] for v in idx.values())} half-hours in "
              f"{sum(1 for v in idx.values() if v['file'])} day files, fetched {sum(v['fetched_now'] for v in idx.values())}", flush=True)
    elif a.what == "events":
        for key, start in EVENTS.items():
            t0 = datetime.fromisoformat(start.replace("Z", "+00:00"))
            m = extract(t0, t0 + timedelta(hours=WINDOW_H), f"event_{key}", a.project, f"canonical event {key}")
            print(key, m["images"], m["lattice_points"], m["status_counts"], flush=True)
    else:
        import ee
        ee.Initialize(project=a.project)
        t1 = datetime.fromtimestamp(newest_info()[0] / 1000, timezone.utc) + timedelta(minutes=30)
        t0 = t1 - timedelta(hours=WINDOW_H)
        m = extract(t0, t1, "live_last72h", a.project, "rolling last 72 h ending at the newest image")
        print("live", m["window_utc"], m["images"], m["status_counts"], "newest age h", m["newest_image_age_h"], flush=True)


if __name__ == "__main__":
    main()
