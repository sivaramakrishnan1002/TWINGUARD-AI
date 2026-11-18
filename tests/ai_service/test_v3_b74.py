"""B74: 9-tab data additions - run stats, ward series, evacuation plan, reservoirs, system info, rivers, rain series."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "ai-service"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_v3_a25_adapter import RUN, env, run_and_wait_a25  # noqa: E402,F401 - reuse the A25 fixture (fake engine)
from test_v3_forecast_spread import SplitOpenMeteo  # noqa: E402
from test_v3_live import Clock  # noqa: E402
from v3_support import assert_contract, custom_request, v3_section, validate  # noqa: E402

from app.v3 import config, live, static  # noqa: E402
from app.v3.runs import MANAGER  # noqa: E402


def draft(path: str, status: int = 200, method: str = "get") -> dict:
    """Response schema of an operation still under draft_paths (B74 is mounted before promotion)."""
    from v3_support import SPEC
    op = (v3_section()["paths"].get(path) or SPEC["x-c4-v3-product-api"]["draft_paths"][path])[method]
    return op["responses"][str(status)]["content"]["application/json"]["schema"]


def check(response, path: str, status: int = 200) -> dict:
    assert response.status_code == status, response.text
    body = response.json()
    errors = validate(body, draft(path, status))
    assert not errors, errors[:10]
    return body


@pytest.fixture()
def run(env):
    return run_and_wait_a25(env["client"], custom_request([6.0, 6.0, 6.0]))


def test_run_stats_on_read(env, run):
    body = assert_contract(env["client"].get(RUN.format(run_id=run)), RUN)
    stats = body["provenance"]["stats"]
    grid = static.grid("citywide", None, None, "a25")
    assert stats["active_cells"] == int(grid.active.sum())
    assert 0 <= stats["flooded_cells_peak"] <= stats["wet_cells_peak"] <= stats["active_cells"]
    assert stats["wall_s"] is not None and stats["wall_s"] >= 0
    assert stats["compute_s"] is None  # the fake engine reports no timing: null, never invented


def test_ward_series(env, run):
    client = env["client"]
    body = check(client.get(f"{RUN.format(run_id=run)}/wards/1/series"), "/v3/simulations/{run_id}/wards/{ward_id}/series")
    frames = len(MANAGER.get(run)["frames"])
    assert body["ward_name"] == "Ward 1" and body["flood_threshold_m"] == config.FLOOD_THRESHOLD_M
    for key in ("valid_time_utc", "max_depth_m", "mean_flooded_depth_m", "flooded_area_km2"):
        assert len(body[key]) == frames
    assert body["max_depth_m"][-1] >= body["max_depth_m"][0]  # the fake flood deepens over time
    wards = {w["ward_id"]: w for w in client.get(f"{RUN.format(run_id=run)}/wards").json()["wards"]}
    assert max(body["max_depth_m"]) == pytest.approx(wards[1]["max_depth_m"], abs=0.011)  # same rules as the summary
    assert client.get(f"{RUN.format(run_id=run)}/wards/99/series").status_code == 404


def test_evacuation_plan(env, run):
    client = env["client"]
    path = "/v3/simulations/{run_id}/evacuation"
    body = check(client.get(f"{RUN.format(run_id=run)}/evacuation"), path)
    assert body["threshold_m"] == 0.5 and body["source_mode"] == "SIMULATED" and body["basis"].startswith("ASSUMPTION")
    t = body["totals"]
    assert t["placed"] + t["unplaced"] == t["people_to_move"] == sum(w["people_to_move"] for w in body["wards"])
    for w in body["wards"]:
        assert sum(x["people"] for x in w["targets"]) + w["unplaced_people"] == w["people_to_move"]
        assert all(x["travel_min"] is None or x["travel_min"] >= 0 for x in w["targets"])
    deep = check(client.get(f"{RUN.format(run_id=run)}/evacuation", params={"threshold_m": 2.0}), path)
    assert deep["totals"]["people_to_move"] <= t["people_to_move"]
    one = check(client.get(f"{RUN.format(run_id=run)}/evacuation", params={"ward_id": 2}), path)
    assert [w["ward_id"] for w in one["wards"]] == [2]
    assert client.get(f"{RUN.format(run_id=run)}/evacuation", params={"capacity_factor": 0.7}).status_code == 422
    assert client.get(f"{RUN.format(run_id=run)}/evacuation", params={"threshold_m": 0.1}).status_code == 422
    assert client.get(f"{RUN.format(run_id=run)}/evacuation", params={"ward_id": 99}).status_code == 404


def test_reservoirs(env, monkeypatch):
    client = env["client"]
    sched = live.LiveScheduler(clock=Clock(datetime(2026, 11, 17, 3, 0, tzinfo=timezone.utc)))
    monkeypatch.setattr(live, "SCHEDULER", sched)
    st = sched.load()
    st.pop("reservoir", None)
    sched.save(st)
    assert client.get("/v3/reservoirs").status_code == 503  # no snapshot yet
    st["reservoir"] = {"received_at": "2026-11-17T09:16:33Z", "source_date": "2026-11-17", "records": [
        {"reservoir_name": "Chembarambakkam", "source_date": "2026-11-17", "water_level_m": 22.92, "average_storage_mcm": 37.28},
        {"reservoir_name": "Puzhal", "source_date": "2026-11-16", "water_level_m": 13.0, "average_storage_mcm": 60.0},
        {"reservoir_name": "Puzhal", "source_date": "2026-11-17", "water_level_m": 13.85, "average_storage_mcm": 65.86},
        {"reservoir_name": "Thervoy Kandigai", "source_date": "2026-11-17", "water_level_m": 32.6, "average_storage_mcm": 10.0}]}
    sched.save(st)
    body = check(client.get("/v3/reservoirs"), "/v3/reservoirs")
    rows = {r["reservoir_id"]: r for r in body["reservoirs"]}
    assert list(rows) == ["CHEMBARAMBAKKAM", "POONDI", "PUZHAL", "CHOLAVARAM"]  # A28's four; no Thervoy Kandigai row
    ch = rows["CHEMBARAMBAKKAM"]
    assert ch["capacity_mcm"] == 103.2 and ch["capacity_mcft"] == 3645  # MCM, never mcft, in capacity_mcm
    assert ch["storage_pct"] == pytest.approx(100 * 37.28 / 103.22, abs=0.1) and ch["capacity_basis"] == "assumption"
    assert rows["PUZHAL"]["storage_mcm"] == 65.86  # the newest record per reservoir
    assert rows["POONDI"]["storage_mcm"] is None and rows["POONDI"]["capacity_mcm"] == 91.5
    for r in rows.values():
        assert r["frl_m"] is None and "datum" in r["frl_note"] and r["projected_72h"] is None
        assert r["release_basis"] == "ASSUMPTION" and r["rule_id"] == "A28-RES-STORAGE-v1"
    assert body["source_mode"] == "PUBLISHED_SNAPSHOT"


def test_system_info_has_facts_not_scores(env):
    body = check(env["client"].get("/v3/system"), "/v3/system")
    assert body["weather_budget"]["daily_cap"] == 5000
    assert body["facts"]["validation_status"] == "not validated against observed depths"
    assert {"Open-Meteo", "CFM-DSS"} <= {s["source"] for s in body["sources"]}
    names = " ".join(x["source"] for x in body["licences"])
    assert all(k in names for k in ("OpenStreetMap", "Open Buildings", "Earth Engine", "Mapbox", "Open-Meteo", "CFM-DSS"))
    assert "confidence" not in json.dumps(body).lower()


def test_rivers_layer(env, monkeypatch, tmp_path):
    client = env["client"]
    product = tmp_path / "product"
    product.mkdir()
    for f in config.product_static_dir().iterdir():
        (product / f.name).write_bytes(f.read_bytes())
    monkeypatch.setenv("TWINGUARD_V3_PRODUCT_STATIC", str(product))
    static.clear_cache()
    assert client.get("/v3/static/rivers").status_code == 503  # not built
    rivers = {"type": "FeatureCollection", "source": "OpenStreetMap (local extract)", "attribution": "© OpenStreetMap contributors (ODbL)",
              "features": [{"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[80.2, 13.0], [80.25, 13.01]]},
                            "properties": {"name": "Adyar River", "name_en": "Adyar River", "waterway": "river",
                                           "osm_way_ids": [1], "length_km": 5.4}}]}
    (product / "rivers.geojson").write_text(json.dumps(rivers), encoding="utf-8")
    body = assert_contract(client.get("/v3/static/rivers"), "/v3/static/{layer}")
    assert body["layer"] == "rivers" and body["source_mode"] == "STATIC_REFERENCE" and "ODbL" in body["attribution"]
    assert body["features"][0]["properties"]["name"] == "Adyar River"
    static.clear_cache()


def test_forecast_spread_hourly_series(env):
    clock = Clock(datetime(2026, 11, 17, 3, 0, tzinfo=timezone.utc))
    spread = live.forecast_spread(SplitOpenMeteo(clock, [2.0, 0.5, 0.0])([80.2, 12.99, 80.27, 13.05]), clock())
    for m, rate in zip(spread["models"], (2.0, 0.5, 0.0)):
        assert len(m["hourly_mm"]) == 72 and all(v == rate for v in m["hourly_mm"])
        assert m["next24_mm"] == pytest.approx(24 * rate) and m["domain_mean_total_mm"] == pytest.approx(72 * rate)
    errors = validate(spread, {"$ref": "#/x-c4-v3-product-api/components/schemas/LiveForecastSpread"})
    assert not errors, errors[:5]
