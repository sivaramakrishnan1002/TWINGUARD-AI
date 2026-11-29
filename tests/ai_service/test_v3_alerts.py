"""B91: alert rules, dedup and rate limits, outbox, notifiers (webhook off by default, SMS/WhatsApp hard-disabled)."""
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

from app import main  # noqa: E402
from app.v3 import alerts  # noqa: E402

T0 = datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc)
SECRET_URL = "https://hooks.example.test/T000/secret-token-abc"


class Net:
    manifest = {"classes": ["motorway", "trunk", "primary", "residential"]}

    def __init__(self):
        self.cols = {"road_class_index": np.array([0, 0, 2, 2, 3, 1]), "ward_id": np.array([5, 5, 7, 7, 7, 0]),
                     "length_m": np.array([400.0, 300.0, 1500.0, 900.0, 5000.0, 800.0]), "osmid": np.array([11, 12, 13, 14, 15, 16])}

    def column(self, name):
        return self.cols[name]


def wards(levels):
    return lambda doc: [{"ward_id": w, "ward_name": f"W{w}", "risk_level": lv, "max_depth_m": 0.8, "flooded_fraction": 0.3,
                         "population_exposed": 1200} for w, lv in levels.items()]


def roads(blocked):
    return lambda doc: (Net(), np.array(blocked, np.uint8))


def reservoirs(pcts):
    return lambda: [{"reservoir_id": k, "name": k.title(), "storage_pct": v, "source_date": "2026-11-28", "capacity_mcm": 100.0}
                    for k, v in pcts.items()]


class Recorder:
    def __init__(self, name):
        self.name, self.got = name, []

    def state(self):
        return {"name": self.name, "state": "enabled", "reason": None}

    def send(self, alert):
        self.got.append(alert)
        return "sent"


def doc(run_id="sim-20261129T090000Z-00000001", agreement="agree"):
    return {"run_id": run_id, "live": {"forecast_spread": {"agreement": agreement, "range_mm": 80.0, "ratio_max_over_min": 4.2,
                                                           "models": [{"model": "ecmwf", "status": "ok", "domain_mean_total_mm": 20.0},
                                                                      {"model": "icon", "status": "ok", "domain_mean_total_mm": 100.0}]}}}


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("TWINGUARD_V3_RUNS", str(tmp_path / "runs"))
    monkeypatch.delenv("TWINGUARD_V3_ALERT_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("TWINGUARD_V3_ALERT_CORRIDORS", raising=False)
    return tmp_path / "runs" / "_alerts"


def run(d, now, w, r, res, notifiers=None):
    return alerts.evaluate(d, now=now, ward_rows=wards(w), road_states=roads(r), reservoirs=reservoirs(res),
                           notifiers=notifiers or [alerts.ConsoleNotifier(), alerts.FileNotifier()])


def test_rules_fire_on_change_only(store):
    first = run(doc(), T0, {1: "low", 2: "high"}, [0] * 6, {"POONDI": 85.0})
    assert first == []  # first cycle: no previous ward levels, nothing crosses a threshold
    second = run(doc("sim-20261129T120000Z-00000002", "disagree"), T0 + timedelta(hours=3),
                 {1: "severe", 2: "high"}, [1, 1, 1, 0, 1, 1], {"POONDI": 92.0})
    by_rule = {a["rule"]: a for a in second}
    assert set(by_rule) == {"ward_risk_change", "corridor_blocked", "reservoir_storage", "forecast_disagreement"}
    ward = by_rule["ward_risk_change"]
    assert ward["severity"] == "warning" and ward["subject"] == {"type": "ward", "id": "1", "name": "W1"}
    assert ward["evidence"]["previous_level"] == "low" and ward["source_mode"] == "SIMULATED"
    corridors = [a for a in second if a["rule"] == "corridor_blocked"]
    # motorway ward 5: 0.7 km blocked -> watch; primary ward 7: 1.5 km -> watch; residential and ward 0 never counted
    assert sorted(a["subject"]["id"] for a in corridors) == ["corridor:motorway:5", "corridor:primary:7"]
    assert all(a["severity"] == "watch" for a in corridors)
    assert by_rule["reservoir_storage"]["severity"] == "watch" and by_rule["reservoir_storage"]["source_mode"] == "PUBLISHED_SNAPSHOT"
    assert by_rule["reservoir_storage"]["evidence"]["capacity_basis"] == "assumption"
    assert by_rule["forecast_disagreement"]["source_mode"] == "MODEL_FORECAST"
    for a in second:
        assert a["generated"] is True and a["disclaimer"] == alerts.DISCLAIMER and alerts.DISCLAIMER in a["message"]
        assert a["alert_id"].startswith("alr-20261129T120000Z-") and a["delivery"]["file"] == "sent"
    lines = (store / "outbox-2026-11.jsonl").read_text().splitlines()
    assert len(lines) == len(second) and json.loads(lines[0])["delivery"]["console"] == "sent"


def test_dedup_window_and_levels(store):
    run(doc(), T0, {1: "low"}, [0] * 6, {"POONDI": 50.0})
    a = run(doc(), T0 + timedelta(hours=1), {1: "low"}, [1, 1, 0, 0, 0, 0], {"POONDI": 95.0})
    assert {x["rule"] for x in a} == {"corridor_blocked", "reservoir_storage"}
    b = run(doc(), T0 + timedelta(hours=2), {1: "low"}, [1, 1, 0, 0, 0, 0], {"POONDI": 96.0})
    assert b == []  # same corridor + level within 6 h; reservoir stays at the alerted level
    c = run(doc(), T0 + timedelta(hours=3), {1: "low"}, [1, 1, 0, 0, 0, 0], {"POONDI": 101.0})
    assert [x["severity"] for x in c if x["rule"] == "reservoir_storage"] == ["warning"]  # crossed 100 %: new level
    d = run(doc(), T0 + timedelta(hours=8), {1: "low"}, [1, 1, 0, 0, 0, 0], {"POONDI": 101.0})
    assert [x["rule"] for x in d] == ["corridor_blocked"]  # window over: still blocked, reported again
    assert alerts.status()["counts"]["suppressed_duplicate"] >= 2


def test_rate_limit_keeps_highest_severity(store, monkeypatch):
    monkeypatch.setattr(alerts, "PER_CYCLE", 3)
    run(doc(), T0, {w: "low" for w in range(10)}, [0] * 6, {})
    levels = {w: ("severe" if w < 2 else "moderate") for w in range(10)}
    sent = run(doc(), T0 + timedelta(hours=3), levels, [0] * 6, {})
    assert len(sent) == 3 and [a["severity"] for a in sent[:2]] == ["warning", "warning"]
    assert alerts.status()["counts"]["suppressed_rate"] == 7


def test_webhook_off_by_default_and_url_never_exposed(store, monkeypatch):
    hook = alerts.WebhookNotifier(opener=lambda *a, **k: pytest.fail("webhook must not be called"))
    run(doc(), T0, {1: "low"}, [0] * 6, {})
    sent = run(doc(), T0 + timedelta(hours=3), {1: "severe"}, [0] * 6, {}, [alerts.ConsoleNotifier(), alerts.FileNotifier(), hook])
    assert sent[0]["delivery"]["webhook"] == "disabled"
    monkeypatch.setenv("TWINGUARD_V3_ALERT_WEBHOOK_URL", SECRET_URL)
    posted = []

    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(request, timeout):
        posted.append((request.full_url, json.loads(request.data), timeout))
        return Resp()

    hook = alerts.WebhookNotifier(opener=opener)
    sent = run(doc(), T0 + timedelta(hours=6), {1: "low"}, [1, 1, 0, 0, 0, 0], {}, [alerts.FileNotifier(), hook])
    assert sent[0]["delivery"]["webhook"] == "sent" and posted[0][0] == SECRET_URL and posted[0][2] == alerts.WEBHOOK_TIMEOUT_S
    assert posted[0][1]["disclaimer"] == alerts.DISCLAIMER and "delivery" not in posted[0][1]
    failing = alerts.WebhookNotifier(opener=lambda *a, **k: (_ for _ in ()).throw(OSError(SECRET_URL)))
    assert failing.send(sent[0]) == "failed"
    client = TestClient(main.app)
    status = client.get("/v3/alerts/status")
    assert status.status_code == 200 and SECRET_URL not in status.text and "secret-token" not in status.text
    web = next(n for n in status.json()["notifiers"] if n["name"] == "webhook")
    assert web["configured"] is True and web["state"] == "enabled"
    listed = client.get("/v3/alerts")
    assert SECRET_URL not in listed.text and "secret-token" not in (store / "outbox-2026-11.jsonl").read_text()


def test_sms_and_whatsapp_hard_disabled(store):
    for cls in (alerts.SmsNotifier, alerts.WhatsAppNotifier):
        n = cls()
        assert n.state()["state"] == "hard_disabled" and "M10" in n.state()["reason"]
        with pytest.raises(alerts.HardDisabled):
            n.send({})
    run(doc(), T0, {1: "low"}, [0] * 6, {})
    sent = run(doc(), T0 + timedelta(hours=3), {1: "high"}, [0] * 6, {}, alerts.NOTIFIERS)
    assert "sms" not in sent[0]["delivery"] and "whatsapp" not in sent[0]["delivery"]


def test_missing_inputs_skip_rule_not_cycle(store):
    def broken(doc):
        raise KeyError("ward_id")
    sent = alerts.evaluate(doc(agreement="disagree"), now=T0, ward_rows=broken, road_states=broken, reservoirs=lambda: [],
                           notifiers=[alerts.FileNotifier()])
    assert [a["rule"] for a in sent] == ["forecast_disagreement"]
    errors = alerts.status()["rule_errors"]
    assert set(errors) == {"ward_risk_change", "corridor_blocked"}


def test_owner_corridors_file(store, tmp_path, monkeypatch):
    spec = tmp_path / "corridors.json"
    spec.write_text(json.dumps([{"corridor_id": "gst", "name": "GST Road", "osmids": [13, 14]}]))
    monkeypatch.setenv("TWINGUARD_V3_ALERT_CORRIDORS", str(spec))
    sent = run(doc(), T0, {}, [0, 0, 1, 1, 0, 0], {})
    assert [(a["subject"]["id"], a["severity"], a["evidence"]["blocked_km"]) for a in sent] == [("gst", "warning", 2.4)]


def test_list_endpoint_filters_and_paging(store):
    run(doc(), T0, {w: "low" for w in range(5)}, [0] * 6, {})
    run(doc(agreement="disagree"), T0 + timedelta(hours=3), {w: "high" for w in range(5)}, [0] * 6, {})
    c = TestClient(main.app)
    body = c.get("/v3/alerts", params={"limit": 2}).json()
    assert len(body["alerts"]) == 2 and body["next_cursor"] == "2" and body["disclaimer"] == alerts.DISCLAIMER
    assert len(c.get("/v3/alerts", params={"rule": "forecast_disagreement"}).json()["alerts"]) == 1
    assert c.get("/v3/alerts", params={"since": "2026-11-29T13:00:00Z"}).json()["alerts"] == []
    assert c.get("/v3/alerts", params={"since": "yesterday"}).status_code == 422
    assert c.get("/v3/alerts", params={"rule": "nope"}).status_code in (400, 422)


def test_stale_reservoir_snapshot_is_skipped(store):
    stale = lambda: [{"reservoir_id": "POONDI", "name": "Poondi", "storage_pct": 99.0, "source_date": "2026-11-26",
                      "capacity_mcm": 100.0}]
    sent = alerts.evaluate(doc(), now=T0, ward_rows=wards({}), road_states=roads([0] * 6), reservoirs=stale,
                           notifiers=[alerts.FileNotifier()])
    assert sent == []
    st = alerts.status()
    res = next(r for r in st["rules"] if r["rule"] == "reservoir_storage")
    assert res["skipped"]["reservoirs"] == ["POONDI"] and "48 h" in res["skipped"]["reason"]
    assert st["counts"]["skipped_stale_reservoir"] == 1


def test_webhook_https_only_no_redirect_and_no_url_in_logs(store, monkeypatch, caplog):
    import logging
    import urllib.request
    monkeypatch.setenv("TWINGUARD_V3_ALERT_WEBHOOK_URL", "http://hooks.example.test/plain")
    assert alerts.WebhookNotifier().state()["configured"] is False  # http is not accepted
    assert alerts.WebhookNotifier().send({"x": 1}) == "disabled"
    handler = next(h for h in alerts._NO_REDIRECT.handlers if isinstance(h, urllib.request.HTTPRedirectHandler))
    assert handler.redirect_request(None, None, 302, "Found", {}, "https://elsewhere.test/") is None
    monkeypatch.setenv("TWINGUARD_V3_ALERT_WEBHOOK_URL", SECRET_URL)
    caplog.set_level(logging.DEBUG, logger="twinguard.v3.alerts")
    failing = alerts.WebhookNotifier(opener=lambda *a, **k: (_ for _ in ()).throw(OSError(SECRET_URL)))
    run(doc(), T0, {1: "low"}, [0] * 6, {})
    sent = run(doc(), T0 + timedelta(hours=3), {1: "severe"}, [0] * 6, {}, [alerts.ConsoleNotifier(), alerts.FileNotifier(), failing])
    assert sent[0]["delivery"]["webhook"] == "failed"
    assert SECRET_URL not in caplog.text and "secret-token" not in caplog.text
    assert all(a["severity"] in ("info", "watch", "warning") for a in sent)


def test_responses_match_contract(store):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from v3_support import SPEC, v3_section, validate

    def schema(path):
        op = (v3_section()["paths"].get(path) or SPEC["x-c4-v3-product-api"]["draft_paths"][path])["get"]
        return op["responses"]["200"]["content"]["application/json"]["schema"]

    run(doc(), T0, {1: "low"}, [0] * 6, {"POONDI": 50.0})
    run(doc(agreement="disagree"), T0 + timedelta(hours=3), {1: "severe"}, [1, 1, 1, 0, 0, 0], {"POONDI": 101.0})
    c = TestClient(main.app)
    listed = c.get("/v3/alerts").json()
    assert len(listed["alerts"]) == 5
    assert not validate(listed, schema("/v3/alerts"))
    assert not validate(c.get("/v3/alerts/status").json(), schema("/v3/alerts/status"))


def test_ward_hysteresis_24h_high_and_min_population(store, monkeypatch):
    t = T0
    seq = ["low", "high", "moderate", "high", "moderate", "high"]  # forecast noise between 3-hourly cycles
    fired = []
    for level in seq:
        fired.append([a["evidence"]["level"] for a in run(doc(), t, {1: level}, [0] * 6, {}) if a["rule"] == "ward_risk_change"])
        t += timedelta(hours=3)
    assert fired == [[], ["high"], [], [], [], []]  # only the first rise to "high" within 24 h
    sev = run(doc(), t, {1: "severe"}, [0] * 6, {})
    assert [a["evidence"]["level"] for a in sev] == ["severe"]  # a new high above the 24 h high still fires
    t += timedelta(hours=27)
    run(doc(), t, {1: "moderate"}, [0] * 6, {})
    again = run(doc(), t + timedelta(hours=3), {1: "high"}, [0] * 6, {})
    assert [a["evidence"]["level"] for a in again] == ["high"]  # the 24 h window has passed
    # minimum population exposed (default 500)
    small = lambda d: [{"ward_id": 9, "ward_name": "W9", "risk_level": lv, "max_depth_m": 1.2, "flooded_fraction": 0.4,
                        "population_exposed": 120} for lv in [levels.pop(0)]]
    levels = ["low", "severe"]
    alerts.evaluate(doc(), now=t + timedelta(hours=6), ward_rows=small, road_states=roads([0] * 6), reservoirs=reservoirs({}),
                    notifiers=[alerts.FileNotifier()])
    got = alerts.evaluate(doc(), now=t + timedelta(hours=9), ward_rows=small, road_states=roads([0] * 6), reservoirs=reservoirs({}),
                          notifiers=[alerts.FileNotifier()])
    assert got == []
    ward_rule = next(r for r in alerts.status()["rules"] if r["rule"] == "ward_risk_change")
    assert ward_rule["thresholds"]["min_population_exposed"] == 500 and "24 h" in ward_rule["thresholds"]["hysteresis"]
