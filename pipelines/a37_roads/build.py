"""A37 (R1, v1.2): citywide drivable road network ``cma_drive_v1``, per-grid edge -> cell indices and road vector tiles.

Input (read-only):
  data/features/live/a25_static_v1/shared/roads.npz      566,307 OSM road segments (the engine's road table)
  data/features/live/a25_static_v1/<grid>/static.npz     per-grid ``road_cell`` (cell of each segment midpoint, -1 outside)
  data/raw/boundary/chennai_cma_boundary.geojson         CMA boundary
Output (git-ignored): data/features/v3/roads_citywide_v1/
  network.npz            edge order and attributes (edge_index = position in these arrays)
  edge_cells/<grid>.npz  edge_cell[int32, edge_count] per grid (-1 = edge midpoint outside that grid's active domain)
  tiles/{z}/{x}/{y}.pbf  MVT, layer "roads", feature id = edge_index, properties edge_index, road_class_index
  tiles/index.json       every tile with bytes and feature count
  manifest.json          network info (RoadNetworkInfo fields), choices, counts, coverage, sha256 of every file

Choices (documented in pipelines/a37_roads/README.md):
  * Drivable classes: motorway, trunk, primary, secondary, tertiary (and their _link), residential, living_street,
    unclassified, service and road (OSM untyped road). Excluded: track, path, footway, pedestrian, steps, cycleway.
  * CMA clip: an edge belongs to the network when its midpoint (roads.npz mid_x/mid_y, EPSG:32644) is inside the CMA
    boundary. Segments are not split (median length ~ 50 m).
  * Fixed edge order: ascending roads.npz index (``source_index``), so edge_index is stable for this network_version.
  * Depth sampling: the cell of the edge midpoint, i.e. the engine's own ``road_cell`` (build_static.cell_index), so
    roads.bin computed from a frame equals the engine's A21 road states for the same edge.

    python -m pipelines.a37_roads.build [--out data/features/v3/roads_citywide_v1] [--zmin 10 --zmax 16]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "data/features/live/a25_static_v1"
BOUNDARY = ROOT / "data/raw/boundary/chennai_cma_boundary.geojson"
OUT = ROOT / "data/features/v3/roads_citywide_v1"
NETWORK_VERSION = "cma_drive_v1"
CLASSES = ["motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link",
           "tertiary", "tertiary_link", "residential", "living_street", "unclassified", "road", "service"]
EXCLUDED = ["track", "path", "footway", "pedestrian", "steps", "cycleway"]
# first zoom at which a class is written to the tiles (all classes from z14; Mapbox over-zooms past maxzoom)
CLASS_MINZOOM = {"motorway": 10, "motorway_link": 10, "trunk": 10, "trunk_link": 10, "primary": 10, "primary_link": 10,
                 "secondary": 12, "secondary_link": 12, "tertiary": 12, "tertiary_link": 12,
                 "residential": 13, "living_street": 13, "unclassified": 13, "road": 13, "service": 14}
GRIDS = ["citywide_30m_v2", "citywide_30m", "citywide_60m", "citywide_90m", "citywide_120m",
         "focus_30m_VELACHERY", "focus_30m_ADYAR", "focus_30m_T_NAGAR", "focus_30m_PORUR"]
VELACHERY_BBOX = (80.196, 12.958, 80.245, 13.005)  # OD-2026-11-29 R1: the area the owner saw coloured
EXTENT = 4096
CLIP_BUFFER = 16 / EXTENT  # tile fraction kept around each tile so lines join without seams


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cma_polygon():
    from shapely.geometry import shape
    from shapely.ops import unary_union
    bnd = json.loads(BOUNDARY.read_text(encoding="utf-8"))
    return unary_union([shape(f["geometry"]) for f in bnd["features"]])


def midpoints_lonlat(mid_x: np.ndarray, mid_y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    from pyproj import Transformer
    tr = Transformer.from_crs("EPSG:32644", "EPSG:4326", always_xy=True)
    lon, lat = tr.transform(mid_x, mid_y)
    return np.asarray(lon), np.asarray(lat)


def select_edges(r: dict, cma) -> dict:
    """Pure selection on the roads.npz arrays: drivable class and midpoint inside the CMA. Returns the network arrays."""
    import shapely
    hw = r["highway"].astype(str)
    drivable = np.isin(hw, CLASSES)
    lon, lat = midpoints_lonlat(r["mid_x"], r["mid_y"])
    inside = shapely.contains_xy(cma, lon, lat)
    src = np.flatnonzero(drivable & inside).astype(np.int64)  # ascending source order = fixed edge order
    cls = {c: i for i, c in enumerate(CLASSES)}
    off = r["line_offsets"]
    counts = (off[src + 1] - off[src]).astype(np.int64)
    new_off = np.concatenate([[0], np.cumsum(counts)]).astype(np.int64)
    take = np.concatenate([np.arange(off[i], off[i + 1]) for i in src]) if len(src) else np.zeros(0, np.int64)
    return {
        "source_index": src.astype(np.int32),
        "road_class_index": np.array([cls[c] for c in hw[src]], np.uint8),
        "length_m": r["length_m"][src].astype(np.float32),
        "structure": r["structure"][src].astype(bool),
        "ward_id": r["ward_id"][src].astype(np.int16),
        "osmid": r["osmid"][src].astype(np.int64),
        "mid_lon": lon[src].astype(np.float64), "mid_lat": lat[src].astype(np.float64),
        "mid_x": r["mid_x"][src].astype(np.float64), "mid_y": r["mid_y"][src].astype(np.float64),
        "line_offsets": new_off, "line_lonlat": r["line_lonlat"][take].astype(np.float32),
        "_drivable": drivable, "_inside": inside,
    }


def lonlat_to_tile(lon, lat, z):
    n = 2 ** z
    x = (np.asarray(lon) + 180.0) / 360.0 * n
    y = (1.0 - np.arcsinh(np.tan(np.radians(lat))) / math.pi) / 2.0 * n
    return x, y


def tile_bounds(x, y, z):
    n = 2 ** z

    def lat(yy):
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yy / n))))
    return x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y)


def build_tiles(net: dict, out: Path, zmin: int, zmax: int, log=print) -> dict:
    import mapbox_vector_tile
    from shapely.geometry import LineString, box
    off, ll, cls = net["line_offsets"], net["line_lonlat"], net["road_class_index"]
    n = len(cls)
    lon_min = np.minimum.reduceat(ll[:, 0], off[:-1]) if n else np.zeros(0)
    lon_max = np.maximum.reduceat(ll[:, 0], off[:-1]) if n else np.zeros(0)
    lat_min = np.minimum.reduceat(ll[:, 1], off[:-1]) if n else np.zeros(0)
    lat_max = np.maximum.reduceat(ll[:, 1], off[:-1]) if n else np.zeros(0)
    class_min = np.array([CLASS_MINZOOM[c] for c in CLASSES], np.int16)[cls]
    index = {"layer": "roads", "minzoom": zmin, "maxzoom": zmax, "zooms": {}}
    present: set[int] = set()
    for z in range(zmin, zmax + 1):
        t = time.perf_counter()
        sel = np.flatnonzero(class_min <= z)
        x0, y1 = lonlat_to_tile(lon_min[sel], lat_min[sel], z)  # tile y grows southward
        x1, y0 = lonlat_to_tile(lon_max[sel], lat_max[sel], z)
        x0, x1, y0, y1 = (np.floor(a).astype(np.int64) for a in (x0, x1, y0, y1))
        buckets = defaultdict(list)
        for e, a, b, c, d in zip(sel.tolist(), x0.tolist(), x1.tolist(), y0.tolist(), y1.tolist()):
            for tx in range(a, b + 1):
                for ty in range(c, d + 1):
                    buckets[(tx, ty)].append(e)
        tiles, total_bytes, total_feats, dropped = [], 0, 0, 0
        for (tx, ty), edges in sorted(buckets.items()):
            w, s, e_, nn = tile_bounds(tx, ty, z)
            bx, by = (e_ - w) * CLIP_BUFFER, (nn - s) * CLIP_BUFFER
            clip = box(w - bx, s - by, e_ + bx, nn + by)
            feats = []
            for ei in edges:
                coords = ll[off[ei]:off[ei + 1]]
                g = LineString(coords)
                if not (lon_min[ei] >= w - bx and lon_max[ei] <= e_ + bx and lat_min[ei] >= s - by and lat_max[ei] <= nn + by):
                    g = g.intersection(clip)
                    if g.is_empty or g.geom_type not in ("LineString", "MultiLineString"):
                        continue
                feats.append({"geometry": g.wkt, "id": int(ei),
                              "properties": {"edge_index": int(ei), "road_class_index": int(cls[ei])}})
            if not feats:
                continue
            data = mapbox_vector_tile.encode([{"name": "roads", "features": feats}],
                                             default_options={"quantize_bounds": (w, s, e_, nn), "extents": EXTENT, "y_coord_down": False})
            # the encoder drops lines that collapse below one tile unit (z10: ~10 m); count what the tile holds
            enc = mapbox_vector_tile.decode(data)["roads"]["features"] if data else []
            n_enc = len(enc)
            if z == zmax:
                present.update(f["id"] for f in enc)
            if n_enc == 0:
                continue
            p = out / str(z) / str(tx)
            p.mkdir(parents=True, exist_ok=True)
            (p / f"{ty}.pbf").write_bytes(data)
            tiles.append([tx, ty, len(data), n_enc])
            total_bytes += len(data)
            total_feats += n_enc
            dropped += len(feats) - n_enc
        sizes = sorted(t_[2] for t_ in tiles)
        index["zooms"][str(z)] = {"tiles": tiles, "tile_count": len(tiles), "bytes": total_bytes, "features": total_feats,
                                  "edges": int(len(sel)), "features_dropped_subunit": dropped, "max_tile_bytes": sizes[-1] if sizes else 0,
                                  "median_tile_bytes": sizes[len(sizes) // 2] if sizes else 0}
        log(f"z{z}: {len(tiles)} tiles, {total_bytes / 2**20:.1f} MB, max {index['zooms'][str(z)]['max_tile_bytes'] / 1024:.0f} KB, "
            f"{time.perf_counter() - t:.0f} s")
    index["maxzoom_edges_present"] = len(present)
    index["maxzoom_all_edges_present"] = len(present) == n
    missing = np.array(sorted(set(range(n)) - present), np.int64)
    # edges no tile can draw: their extent is below one maxzoom tile unit (zero-length OSM segments); they keep their
    # edge cells and roads.bin states, only the map cannot show them
    index["maxzoom_undrawable_edges"] = {"count": int(len(missing)), "edge_index": missing.tolist(),
                                         "max_length_m": round(float(net["length_m"][missing].max()), 3) if len(missing) else None}
    (out / "index.json").write_text(json.dumps(index), encoding="utf-8")
    return index


def coverage(net: dict, cma) -> dict:
    """Share of 1 km cells (EPSG:32644) whose centre is inside the CMA that contain at least one network edge midpoint."""
    import shapely
    from pyproj import Transformer
    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32644", always_xy=True)
    xmin, ymin, xmax, ymax = shapely.transform(cma, lambda c: np.column_stack(to_utm.transform(c[:, 0], c[:, 1]))).bounds
    tr = Transformer.from_crs("EPSG:32644", "EPSG:4326", always_xy=True)
    x0, y0 = math.floor(xmin / 1000) * 1000, math.floor(ymin / 1000) * 1000
    xs = np.arange(x0 + 500, xmax, 1000)
    ys = np.arange(y0 + 500, ymax, 1000)
    gx, gy = np.meshgrid(xs, ys)
    lon, lat = tr.transform(gx.ravel(), gy.ravel())
    in_cma = shapely.contains_xy(cma, lon, lat)
    ix = np.floor((net["mid_x"] - x0) / 1000).astype(np.int64)
    iy = np.floor((net["mid_y"] - y0) / 1000).astype(np.int64)
    ok = (ix >= 0) & (ix < len(xs)) & (iy >= 0) & (iy < len(ys))
    has = np.zeros(gx.shape, bool)
    has[iy[ok], ix[ok]] = True
    has = has.ravel()
    return {"cell_km": 1, "cma_cells": int(in_cma.sum()), "cma_cells_with_edges": int((has & in_cma).sum()),
            "share": round(float((has & in_cma).sum() / max(1, in_cma.sum())), 4)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--zmin", type=int, default=10)
    ap.add_argument("--zmax", type=int, default=16)
    ap.add_argument("--no-tiles", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    src_path = STATIC / "shared/roads.npz"
    with np.load(src_path, allow_pickle=False) as z:
        r = {k: z[k] for k in z.files}
    cma = cma_polygon()
    net = select_edges(r, cma)
    hw = r["highway"].astype(str)
    n = len(net["source_index"])
    print(f"network {NETWORK_VERSION}: {n:,} edges of {len(hw):,} segments", flush=True)
    np.savez_compressed(out / "network.npz", **{k: v for k, v in net.items() if not k.startswith("_")},
                        classes=np.array(CLASSES), network_version=np.array(NETWORK_VERSION))
    # ---- per-grid edge -> cell (the engine's own road_cell, reindexed to the network order)
    (out / "edge_cells").mkdir(exist_ok=True)
    grids = {}
    for g in GRIDS:
        meta = json.loads((STATIC / g / "meta.json").read_text(encoding="utf-8"))
        with np.load(STATIC / g / "static.npz", allow_pickle=False) as s:
            rc = s["road_cell"]
        if len(rc) != len(hw):
            raise SystemExit(f"{g}: road_cell length {len(rc)} != roads.npz {len(hw)}")
        ec = rc[net["source_index"]].astype(np.int32)
        np.savez_compressed(out / "edge_cells" / f"{g}.npz", edge_cell=ec, grid=np.array(g), network_version=np.array(NETWORK_VERSION),
                            rows=np.int32(meta["grid"]["rows"]), cols=np.int32(meta["grid"]["cols"]))
        grids[g] = {"rows": meta["grid"]["rows"], "cols": meta["grid"]["cols"], "cell_size_m": meta["grid"]["cell_size_m"],
                    "edges_in_domain": int((ec >= 0).sum()), "share_in_domain": round(float((ec >= 0).mean()), 4),
                    "static_npz_sha256": sha256(STATIC / g / "static.npz")}
        print(f"  {g}: {grids[g]['edges_in_domain']:,} edges in domain ({grids[g]['share_in_domain']:.1%})", flush=True)
    # ---- Velachery subset check (/roads selection on citywide_30m_v2: road_cell >= 0, first vertex in the bbox, all classes)
    with np.load(STATIC / "citywide_30m_v2/static.npz", allow_pickle=False) as s:
        rc30 = s["road_cell"]
    first = r["line_lonlat"][r["line_offsets"][:-1]]
    w, so, e, nn = VELACHERY_BBOX
    vel = np.flatnonzero((rc30 >= 0) & (first[:, 0] >= w) & (first[:, 0] <= e) & (first[:, 1] >= so) & (first[:, 1] <= nn))
    in_net = np.isin(vel, net["source_index"])
    vel_missing = {}
    for c in hw[vel[~in_net]]:
        vel_missing[c] = vel_missing.get(c, 0) + 1
    vel_drivable = np.isin(hw[vel], CLASSES)
    # the whole bbox, any grid: every drivable segment with its first vertex or midpoint in the bbox
    lon_all, lat_all = midpoints_lonlat(r["mid_x"], r["mid_y"])
    any_in = ((first[:, 0] >= w) & (first[:, 0] <= e) & (first[:, 1] >= so) & (first[:, 1] <= nn)) |              ((lon_all >= w) & (lon_all <= e) & (lat_all >= so) & (lat_all <= nn))
    box_drv = np.flatnonzero(any_in & np.isin(hw, CLASSES))
    velachery = {"bbox": list(VELACHERY_BBOX),
                 "note": "The owner's 14,665 could not be reproduced from the source tables with a simple bbox rule (the bbox holds "
                         "16,634 segments by first vertex; /roads on citywide_30m_v2 selects 16,040). The check therefore covers the "
                         "whole bbox: every drivable segment in it is in the network, so any subset of it is contained.",
                 "bbox_segments_any_class": int(any_in.sum()), "bbox_drivable_segments": int(len(box_drv)),
                 "bbox_drivable_contained": int(np.isin(box_drv, net["source_index"]).sum()),
                 "roads_endpoint_selection_30m_v2": int(len(vel)), "drivable_in_selection": int(vel_drivable.sum()),
                 "drivable_contained": int((in_net & vel_drivable).sum()), "not_in_network_by_class": dict(sorted(vel_missing.items())),
                 "all_drivable_contained": bool((in_net | ~vel_drivable).all() and np.isin(box_drv, net["source_index"]).all())}
    print(f"  Velachery bbox: drivable {velachery['bbox_drivable_segments']:,}, contained {velachery['bbox_drivable_contained']:,}; "
          f"/roads selection {len(vel):,}, drivable contained {velachery['drivable_contained']:,}", flush=True)
    # ---- tiles
    tiles = None
    if not a.no_tiles:
        tiles = build_tiles(net, out / "tiles", a.zmin, a.zmax, log=lambda m: print("  " + m, flush=True))
    per_class = {c: {"edges": int((net["road_class_index"] == i).sum()),
                     "length_km": round(float(net["length_m"][net["road_class_index"] == i].sum()) / 1000, 1)} for i, c in enumerate(CLASSES)}
    ll = net["line_lonlat"]
    manifest = {
        "network_version": NETWORK_VERSION, "edge_count": n, "classes": CLASSES,
        "bbox_wgs84": [round(float(ll[:, 0].min()), 6), round(float(ll[:, 1].min()), 6), round(float(ll[:, 0].max()), 6), round(float(ll[:, 1].max()), 6)],
        "tiles": {"url_template": "/v3/static/road-tiles/{z}/{x}/{y}.pbf", "minzoom": a.zmin, "maxzoom": a.zmax, "layer": "roads", "id_property": "edge_index"},
        "source": "OpenStreetMap contributors (ODbL)",
        "choices": {"drivable_classes": CLASSES, "excluded_classes": EXCLUDED,
                    "cma_clip": "edge kept when its midpoint (roads.npz mid_x/mid_y, EPSG:32644) is inside data/raw/boundary/chennai_cma_boundary.geojson; segments not split",
                    "edge_order": "ascending roads.npz index (network.npz source_index); edge_index = position",
                    "depth_sampling": "cell of the edge midpoint = the engine's road_cell (pipelines/a25_hires/build_static.py cell_index), -1 outside the grid's active domain",
                    "tile_class_minzoom": CLASS_MINZOOM, "tile_clip_buffer_extent_units": int(CLIP_BUFFER * EXTENT)},
        "source_roads": {"path": "data/features/live/a25_static_v1/shared/roads.npz", "segments": int(len(hw)), "sha256": sha256(src_path),
                         "segments_drivable": int(net["_drivable"].sum()), "segments_inside_cma": int(net["_inside"].sum())},
        "boundary": {"path": "data/raw/boundary/chennai_cma_boundary.geojson", "sha256": sha256(BOUNDARY)},
        "per_class": per_class, "total_length_km": round(float(net["length_m"].sum()) / 1000, 1),
        "structures": int(net["structure"].sum()), "coverage": coverage(net, cma), "grids": grids, "velachery_check": velachery,
        "tile_summary": None if tiles is None else {z: {k: v for k, v in d.items() if k != "tiles"} for z, d in tiles["zooms"].items()},
        "tiles_maxzoom_edges_present": None if tiles is None else tiles["maxzoom_edges_present"],
        "tiles_maxzoom_undrawable_edges": None if tiles is None else tiles["maxzoom_undrawable_edges"],
        "build_seconds": None,
    }
    files = {}
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.name != "manifest.json" and "tiles" not in p.relative_to(out).parts:
            files[p.relative_to(out).as_posix()] = {"bytes": p.stat().st_size, "sha256": sha256(p)}
    if tiles is not None:
        h = hashlib.sha256()
        for p in sorted((out / "tiles").rglob("*.pbf")):
            h.update(p.relative_to(out).as_posix().encode())
            h.update(p.read_bytes())
        files["tiles/index.json"] = {"bytes": (out / "tiles/index.json").stat().st_size, "sha256": sha256(out / "tiles/index.json")}
        manifest["tiles_tree_sha256"] = h.hexdigest()
        manifest["tiles_total_bytes"] = sum(d["bytes"] for d in tiles["zooms"].values())
        manifest["tiles_total_count"] = sum(d["tile_count"] for d in tiles["zooms"].values())
    manifest["files"] = files
    manifest["build_seconds"] = round(time.perf_counter() - t0, 1)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    ev = {k: manifest[k] for k in ("network_version", "edge_count", "classes", "bbox_wgs84", "tiles", "per_class", "total_length_km",
                                   "structures", "coverage", "grids", "velachery_check", "tile_summary", "tiles_maxzoom_edges_present", "tiles_maxzoom_undrawable_edges", "source_roads", "boundary",
                                   "choices", "build_seconds")}
    ev["manifest_sha256"] = sha256(out / "manifest.json")
    ev["tiles_tree_sha256"] = manifest.get("tiles_tree_sha256")
    ev["tiles_total_bytes"] = manifest.get("tiles_total_bytes")
    ev["tiles_total_count"] = manifest.get("tiles_total_count")
    ev["output_dir"] = "data/features/v3/roads_citywide_v1 (git-ignored)"
    (Path(__file__).parent / "A37_ROADS_EVIDENCE.json").write_text(json.dumps(ev, indent=2), encoding="utf-8")
    print(f"done in {manifest['build_seconds']} s -> {out}", flush=True)


if __name__ == "__main__":
    main()
