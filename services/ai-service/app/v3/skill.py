"""Per-model forecast skill of past live cycles (B85): 72 h domain-mean forecast totals against a reference.

For every stored live headline (the run store and ``runs_archive``) with a B66 ``forecast_spread``, each model's
``domain_mean_total_mm`` over the 72 h window is compared with a reference total over the same window and the same
domain (the active cells of citywide_120m, each taking its nearest reference point, as ``forecast_spread`` does):

- ``imerg`` (default): GPM IMERG V07 half-hours from the A40/A48 files (OBSERVED_SATELLITE, satellite estimate).
- ``era5``: ERA5 hourly precipitation from the Open-Meteo archive API (REANALYSIS: model-assimilated, not an
  observation). Fetched at most once per window and cached on disk; past data does not change.

A cycle is skipped when its window ended less than MIN_AGE_H ago (the reference is still filling in), when the
reference covers under COVERAGE of its half-hours, or when it has no spread. Metrics per model: bias and MAE in mm, and
hit / miss / false alarm / correct negative for the 72 h total reaching ``event_threshold_mm``. The sample is small
and says so; this is not a validated skill score.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from . import config

WINDOW_H = 72
MIN_AGE_H = 48
COVERAGE = 0.9
EVENT_MM = 50.0
DOMAIN = "Same citywide_120m active cells as forecast_spread (nearest reference point)."
ERA5_URL = "https://archive-api.open-meteo.com/v1/archive"
ERA5_LAG_DAYS = 5
_LOCK = threading.Lock()
_CACHE: dict = {}


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(text) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------ cycles
HISTORY = "cycles.jsonl"


def _history_path() -> Path:
    path = config.runs_dir() / "_skill"
    path.mkdir(parents=True, exist_ok=True)
    return path / HISTORY


def _summary_doc(doc: dict) -> dict | None:
    """The part of a live headline that skill needs, so history survives the run's retention (B103)."""
    live = doc.get("live") or {}
    spread = live.get("forecast_spread") or {}
    if doc.get("mode") != "live" or live.get("member_of") or not spread.get("models"):
        return None
    return {"run_id": doc["run_id"], "mode": "live", "state": "completed", "created_at": doc.get("created_at"),
            "live": {"forecast_spread": {"window_utc": spread.get("window_utc"),
                                         "models": [{k: m.get(k) for k in ("model", "label", "status", "domain_mean_total_mm")}
                                                    for m in spread["models"]]}}}


def _history() -> dict[str, dict]:
    try:
        lines = _history_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    out = {}
    for line in lines:
        try:
            rec = json.loads(line)
            out.setdefault(rec["run_id"], rec)
        except (ValueError, KeyError):
            continue
    return out


def record_cycle(doc: dict) -> bool:
    """Append a published live headline to the skill history (append-only; once per run_id). True when written."""
    rec = _summary_doc(doc)
    if rec is None:
        return False
    with _LOCK:
        if rec["run_id"] in _history():
            return False
        with open(_history_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, separators=(",", ":")) + "\n")
    return True


def backfill_history() -> int:
    """One-off: record every headline still in the store or the archive. Returns how many were added."""
    return sum(record_cycle(d) for d in _documents())


def cycles() -> list[dict]:
    """Live headlines (not members) with a forecast spread: the skill history plus the store and the archive."""
    out = dict(_history())
    for doc in _documents():
        out.setdefault(doc["run_id"], doc)
    return sorted(out.values(), key=lambda d: d.get("created_at") or "")


def _documents() -> list[dict]:
    """Live headline run documents (not members) from the store and the archive."""
    from .archive import archive_dir as archive_root
    out, seen = [], set()
    for root in (config.runs_dir(), archive_root()):
        if not root.exists():
            continue
        for path in sorted(root.glob("sim-*/run.json")):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            live = doc.get("live") or {}
            if doc.get("mode") != "live" or doc.get("state") != "completed" or live.get("member_of") or doc["run_id"] in seen:
                continue
            seen.add(doc["run_id"])
            out.append(doc)
    return sorted(out, key=lambda d: d.get("created_at") or "")


def _domain():
    """(lat, lon) of the active citywide_120m cells, as in live.forecast_spread."""
    static_npz = config.a25_root() / "citywide_120m" / "static.npz"
    with np.load(static_npz, allow_pickle=False) as z:
        active = z["active"].astype(bool)
        return np.asarray(z["cell_lat"], float)[active], np.asarray(z["cell_lon"], float)[active]


def _weights(lat_pts, lon_pts, cell_lat, cell_lon) -> np.ndarray:
    """Share of domain cells whose nearest reference point is each point."""
    from scipy.spatial import cKDTree
    _, idx = cKDTree(np.column_stack([lat_pts, lon_pts])).query(np.column_stack([cell_lat, cell_lon]))
    return np.bincount(idx, minlength=len(lat_pts)) / float(len(idx))


# ------------------------------------------------------------------------------------------------ IMERG
def imerg_points() -> dict:
    """Half-hour domain-mean rates (mm/h) keyed by start time, from every IMERG file (archive included)."""
    from . import observed
    root = observed.root()
    files = sorted(root.rglob("*.npz")) if root.exists() else []
    stamp = tuple((str(p), p.stat().st_mtime_ns) for p in files)
    with _LOCK:
        if _CACHE.get("imerg_stamp") == stamp:
            return _CACHE["imerg"]
    cell_lat, cell_lon = _domain()
    series: dict[datetime, tuple[float, str]] = {}
    for path in files:
        with np.load(path, allow_pickle=False) as z:
            if "rate_mm_h" not in z.files:
                continue
            w = _weights(np.asarray(z["lat"], float), np.asarray(z["lon"], float), cell_lat, cell_lon)
            rates = np.asarray(z["rate_mm_h"], float)
            status = [str(s) for s in z["status"].tolist()]
            for t, row, s in zip(z["time_start_utc"].tolist(), rates, status):
                when = _parse(t)
                if when is None or when in series or not np.all(np.isfinite(row[w > 0])):
                    continue
                series[when] = (float(np.dot(w, np.nan_to_num(row))), s)
    with _LOCK:
        _CACHE.update(imerg=series, imerg_stamp=stamp)
    return series


def imerg_total(start: datetime, end: datetime) -> tuple[float | None, float, str | None]:
    """(total mm or None, coverage, run) over [start, end)."""
    series = imerg_points()
    n = int((end - start) / timedelta(minutes=30))
    got = [series.get(start + k * timedelta(minutes=30)) for k in range(n)]
    present = [g for g in got if g is not None]
    coverage = len(present) / n if n else 0.0
    kinds = {s for _, s in present}
    run = None if not kinds else ("permanent" if kinds == {"permanent"} else "provisional" if kinds == {"provisional"} else "mixed")
    if coverage < COVERAGE:
        return None, coverage, run
    # missing half-hours (at most 10 %) are filled with the window's mean rate, so totals stay comparable
    mean = float(np.mean([v for v, _ in present]))
    return round(mean * 0.5 * n, 1), coverage, run


# ------------------------------------------------------------------------------------------------ ERA5
def _era5_dir() -> Path:
    path = config.runs_dir() / "_skill" / "era5"
    path.mkdir(parents=True, exist_ok=True)
    return path


def era5_total(start: datetime, end: datetime, budget: dict) -> tuple[float | None, float, str | None]:
    """ERA5 domain-mean total over the window, from the disk cache or (at most budget['calls'] times) the archive API."""
    cache = _era5_dir() / f"{start:%Y%m%dT%H}_{end:%Y%m%dT%H}.json"
    if cache.exists():
        doc = json.loads(cache.read_text(encoding="utf-8"))
        return doc["total_mm"], doc["coverage"], "reanalysis"
    if datetime.now(timezone.utc) - end < timedelta(days=ERA5_LAG_DAYS) or budget.get("calls", 0) <= 0:
        return None, 0.0, None
    from services.flood_engine import forcing as fm
    cell_lat, cell_lon = _domain()
    bounds = [float(cell_lon.min()), float(cell_lat.min()), float(cell_lon.max()), float(cell_lat.max())]
    lat, lon = fm.lattice(bounds)
    import urllib.parse
    import urllib.request
    query = urllib.parse.urlencode({"latitude": ",".join(f"{v:.4f}" for v in lat), "longitude": ",".join(f"{v:.4f}" for v in lon),
                                    "start_date": f"{start:%Y-%m-%d}", "end_date": f"{end:%Y-%m-%d}", "hourly": "precipitation",
                                    "timezone": "GMT"})
    from . import live
    live.reserve_external_calls("open_meteo", len(lat), "B85 ERA5 skill CLI")  # refuses past the shared daily budget
    budget["calls"] -= 1
    with urllib.request.urlopen(urllib.request.Request(f"{ERA5_URL}?{query}", headers={"User-Agent": "TwinGuard/1"}), timeout=60) as r:
        body = json.loads(r.read().decode("utf-8"))
    rows = body if isinstance(body, list) else [body]
    w = _weights(np.asarray(lat, float), np.asarray(lon, float), cell_lat, cell_lon)
    times = [_parse(t + "Z") for t in rows[0]["hourly"]["time"]]
    keep = [i for i, t in enumerate(times) if t and start <= t < end]
    values = np.array([[row["hourly"]["precipitation"][i] if row["hourly"]["precipitation"][i] is not None else np.nan
                        for i in keep] for row in rows], float)
    coverage = float(np.isfinite(values).all(axis=0).mean()) if values.size else 0.0
    total = round(float(np.nansum(w[:, None] * values)), 1) if coverage >= COVERAGE else None
    budget["points"] = budget.get("points", 0) + len(rows)
    cache.write_text(json.dumps({"total_mm": total, "coverage": coverage, "fetched_at": iso(datetime.now(timezone.utc)),
                                 "points": len(rows), "source": ERA5_URL}), encoding="utf-8")
    return total, coverage, "reanalysis"


# ------------------------------------------------------------------------------------------------ table
def _note(n: int, events: int, threshold: float, kind: str) -> str:
    ref = "IMERG (satellite estimate)" if kind == "imerg" else "ERA5 (reanalysis)"
    return (f"n = {n} cycle{'s' if n != 1 else ''}, {events} reached {threshold:g} mm in {ref}: a small sample, "
            "not a validated skill score.")


def table(reference: str = "imerg", now: datetime | None = None, event_mm: float = EVENT_MM, era5_calls: int = 0) -> dict:
    """The skill table. ``era5_calls`` > 0 lets this call fetch that many uncached ERA5 windows (the CLI only; API
    requests read the cache and never call out)."""
    now = now or datetime.now(timezone.utc)
    docs = cycles()
    skipped, rows = [], []
    budget = {"calls": era5_calls}
    runs: set[str] = set()
    for doc in docs:
        spread = (doc.get("live") or {}).get("forecast_spread") or {}
        window = spread.get("window_utc") or []
        start, end = (_parse(window[0]), _parse(window[1])) if len(window) == 2 else (None, None)
        if not start or not end or not spread.get("models"):
            skipped.append({"run_id": doc["run_id"], "reason": "no forecast_spread (cycle before B66)"})
            continue
        if now - end < timedelta(hours=MIN_AGE_H):
            skipped.append({"run_id": doc["run_id"], "reason": f"window ended less than {MIN_AGE_H} h ago (reference still filling in)"})
            continue
        try:
            total, coverage, run = imerg_total(start, end) if reference == "imerg" else era5_total(start, end, budget)
        except Exception as error:  # noqa: BLE001 - a reference failure skips the cycle
            skipped.append({"run_id": doc["run_id"], "reason": f"reference unavailable ({type(error).__name__})"})
            continue
        if total is None:
            why = (f"reference coverage {coverage:.1%} below {COVERAGE:.0%}" if reference == "imerg" or coverage
                   else "ERA5 not fetched yet (archive lag, or the daily fetch budget is used)")
            skipped.append({"run_id": doc["run_id"], "reason": why})
            continue
        rows.append({"doc": doc, "spread": spread, "window": [iso(start), iso(end)], "reference_mm": total, "run": run})
        if run:
            runs.add(run)
    models: dict[str, dict] = {}
    for row in rows:
        for m in row["spread"]["models"]:
            if m.get("status") != "ok" or m.get("domain_mean_total_mm") is None:
                continue
            entry = models.setdefault(m["model"], {"model": m["model"], "label": m.get("label"), "per_cycle": []})
            entry["per_cycle"].append({"run_id": row["doc"]["run_id"], "window_utc": row["window"],
                                       "forecast_mm": float(m["domain_mean_total_mm"]), "reference_mm": row["reference_mm"]})
    out_models = []
    for entry in models.values():
        f = np.array([c["forecast_mm"] for c in entry["per_cycle"]])
        r = np.array([c["reference_mm"] for c in entry["per_cycle"]])
        fe, re = f >= event_mm, r >= event_mm
        out_models.append({**entry, "n": int(len(f)), "bias_mm": round(float(np.mean(f - r)), 1) if len(f) else None,
                           "mae_mm": round(float(np.mean(np.abs(f - r))), 1) if len(f) else None,
                           "hit": int(np.sum(fe & re)), "miss": int(np.sum(~fe & re)), "false_alarm": int(np.sum(fe & ~re)),
                           "correct_negative": int(np.sum(~fe & ~re))})
    events = int(sum(1 for row in rows if row["reference_mm"] >= event_mm))
    run_kind = None if not runs else (runs.pop() if len(runs) == 1 else "mixed")
    return {"n_cycles": len(rows), "window_hours": WINDOW_H, "cycles_considered": len(docs), "cycles_skipped": skipped,
            "event_threshold_mm": event_mm, "models": sorted(out_models, key=lambda m: m["model"]),
            "reference": {"kind": reference, "source_mode": "OBSERVED_SATELLITE" if reference == "imerg" else "REANALYSIS",
                          "coverage_threshold": COVERAGE, "domain": DOMAIN, "run": run_kind,
                          "min_window_age_h": MIN_AGE_H},
            "events_in_sample": events, "small_sample_note": _note(len(rows), events, event_mm, reference),
            "computed_at": iso(now), "source_mode": "DERIVED"}


def main(argv: list[str] | None = None) -> int:
    """python -m app.v3.skill [imerg|era5] [out.json] [--fetch N] | backfill-history: the skill table (B85 evidence)."""
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["backfill-history"]:
        added = backfill_history()
        print(json.dumps({"added": added, "history": len(_history()), "file": str(_history_path())}))
        return 0
    fetch = 0
    if "--fetch" in args:  # ERA5 only: archive API batches allowed in this run (each is one multi-point request)
        i = args.index("--fetch")
        fetch = int(args[i + 1])
        del args[i:i + 2]
    reference = args[0] if args else "imerg"
    out = Path(args[1]) if len(args) > 1 else None
    t0 = time.perf_counter()
    result = table(reference, era5_calls=fetch)
    result["seconds"] = round(time.perf_counter() - t0, 1)
    text = json.dumps(result, indent=1)
    if out:
        out.write_text(text, encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("n_cycles", "cycles_considered", "events_in_sample", "small_sample_note")}))
    for m in result["models"]:
        print(m["model"], m["n"], m["bias_mm"], m["mae_mm"], m["hit"], m["miss"], m["false_alarm"], m["correct_negative"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
