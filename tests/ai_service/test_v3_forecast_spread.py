"""B66: LiveForecastSpread - every fetched model's 72 h domain-mean total on live runs, with an agreement flag."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "ai-service"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_v3_a25_adapter import env, fake_run_scenario  # noqa: E402,F401 - reuse the A25 fixture (fake engine)
from test_v3_live import Clock, FakeReservoir  # noqa: E402
from v3_support import assert_contract  # noqa: E402

from app.v3 import live, static  # noqa: E402
from app.v3.runs import MANAGER  # noqa: E402
from services.flood_engine import scenario  # noqa: E402


class SplitOpenMeteo:
    """Three models with different constant rain rates (mm/h), so their 72 h totals differ in a known way."""

    def __init__(self, clock, rates):
        self.clock, self.rates, self.calls = clock, rates, 0

    def __call__(self, bounds):
        from services.flood_engine import forcing as fm
        self.calls += 1
        hours = fm.PAST_HOURS + fm.FORECAST_HOURS
        lat, lon = fm.lattice(bounds)
        start = self.clock().replace(minute=0) - timedelta(hours=fm.PAST_HOURS - 1)
        times = [(start + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(hours)]
        models = [fm.ModelForcing(m, label, km, fm.ENDPOINT, f"{i:064x}", times, lat, lon, lat, lon,
                                  np.full((lat.size, hours), float(rate)))
                  for i, ((m, label, km), rate) in enumerate(zip(fm.MODELS, self.rates))]
        return fm.ForcingSnapshot(fetched_at=self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"), lattice_deg=fm.LATTICE_DEG, models=models)


def _cycle(env, monkeypatch, rates):
    monkeypatch.setenv("TWINGUARD_V3_LIVE", "1")
    monkeypatch.setenv("TWINGUARD_V3_LIVE_CELL_M", "120")
    monkeypatch.setattr(scenario, "run_scenario", fake_run_scenario(env["calls"]))
    clock = Clock(datetime(2026, 11, 17, 3, 0, tzinfo=timezone.utc) + timedelta(hours=len(env["calls"])))
    om = SplitOpenMeteo(clock, rates)
    sched = live.LiveScheduler(clock=clock, fetch_forecast=om, fetch_reservoir=FakeReservoir(clock), forecast_calls=lambda b: 240)
    monkeypatch.setattr(live, "SCHEDULER", sched)
    static.clear_cache()
    run_id = sched.run_cycle("catch_up")
    assert run_id and om.calls == 1  # the spread makes no extra upstream call
    return run_id


def test_models_disagree_on_live_run(env, monkeypatch):
    client = env["client"]
    run_id = _cycle(env, monkeypatch, [2.0, 0.5, 0.0])  # ECMWF 144 mm, UKMO 36 mm, ICON 0 mm over 72 h
    latest = assert_contract(client.get("/v3/live/latest"), "/v3/live/latest")
    spread = latest["forecast_spread"]
    assert spread["driving_model"] == "ecmwf_ifs" and spread["agreement"] == "disagree" and spread["horizon_hours"] == 72
    totals = {m["model"]: m["domain_mean_total_mm"] for m in spread["models"]}
    assert totals == {"ecmwf_ifs": 144.0, "ukmo_global_deterministic_10km": 36.0, "icon_global": 0.0}
    assert [m["model"] for m in spread["models"] if m["used_by_run"]] == ["ecmwf_ifs"]
    assert spread["min_total_mm"] == 0.0 and spread["max_total_mm"] == 144.0 and spread["range_mm"] == 144.0
    assert spread["ratio_max_over_min"] == 144.0  # floor of 1 mm under the 0 mm model
    assert spread["models"][0]["domain_max_hourly_mm"] == 2.0
    assert spread["window_utc"][1] == (datetime.fromisoformat(spread["window_utc"][0].replace("Z", "+00:00"))
                                       + timedelta(hours=72)).strftime("%Y-%m-%dT%H:%M:%SZ")
    status = assert_contract(client.get("/v3/live/status"), "/v3/live/status")
    assert status["latest"]["forecast_spread"] == spread
    run = assert_contract(client.get(f"/v3/simulations/{run_id}"), "/v3/simulations/{run_id}")
    assert run["live"]["forecast_spread"] == spread
    assert MANAGER.get(run_id)["live"]["forecast_spread"]["agreement"] == "disagree"


@pytest.mark.parametrize("rates,agreement", [([0.5, 0.45, 0.4], "agree"),       # 36 / 32.4 / 28.8 mm
                                             ([0.005, 0.0, 0.0], "agree"),      # 0.4 mm vs 0: below the 1 mm floor
                                             ([2.0, 1.2, 1.0], "disagree")])    # 144 vs 72 mm: range > 50 mm
def test_agreement_rule(env, monkeypatch, rates, agreement):
    _cycle(env, monkeypatch, rates)
    spread = env["client"].get("/v3/live/latest").json()["forecast_spread"]
    assert spread["agreement"] == agreement, spread


def test_spread_is_null_without_the_a25_bundle(monkeypatch, tmp_path):
    monkeypatch.setenv("TWINGUARD_V3_A25_STATIC", str(tmp_path / "missing"))
    clock = Clock(datetime(2026, 11, 17, 3, 0, tzinfo=timezone.utc))
    assert live.forecast_spread(SplitOpenMeteo(clock, [1, 1, 1])([80.0, 12.8, 80.4, 13.3]), clock()) is None
