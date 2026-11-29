"""A37: cma_drive_v1 network selection, per-grid edge cells (= engine road_cell) and road vector tiles."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipelines.a37_roads import build as rb  # noqa: E402
from services.flood_engine import hires, scenario  # noqa: E402

OUT = ROOT / "data/features/v3/roads_citywide_v1"
STATIC = ROOT / "data/features/live/a25_static_v1"


def _toy():
    from pyproj import Transformer
    from shapely.geometry import box
    tr = Transformer.from_crs("EPSG:4326", "EPSG:32644", always_xy=True)
    lons = np.array([80.20, 80.21, 80.22, 80.23, 80.50, 80.24])
    lats = np.array([13.00, 13.01, 13.02, 13.03, 13.00, 13.04])
    hw = np.array(["primary", "footway", "residential", "service", "primary", "track"])
    mx, my = tr.transform(lons, lats)
    off = np.arange(0, 2 * len(lons) + 1, 2, dtype=np.int64)
    ll = np.repeat(np.column_stack([lons, lats]), 2, axis=0).astype(np.float32)
    ll[1::2] += 0.001
    r = {"highway": hw, "mid_x": np.asarray(mx), "mid_y": np.asarray(my), "line_offsets": off, "line_lonlat": ll,
         "length_m": np.arange(len(lons), dtype=np.float32) + 10, "structure": np.array([0, 0, 1, 0, 0, 0], bool),
         "ward_id": np.arange(len(lons), dtype=np.int16), "osmid": np.arange(len(lons), dtype=np.int64) + 100}
    return r, box(80.1, 12.9, 80.3, 13.1)


def test_selection_classes_clip_and_order():
    r, cma = _toy()
    net = rb.select_edges(r, cma)
    # footway and track excluded; the primary at 80.50 E is outside the CMA box
    assert net["source_index"].tolist() == [0, 2, 3]
    assert [rb.CLASSES[i] for i in net["road_class_index"]] == ["primary", "residential", "service"]
    assert net["structure"].tolist() == [False, True, False]
    assert net["line_offsets"].tolist() == [0, 2, 4, 6]
    np.testing.assert_array_equal(net["line_lonlat"][2:4], r["line_lonlat"][4:6])
    np.testing.assert_array_equal(net["length_m"], r["length_m"][[0, 2, 3]])


def test_tiles_roundtrip(tmp_path):
    import mapbox_vector_tile
    r, cma = _toy()
    net = rb.select_edges(r, cma)
    idx = rb.build_tiles(net, tmp_path, 14, 15, log=lambda m: None)
    feats = {}
    for z in ("14", "15"):
        for x, y, nbytes, nf in idx["zooms"][z]["tiles"]:
            data = (tmp_path / z / str(x) / f"{y}.pbf").read_bytes()
            assert len(data) == nbytes
            layer = mapbox_vector_tile.decode(data)["roads"]
            assert len(layer["features"]) == nf
            for f in layer["features"]:
                assert f["id"] == f["properties"]["edge_index"]
                feats.setdefault(z, set()).add((f["id"], f["properties"]["road_class_index"]))
    expect = {(i, int(c)) for i, c in enumerate(net["road_class_index"])}
    assert feats["14"] == expect and feats["15"] == expect  # all classes from z14
    assert idx["maxzoom_all_edges_present"]
    idx12 = rb.build_tiles(net, tmp_path / "low", 12, 12, log=lambda m: None)
    got = set()
    for x, y, _, _ in idx12["zooms"]["12"]["tiles"]:
        got |= {f["id"] for f in mapbox_vector_tile.decode((tmp_path / "low/12" / str(x) / f"{y}.pbf").read_bytes())["roads"]["features"]}
    assert got == {0}  # z12: primary only (residential from z13, service from z14)


built = pytest.mark.skipif(not (OUT / "manifest.json").exists(), reason="A37 output not built")


@built
def test_built_manifest_and_files():
    import hashlib
    m = json.loads((OUT / "manifest.json").read_text(encoding="utf-8"))
    assert m["network_version"] == "cma_drive_v1" and m["classes"] == rb.CLASSES
    assert m["tiles"] == {"url_template": "/v3/static/road-tiles/{z}/{x}/{y}.pbf", "minzoom": 10, "maxzoom": 16, "layer": "roads", "id_property": "edge_index"}
    for rel, info in m["files"].items():
        assert hashlib.sha256((OUT / rel).read_bytes()).hexdigest() == info["sha256"], rel
    with np.load(OUT / "network.npz", allow_pickle=False) as z:
        assert len(z["source_index"]) == m["edge_count"] and np.all(np.diff(z["source_index"]) > 0)
    v = m["velachery_check"]
    assert v["all_drivable_contained"] and v["bbox_drivable_contained"] == v["bbox_drivable_segments"]
    assert m["coverage"]["share"] > 0.95
    und = m["tiles_maxzoom_undrawable_edges"]
    assert m["tiles_maxzoom_edges_present"] + und["count"] == m["edge_count"]  # every other edge is drawn at z16
    assert und["count"] < 100 and und["max_length_m"] < 1.0  # only zero-length OSM segments are not drawable


@built
@pytest.mark.parametrize("grid", ["citywide_30m_v2", "citywide_60m", "citywide_120m"])
def test_edge_cells_equal_engine_road_cell_and_states(grid):
    with np.load(OUT / "network.npz", allow_pickle=False) as z:
        src, structure = z["source_index"], z["structure"]
    with np.load(OUT / "edge_cells" / f"{grid}.npz", allow_pickle=False) as z:
        ec = z["edge_cell"]
    with np.load(STATIC / grid / "static.npz", allow_pickle=False) as s:
        rc, active = s["road_cell"], s["active"]
    np.testing.assert_array_equal(ec, rc[src])
    # roads.bin from any frame = the engine's A21 states for the same edges (engine rule). The service segment rule
    # (analysis.segment_states: tunnels blocked at half threshold, product bridges seg_structure 2) is authoritative for
    # served states; only edge_cell is shared, see pipelines/a37_roads/README.md
    rng = np.random.default_rng(37)
    frame = np.where(active, rng.integers(0, 80, active.shape), hires.NODATA_CM).astype(np.uint16)
    with np.load(STATIC / "shared/roads.npz", allow_pickle=False) as r:
        struct_all = r["structure"]
    st_engine, d_engine = scenario.road_states(frame, rc, struct_all)
    st_net, d_net = scenario.road_states(frame, ec, structure)
    np.testing.assert_array_equal(st_net, st_engine[src])
    np.testing.assert_array_equal(d_net, d_engine[src])


@built
def test_built_tiles_ids_valid():
    import mapbox_vector_tile
    m = json.loads((OUT / "manifest.json").read_text(encoding="utf-8"))
    idx = json.loads((OUT / "tiles/index.json").read_text(encoding="utf-8"))
    for z in ("10", "16"):
        x, y, nbytes, nf = max(idx["zooms"][z]["tiles"], key=lambda t: t[3])
        feats = mapbox_vector_tile.decode((OUT / "tiles" / z / str(x) / f"{y}.pbf").read_bytes())["roads"]["features"]
        assert len(feats) == nf
        assert all(0 <= f["id"] < m["edge_count"] and f["id"] == f["properties"]["edge_index"] for f in feats)
        assert all(0 <= f["properties"]["road_class_index"] < len(rb.CLASSES) for f in feats)
