"""B103 (OD-2026-11-30b): live retention archives runs instead of deleting them; skill history survives retention."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "ai-service"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_v3_live import env  # noqa: E402,F401
from datetime import timedelta  # noqa: E402

from app.v3 import archive, config, live, skill  # noqa: E402
from app.v3.runs import MANAGER  # noqa: E402


def test_retention_moves_runs_to_archive_and_never_deletes(env, monkeypatch, tmp_path):
    sched, clock = env["sched"], env["clock"]
    monkeypatch.setenv("TWINGUARD_V3_ARCHIVE", str(tmp_path / "runs_archive"))
    monkeypatch.setattr(live, "KEEP_LAST", 2)
    monkeypatch.setattr(live, "KEEP_HEAVY", 1)

    def forbidden(*a, **k):
        raise AssertionError("delete_run must not be called on the scheduler path (B103)")
    monkeypatch.setattr(MANAGER, "delete_run", forbidden)
    ids = []
    for _ in range(4):
        ids.append(sched.run_cycle("scheduled"))
        clock.advance(hours=3)
    assert all(ids)
    arch = tmp_path / "runs_archive"
    store = config.runs_dir()
    for old in ids[:2]:  # beyond retention: moved with their sha256 manifest, not deleted
        assert (arch / old / "run.json").exists() and not (store / old).exists()
        assert old in json.loads((arch / "_manifest.json").read_text())["runs"]
    for kept in ids[2:]:
        assert (store / kept / "run.json").exists()
    assert sched.load()["runs"] == ids[2:]
    snaps = list((arch / "_live_snapshots").glob("forecast_*.npz"))
    assert snaps  # forecast snapshots of retired cycles are archived too
    assert archive.size()["runs"] == 2 and archive.size()["bytes"] > 0
    # restorable with the B77 mechanism
    archive.restore(ids[0], store)
    assert (store / ids[0] / "run.json").exists() and not (arch / ids[0]).exists()


def test_skill_history_survives_retention(env, monkeypatch, tmp_path):
    sched, clock = env["sched"], env["clock"]
    monkeypatch.setenv("TWINGUARD_V3_ARCHIVE", str(tmp_path / "runs_archive"))
    run_id = sched.run_cycle("scheduled")
    hist = skill._history()
    if not MANAGER.get(run_id).get("live", {}).get("forecast_spread"):
        pytest.skip("this fixture has no A25 bundle, so live runs carry no forecast_spread")
    assert run_id in hist
    assert skill.record_cycle(MANAGER.get(run_id)) is False  # once per run


def test_history_union_and_backfill(tmp_path, monkeypatch):
    monkeypatch.setenv("TWINGUARD_V3_RUNS", str(tmp_path / "runs"))
    monkeypatch.setenv("TWINGUARD_V3_ARCHIVE", str(tmp_path / "runs_archive"))
    for root, rid in ((tmp_path / "runs", "sim-20261120T000000Z-00000001"), (tmp_path / "runs_archive", "sim-20261121T000000Z-00000002")):
        (root / rid).mkdir(parents=True)
        doc = {"run_id": rid, "mode": "live", "state": "completed", "created_at": rid[4:20],
               "live": {"forecast_spread": {"window_utc": ["2026-11-20T00:00:00Z", "2026-11-23T00:00:00Z"],
                                            "models": [{"model": "ecmwf", "status": "ok", "domain_mean_total_mm": 3.0}]}}}
        (root / rid / "run.json").write_text(json.dumps(doc))
    member = tmp_path / "runs" / "sim-20261120T000000Z-00000003"
    member.mkdir()
    (member / "run.json").write_text(json.dumps({**doc, "run_id": member.name, "live": {**doc["live"], "member_of": "x"}}))
    assert skill.backfill_history() == 2 and skill.backfill_history() == 0
    # the run leaves both the store and the archive (e.g. an old deletion): its history entry remains
    (tmp_path / "runs" / "sim-20261120T000000Z-00000001" / "run.json").unlink()
    ids = [d["run_id"] for d in skill.cycles()]
    assert ids == ["sim-20261120T000000Z-00000001", "sim-20261121T000000Z-00000002"]
    lines = (tmp_path / "runs" / "_skill" / "cycles.jsonl").read_text().splitlines()
    assert len(lines) == 2 and all(json.loads(x)["live"]["forecast_spread"]["models"][0]["domain_mean_total_mm"] == 3.0 for x in lines)


def test_system_storage_field(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    from v3_support import SPEC, v3_section, validate
    monkeypatch.setenv("TWINGUARD_V3_RUNS", str(tmp_path / "runs"))
    monkeypatch.setenv("TWINGUARD_V3_ARCHIVE", str(tmp_path / "runs_archive"))
    (tmp_path / "runs_archive" / "sim-20261120T000000Z-00000001").mkdir(parents=True)
    (tmp_path / "runs_archive" / "sim-20261120T000000Z-00000001" / "run.json").write_text("{}")
    body = TestClient(main.app).get("/v3/system").json()
    assert body["storage"] == {"runs_archive": {"runs": 1, "bytes": 2}, "live_retention": {"keep_last": 16, "keep_frames": 4}}
    op = v3_section()["paths"].get("/v3/system") or SPEC["x-c4-v3-product-api"]["draft_paths"]["/v3/system"]
    assert not validate(body, op["get"]["responses"]["200"]["content"]["application/json"]["schema"])
