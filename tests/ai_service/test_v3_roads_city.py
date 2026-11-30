"""B81 (R1): citywide road network info, MVT tiles and roads.bin (TGR1) per edge for the whole network."""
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

from v3_support import SPEC, build_fixture, custom_request, v3_section, validate  # noqa: E402

from app import main  # noqa: E402
from app.v3 import roads_city, static  # noqa: E402
from app.v3.runs import MANAGER  # noqa: E402

CLASSES = ["primary", "residential"]


def schema(path: str, status: int = 200, method: str = "get") -> dict:
    op = (v3_section()["paths"].get(path) or SPEC["x-c4-v3-product-api"]["draft_paths"][path])[method]
    return op["responses"][str(status)]["content"]["application/json"]["schema"]


def _network(root: Path, product_dir: Path, grid_dir: Path) -> dict:
    with np.load(product_dir / "roads.npz", allow_pickle=False) as z:
        seg_cell = np.asarray(z["seg_cell"], np.int64)
    n_seg = len(seg_cell)
    src = np.arange(0, n_seg, 2)[::-1].copy()  # a subset, in a different order than the product (edge order != source order)
    src.sort()
    cells = seg_cell[src].copy()
    cells[-3:] = -1  # outside the run's model domain
    root.mkdir(parents=True)
    np.savez(root / "network.npz", source_index=src.astype(np.int32), network_version=np.array("test_v1"))
    (root / "edge_cells").mkdir()
    meta = json.loads((grid_dir / "static_meta.json").read_text())["grid"]
    np.savez(root / "edge_cells" / f"{grid_dir.name}.npz", edge_cell=cells.astype(np.int32), network_version=np.array("test_v1"),
             rows=np.array(meta["rows"]), cols=np.array(meta["cols"]), grid=np.array(grid_dir.name))
    tile = root / "tiles" / "12" / "2913" / "1876.pbf"
    tile.parent.mkdir(parents=True)
    tile.write_bytes(b"\x1a\x05roads")  # opaque bytes: served as stored
    manifest = {"network_version": "test_v1", "edge_count": int(len(src)), "classes": CLASSES,
                "bbox_wgs84": [80.2, 13.0, 80.27, 13.05], "source": "OpenStreetMap contributors (ODbL)",
                "tiles": {"url_template": "/v3/static/road-tiles/{z}/{x}/{y}.pbf", "minzoom": 10, "maxzoom": 16,
                          "layer": "roads", "id_property": "edge_index"},
                "choices": {"not": "served"}}
    (root / "manifest.json").write_text(json.dumps(manifest))
    return {"src": src, "cells": cells}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    grid_dir, product_dir = build_fixture(tmp_path)
    net = _network(tmp_path / "roads_city", product_dir, grid_dir)
    for key, value in {"TWINGUARD_LIVE_STATIC": str(grid_dir), "TWINGUARD_V3_PRODUCT_STATIC": str(product_dir),
                       "TWINGUARD_V3_RUNS": str(tmp_path / "runs"), "TWINGUARD_V3_INLINE_WORKER": "1",
                       "TWINGUARD_V3_RUN_MIN_INTERVAL_S": "0", "TWINGUARD_V3_ENGINE": "a06", "TWINGUARD_V3_DEVICE_PROBE": "0",
                       "TWINGUARD_V3_LIVE": "0", "TWINGUARD_V3_ROADS_CITY": str(tmp_path / "roads_city")}.items():
        monkeypatch.setenv(key, value)
    static.clear_cache()
    roads_city.clear_cache()
    client = TestClient(main.app)
    created = client.post("/v3/simulations", json=custom_request([0, 20, 60, 60, 30, 5]))
    assert created.status_code in (200, 202), created.text
    assert MANAGER.wait_idle(120)
    yield {"client": client, "run_id": created.json()["run_id"], **net}
    MANAGER.wait_idle(60)
    static.clear_cache()
    roads_city.clear_cache()


def test_road_network_info_contract_fields_only(env):
    r = env["client"].get("/v3/static/road-network")
    assert r.status_code == 200
    body = r.json()
    assert not validate(body, schema("/v3/static/road-network"))
    assert body["network_version"] == "test_v1" and body["edge_count"] == len(env["src"]) and body["classes"] == CLASSES
    assert body["tiles"]["id_property"] == "edge_index" and "choices" not in body


def test_tiles_200_204_404(env):
    c = env["client"]
    r = c.get("/v3/static/road-tiles/12/2913/1876.pbf")
    assert r.status_code == 200 and r.content == b"\x1a\x05roads"
    assert r.headers["content-type"] == "application/vnd.mapbox-vector-tile" and "immutable" in r.headers["cache-control"]
    assert c.get("/v3/static/road-tiles/12/2913/1877.pbf").status_code == 204  # in range, no roads
    assert c.get("/v3/static/road-tiles/9/0/0.pbf").status_code == 404  # below minzoom
    assert c.get("/v3/static/road-tiles/12/5000/0.pbf").status_code == 404  # outside the tile lattice


def _bin(c, run_id, **params):
    r = c.get(f"/v3/simulations/{run_id}/roads.bin", params=params, headers={"Accept-Encoding": "identity"})
    assert r.status_code == 200, r.text
    return roads_city.unpack(r.content)


def test_roads_bin_format_order_and_states_match_json_roads(env):
    c, run_id, src, cells = env["client"], env["run_id"], env["src"], env["cells"]
    for frame in (None, 3):
        params = {} if frame is None else {"frame_index": frame}
        header, state, depth = _bin(c, run_id, **params)
        assert header["network_version"] == "test_v1" and header["edge_count"] == len(src) == len(state) == len(depth)
        assert header["states"] == ["ASSESSED_PASSABLE", "ASSESSED_BLOCKED", "UNKNOWN", "NOT_IN_RUN_DOMAIN"]
        assert header["frame_index"] == frame and header["blocked_depth_threshold_m"] == 0.3 and header["run_id"] == run_id
        assert sum(header["counts"].values()) == len(src)
        assert np.all(state[cells < 0] == 3) and np.all(depth[cells < 0] == 65535)
        roads = c.get(f"/v3/simulations/{run_id}/roads", params=params).json()["features"]
        by_seg = {int(f["properties"]["edge_id"][2:]): f["properties"] for f in roads}
        for e, s in enumerate(src):
            if cells[e] < 0:
                continue
            want = by_seg[int(s)]
            assert roads_city.STATES[state[e]] == want["state"], (e, s)
            if want["depth_m"] is None:
                assert depth[e] == 65535
            else:
                assert abs(depth[e] / 100 - want["depth_m"]) <= 0.005 + 1e-9
    assert state[0] == 2  # segment 0 is a bridge: UNKNOWN, as in JSON /roads
    blocked_low = _bin(c, run_id, blocked_depth_threshold_m=0.1)[1]
    blocked_high = _bin(c, run_id, blocked_depth_threshold_m=1.0)[1]
    assert (blocked_low == 1).sum() >= (blocked_high == 1).sum()


def test_payload_layout_and_gzip(env):
    c, run_id = env["client"], env["run_id"]
    raw = c.get(f"/v3/simulations/{run_id}/roads.bin", headers={"Accept-Encoding": "identity"}).content
    assert raw[:4] == b"TGR1" and raw[4] == 1 and raw[5:8] == b"\0\0\0"
    size = int.from_bytes(raw[8:12], "little")
    start = 12 + size + (-(12 + size) % 8)
    n = len(env["src"])
    assert start % 8 == 0 and len(raw) == start + 3 * n
    big = roads_city.pack({"edge_count": 5000}, np.zeros(5000, np.uint8), np.zeros(5000, "<u2"))
    assert roads_city.unpack(gzip.decompress(gzip.compress(big)))[0]["edge_count"] == 5000


def test_cleared_frames_503_and_errors(env):
    c, run_id = env["client"], env["run_id"]
    assert c.get("/v3/simulations/sim-20990101T000000Z-00000000/roads.bin").status_code == 404
    assert c.get(f"/v3/simulations/{run_id}/roads.bin", params={"frame_index": 999}).status_code == 422
    assert c.get(f"/v3/simulations/{run_id}/roads.bin", params={"blocked_depth_threshold_m": 2}).status_code == 422
    doc = MANAGER.get(run_id)
    doc["_slimmed"] = True  # live retention removed the frames (B79: frames_available=false)
    try:
        r = c.get(f"/v3/simulations/{run_id}/roads.bin")
        assert r.status_code == 503 and not validate(r.json(), schema(f"/v3/simulations/{{run_id}}/roads.bin", 503))
        assert c.get(f"/v3/simulations/{run_id}").json()["frames_available"] is False
    finally:
        doc.pop("_slimmed")


def test_network_missing_or_unmapped_grid_is_503(env, tmp_path, monkeypatch):
    c, run_id = env["client"], env["run_id"]
    (tmp_path / "roads_city" / "edge_cells" / "grid.npz").rename(tmp_path / "roads_city" / "edge_cells" / "other.npz")
    roads_city.clear_cache()
    assert c.get(f"/v3/simulations/{run_id}/roads.bin").status_code == 503
    monkeypatch.setenv("TWINGUARD_V3_ROADS_CITY", str(tmp_path / "missing"))
    roads_city.clear_cache()
    assert c.get("/v3/static/road-network").status_code == 503
    assert c.get("/v3/static/road-tiles/12/2913/1876.pbf").status_code == 503


def test_router_cache_counts_growth_after_insert():
    """B81: a router builds its policy matrices after it is cached; the LRU re-measures on use and evicts."""
    from app.v3.router import _Lru

    class Grows:
        def __init__(self):
            self.size = 10

        def nbytes(self):
            return self.size

    cache = _Lru(6, max_bytes=100)
    a = cache.get("a", Grows)
    cache.get("b", Grows)
    assert cache.stats()["entries"] == 2 and cache.stats()["bytes"] == 20
    a.size = 95  # grew after insertion
    cache.get("a", Grows)  # hit: re-measured; "b" (oldest) evicted to stay within the budget
    assert set(cache.data) == {"a"} and cache.stats()["bytes"] == 95


def test_routers_share_the_profile_graph(env):
    """B81 follow-up (5896f21): routers of one profile share the graph and KD tree; nbytes counts only their own arrays."""
    from app.v3 import analysis, static as st
    product = st.product()
    depth = np.zeros(st.grid("citywide").active.shape)
    a = analysis.Router(product, depth, 0.3, "car")
    b = analysis.Router(product, None, 0.3, "car")
    w = analysis.Router(product, depth, 0.3, "walk")
    assert a.frm is b.frm and a.tree is b.tree and a.frm is not w.frm
    own = a.state.nbytes + a.factor.nbytes + a.depth.nbytes
    assert a.nbytes() == own
    src, _ = a.snap(80.21, 13.04)
    dst, _ = a.snap(80.25, 13.0)
    path = a.shortest("avoid_blocked", src, dst)
    assert path is not None and a.nbytes() > own  # the policy matrix is counted once built


def _reference_matrix(r, policy):
    from scipy.sparse import csr_matrix
    w = r.weights(policy)
    ok = np.isfinite(w)
    f, t, ww, arcs = r.frm[ok], r.to[ok], w[ok], np.flatnonzero(ok)
    order = np.lexsort((ww, t, f))
    f, t, ww, arcs = f[order], t[order], ww[order], arcs[order]
    first = np.ones(len(f), bool)
    first[1:] = (f[1:] != f[:-1]) | (t[1:] != t[:-1])
    f, t, ww, arcs = f[first], t[first], np.maximum(ww[first], 1e-6), arcs[first]
    return csr_matrix((ww, (f, t)), shape=(r.n, r.n)), f.astype(np.int64) * r.n + t, arcs


def test_b100_matrices_identical_to_lexsort_construction(env):
    """B100: the O(arcs) per-policy build equals the earlier lexsort build, with parallel arcs, ties and blocked arcs."""
    from app.v3 import analysis, static as st
    product = st.product()
    shape = st.grid("citywide").active.shape
    rng = np.random.default_rng(7)
    for profile in ("car", "walk", "emergency_vehicle"):
        base = analysis._graph_base(product, profile)
        base.pop("groups", None)
        for trial in range(3):
            depth = rng.choice([0.0, 0.05, 0.2, 0.35, 0.8, np.nan], size=shape)
            r = analysis.Router(product, depth, 0.3, profile)
            # parallel arcs with tied weights: duplicate pairs exist in walk (both directions of every segment)
            for policy in ("avoid_blocked", "avoid_blocked_and_unknown", "shortest_dry", "dry_baseline"):
                m1, k1, a1 = r._matrix(policy)
                m2, k2, a2 = _reference_matrix(r, policy)
                assert np.array_equal(m1.indptr, m2.indptr) and np.array_equal(m1.indices, m2.indices)
                assert np.array_equal(m1.data, m2.data) and np.array_equal(k1, k2) and np.array_equal(a1, a2)


def test_b100_route_results_cached_and_identical(env):
    from app.v3 import router as R
    c, run_id = env["client"], env["run_id"]
    body = {"run_id": run_id, "frame_index": 2, "origin": {"lon": 80.205, "lat": 13.045}, "destination": {"lon": 80.25, "lat": 13.01},
            "policy": "avoid_blocked", "profile": "car"}
    R.ROUTE_RESULTS.data.clear()
    first = c.post("/v3/routes", json=body).json()
    n = len(R.ROUTE_RESULTS.data)
    second = c.post("/v3/routes", json=body).json()
    assert first == second and n >= 4 and len(R.ROUTE_RESULTS.data) == n  # served from the cache
    R.ROUTE_RESULTS.data.clear()
    R.ROUTERS.data.clear()
    R.ROUTERS.sizes.clear()
    assert c.post("/v3/routes", json=body).json() == first  # rebuilt from scratch: same answer


def test_b100_warm_routing_builds_shared_graphs(env):
    from app.v3 import analysis, router as R, static as st
    R.ROUTERS.data.clear()
    R.ROUTERS.sizes.clear()
    analysis._GRAPH_BASES.clear()
    done = R.warm_routing()
    assert set(done) == {"emergency_vehicle", "car", "walk"}
    product = st.product()
    for profile in done:
        assert "groups" in analysis._graph_base(product, profile)
        assert ("dry", profile) in R.ROUTERS.data and "dry_baseline" in R.ROUTERS.data[("dry", profile)]._matrices
