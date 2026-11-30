"""B84: IMERG observed rainfall next to the forcing (replays) and observed-so-far with latency (live)."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "ai-service"))
sys.path.insert(0, str(ROOT))

from app.v3 import observed, static  # noqa: E402

EVENT = {"event_key": "2099-01-02", "label": "Test event", "start_utc": "2099-01-01T00:00:00Z", "end_utc": "2099-01-04T00:00:00Z",
         "interval_minutes": 60, "values_mm": [1.0] * 72, "total_mm": 72.0}


def write_imerg(path: Path, start: str, rates, status="permanent"):
    t0 = datetime.fromisoformat(start.replace("Z", "+00:00"))
    times = [(t0 + timedelta(minutes=30 * i)).strftime("%Y-%m-%dT%H:%M:%SZ") for i in range(len(rates))]
    np.savez(path, time_start_utc=np.array(times), lon=np.zeros(1), lat=np.zeros(1), rate_mm_h=np.asarray(rates, float)[:, None],
             cma_mean_mm_h=np.asarray(rates, float), status=np.array([status] * len(rates)),
             meta=np.array(json.dumps({"source_mode": "OBSERVED_SATELLITE"})))


@pytest.fixture()
def imerg(tmp_path, monkeypatch):
    monkeypatch.setenv("TWINGUARD_V3_IMERG", str(tmp_path / "imerg"))
    (tmp_path / "imerg").mkdir()
    monkeypatch.setattr(static, "events", lambda: [EVENT])
    observed._FILES.clear()
    return tmp_path / "imerg"


def event_doc(hours=48, start="2099-01-02T00:00:00Z"):
    t0 = datetime.fromisoformat(start.replace("Z", "+00:00"))
    frames = [{"index": k, "valid_time_utc": (t0 + timedelta(minutes=30 * k)).strftime("%Y-%m-%dT%H:%M:%SZ")} for k in range(hours * 2 + 1)]
    return {"run_id": "evt-20990101T000000Z-00000001", "mode": "event", "state": "completed", "request": {"event_key": "2099-01-02"},
            "frames": frames}


def test_replay_window_forcing_and_event_total(imerg):
    rates = np.full(144, 2.0)  # 2 mm/h for 72 h = 144 mm over the event
    rates[50] = 20.0  # 25:00 -> peak hour 2099-01-02T01:00 (half-hours 50, 51 = hour 25)
    rates[3] = np.nan  # one missing half-hour, before the run window
    write_imerg(imerg / "event_2099-01-02.npz", "2099-01-01T00:00:00Z", rates)
    o = observed.replay(event_doc())
    assert o["source_mode"] == "OBSERVED_SATELLITE" and o["run"] == "permanent"
    assert o["window_utc"] == ["2099-01-02T00:00:00Z", "2099-01-04T00:00:00Z"]
    assert o["coverage"] == {"half_hours_present": 96, "half_hours_expected": 96}
    assert o["cma_total_mm"] == round((95 * 2.0 + 20.0) * 0.5, 1) and o["forcing_total_mm"] == 48.0
    assert o["peak_hour_utc"]["observed"] == "2099-01-02T01:00:00Z" and len(o["hourly_mm"]) == 48
    assert o["event_total_72h_mm"] == round((142 * 2.0 + 20.0) * 0.5, 1)  # the missing half-hour is not filled
    assert "not rain-gauge" in o["note"]


def test_replay_none_without_file_or_for_other_modes(imerg):
    assert observed.replay(event_doc()) is None
    assert observed.replay({**event_doc(), "mode": "custom"}) is None


def live_doc(start: datetime, hourly=None):
    end = start + timedelta(hours=72)
    f = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    return {"run_id": "sim-20990101T000000Z-00000002", "mode": "live", "state": "completed",
            "live": {"forecast_valid_from": f(start), "forecast_valid_to": f(end),
                     "forecast_spread": {"window_utc": [f(start), f(end)],
                                         "models": [{"model": "ecmwf", "used_by_run": True, "hourly_mm": hourly or [0.5] * 72}]}}}


def test_live_latency_and_unavailable_reasons(imerg):
    start = datetime(2099, 1, 10, 0, tzinfo=timezone.utc)
    assert observed.so_far(live_doc(start), now=start + timedelta(hours=10))["reason"] == "no IMERG file installed"
    write_imerg(imerg / "live_last72h.npz", "2099-01-08T00:00:00Z", np.full(96, 1.0), "provisional")  # newest 09 Jan 23:30
    o = observed.so_far(live_doc(start), now=start + timedelta(hours=10))
    assert o["available"] is False and "lags" in o["reason"] and "10.0 h old" in o["reason"] and o["latency_h"] == 10.0
    assert o["newest_image_start_utc"] == "2099-01-09T23:30:00Z"


def test_live_observed_so_far_with_forecast_same_window(imerg):
    start = datetime(2099, 1, 10, 0, tzinfo=timezone.utc)
    rates = np.full(24, 4.0)
    rates[5] = np.nan  # 1 of 24 half-hours missing -> 96 % coverage
    write_imerg(imerg / "live_last72h.npz", "2099-01-10T00:00:00Z", rates, "provisional")
    o = observed.so_far(live_doc(start), now=start + timedelta(hours=40))
    assert o["available"] is True and o["window_utc"] == ["2099-01-10T00:00:00Z", "2099-01-10T12:00:00Z"]
    assert o["coverage"] == {"half_hours_present": 23, "half_hours_expected": 24} and o["run"] == "provisional"
    assert o["cma_total_mm"] == 46.0 and o["forecast_same_window_mm"] == 6.0 and o["latency_h"] == 28.0
    sparse = np.full(24, np.nan)
    sparse[::3] = 1.0
    sparse[23] = 1.0  # newest image at 11:30, but only 9 of 24 half-hours present
    write_imerg(imerg / "live_last72h.npz", "2099-01-10T00:00:00Z", sparse, "provisional")
    observed._FILES.clear()
    o = observed.so_far(live_doc(start), now=start + timedelta(hours=40))
    assert o["available"] is False and "coverage below 80 %" in o["reason"]


def test_files_are_unioned(imerg):
    write_imerg(imerg / "a.npz", "2099-01-02T00:00:00Z", np.full(48, 1.0))
    write_imerg(imerg / "b.npz", "2099-01-03T00:00:00Z", np.full(48, 3.0), "provisional")
    o = observed.replay(event_doc())
    assert o["coverage"]["half_hours_present"] == 96 and o["run"] == "mixed" and o["cma_total_mm"] == 96.0


def test_outputs_match_drafted_schemas(imerg):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from v3_support import SPEC, validate
    comps = SPEC["x-c4-v3-product-api"]["components"]["schemas"]
    write_imerg(imerg / "event_2099-01-02.npz", "2099-01-01T00:00:00Z", np.full(144, 2.0))
    o = observed.replay(event_doc())
    assert not validate(o, comps["ObservedRainfall"])
    assert o["attribution"] == "NASA GPM IMERG V07 via Google Earth Engine" and o["source_mode"] == "OBSERVED_SATELLITE"
    start = datetime(2099, 1, 2, 0, tzinfo=timezone.utc)
    for now in (start + timedelta(hours=30), start - timedelta(hours=1) + timedelta(hours=2)):
        so = observed.so_far(live_doc(start), now=now)
        assert not validate(so, comps["ObservedSoFar"]), validate(so, comps["ObservedSoFar"])
        assert so["attribution"] == "NASA GPM IMERG V07 via Google Earth Engine" and so["source_mode"] == "OBSERVED_SATELLITE"
