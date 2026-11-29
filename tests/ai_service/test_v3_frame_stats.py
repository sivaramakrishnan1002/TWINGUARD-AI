"""B78: full-resolution per-frame max depth and wet area (Frame.max_depth_m, wet_cells, wet_area_km2).

Checked against an independent full-resolution read: display mask applied (class 0 only on the citywide 30 m grid),
wet means >= 0.10 m, null when the run's frames are gone (B79) or the stats were not computed. TGV3 header unchanged.
"""
from __future__ import annotations

import json
import sys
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
from app.v3 import binary, frame_stats, static  # noqa: E402
from app.v3 import frames as frames_mod  # noqa: E402
from app.v3.runs import MANAGER, with_frame_stats  # noqa: E402

ROWS, COLS = 40, 50


class StubGrid:
    def __init__(self, name: str, cell: float, active: np.ndarray):
        self.directory, self.cell_size_m, self.active = Path(name), cell, active


def _stack(rng) -> np.ndarray:
    cm = rng.integers(0, 400, size=(6, ROWS, COLS)).astype(np.uint16)
    cm[:, :, :3] = frames_mod.NODATA_CM  # outside the domain
    cm[2, 5, 10] = 9   # just below the wet threshold
    cm[2, 5, 11] = 10  # exactly 0.10 m: wet
    return cm


def _mask() -> np.ndarray:
    cls = np.zeros((ROWS, COLS), np.uint8)
    cls[:, :3] = 255
    cls[0:5, 20:30] = 1   # water body
    cls[10:12, :] = 2     # channel
    cls[30:32, 40:45] = 3  # quarry
    cls[20:25, 20:25] = 4  # DEM artefact
    return cls


def _reference(cm: np.ndarray, include: np.ndarray, cell: float) -> list[dict]:
    """Independent full-resolution read in float metres."""
    out = []
    for i in range(cm.shape[0]):
        depth = frames_mod.from_cm(cm[i])
        vals = depth[include & np.isfinite(depth)]
        wet = int(np.count_nonzero(np.round(vals * 100) >= 10))
        out.append({"max_depth_m": round(float(vals.max()), 2), "wet_cells": wet, "wet_area_km2": round(wet * cell * cell / 1e6, 6)})
    return out


@pytest.fixture()
def masked(tmp_path, monkeypatch):
    path = tmp_path / "display_mask_citywide_30m_v2.npz"
    np.savez_compressed(path, cell_class=_mask())
    monkeypatch.setenv("TWINGUARD_V3_DISPLAY_MASK_V2", str(path))
    return path


def test_30m_stats_match_full_resolution_read_with_mask(tmp_path, masked):
    rng = np.random.default_rng(78)
    cm = _stack(rng)
    cm[3, 22, 22] = 5000  # 50 m in a DEM-artefact cell: excluded, like the map
    cm[4, 1, 25] = 4000   # 40 m in a water body: excluded
    run = tmp_path / "run"
    run.mkdir()
    frames_mod.write(run, cm)
    active = np.ones((ROWS, COLS), bool)
    active[:, :3] = False
    doc = frames_mod.write_stats(run, StubGrid("citywide_30m_v2", 30.0, active), "v2")
    include = active & (_mask() == 0)
    ref = _reference(cm, include, 30.0)
    assert [{k: r[k] for k in ("max_depth_m", "wet_cells", "wet_area_km2")} for r in doc["frames"]] == ref
    assert doc["frames"][3]["max_depth_m"] < 5 and doc["frames"][4]["max_depth_m"] < 5
    assert doc["mask"]["grid_version"] == "v2" and doc["mask"]["classes_counted"] == [0] and len(doc["mask"]["sha256"]) == 64
    assert doc["cells_counted"] == int(include.sum()) and doc["wet_threshold_m"] == 0.1
    # threshold boundary: 9 cm dry, 10 cm wet
    one = frames_mod.frame_stats(frames_mod.load(run)["depth_mean"], np.isin(np.arange(ROWS * COLS).reshape(ROWS, COLS), [5 * COLS + 10, 5 * COLS + 11]), 30.0)
    assert one[2]["wet_cells"] == 1 and one[2]["max_depth_m"] == 0.1
    assert frames_mod.read_stats(run) == json.loads((run / frames_mod.STATS_FILE).read_text())


def test_full_resolution_beats_stride_sample(tmp_path, masked):
    cm = np.zeros((2, ROWS, COLS), np.uint16)
    cm[1, 13, 13] = 250  # off the 1-in-4 lattice
    run = tmp_path / "run"
    run.mkdir()
    frames_mod.write(run, cm)
    doc = frames_mod.write_stats(run, StubGrid("citywide_30m_v2", 30.0, np.ones((ROWS, COLS), bool)), None)
    assert cm[1, ::4, ::4].max() == 0 and doc["frames"][1]["max_depth_m"] == 2.5 and doc["frames"][1]["wet_cells"] == 1


def test_grid_without_mask_counts_all_active_cells(tmp_path, monkeypatch):
    monkeypatch.setenv("TWINGUARD_V3_DISPLAY_MASK_V2", str(tmp_path / "missing.npz"))  # never read for a 60 m grid
    cm = _stack(np.random.default_rng(1))
    run = tmp_path / "run"
    run.mkdir()
    frames_mod.write(run, cm)
    active = np.ones((ROWS, COLS), bool)
    doc = frames_mod.write_stats(run, StubGrid("citywide_60m", 60.0, active), None)
    assert doc["mask"] is None
    assert [{k: r[k] for k in ("max_depth_m", "wet_cells", "wet_area_km2")} for r in doc["frames"]] == _reference(cm, active, 60.0)


def test_missing_30m_mask_is_an_error_not_a_silent_unmasked_value(tmp_path, monkeypatch):
    monkeypatch.setenv("TWINGUARD_V3_DISPLAY_MASK_V2", str(tmp_path / "missing.npz"))
    run = tmp_path / "run"
    run.mkdir()
    frames_mod.write(run, np.zeros((1, ROWS, COLS), np.uint16))
    with pytest.raises(OSError):
        frames_mod.write_stats(run, StubGrid("citywide_30m_v2", 30.0, np.ones((ROWS, COLS), bool)), "v2")


def test_with_frame_stats_nulls(monkeypatch, tmp_path):
    monkeypatch.setenv("TWINGUARD_V3_RUNS", str(tmp_path / "runs"))
    run = tmp_path / "runs" / "r1"
    run.mkdir(parents=True)
    frames = [{"index": 0, "valid_time_utc": "2026-11-29T00:00:00Z"}, {"index": 1, "valid_time_utc": "2026-11-29T00:15:00Z"}]
    doc = {"run_id": "r1"}
    assert all(f["max_depth_m"] is None and f["wet_cells"] is None for f in with_frame_stats(doc, frames, True))  # no sidecar
    (run / frames_mod.STATS_FILE).write_text(json.dumps({"frames": [
        {"index": 0, "max_depth_m": 0.0, "wet_cells": 0, "wet_area_km2": 0.0},
        {"index": 1, "max_depth_m": 1.23, "wet_cells": 7, "wet_area_km2": 0.0063}]}))
    got = with_frame_stats(doc, frames, True)
    assert got[1] == {**frames[1], "max_depth_m": 1.23, "wet_cells": 7, "wet_area_km2": 0.0063}
    assert all(f["wet_area_km2"] is None for f in with_frame_stats(doc, frames, False))  # frames cleared (B79)
    assert all(f["wet_cells"] is None for f in with_frame_stats(doc, frames[:1], True))  # length mismatch: never misalign


# --------------------------------------------------------------------------------------- through the API (worker)
@pytest.fixture()
def api(tmp_path, monkeypatch):
    grid_dir, product_dir = build_fixture(tmp_path)
    for key, value in {"TWINGUARD_LIVE_STATIC": str(grid_dir), "TWINGUARD_V3_PRODUCT_STATIC": str(product_dir),
                       "TWINGUARD_V3_RUNS": str(tmp_path / "runs"), "TWINGUARD_V3_INLINE_WORKER": "1",
                       "TWINGUARD_V3_RUN_MIN_INTERVAL_S": "0", "TWINGUARD_V3_ENGINE": "a06", "TWINGUARD_V3_DEVICE_PROBE": "0",
                       "TWINGUARD_V3_LIVE": "0"}.items():
        monkeypatch.setenv(key, value)
    static.clear_cache()
    yield TestClient(main.app)
    MANAGER.wait_idle(60)
    static.clear_cache()


def test_new_run_serves_stats_and_tgv3_header_is_unchanged(api):
    created = api.post("/v3/simulations", json=custom_request())
    assert created.status_code in (200, 202), created.text
    run_id = created.json()["run_id"]
    assert MANAGER.wait_idle(120)
    run = assert_contract(api.get(f"/v3/simulations/{run_id}"), "/v3/simulations/{run_id}")
    assert run["state"] == "completed" and run["frames_available"] is True
    stack = MANAGER.frames(run_id)["depth_mean"]
    grid = static.grid("citywide")
    ref = _reference(np.stack([np.asarray(stack.cm(i)) for i in range(len(stack))]), grid.active, grid.cell_size_m)
    assert [{k: f[k] for k in ("max_depth_m", "wet_cells", "wet_area_km2")} for f in run["frames"]] == ref
    listed = {r["run_id"]: r for r in assert_contract(api.get("/v3/simulations"), "/v3/simulations")["runs"]}
    assert listed[run_id]["frames"][-1]["max_depth_m"] == ref[-1]["max_depth_m"]
    kind, header, _ = binary.unpack(api.get(f"/v3/simulations/{run_id}/depth.bin", params={"frame_index": 0}).content)
    assert not {"max_depth_m", "wet_cells", "wet_area_km2"} & set(header)  # TGV3 header unchanged

    # backfill: removing the sidecar gives null; the CLI writes it back with the same values, picked up without restart
    sidecar = MANAGER.run_dir(run_id) / frames_mod.STATS_FILE
    first = sidecar.read_text()
    sidecar.unlink()
    assert all(f["max_depth_m"] is None for f in api.get(f"/v3/simulations/{run_id}").json()["frames"])
    report = frame_stats.backfill([run_id])
    assert report[0]["result"] == "written" and json.loads(sidecar.read_text()) == json.loads(first)
    assert api.get(f"/v3/simulations/{run_id}").json()["frames"] == run["frames"]
    assert frame_stats.backfill([run_id])[0]["result"] == "skipped"
    checked = frame_stats.verify([run_id])[0]
    assert checked["mismatched_frames"] == 0 and checked["frames"] == len(ref)


# --------------------------------------------------------------------------------------- canonical runs (local store)
STORE = ROOT / "data" / "features" / "v3" / "runs"
CANONICAL = json.loads((STORE / "_catalogue.json").read_text())["canonical"] if (STORE / "_catalogue.json").exists() else {}


@pytest.mark.skipif(not CANONICAL, reason="local run store with the B75 canonical runs not present")
@pytest.mark.parametrize("event_key", sorted(CANONICAL) or ["none"])
def test_canonical_peak_extent_plausible_against_summary(event_key):
    """Integrator (a): the largest frame wet area (one frame, >= 0.10 m, mask class 0) against the summary's
    flooded_area_km2 (envelope over all frames, >= 0.15 m on land, unmasked). Different definitions, so a band, not
    equality; measured 0.875-0.930 on 29 Nov. The frame max may be below the summary peak (water features excluded)."""
    run = STORE / CANONICAL[event_key]
    stats, doc = frames_mod.read_stats(run), json.loads((run / "run.json").read_text())
    if stats is None:
        pytest.skip("canonical run not backfilled yet")
    rows = stats["frames"]
    assert len(rows) == len(doc["frames"]) and stats["mask"]["classes_counted"] == [0]
    best = max(r["wet_area_km2"] for r in rows)
    flooded = doc["summary"]["flooded_area_km2"]
    assert 0.5 <= best / flooded <= 1.2, (best, flooded)
    assert max(r["max_depth_m"] for r in rows) <= doc["summary"]["max_depth_m"] + 1e-9
    assert all(abs(r["wet_area_km2"] - r["wet_cells"] * 0.0009) < 1e-6 for r in rows)
