"""B51 (CR-021 / OD-2026-11-10): live forecast scheduler and /v3/live endpoints, with a fake clock and fake transports."""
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

from v3_support import assert_contract, build_fixture, custom_request  # noqa: E402

from app import main  # noqa: E402
from app.v3 import live, static  # noqa: E402
from app.v3.runs import MANAGER  # noqa: E402

DISCLAIMER = "Model forecast — not an official warning"
T0 = datetime(2026, 11, 10, 6, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


class FakeOpenMeteo:
    """A23-shaped lattice snapshot; rain changes per call so each cycle has distinct forcing."""

    def __init__(self, clock):
        self.clock, self.calls, self.fail = clock, 0, False

    def __call__(self, bounds):
        from services.flood_engine import forcing as fm
        self.calls += 1
        if self.fail:
            raise OSError("HTTP 429 after one back-off, secret=abc")
        hours = fm.PAST_HOURS + fm.FORECAST_HOURS
        lat, lon = fm.lattice(bounds)
        start = self.clock().replace(minute=0) - timedelta(hours=fm.PAST_HOURS - 1)
        times = [(start + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(hours)]
        rain = np.full((lat.size, hours), 1.0 + 0.5 * self.calls)
        models = [fm.ModelForcing(m, label, km, "https://api.open-meteo.com/v1/forecast", f"{self.calls:064x}", times,
                                  lat, lon, lat, lon, rain) for m, label, km in fm.MODELS]
        return fm.ForcingSnapshot(fetched_at=self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"), lattice_deg=fm.LATTICE_DEG, models=models)


class FakeReservoir:
    def __init__(self, clock):
        self.clock, self.calls = clock, 0

    def __call__(self):
        self.calls += 1
        day = (self.clock() - timedelta(days=1)).strftime("%Y-%m-%d")
        return {"received_at": self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"), "source_date": day,
                "records": [{"reservoir_id": "POONDI", "source_date": day, "water_level_m": 10.5}]}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    grid_dir, product_dir = build_fixture(tmp_path)
    for key, value in {"TWINGUARD_LIVE_STATIC": str(grid_dir), "TWINGUARD_V3_PRODUCT_STATIC": str(product_dir),
                       "TWINGUARD_V3_RUNS": str(tmp_path / "runs"), "TWINGUARD_V3_INLINE_WORKER": "1",
                       "TWINGUARD_V3_MEMBERS": "1", "TWINGUARD_V3_RUN_MIN_INTERVAL_S": "0", "TWINGUARD_V3_ENGINE": "a06",
                       "TWINGUARD_V3_DEVICE_PROBE": "0", "TWINGUARD_V3_LIVE": "1"}.items():
        monkeypatch.setenv(key, value)
    static.clear_cache()
    clock = Clock(T0)
    om, cfm = FakeOpenMeteo(clock), FakeReservoir(clock)
    sched = live.LiveScheduler(clock=clock, fetch_forecast=om, fetch_reservoir=cfm, forecast_calls=lambda b: 240)
    monkeypatch.setattr(live, "SCHEDULER", sched)
    yield {"client": TestClient(main.app), "clock": clock, "om": om, "cfm": cfm, "sched": sched, "mp": monkeypatch}
    MANAGER.wait_idle(60)
    static.clear_cache()


def test_disabled_switch(env, monkeypatch):
    monkeypatch.setenv("TWINGUARD_V3_LIVE", "0")
    client = env["client"]
    status = assert_contract(client.get("/v3/live/status"), "/v3/live/status")
    assert status["enabled"] is False and status["state"] == "disabled" and status["disclaimer"] == DISCLAIMER
    assert status["sources"]["open_meteo"]["state"] == "disabled" and status["next_scheduled_at"] is None
    for method, path in (("get", "/v3/live/latest"), ("post", "/v3/live/refresh")):
        response = getattr(client, method)(path)
        assert response.status_code == 503 and DISCLAIMER in response.json()["detail"]
        assert_contract(response, path, method)
    assert env["om"].calls == 0


def test_catch_up_cycle_publishes_live_run(env):
    client, sched = env["client"], env["sched"]
    assert sched.due() == "catch_up"
    assert client.get("/v3/live/latest").status_code == 404  # before the first run
    run_id = sched.run_cycle("catch_up")
    assert run_id and run_id.startswith("sim-")
    latest = assert_contract(client.get("/v3/live/latest"), "/v3/live/latest")
    assert latest["run_id"] == run_id and latest["run_kind"] == "LIVE_FORECAST" and latest["disclaimer"] == DISCLAIMER
    assert latest["horizon_hours"] == 72 and latest["issued_at"] == "2026-11-10T06:00:00Z" and latest["device"] == "cpu"
    assert {"MODEL_FORECAST", "PUBLISHED_SNAPSHOT"} <= {i["source_mode"] for i in latest["inputs"]}
    run = assert_contract(client.get(f"/v3/simulations/{run_id}"), "/v3/simulations/{run_id}")
    assert run["mode"] == "live" and run["run_kind"] == "LIVE_FORECAST" and run["source_mode"] == "SIMULATED"
    assert run["live"]["cycle"] == "catch_up" and run["live"]["disclaimer"] == DISCLAIMER
    assert run["live"]["reservoir_source_date"] == "2026-11-09" and "zero reservoir inflow" in run["live"]["reservoir_coupling_rule"]
    status = assert_contract(client.get("/v3/live/status"), "/v3/live/status")
    assert status["state"] == "idle" and status["last_good_run_id"] == run_id and status["last_error"] is None
    assert status["sources"]["open_meteo"]["state"] == "ok" and status["sources"]["open_meteo"]["calls_today"] == 240
    assert status["sources"]["cfm_dss"]["calls_today"] == 2 and status["retention"] == {"keep_last": 16, "stored": 1}
    assert status["next_scheduled_at"] == "2026-11-10T09:00:00Z"
    overview = assert_contract(client.get("/v3/overview"), "/v3/overview")
    assert overview["badge"] == "LIVE FORECAST" and overview["live"]["run_id"] == run_id
    assert client.post("/v3/simulations", json={"mode": "live"}).status_code == 422  # live runs only from the cycle


def test_schedule_and_catch_up(env):
    sched, clock = env["sched"], env["clock"]
    sched.run_cycle("catch_up")
    clock.advance(hours=1)
    assert sched.due() is None
    clock.advance(hours=2)
    assert sched.due() == "scheduled"
    clock.advance(hours=4)  # service was down across a whole cycle
    assert sched.due() == "catch_up"


def test_overlap_lock_and_manual_refresh_window(env):
    client, sched, clock = env["client"], env["sched"], env["clock"]
    sched.lock.acquire()
    try:
        busy = assert_contract(client.post("/v3/live/refresh"), "/v3/live/refresh", "post")
        assert busy["state"] == "already_running" and busy["accepted"] is False
        with pytest.raises(live.LiveBusy):
            sched.run_cycle("scheduled")
        assert assert_contract(client.get("/v3/live/status"), "/v3/live/status")["state"] == "running"
    finally:
        sched.lock.release()
    started = sched.refresh(background=False)
    assert started["state"] == "started" and started["disclaimer"] == DISCLAIMER
    clock.advance(seconds=300)
    limited = client.post("/v3/live/refresh")
    assert limited.status_code == 429 and 0 < int(limited.headers["retry-after"]) <= 300
    assert_contract(limited, "/v3/live/refresh", "post")
    clock.advance(seconds=301)
    assert sched.refresh(background=False)["state"] == "started"
    assert env["om"].calls == 2


def test_retention_prunes_only_live_runs(env, monkeypatch):
    client, sched, clock = env["client"], env["sched"], env["clock"]
    monkeypatch.setattr(live, "KEEP_LAST", 3)
    custom = client.post("/v3/simulations", json=custom_request([5.0, 5.0])).json()["run_id"]
    assert MANAGER.wait_idle(60)
    ids = []
    for _ in range(5):
        ids.append(sched.run_cycle("scheduled"))
        clock.advance(hours=3)
    assert len(set(ids)) == 5
    for old in ids[:2]:
        assert client.get(f"/v3/simulations/{old}").status_code == 404
    for kept in ids[2:]:
        assert client.get(f"/v3/simulations/{kept}").json()["state"] == "completed"
    assert client.get(f"/v3/simulations/{custom}").json()["state"] == "completed"  # non-live runs are never pruned
    assert sched.status()["retention"] == {"keep_last": 3, "stored": 3}
    assert len(list((Path(sched._dir())).glob("forecast_*.npz"))) == 3


def test_failure_keeps_last_good_run(env):
    client, sched, clock = env["client"], env["sched"], env["clock"]
    good = sched.run_cycle("catch_up")
    clock.advance(hours=3)
    env["om"].fail = True
    assert sched.run_cycle("scheduled") is None
    status = assert_contract(client.get("/v3/live/status"), "/v3/live/status")
    assert status["last_error"]["stage"] == "fetch_forecast" and status["last_good_run_id"] == good
    assert status["sources"]["open_meteo"]["state"] == "error"
    assert "secret" not in json.dumps(status)  # credential-free messages only
    assert client.get("/v3/live/latest").json()["run_id"] == good


def test_daily_budget_stops_before_5000(env, monkeypatch):
    client, sched, clock = env["client"], env["sched"], env["clock"]
    sched.forecast_calls = lambda b: 2600
    first = sched.run_cycle("catch_up")
    clock.advance(hours=3)
    assert sched.run_cycle("scheduled") is None  # 2600 + 2600 >= 5000
    status = client.get("/v3/live/status").json()
    assert "budget" in status["last_error"]["message"] and status["sources"]["open_meteo"]["calls_today"] == 2600
    assert env["om"].calls == 1 and status["last_good_run_id"] == first
    clock.advance(minutes=30)
    refused = client.post("/v3/live/refresh")
    assert refused.status_code == 503 and "budget" in refused.json()["detail"]
    clock.t = datetime(2026, 11, 11, 0, 30, tzinfo=timezone.utc)  # new UTC day resets the count
    assert sched.run_cycle("scheduled")


def test_reservoir_snapshot_at_most_daily(env):
    sched, clock = env["sched"], env["clock"]
    sched.run_cycle("catch_up")
    for _ in range(3):
        clock.advance(hours=3)
        sched.run_cycle("scheduled")
    assert env["cfm"].calls == 1  # reused while under 24 h old
    clock.advance(hours=16)
    sched.run_cycle("scheduled")
    assert env["cfm"].calls == 2


def test_no_google_key_in_live_responses(env):
    client, sched = env["client"], env["sched"]
    sched.run_cycle("catch_up")
    blob = json.dumps([client.get(p).json() for p in ("/v3/live/status", "/v3/live/latest", "/v3/overview")])
    assert "AIza" not in blob and "VITE_GOOGLE" not in blob and "token" not in blob.lower()


def test_what_if_on_live_run_makes_no_upstream_fetch(env):
    client, sched = env["client"], env["sched"]
    base = sched.run_cycle("catch_up")
    calls = env["om"].calls
    accepted = client.post("/v3/simulations", json={"mode": "what_if", "what_if": {"base_run_id": base, "rainfall_scale_pct": 150}})
    assert accepted.status_code == 202, accepted.text
    assert MANAGER.wait_idle(60)
    run = client.get(f"/v3/simulations/{accepted.json()['run_id']}").json()
    assert run["state"] == "completed" and run["run_kind"] == "WHAT_IF" and env["om"].calls == calls
    job = json.loads((MANAGER.run_dir(run["run_id"]) / "job.json").read_text(encoding="utf-8"))
    assert job["base_snapshot"].endswith(".npz")


def test_disclaimer_is_exact_utf8_everywhere(env):
    """The disclaimer is U+2014 EM DASH, sent as UTF-8 (e2 80 94) with an explicit charset; never cp1252 mojibake."""
    client, sched = env["client"], env["sched"]
    assert live.DISCLAIMER == "Model forecast \u2014 not an official warning"
    sched.run_cycle("catch_up")
    expected = "Model forecast \u2014 not an official warning".encode("utf-8")
    assert b"\xe2\x80\x94" in expected and "\u00e2\u20ac".encode("utf-8") not in expected
    for method, path in (("get", "/v3/live/status"), ("get", "/v3/live/latest"), ("post", "/v3/live/refresh")):
        response = getattr(client, method)(path)
        assert response.headers["content-type"] == "application/json; charset=utf-8", path
        assert expected in response.content and "\u00e2\u20ac".encode("utf-8") not in response.content, path
    status = client.get("/v3/live/status").json()
    assert status["disclaimer"] == status["latest"]["disclaimer"] == "Model forecast \u2014 not an official warning"
    run = client.get(f"/v3/simulations/{status['last_good_run_id']}").json()
    assert run["live"]["disclaimer"] == "Model forecast \u2014 not an official warning"


def test_retention_slims_older_live_runs_keeps_summary(env, monkeypatch):
    """B61: only the newest KEEP_HEAVY live runs keep frames/flow; older ones keep run document and summary."""
    client, sched, clock = env["client"], env["sched"], env["clock"]
    monkeypatch.setattr(live, "KEEP_LAST", 5)
    monkeypatch.setattr(live, "KEEP_HEAVY", 2)
    custom = client.post("/v3/simulations", json=custom_request([5.0, 5.0])).json()["run_id"]
    assert MANAGER.wait_idle(60)
    ids = []
    for _ in range(4):
        ids.append(sched.run_cycle("scheduled"))
        clock.advance(hours=3)
    for old in ids[:2]:
        run = assert_contract(client.get(f"/v3/simulations/{old}"), "/v3/simulations/{run_id}")
        assert run["state"] == "completed" and run["summary"]
        assert not (MANAGER.run_dir(old) / "depth_cm.tgzs").exists() and (MANAGER.run_dir(old) / "run.json").exists()
        gone = client.get(f"/v3/simulations/{old}/depth.bin", params={"frame_index": 0})
        assert gone.status_code == 503 and "retention" in gone.json()["detail"]
    for kept in ids[2:]:
        assert (MANAGER.run_dir(kept) / "depth_cm.tgzs").exists()
        assert client.get(f"/v3/simulations/{kept}/depth.bin", params={"frame_index": 0}).status_code == 200
    assert (MANAGER.run_dir(custom) / "depth_cm.tgzs").exists()  # user runs are never slimmed


_IDS: list = []


def test_user_runs_go_before_live_cycles(env):
    """B61: a user run is queued ahead of a queued live run, and a due scheduled cycle waits for user runs."""
    client, sched = env["client"], env["sched"]
    MANAGER._start_thread = lambda: None  # hold the queue so the order can be inspected
    try:
        _check_user_first(client, sched)
    finally:
        del MANAGER._start_thread
    MANAGER._start_thread()
    assert MANAGER.wait_idle(60)
    user, live_id = _IDS
    assert MANAGER.get(user)["completed_at"] <= MANAGER.get(live_id)["completed_at"]
    assert MANAGER.user_busy() is False and sched._defer_for_users("scheduled") is False


def _check_user_first(client, sched):
    live_doc, _ = MANAGER.submit(dict(live.LIVE_REQUEST), {"label": "live", "engine": "a06"})
    user = client.post("/v3/simulations", json=custom_request([5.0, 5.0])).json()["run_id"]
    assert list(MANAGER.queue) == [user, live_doc["run_id"]]
    assert MANAGER.user_busy() is True
    assert sched._defer_for_users("scheduled") is True and sched._defer_for_users("catch_up") is True
    assert sched._defer_for_users("manual") is False  # a user-triggered refresh is a user request itself
    sched.deferred_since -= live.USER_PRIORITY_MAX_WAIT_S + 1
    assert sched._defer_for_users("scheduled") is False  # waits at most 30 min
    _IDS[:] = [user, live_doc["run_id"]]


def test_lifespan_starts_no_real_scheduler_in_tests():
    """B65: `with TestClient(app)` runs the lifespan; the session conftest keeps the real scheduler off, so no cycle
    with real Open-Meteo / CFM-DSS calls can leak into later tests."""
    import os
    import threading
    assert os.environ["TWINGUARD_V3_LIVE_SCHEDULER"] == "0"
    with TestClient(main.app) as client:
        assert client.get("/health").status_code == 200
        assert not [t for t in threading.enumerate() if t.name == "v3-live-scheduler" and t.is_alive()]


def test_state_read_survives_a_concurrent_save(env, monkeypatch):
    """B71 soak finding: a read during save()'s file replace (Windows sharing violation) must not look like 'no state'
    (status briefly had no latest run while a manual refresh was saving)."""
    sched = env["sched"]
    run_id = sched.run_cycle("catch_up")
    real = Path.read_text
    fails = {"n": 2}

    def flaky(self, *args, **kwargs):
        if self.name == "state.json" and fails["n"] > 0:
            fails["n"] -= 1
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real(self, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", flaky)
    assert sched.load()["last_good_run_id"] == run_id and fails["n"] == 0
    monkeypatch.setattr(Path, "read_text", real)
    (sched._dir() / "state.json").unlink()
    assert sched.load()["runs"] == []  # no state yet: immediate default, no retries


def test_frames_available_reports_retention(env, monkeypatch):
    """B79: every SimulationRun says whether its frames are on disk; retention-trimmed live runs say why not."""
    client, sched, clock = env["client"], env["sched"], env["clock"]
    monkeypatch.setattr(live, "KEEP_LAST", 5)
    monkeypatch.setattr(live, "KEEP_HEAVY", 1)
    ids = []
    for _ in range(2):
        ids.append(sched.run_cycle("scheduled"))
        clock.advance(hours=3)
    old, new = ids
    o = assert_contract(client.get(f"/v3/simulations/{old}"), "/v3/simulations/{run_id}")
    n = assert_contract(client.get(f"/v3/simulations/{new}"), "/v3/simulations/{run_id}")
    assert (o["frames_available"], o["frames_removed_reason"]) == (False, "live_retention")
    assert (n["frames_available"], n["frames_removed_reason"]) == (True, None)
    listed = {r["run_id"]: r for r in assert_contract(client.get("/v3/simulations", params={"limit": 50}), "/v3/simulations")["runs"]}
    assert (listed[old]["frames_available"], listed[old]["frames_removed_reason"]) == (False, "live_retention")
    assert listed[new]["frames_available"] is True
    cat = client.get("/v3/simulations", params={"view": "catalogue"}).json()
    assert all("frames_available" in r and "frames_removed_reason" in r for r in cat["runs"])
    # the UI's failure mode: a frame request on a trimmed run answers 503 - the flag lets it avoid asking
    assert client.get(f"/v3/simulations/{old}/depth.bin", params={"frame_index": 0}).status_code == 503
    failed = dict(MANAGER.get(new), state="failed")
    from app.v3.runs import frames_status
    assert frames_status(failed) == (False, None)
