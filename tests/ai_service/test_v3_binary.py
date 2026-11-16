"""B59: binary depth frames, cell-aligned grid tiles, tile index and memory-safe frame storage."""
from __future__ import annotations

import gzip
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

from v3_support import COLS, ROWS, assert_contract, build_fixture, custom_request  # noqa: E402

from app import main  # noqa: E402
from app.v3 import binary, frames, static  # noqa: E402
from app.v3.runs import MANAGER  # noqa: E402

RUN = "/v3/simulations/{run_id}"


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    root = tmp_path_factory.mktemp("v3bin")
    grid_dir, product_dir = build_fixture(root)
    mp = pytest.MonkeyPatch()
    for key, value in {"TWINGUARD_LIVE_STATIC": str(grid_dir), "TWINGUARD_V3_PRODUCT_STATIC": str(product_dir),
                       "TWINGUARD_V3_RUNS": str(root / "runs"), "TWINGUARD_V3_INLINE_WORKER": "1", "TWINGUARD_V3_MEMBERS": "1",
                       "TWINGUARD_V3_RUN_MIN_INTERVAL_S": "0", "TWINGUARD_V3_ENGINE": "a06", "TWINGUARD_V3_DEVICE_PROBE": "0",
                       "TWINGUARD_V3_LIVE": "0"}.items():
        mp.setenv(key, value)
    static.clear_cache()
    client = TestClient(main.app)
    wet = client.post("/v3/simulations", json=custom_request()).json()["run_id"]
    assert MANAGER.wait_idle(60)
    dry = client.post("/v3/simulations", json=custom_request([0.0] * 6)).json()["run_id"]
    assert MANAGER.wait_idle(60)
    yield {"client": client, "wet": wet, "dry": dry}
    mp.undo()
    static.clear_cache()


def _bin(client, path, **headers):
    r = client.get(path, headers=headers)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/octet-stream"
    kind, header, payload = binary.unpack(r.content)
    return r, kind, header, payload


def _json_values(client, run_id, frame=None):
    q = f"?frame_index={frame}" if frame is not None else ""
    d = client.get(RUN.format(run_id=run_id) + "/depth" + q).json()
    return np.array([[np.nan if v is None else v for v in row] for row in d["values"]]), d


def test_new_runs_store_compressed_uint16_stack(env):
    run_dir = MANAGER.run_dir(env["wet"])
    assert (run_dir / "depth_cm.tgzs").exists() and (run_dir / "peak_cm.npy").exists()  # B63: per-frame zlib
    assert not (run_dir / "depth_cm.npy").exists()
    layers = frames.load(run_dir)
    assert isinstance(layers["depth_mean"], frames.DepthStack) and isinstance(layers["depth_mean"].data, frames.ZStack)
    assert layers["depth_mean"].shape == (12, ROWS, COLS)


def test_zstack_roundtrip_and_cache(tmp_path):
    rng = np.random.default_rng(1)
    data = rng.integers(0, 65535, size=(7, 33, 21)).astype(np.uint16)
    data[:, :5] = 0
    frames.write_zstack(tmp_path / "s.tgzs", data, np.uint16)
    stack = frames.ZStack(tmp_path / "s.tgzs", cache_frames=2)
    assert stack.shape == data.shape and len(stack) == 7 and stack[0].dtype == np.uint16
    for i in (0, 6, -1, 3, 3):
        assert np.array_equal(stack[i], data[i])
    assert len(stack._cache) == 2
    assert not stack[3].flags.writeable  # cached frames cannot be modified by a caller
    with pytest.raises(IndexError):
        stack[7]
    flow = rng.integers(-32768, 32767, size=(3, 8, 9)).astype(np.int16)
    frames.write_zstack(tmp_path / "f.tgzs", flow, np.int16)
    assert all(np.array_equal(frames.ZStack(tmp_path / "f.tgzs")[i], flow[i]) for i in range(3))


def test_legacy_npy_run_is_byte_identical_after_compact(env, tmp_path):
    """Runs stored before B63 (depth_cm.npy, flow_*.npy) keep serving; compact() converts them and the bodies match."""
    import shutil
    client, run_id = env["client"], env["wet"]
    run_dir = MANAGER.run_dir(run_id)
    paths = [RUN.format(run_id=run_id) + p for p in ("/depth.bin", "/depth.bin?frame_index=5", "/tiles?frame_index=5",
                                                       "/depth?frame_index=5", "/wards?frame_index=5", "/depth-tiles/0/0/0?frame_index=5")]
    new = [client.get(p).content for p in paths]
    stack = frames.ZStack(run_dir / "depth_cm.tgzs")
    legacy = np.stack([stack[i] for i in range(len(stack))])
    backup = tmp_path / "depth_cm.tgzs"
    shutil.move(run_dir / "depth_cm.tgzs", backup)
    np.save(run_dir / "depth_cm.npy", legacy)  # the pre-B63 layout
    MANAGER.frames_cache.pop(run_id, None)
    assert isinstance(frames.load(run_dir)["depth_mean"].data, np.memmap)
    assert [client.get(p).content for p in paths] == new
    MANAGER.frames_cache.pop(run_id, None)
    done = frames.compact(run_dir)
    assert set(done) == {"depth_cm.npy"} and done["depth_cm.npy"][1] < done["depth_cm.npy"][0]
    assert not (run_dir / "depth_cm.npy").exists() and (run_dir / "depth_cm.tgzs").exists()
    assert [client.get(p).content for p in paths] == new
    MANAGER.frames_cache.pop(run_id, None)


def test_depth_bin_full_frame_matches_json(env):
    client, run_id = env["client"], env["wet"]
    r, kind, header, payload = _bin(client, RUN.format(run_id=run_id) + "/depth.bin?frame_index=6")
    assert kind == binary.KIND_DEPTH and header["format"] == "TGV3" and header["_version"] == 1
    assert header["encoding"]["unit"] == "mm" and header["source_mode"] == "SIMULATED"
    run = client.get(RUN.format(run_id=run_id)).json()
    assert header["grid"] == {k: run["grid"][k] for k in ("crs", "origin_x_m", "origin_y_m", "rows", "cols")} | {"cell_size_m": 600.0}
    mm = np.frombuffer(payload, "<u2").reshape(ROWS, COLS)
    values, _ = _json_values(client, run_id, 6)
    assert np.array_equal(mm == 65535, np.isnan(values))
    finite = ~np.isnan(values)
    assert np.allclose(mm[finite] / 1000.0, values[finite], atol=0.006)  # JSON is rounded to 0.01 m


def test_depth_bin_peak_bbox_stride_and_gzip(env):
    client, run_id = env["client"], env["wet"]
    peak_values, _ = _json_values(client, run_id)
    r, _, header, payload = _bin(client, RUN.format(run_id=run_id) + "/depth.bin", **{"accept-encoding": "gzip"})
    assert header["frame_index"] is None and header["valid_time_utc"] is None
    peak = np.frombuffer(payload, "<u2").reshape(ROWS, COLS)
    assert np.allclose(peak[~np.isnan(peak_values)] / 1000.0, peak_values[~np.isnan(peak_values)], atol=0.006)
    # bbox: the fixture's cell centres are at lon 80.20 + 0.0055*c, lat 13.05 - 0.0055*r (synthetic lat/lon over a UTM lattice)
    _, _, h2, p2 = _bin(client, RUN.format(run_id=run_id) + "/depth.bin?frame_index=6&stride=2")
    assert h2["window"]["stride"] == 2 and (h2["grid"]["rows"], h2["grid"]["cols"]) == ((ROWS + 1) // 2, (COLS + 1) // 2)
    assert h2["grid"]["cell_size_m"] == 1200.0 and h2["grid"]["origin_x_m"] == 390000.0 - 300.0
    full = np.frombuffer(_bin(client, RUN.format(run_id=run_id) + "/depth.bin?frame_index=6")[3], "<u2").reshape(ROWS, COLS)
    assert np.array_equal(np.frombuffer(p2, "<u2").reshape(h2["grid"]["rows"], h2["grid"]["cols"]), full[::2, ::2])


def test_window_from_bbox_uses_utm():
    grid = {"origin_x_m": 390000.0, "origin_y_m": 1471620.0, "cell_size_m": 30.0, "rows": 1760, "cols": 1373}
    row0, row1, col0, col1 = binary.window_from_bbox(grid, (80.21, 12.97, 80.23, 12.99))
    x, y = binary.lonlat_to_utm44(80.22, 12.98)
    assert col0 <= (x - 390000) / 30 <= col1 and row0 <= (1471620 - y) / 30 <= row1
    assert 0 < row1 - row0 < 120 and 0 < col1 - col0 < 120
    assert binary.window_from_bbox(grid, None) == (0, 1760, 0, 1373)


def test_depth_bin_errors(env, monkeypatch):
    client, run_id = env["client"], env["wet"]
    assert client.get(RUN.format(run_id="evt-20200101T000000Z-deadbeef") + "/depth.bin").status_code == 404
    assert client.get(RUN.format(run_id=run_id) + "/depth.bin?frame_index=99").status_code == 422
    assert client.get(RUN.format(run_id=run_id) + "/depth.bin?stride=0").status_code == 422
    monkeypatch.setattr(binary, "MAX_CELLS", 10)
    too_big = client.get(RUN.format(run_id=run_id) + "/depth.bin?frame_index=1")
    assert too_big.status_code == 422 and "tiles" in too_big.json()["detail"]
    assert client.get(RUN.format(run_id=run_id) + "/flow.bin?frame_index=1").status_code == 503  # A06: no flow


def test_tiles_index_and_tile_bodies(env):
    client, wet, dry = env["client"], env["wet"], env["dry"]
    index = client.get(RUN.format(run_id=wet) + "/tiles?frame_index=6").json()
    assert index["tile_size"] == 256 and len(index["levels"]) == binary.MAX_LEVEL + 1
    assert index["levels"][0] == {"level": 0, "stride": 1, "cell_size_m": 600.0, "tiles_y": 1, "tiles_x": 1, "wet_tiles": [[0, 0]]}
    _, kind, header, payload = _bin(client, RUN.format(run_id=wet) + "/depth-tiles/0/0/0?frame_index=6")
    assert header["tile"] == {"level": 0, "ty": 0, "tx": 0, "size": 256} and kind == binary.KIND_DEPTH
    assert len(payload) == ROWS * COLS * 2  # the edge tile is clipped to the grid
    _, _, h1, _ = _bin(client, RUN.format(run_id=wet) + "/depth-tiles/1/0/0?frame_index=6")
    assert h1["window"]["stride"] == 2
    assert client.get(RUN.format(run_id=wet) + "/depth-tiles/0/1/0?frame_index=6").status_code == 404
    assert client.get(RUN.format(run_id=wet) + "/depth-tiles/9/0/0").status_code == 422
    dry_tile = client.get(RUN.format(run_id=dry) + "/depth-tiles/0/0/0?frame_index=3")
    assert dry_tile.status_code == 204 and dry_tile.content == b""
    assert client.get(RUN.format(run_id=dry) + "/tiles?frame_index=3").json()["levels"][0]["wet_tiles"] == []


def test_depth_stack_peak_matches_float_stack(tmp_path):
    rng = np.random.default_rng(7)
    depth = rng.uniform(0, 2, (9, 40, 50)).astype(np.float32)
    depth[:, :3, :] = np.nan  # outside the domain
    frames.write(tmp_path, depth)
    stack, ref = frames.load(tmp_path)["depth_mean"], frames.FloatStack(depth)
    for k in (None, 0, 4, 8):
        p1, a1 = stack.peak(k)
        p2, a2 = ref.peak(k)
        assert np.array_equal(np.isnan(p1), np.isnan(p2))
        assert np.allclose(p1[~np.isnan(p1)], p2[~np.isnan(p2)], atol=0.006)
    assert np.allclose(stack[3][3:], depth[3][3:], atol=0.006) and np.isnan(stack[3][:3]).all()
    assert stack.cm(None).dtype == np.uint16 and stack.cm(None)[0, 0] == frames.NODATA_CM


def test_pack_unpack_roundtrip_and_alignment():
    payload = np.arange(6, dtype="<u2").tobytes()
    blob = binary.pack(binary.KIND_DEPTH, {"x": "é"}, payload)
    kind, header, body = binary.unpack(blob)
    assert kind == 1 and header["x"] == "é" and bytes(body) == payload and (len(blob) - len(payload)) % 8 == 0
    assert gzip.decompress(binary.maybe_gzip("gzip", blob + b"\0" * 2000)[0]).startswith(b"TGV3")
    with pytest.raises(ValueError):
        binary.unpack(b"NOPE" + blob[4:])


def test_existing_json_depth_contract_unchanged(env):
    assert_contract(env["client"].get(RUN.format(run_id=env["wet"]) + "/depth?frame_index=6"), RUN + "/depth")
    assert_contract(env["client"].get(RUN.format(run_id=env["wet"]) + "/buildings?limit=5"), RUN + "/buildings")


def test_tile_index_matches_contract_draft(env):
    """The B59 contract draft (for the Integrator) must describe what the runtime serves."""
    from v3_support import validate
    draft = json.loads((ROOT / "docs/trackb/B59_C4V3_BINARY_TILES_DRAFT.json").read_text(encoding="utf-8"))
    section = draft["x-c4-v3-product-api"]
    body = env["client"].get(RUN.format(run_id=env["wet"]) + "/tiles?frame_index=6").json()
    assert validate(body, section["components"]["schemas"]["TileIndex"]) == []
    from app import main as app_main
    runtime = {(p, op["operationId"]) for p, item in app_main.app.openapi()["paths"].items() for op in item.values()}
    for path, item in section["proposed_paths"].items():
        assert (path, item["get"]["operationId"]) in runtime


def test_incident_units_aggregate_fine_grids_to_120m_blocks():
    """B59: on grids finer than 120 m, incidents use fixed 120 m blocks (thresholds keep their ground meaning)."""
    from types import SimpleNamespace
    from app.v3 import analysis

    flat = np.full(64, -1.0)
    flat[[0, 1, 9]] = [0.2, 1.4, 0.6]  # three wet 30 m cells in the first 4x4 block (8x8 grid)
    bcount = np.zeros(64); bcount[[0, 9]] = [3, 2]
    blocked = np.zeros(64); blocked[[1, 2, 3]] = 0.2
    pop = np.full(64, 100.0)
    fine = analysis._incident_units(SimpleNamespace(cell_size_m=30.0, shape=(8, 8)), flat, bcount, blocked, pop)
    assert fine["block"] == 4 and fine["depth"].size == 4
    assert fine["depth"][0] == 1.4 and fine["cell"][0] == 1  # deepest cell represents the block
    assert fine["buildings"][0] == 5 and abs(fine["blocked_km"][0] - 0.6) < 1e-9 and fine["pop_wet"][0] == 200.0  # cells 1, 9 >= 0.30 m
    coarse = analysis._incident_units(SimpleNamespace(cell_size_m=120.0, shape=(8, 8)), flat, bcount, blocked, pop)
    assert coarse["block"] == 1 and coarse["depth"] is flat  # 120 m and coarser: unchanged per-cell behaviour
