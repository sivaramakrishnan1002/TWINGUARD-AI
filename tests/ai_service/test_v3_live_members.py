"""B68 / CR-023: extra 60 m forecast-model members on live cycles (driest and median model), within a 30 min budget."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "ai-service"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_v3_a25_adapter import _fine_grids, env, fake_run_scenario  # noqa: E402,F401 - reuse the A25 fixture
from test_v3_forecast_spread import SplitOpenMeteo  # noqa: E402
from test_v3_live import Clock, FakeReservoir  # noqa: E402
from v3_support import assert_contract  # noqa: E402

from app.v3 import live, static  # noqa: E402
from app.v3.runs import MANAGER  # noqa: E402
from services.flood_engine import scenario  # noqa: E402


def _cycle(env, monkeypatch, rates, hour=0):
    _fine_grids()
    monkeypatch.setenv("TWINGUARD_V3_LIVE", "1")
    monkeypatch.setenv("TWINGUARD_V3_LIVE_CELL_M", "120")  # fixture grids; the member size is fixed at 60 m
    monkeypatch.setattr(scenario, "run_scenario", fake_run_scenario(env["calls"]))
    clock = Clock(datetime(2026, 11, 17, 3, 0, tzinfo=timezone.utc) + timedelta(hours=3 * len(env["calls"]) + hour))
    om = SplitOpenMeteo(clock, rates)
    sched = live.LiveScheduler(clock=clock, fetch_forecast=om, fetch_reservoir=FakeReservoir(clock), forecast_calls=lambda b: 240)
    monkeypatch.setattr(live, "SCHEDULER", sched)
    static.clear_cache()
    before = len(env["calls"])
    run_id = sched.run_cycle("catch_up")
    assert run_id and om.calls == 1  # members reuse the fetched snapshot: no extra upstream call
    return run_id, env["calls"][before:], sched


def test_driest_and_median_members(env, monkeypatch):
    client = env["client"]
    head, calls, sched = _cycle(env, monkeypatch, [2.0, 0.5, 0.0])  # ECMWF 144 (headline), UKMO 36, ICON 0 mm
    assert [c["citywide_cell_m"] for c in calls] == [120, 60, 60]  # headline first, then two 60 m members
    latest = assert_contract(client.get("/v3/live/latest"), "/v3/live/latest")
    assert latest["run_id"] == head  # the headline stays the live run
    members = {m["role"]: m for m in latest["members"]}
    assert members["driest"]["model"] == "icon_global" and members["median"]["model"] == "ukmo_global_deterministic_10km"
    for m in members.values():
        assert m["state"] == "completed" and m["cell_size_m"] == 60 and m["grid_name"] == "citywide_60m" and m["summary"]
        run = assert_contract(client.get(f"/v3/simulations/{m['run_id']}"), "/v3/simulations/{run_id}")
        assert run["run_kind"] == "LIVE_FORECAST" and MANAGER.get(m["run_id"])["request"]["cell_m"] == 60
        assert run["live"]["member_of"] == {"headline_run_id": head, "role": m["role"], "model": m["model"]}
        job = __import__("json").loads((MANAGER.run_dir(m["run_id"]) / "job.json").read_text(encoding="utf-8"))
        from app.v3 import weather
        snap = weather.load_forecast_snapshot(job["live_snapshot"])  # the member is driven by its own model only
        assert [x.model for x in snap.models] == [m["model"]]
    status = assert_contract(client.get("/v3/live/status"), "/v3/live/status")
    assert status["last_good_run_id"] == head and status["latest"]["members"] == latest["members"]
    headline = assert_contract(client.get(f"/v3/simulations/{head}"), "/v3/simulations/{run_id}")
    assert headline["live"]["members"] == latest["members"] and "member_of" not in headline["live"]
    assert sorted(sched.load()["member_runs"]) == sorted(m["run_id"] for m in members.values())


def test_role_on_headline_model_is_skipped(env, monkeypatch):
    _head, calls, _ = _cycle(env, monkeypatch, [0.5, 2.0, 0.0])  # ECMWF is the median: no median member
    members = {m["role"]: m for m in env["client"].get("/v3/live/latest").json()["members"]}
    assert members["median"]["state"] == "skipped" and members["median"]["skipped_reason"] == "same model as headline"
    assert members["median"]["run_id"] is None and members["driest"]["state"] == "completed"
    assert [c["citywide_cell_m"] for c in calls] == [120, 60]


def test_members_skipped_when_over_budget(env, monkeypatch):
    monkeypatch.setattr(live, "CYCLE_BUDGET_S", 0)
    head, calls, _ = _cycle(env, monkeypatch, [2.0, 0.5, 0.0])
    members = env["client"].get("/v3/live/latest").json()["members"]
    assert {m["state"] for m in members} == {"skipped"} and all("cycle budget" in m["skipped_reason"] for m in members)
    assert len(calls) == 1 and env["client"].get("/v3/live/latest").json()["run_id"] == head  # headline unaffected


def test_members_can_be_switched_off(env, monkeypatch):
    monkeypatch.setenv("TWINGUARD_V3_LIVE_MEMBERS", "0")
    _head, calls, _ = _cycle(env, monkeypatch, [2.0, 0.5, 0.0])
    assert len(calls) == 1 and env["client"].get("/v3/live/latest").json()["members"] is None


def test_member_plan_edges():
    def spread(totals, driving="a"):
        return {"driving_model": driving, "models": [{"model": k, "label": k, "status": "ok", "domain_mean_total_mm": v}
                                                     for k, v in totals.items()]}
    assert live.member_plan(None) == []
    assert [(m["role"], m["model"], m["state"]) for m in live.member_plan(spread({"a": 9.0, "b": 1.0}))] == [("driest", "b", "queued")]
    plan = live.member_plan(spread({"a": 0.0, "b": 5.0, "c": 9.0}))
    assert [(m["role"], m["model"], m["state"]) for m in plan] == [("driest", "a", "skipped"), ("median", "b", "queued")]


def test_ties_prefer_models_other_than_the_headline():
    """Real cycle 2026-11-17 10:27Z: all three models 0.0 mm. A tie must not hand a role to the headline's own model."""
    spread = {"driving_model": "ecmwf_ifs", "models": [{"model": k, "label": k, "status": "ok", "domain_mean_total_mm": 0.0}
                                                       for k in ("ecmwf_ifs", "ukmo_global_deterministic_10km", "icon_global")]}
    plan = live.member_plan(spread)
    assert [(m["role"], m["model"], m["state"]) for m in plan] == [("driest", "icon_global", "queued"),
                                                                  ("median", "ukmo_global_deterministic_10km", "queued")]
