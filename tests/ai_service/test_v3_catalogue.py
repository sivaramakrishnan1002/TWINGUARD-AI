"""B75 (OD-2026-11-20): run catalogue - canonical event replays, today's live forecast, recent user runs."""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "ai-service"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_v3_a25_adapter import RUN, _fine_grids, env, fake_run_scenario, run_and_wait_a25  # noqa: E402,F401
from v3_support import assert_contract, custom_request  # noqa: E402

from app.v3 import catalogue, live, static  # noqa: E402
from app.v3.runs import MANAGER  # noqa: E402

LIST = "/v3/simulations"


def _event(client, key, cell_m=30, grid_version="v2", hours=24):
    body = {"mode": "event", "event_key": key, "duration_hours": hours, "resolution": "citywide", "cell_m": cell_m}
    if cell_m == 30:
        body["grid_version"] = grid_version
    return run_and_wait_a25(client, body)


def test_canonical_cli_checks_the_run(env):
    _fine_grids()
    static.clear_cache()
    client = env["client"]
    good = _event(client, "2015-12-01")
    coarse = _event(client, "2015-12-01", cell_m=120)
    v1 = _event(client, "2015-12-01", grid_version="v1")
    user = run_and_wait_a25(client, custom_request([2.0, 2.0]))
    for bad in (coarse, v1, user, "evt-20990101T000000Z-deadbeef"):
        with pytest.raises(catalogue.CatalogueError):
            catalogue.set_canonical(bad)
    assert catalogue.main(["set-canonical", coarse]) == 2  # CLI refuses, does not write
    assert catalogue.load()["canonical"] == {}
    assert catalogue.set_canonical(good)["canonical"] == {"2015-12-01": good}


def test_default_listing_and_run_are_byte_identical(env):
    """view=all (default) and GET /v3/simulations/{id} never carry catalogue fields, with or without a catalogue."""
    client = env["client"]
    run_id = run_and_wait_a25(client, custom_request([3.0, 3.0]))
    path = catalogue._path()
    saved = path.read_bytes() if path.exists() else None
    if path.exists():
        path.unlink()
    before = [client.get(LIST).content, client.get(LIST, params={"view": "all"}).content, client.get(RUN.format(run_id=run_id)).content]
    try:
        path.write_text(json.dumps({"canonical": {"2015-12-01": run_id}}), encoding="utf-8")
        after = [client.get(LIST).content, client.get(LIST, params={"view": "all"}).content, client.get(RUN.format(run_id=run_id)).content]
    finally:
        path.unlink()
        if saved is not None:
            path.write_bytes(saved)
    assert [hashlib.sha256(b).hexdigest() for b in before] == [hashlib.sha256(b).hexdigest() for b in after]
    assert before[0] == before[1]
    body = assert_contract(client.get(LIST), LIST)
    assert all("catalogue_role" not in r and "featured_label" not in r for r in body["runs"])
    assert "canonical" not in body and "default_baseline_run_id" not in body


def test_catalogue_view(env, monkeypatch):
    _fine_grids()
    static.clear_cache()
    client = env["client"]
    e2015 = _event(client, "2015-12-01")
    e2023 = _event(client, "2015-12-01", hours=12)  # the fixture has one event; relabel this replay as 2023 below
    doc2023 = MANAGER.get(e2023)
    monkeypatch.setitem(doc2023, "request", {**doc2023["request"], "event_key": "2023-12-03"})
    _event(client, "2015-12-01", cell_m=120)  # a non-canonical duplicate: excluded
    old_live = run_and_wait_a25(client, custom_request([1.0]))
    recent = [run_and_wait_a25(client, custom_request([1.0 + i, 1.0])) for i in range(6)]
    catalogue.set_canonical(e2023)
    catalogue.set_canonical(e2015)
    # pretend the first recent run is older than the window
    stale = MANAGER.get(recent[0])
    stale["created_at"] = (datetime.now(timezone.utc) - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # a live headline with one completed member (the member run is any completed run in this fixture)
    head = MANAGER.get(old_live)
    member = MANAGER.get(recent[1])
    monkeypatch.setitem(head, "mode", "live")
    monkeypatch.setitem(member, "mode", "live")
    monkeypatch.setitem(head, "live", {"issued_at": "2026-11-20T07:05:00Z",
                                       "members": [{"role": "driest", "model": "icon_global", "label": "DWD ICON Global",
                                                    "cell_size_m": 60, "grid_name": "citywide_60m", "state": "completed",
                                                    "run_id": recent[1], "skipped_reason": None, "domain_mean_total_mm": 0.0,
                                                    "summary": None, "device": "cuda"},
                                                   {"role": "median", "model": "ecmwf_ifs", "label": "ECMWF IFS HRES",
                                                    "cell_size_m": 60, "grid_name": "citywide_60m", "state": "skipped",
                                                    "run_id": None, "skipped_reason": "same model as headline",
                                                    "domain_mean_total_mm": 0.0, "summary": None, "device": None}]})
    monkeypatch.setattr(live, "enabled", lambda: True)
    monkeypatch.setattr(live.SCHEDULER, "load", lambda: {"last_good_run_id": old_live})
    body = assert_contract(client.get(LIST, params={"view": "catalogue"}), LIST)
    roles = [(r["run_id"], r["catalogue_role"]) for r in body["runs"]]
    assert roles[:2] == [(e2015, "canonical_event"), (e2023, "canonical_event")]  # by event date
    assert roles[2] == (old_live, "live_latest") and roles[3] == (recent[1], "live_member")
    users = [r for r, role in roles if role == "recent_user"]
    assert len(users) == catalogue.RECENT_MAX and recent[0] not in users and recent[1] not in users
    label2015 = next(e["label"] for e in static.events() if e["event_key"] == "2015-12-01")
    assert body["runs"][0]["featured_label"] == catalogue.featured_label(label2015)
    assert body["runs"][1]["featured_label"] == "2023-12-03"  # not in the fixture's event list: the key, never a guess
    assert body["runs"][2]["featured_label"] == "Live forecast · 12:35 IST"
    assert body["canonical"] == {"2015-12-01": e2015, "2023-12-03": e2023}
    assert body["default_baseline_run_id"] == old_live and body["next_cursor"] is None
    assert all(r["state"] == "completed" for r in body["runs"])
    assert client.get(LIST, params={"view": "nope"}).status_code == 422


def test_featured_label():
    assert catalogue.featured_label("Chennai heavy rain, Nov 2021") == "Chennai heavy rain · Nov 2021"
    assert catalogue.featured_label("Plain") == "Plain"


def test_set_canonical_takes_effect_without_restart(env):
    """The running service reads _catalogue.json on every catalogue request: the CLI needs no restart."""
    _fine_grids()
    static.clear_cache()
    client = env["client"]
    run_id = _event(client, "2015-12-01", hours=6)
    path = catalogue._path()
    saved = path.read_bytes() if path.exists() else None
    if path.exists():
        path.unlink()
    try:
        assert client.get(LIST, params={"view": "catalogue"}).json()["canonical"] == {}
        assert catalogue.main(["set-canonical", run_id]) == 0
        body = client.get(LIST, params={"view": "catalogue"}).json()
        assert body["canonical"] == {"2015-12-01": run_id}
        assert body["runs"][0]["run_id"] == run_id and body["runs"][0]["catalogue_role"] == "canonical_event"
    finally:
        if path.exists():
            path.unlink()
        if saved is not None:
            path.write_bytes(saved)


def test_b99_switch_keeps_superseded_run_and_archive_never_moves_it(env):
    """B99: a new canonical for an event supersedes the old one: still retrievable, recorded, never archived."""
    from app.v3 import archive
    _fine_grids()
    static.clear_cache()
    client = env["client"]
    path = catalogue._path()
    saved = path.read_bytes() if path.exists() else None
    if path.exists():
        path.unlink()
    try:
        old = _event(client, "2015-12-01", hours=6)
        new = _event(client, "2015-12-01", hours=12)
        catalogue.set_canonical(old)
        cat = catalogue.set_canonical(new)
        assert cat["canonical"] == {"2015-12-01": new}
        sup = cat["superseded"][old]
        assert sup["superseded_by"] == new and sup["event_key"] == "2015-12-01" and sup["duration_hours"] == 6
        body = client.get(LIST, params={"view": "catalogue"}).json()
        assert body["canonical"] == {"2015-12-01": new} and old not in [r["run_id"] for r in body["runs"]]
        run = client.get(f"/v3/simulations/{old}").json()
        assert run["state"] == "completed"  # still retrievable
        assert run["superseded"]["superseded_by"] == new and run["superseded"]["label"].endswith("Dec 2015 (6 h, superseded)")
        assert client.get(f"/v3/simulations/{new}").json()["superseded"] is None
        assert list(body["superseded"]) == [old] and body["superseded"][old] == run["superseded"]["label"]
        prot = archive.protected()
        assert old in prot["superseded"]
        doc = MANAGER.get(old)
        assert archive.classify(doc, prot, datetime.now(timezone.utc) + timedelta(days=30))[0] == "keep"
        with pytest.raises(archive.ArchiveError):
            archive._check_movable(old, catalogue.config.runs_dir())
        assert catalogue.set_canonical(old)["superseded"] == {new: {**catalogue.load()["superseded"][new]}}  # swap back
        assert old not in catalogue.load()["superseded"]
    finally:
        if path.exists():
            path.unlink()
        if saved is not None:
            path.write_bytes(saved)
