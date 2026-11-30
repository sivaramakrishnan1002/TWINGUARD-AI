"""B85: forecast skill of past live cycles against IMERG (satellite) and cached ERA5 (reanalysis)."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "ai-service"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from v3_support import SPEC, validate  # noqa: E402

from app import main  # noqa: E402
from app.v3 import router, skill  # noqa: E402

NOW = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)
f = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731


def live_run(root: Path, run_id: str, start: datetime, totals: dict, member_of=None, spread=True):
    d = root / run_id
    d.mkdir(parents=True)
    live = {"forecast_valid_from": f(start), "forecast_valid_to": f(start + timedelta(hours=72))}
    if member_of:
        live["member_of"] = member_of
    if spread:
        live["forecast_spread"] = {"window_utc": [f(start), f(start + timedelta(hours=72))], "models": [
            {"model": m, "label": m.upper(), "status": "ok", "domain_mean_total_mm": v} for m, v in totals.items()]}
    (d / "run.json").write_text(json.dumps({"run_id": run_id, "mode": "live", "state": "completed", "created_at": f(start), "live": live}))


def imerg_file(path: Path, start: datetime, hours: int, rate: float, holes=()):
    n = hours * 2
    rates = np.full((n, 2), rate)
    for h in holes:
        rates[h] = np.nan
    times = [f(start + timedelta(minutes=30 * i)) for i in range(n)]
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, time_start_utc=np.array(times), lon=np.array([80.1, 80.2]), lat=np.array([13.0, 13.1]), rate_mm_h=rates,
             cma_mean_mm_h=rates.mean(axis=1), status=np.array(["provisional"] * n), meta=np.array("{}"))


@pytest.fixture()
def store(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    runs.mkdir()
    monkeypatch.setenv("TWINGUARD_V3_RUNS", str(runs))
    monkeypatch.setenv("TWINGUARD_V3_ARCHIVE", str(tmp_path / "runs_archive"))
    monkeypatch.setenv("TWINGUARD_V3_IMERG", str(tmp_path / "imerg"))
    monkeypatch.setattr(skill, "_domain", lambda: (np.array([13.0, 13.0, 13.1]), np.array([80.1, 80.1, 80.2])))
    skill._CACHE.clear()
    router._SKILL_CACHE.clear()
    t0 = datetime(2026, 11, 18, 0, tzinfo=timezone.utc)
    imerg_file(tmp_path / "imerg" / "archive" / "2026-11-18.npz", t0, 24 * 9, 1.0, holes=range(300, 320))  # 1 mm/h
    live_run(runs, "sim-20261118T000000Z-00000001", t0, {"ecmwf": 80.0, "icon": 60.0})              # ref 72 mm: event
    live_run(tmp_path / "runs_archive", "sim-20261121T000000Z-00000002", t0 + timedelta(days=3), {"ecmwf": 40.0, "icon": 75.0})
    live_run(runs, "sim-20261121T000000Z-00000003", t0 + timedelta(days=3), {"ecmwf": 1.0}, member_of="sim-20261121T000000Z-00000002")
    live_run(runs, "sim-20261129T000000Z-00000004", NOW - timedelta(hours=80), {"ecmwf": 5.0})       # window ended 8 h ago
    live_run(runs, "sim-20261126T000000Z-00000005", datetime(2026, 11, 25, 0, tzinfo=timezone.utc), {"ecmwf": 5.0})  # IMERG ends 27 Nov
    live_run(runs, "sim-20261117T000000Z-00000006", t0 - timedelta(days=1), {}, spread=False)
    return tmp_path


def test_imerg_metrics_skips_and_note(store):
    t = skill.table("imerg", now=NOW)
    assert t["cycles_considered"] == 5 and t["n_cycles"] == 2  # the member is never a cycle
    reasons = {s["run_id"]: s["reason"] for s in t["cycles_skipped"]}
    assert "less than 48 h ago" in reasons["sim-20261129T000000Z-00000004"]
    assert "below 90%" in reasons["sim-20261126T000000Z-00000005"]
    assert "before B66" in reasons["sim-20261117T000000Z-00000006"]
    ec = next(m for m in t["models"] if m["model"] == "ecmwf")
    assert [c["reference_mm"] for c in ec["per_cycle"]] == [72.0, 72.0]  # 1 mm/h; a 20-half-hour gap filled by the mean
    assert ec["bias_mm"] == round(((80 - 72) + (40 - 72)) / 2, 1) and ec["mae_mm"] == 20.0
    assert (ec["hit"], ec["miss"], ec["false_alarm"], ec["correct_negative"]) == (1, 1, 0, 0)
    assert t["events_in_sample"] == 2 and t["small_sample_note"].startswith("n = 2 cycles, 2 reached 50 mm")
    assert t["reference"]["source_mode"] == "OBSERVED_SATELLITE" and t["reference"]["run"] == "provisional"
    assert t["source_mode"] == "DERIVED" and t["window_hours"] == 72


def test_era5_reads_cache_only_and_is_reanalysis(store, monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("the API must not call out")
    monkeypatch.setattr("urllib.request.urlopen", no_network)
    t = skill.table("era5", now=NOW)
    assert t["n_cycles"] == 0 and t["reference"]["source_mode"] == "REANALYSIS"
    assert all("ERA5 not fetched" in s["reason"] or "48 h" in s["reason"] or "B66" in s["reason"] for s in t["cycles_skipped"])
    cache = Path(skill._era5_dir()) / "20261118T00_20261121T00.json"
    cache.write_text(json.dumps({"total_mm": 70.0, "coverage": 1.0}))
    t = skill.table("era5", now=NOW)
    assert t["n_cycles"] == 1 and t["models"][0]["per_cycle"][0]["reference_mm"] == 70.0
    assert "ERA5 (reanalysis)" in t["small_sample_note"]


def test_endpoint_contract(store):
    c = TestClient(main.app)
    r = c.get("/v3/forecast-skill")
    assert r.status_code == 200
    op = SPEC["x-c4-v3-product-api"]["draft_paths"].get("/v3/forecast-skill") or SPEC["x-c4-v3-product-api"]["paths"]["/v3/forecast-skill"]
    errors = validate(r.json(), op["get"]["responses"]["200"]["content"]["application/json"]["schema"])
    assert not errors, errors[:5]
    assert c.get("/v3/forecast-skill", params={"reference": "gauges"}).status_code in (400, 422)


def test_external_calls_ledger_counts_and_refuses(store, monkeypatch):
    """B85 follow-up: CLI fetches are counted in the shared Open-Meteo budget; over budget they are refused."""
    from app.v3 import live
    sched = live.LiveScheduler(clock=lambda: NOW)
    monkeypatch.setattr(live, "SCHEDULER", sched)
    assert sched._calls(sched.load(), "open_meteo", NOW) == 0
    live.reserve_external_calls("open_meteo", 80, "test", now=NOW)
    live.reserve_external_calls("open_meteo", 80, "test", now=NOW)
    assert sched._calls(sched.load(), "open_meteo", NOW) == 160
    assert sched.status()["sources"]["open_meteo"]["calls_today"] == 160
    with pytest.raises(ValueError):
        live.reserve_external_calls("open_meteo", live.DAILY_CALL_BUDGET, "test", now=NOW)
    assert sched._calls(sched.load(), "open_meteo", NOW + timedelta(days=1)) == 0  # per UTC day
