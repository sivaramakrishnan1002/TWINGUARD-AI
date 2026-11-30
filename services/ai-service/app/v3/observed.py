"""Observed satellite rainfall (B84): GPM IMERG V07 from the A40 files, next to the rainfall a run used.

- Event replays: ``SimulationRun.observed_rainfall``. IMERG over the run's own window, the run's forcing over the same
  window, coverage, hourly series and peaks, plus the IMERG total over the event's full 72 h.
- Live runs: ``observed_so_far`` on ``/v3/live/latest`` and on the run's ``live`` block. IMERG since the forecast window
  started, up to the newest image, with its latency. Earth Engine's IMERG lags 20–34 h, so for the newest cycle this
  is usually unavailable; it says why.

The service only reads ``TWINGUARD_V3_IMERG`` (default ``/app/data/features/v3/imerg``), written by Lane A's
``python -m pipelines.a40_imerg.extract``. It makes no Earth Engine calls and holds no credentials. Values are
OBSERVED_SATELLITE: satellite precipitation estimates, not rain-gauge observations.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from . import config

SOURCE_MODE = "OBSERVED_SATELLITE"
PRODUCT = "GPM IMERG V07 (NASA/GPM_L3/IMERG_V07)"
ATTRIBUTION = "NASA GPM IMERG V07 via Google Earth Engine"
NOTE = "Satellite precipitation estimate (IMERG), CMA area-weighted mean; not rain-gauge observations."
MIN_COVERAGE = 0.8
HALF_HOUR = timedelta(minutes=30)
_LOCK = threading.Lock()
_FILES: dict[str, tuple[tuple, dict]] = {}


def root() -> Path:
    return config.env_path("TWINGUARD_V3_IMERG", "/app/data/features/v3/imerg")


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(text) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _load(path: Path) -> dict:
    stamp = (path.stat().st_mtime_ns, path.stat().st_size)
    with _LOCK:
        hit = _FILES.get(str(path))
        if hit and hit[0] == stamp:
            return hit[1]
    with np.load(path, allow_pickle=False) as z:
        times = [_parse(t) for t in z["time_start_utc"].tolist()]
        data = {"times": times, "cma": np.asarray(z["cma_mean_mm_h"], np.float64), "status": [str(s) for s in z["status"].tolist()],
                "meta": json.loads(str(z["meta"]))}
    with _LOCK:
        _FILES[str(path)] = (stamp, data)
    return data


def files() -> list[dict]:
    directory = root()
    if not directory.exists():
        return []
    return [_load(p) for p in sorted(directory.glob("*.npz"))]


def series(start: datetime, end: datetime, until: datetime | None = None) -> dict:
    """Half-hour CMA means (mm/h) in [start, end) from the union of the files; NaN where no file has the half-hour."""
    n = max(0, int((end - start) / HALF_HOUR))
    values = np.full(n, np.nan)
    status: list[str | None] = [None] * n
    newest = None
    for f in files():
        for t, v, s in zip(f["times"], f["cma"], f["status"]):
            if t is None or not np.isfinite(v) or (until is not None and t + HALF_HOUR > until):
                continue  # an image not yet ended at `until` (clock skew) is ignored
            newest = t if newest is None or t > newest else newest
            k = int((t - start) / HALF_HOUR)
            if 0 <= k < n and (t - start) % HALF_HOUR == timedelta(0) and not np.isfinite(values[k]):
                values[k], status[k] = v, s
    return {"values": values, "status": status, "newest": newest}


def _run_kind(status: list) -> str | None:
    kinds = {s for s in status if s}
    if not kinds:
        return None
    return "permanent" if kinds == {"permanent"} else "provisional" if kinds == {"provisional"} else "mixed"


def _hourly(values: np.ndarray) -> list:
    """mm per hour from half-hour rates: (r1 + r2) x 0.5; null when either half is missing."""
    out = []
    for i in range(0, len(values) - 1, 2):
        a, b = values[i], values[i + 1]
        out.append(round(float((a + b) * 0.5), 3) if np.isfinite(a) and np.isfinite(b) else None)
    return out


def _peak(hourly: list, start: datetime) -> str | None:
    vals = [v if v is not None else -1.0 for v in hourly]
    return iso(start + timedelta(hours=int(np.argmax(vals)))) if vals and max(vals) > 0 else None


def replay(doc: dict) -> dict | None:
    """ObservedRainfall for an event replay, or None (not an event run, no IMERG for it, or no frames list)."""
    request = doc.get("request") or {}
    if doc.get("mode") != "event" or doc.get("state") != "completed" or not doc.get("frames"):
        return None
    key = request.get("event_key") or request.get("event_id")
    from . import static
    try:
        event = next((e for e in static.events() if e.get("event_key") == key), None)
    except Exception:  # noqa: BLE001 - no event catalogue installed
        event = None
    if event is None:
        return None
    start = _parse(doc["frames"][0]["valid_time_utc"])
    end = _parse(doc["frames"][-1]["valid_time_utc"])
    ev_start, ev_end = _parse(event["start_utc"]), _parse(event["end_utc"])
    if not start or not end or end <= start:
        return None
    obs = series(start, end)
    present = int(np.isfinite(obs["values"]).sum())
    if present == 0:
        return None
    total = float(np.nansum(obs["values"]) * 0.5)
    hourly = _hourly(obs["values"])
    # the run's own forcing over the same window (hourly event input, starting at the event start)
    step = timedelta(minutes=int(event.get("interval_minutes", 60)))
    forcing = [(ev_start + k * step, float(v)) for k, v in enumerate(event["values_mm"])]
    window_forcing = [(t, v) for t, v in forcing if start <= t < end]
    forcing_total = sum(v for _, v in window_forcing)
    f_hourly = [v for _, v in window_forcing]
    full = series(ev_start, ev_end)
    full_present = int(np.isfinite(full["values"]).sum())
    return {"source_mode": SOURCE_MODE, "product": PRODUCT, "run": _run_kind(obs["status"]),
            "window_utc": [iso(start), iso(end)], "cma_total_mm": round(total, 1),
            "forcing_total_mm": round(forcing_total, 1),
            "ratio_observed_over_forcing": round(total / forcing_total, 3) if forcing_total > 0 else None,
            "coverage": {"half_hours_present": present, "half_hours_expected": len(obs["values"])},
            "hourly_mm": hourly, "peak_hour_utc": {"observed": _peak(hourly, start), "forcing": _peak(f_hourly, start)},
            "event_total_72h_mm": round(float(np.nansum(full["values"]) * 0.5), 1) if full_present else None,
            "event_window_utc": [iso(ev_start), iso(ev_end)], "note": NOTE, "attribution": ATTRIBUTION}


def so_far(doc: dict, now: datetime | None = None) -> dict | None:
    """ObservedSoFar for a live run: IMERG since its forecast window start, up to the newest image."""
    live = doc.get("live") or {}
    spread = live.get("forecast_spread") or {}
    start = _parse(live.get("forecast_valid_from") or (spread.get("window_utc") or [None])[0])
    end = _parse(live.get("forecast_valid_to") or (spread.get("window_utc") or [None, None])[1])
    if doc.get("mode") != "live" or not start or not end:
        return None
    now = now or datetime.now(timezone.utc)
    base = {"source_mode": SOURCE_MODE, "product": PRODUCT, "available": False, "reason": None, "window_utc": None,
            "newest_image_start_utc": None, "latency_h": None, "coverage": None, "cma_total_mm": None,
            "forecast_same_window_mm": None, "run": None, "attribution": ATTRIBUTION}
    if not files():
        return {**base, "reason": "no IMERG file installed"}
    obs = series(start, min(end, now), until=now)
    newest = obs["newest"]
    if newest is not None:
        base.update(newest_image_start_utc=iso(newest), latency_h=round((now - (newest + HALF_HOUR)).total_seconds() / 3600, 1))
    stop = min(end, now, newest + HALF_HOUR) if newest is not None else start
    if stop <= start:
        lag = f"newest image {base['latency_h']} h old" if base["latency_h"] is not None else "no image yet"
        return {**base, "reason": f"IMERG lags behind real time ({lag}): no image yet for this forecast window"}
    k = int((stop - start) / HALF_HOUR)
    values, status = obs["values"][:k], obs["status"][:k]
    present = int(np.isfinite(values).sum())
    coverage = {"half_hours_present": present, "half_hours_expected": k}
    base.update(window_utc=[iso(start), iso(stop)], coverage=coverage, run=_run_kind(status))
    if present == 0:
        return {**base, "reason": "no IMERG file covers this forecast window"}
    if present < MIN_COVERAGE * k:
        return {**base, "reason": f"IMERG coverage below {int(MIN_COVERAGE * 100)} % for the elapsed window"}
    driving = next((m for m in spread.get("models") or [] if m.get("used_by_run")), None)
    hours = int((stop - start).total_seconds() // 3600)
    spread_start = _parse((spread.get("window_utc") or [None])[0])
    forecast = None
    if driving and driving.get("hourly_mm") and spread_start:
        off = int((start - spread_start).total_seconds() // 3600)
        part = driving["hourly_mm"][max(off, 0):max(off, 0) + hours]
        forecast = round(float(sum(part)), 1) if len(part) == hours else None
    return {**base, "available": True, "cma_total_mm": round(float(np.nansum(values) * 0.5), 1), "forecast_same_window_mm": forecast,
            "forecast_model": driving.get("model") if driving else None}
