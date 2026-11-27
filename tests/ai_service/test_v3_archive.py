"""B77 (OD-2026-11-24): archive runs by moving them (never deleting), restore byte for byte, optional daily job."""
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

from test_v3_a25_adapter import RUN, _fine_grids, env, run_and_wait_a25  # noqa: E402,F401
from v3_support import custom_request  # noqa: E402

from app.v3 import archive, catalogue, config, live, static  # noqa: E402
from app.v3.runs import MANAGER  # noqa: E402

NOW = datetime.now(timezone.utc)


def _event(client, key="2015-12-01", cell_m=30, hours=24):
    body = {"mode": "event", "event_key": key, "duration_hours": hours, "resolution": "citywide", "cell_m": cell_m}
    if cell_m == 30:
        body["grid_version"] = "v2"
    return run_and_wait_a25(client, body)


def _patch_doc(run_id, **fields):
    path = MANAGER.run_dir(run_id) / "run.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc.update(fields)
    path.write_text(json.dumps(doc), encoding="utf-8")
    MANAGER.get(run_id).update(fields)


def _ours(ids):
    """Plan rows for this test's runs only (the shared test store also holds other modules' runs)."""
    return [r for r in archive.plan() if r["run_id"] in set(ids.values())]


@pytest.fixture()
def store(env, monkeypatch, tmp_path):
    _fine_grids()
    static.clear_cache()
    monkeypatch.setenv("TWINGUARD_V3_ARCHIVE", str(tmp_path / "runs_archive"))
    client = env["client"]
    ids = {"canonical": _event(client, hours=6), "dup": _event(client, cell_m=120, hours=6),
           "recent": run_and_wait_a25(client, custom_request([4.0, 4.0])),
           "old": run_and_wait_a25(client, custom_request([4.5, 4.5])),
           "failed": run_and_wait_a25(client, custom_request([5.0, 5.0])),
           "headline": run_and_wait_a25(client, custom_request([5.5, 5.5]))}
    _patch_doc(ids["old"], created_at=(NOW - timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    _patch_doc(ids["failed"], state="failed", error="test")
    _patch_doc(ids["headline"], mode="live")
    catalogue.set_canonical(ids["canonical"])
    st_dir = config.runs_dir() / "_live"
    st_dir.mkdir(parents=True, exist_ok=True)
    state = st_dir / "state.json"
    saved = state.read_bytes() if state.exists() else None
    state.write_text(json.dumps({"runs": [ids["headline"]], "member_runs": [], "last_good_run_id": ids["headline"]}), encoding="utf-8")
    yield client, ids
    if saved is None:
        state.unlink(missing_ok=True)
    else:
        state.write_bytes(saved)
    (config.runs_dir() / catalogue.FILE).unlink(missing_ok=True)


def test_plan_follows_the_rule(store):
    _client, ids = store
    rows = {r["run_id"]: r for r in archive.plan()}
    assert rows[ids["canonical"]]["action"] == "keep" and rows[ids["headline"]]["action"] == "keep"
    assert rows[ids["recent"]]["action"] == "keep"
    for key, reason in (("dup", "non-canonical event replay"), ("old", "user run older than 7 days"), ("failed", "failed or interrupted")):
        assert rows[ids[key]]["action"] == "archive" and rows[ids[key]]["reason"] == reason
    assert not (Path(archive.archive_dir())).exists() or not any(Path(archive.archive_dir()).iterdir())  # plan moves nothing
    assert archive.main(["apply"]) == 2  # refuses without --yes


def test_apply_and_restore_round_trip_byte_identical(store):
    client, ids = store
    run_id = ids["dup"]
    before_body = client.get(RUN.format(run_id=run_id)).content
    before_files = archive._hashes(MANAGER.run_dir(run_id))
    moved = archive.apply(_ours(ids))
    assert {m["run_id"] for m in moved} == {ids["dup"], ids["old"], ids["failed"]}
    assert not MANAGER.run_dir(run_id).exists() and (archive.archive_dir() / run_id).is_dir()
    assert client.get(RUN.format(run_id=run_id)).status_code == 404  # the running service follows the move
    listed = {r["run_id"] for r in client.get("/v3/simulations", params={"limit": 50}).json()["runs"]}
    assert run_id not in listed and ids["canonical"] in listed and ids["recent"] in listed
    cat = client.get("/v3/simulations", params={"view": "catalogue"}).json()
    assert cat["canonical"] == {"2015-12-01": ids["canonical"]}
    for other in (ids["old"], ids["failed"]):
        archive.restore(other)
    out = archive.restore(run_id)
    assert out["byte_identical"] is True and archive._hashes(MANAGER.run_dir(run_id)) == before_files
    assert hashlib.sha256(client.get(RUN.format(run_id=run_id)).content).digest() == hashlib.sha256(before_body).digest()
    assert run_id not in json.loads((archive.archive_dir() / archive.MANIFEST).read_text())["runs"]
    with pytest.raises(archive.ArchiveError):
        archive.restore(run_id)  # no longer archived


def test_refusals(store):
    _client, ids = store
    for key in ("canonical", "headline"):
        with pytest.raises(archive.ArchiveError):
            archive.apply([{"run_id": ids[key], "action": "archive", "reason": "forced", "bytes": 0,
                            "engine_run_id": None, "engine_moves": False, "engine_bytes": 0}])
    _patch_doc(ids["recent"], state="running")
    try:
        with pytest.raises(archive.ArchiveError):
            archive.apply([{"run_id": ids["recent"], "action": "archive", "reason": "forced", "bytes": 0,
                            "engine_run_id": None, "engine_moves": False, "engine_bytes": 0}])
    finally:
        _patch_doc(ids["recent"], state="completed")
    assert all(MANAGER.run_dir(ids[k]).is_dir() for k in ("canonical", "headline", "recent"))


def test_daily_job_off_by_default_and_user_runs_only(store, monkeypatch):
    _client, ids = store
    sched = live.LiveScheduler()
    sched._maybe_archive()  # switch off: nothing moves
    assert MANAGER.run_dir(ids["old"]).is_dir() and "last_archive_at" not in sched.load()
    monkeypatch.setenv("TWINGUARD_V3_ARCHIVE_DAILY", "1")
    sched._maybe_archive()
    assert not MANAGER.run_dir(ids["old"]).exists()  # the old user run moved
    assert MANAGER.run_dir(ids["dup"]).is_dir() and MANAGER.run_dir(ids["failed"]).is_dir()  # only user runs by the daily job
    assert sched.load()["last_archive_at"]
    sched._maybe_archive()  # at most once a day
    archive.restore(ids["old"])


@pytest.mark.skipif(sys.platform != "win32", reason="file locks on memory-mapped files are a Windows behaviour")
def test_locked_run_is_skipped_not_half_moved(store):
    import numpy as np
    _client, ids = store
    run_dir = MANAGER.run_dir(ids["dup"])
    before = archive._hashes(run_dir)
    held = np.load(run_dir / "peak_cm.npy", mmap_mode="r")  # what a legacy memory-mapped serve looks like
    try:
        moved = archive.apply(_ours(ids))
        assert ids["dup"] not in {m["run_id"] for m in moved}
        assert any(s["run_id"] == ids["dup"] and "in use" in s["reason"] for s in archive.apply.skipped)
        assert archive._hashes(run_dir) == before and not (archive.archive_dir() / ids["dup"]).exists()
    finally:
        del held
    for rid in (ids["old"], ids["failed"]):
        archive.restore(rid)
