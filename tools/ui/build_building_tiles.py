"""Build Mapbox vector tiles (.pbf, layer "buildings", property h = height m) from the Open Buildings height tiles.

Input:  data/features/buildings/ob_heights_cma/*.geojson (tools/ui/export_open_buildings_heights.py), clipped to the
        CMA boundary (data/raw/boundary/chennai_cma_boundary.geojson).
Output: <out>/{z}/{x}/{y}.pbf for z = ZMIN..ZMAX (web mercator, extent 4096). Lower zooms drop small buildings.
        Each feature has a stable numeric id (B64: Mapbox feature-state, flooded buildings coloured by depth) and its
        centroid as properties cx, cy (degrees, 1e-5) so the UI can sample the flood depth at the building.
Usage:  python tools/ui/build_building_tiles.py --out frontend/public/tiles/buildings   (B60: served by Vite and nginx at /tiles/buildings; git-ignored)
        The I28 prototype (frontend/city-3d.html) read the same tiles from frontend/src/proto/generated/btiles.
"""
import argparse, json, math
from collections import defaultdict
from pathlib import Path
import mapbox_vector_tile
from shapely.geometry import shape, box, mapping
from shapely.prepared import prep
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[2]
ZMIN, ZMAX = 12, 15
MIN_AREA = {12: 400.0, 13: 120.0, 14: 0.0, 15: 0.0}  # m² footprint threshold per zoom
EXTENT = 4096


def lonlat_to_tile(lon, lat, z):
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    y = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    return x, y


def tile_bounds(x, y, z):
    n = 2 ** z
    def lat(yy): return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yy / n))))
    return x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(ROOT / "data/features/buildings/ob_heights_cma"))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    bnd = json.loads((ROOT / "data/raw/boundary/chennai_cma_boundary.geojson").read_text())
    cma = prep(unary_union([shape(f["geometry"]) for f in bnd["features"]]))
    buckets = {z: defaultdict(list) for z in range(ZMIN, ZMAX + 1)}
    n_in = n_keep = 0
    for f in sorted(Path(a.src).glob("*.geojson")):
        for feat in json.loads(f.read_text())["features"]:
            n_in += 1
            g = shape(feat["geometry"])
            if g.is_empty: continue
            c = g.centroid
            if not cma.contains(c): continue
            n_keep += 1
            h = feat["properties"].get("h"); h = round(max(3.0, h if h is not None else 3.0), 1)
            area = feat["properties"].get("area") or 0
            for z in range(ZMIN, ZMAX + 1):
                if area < MIN_AREA[z]: continue
                tx, ty = lonlat_to_tile(c.x, c.y, z)
                buckets[z][(int(tx), int(ty))].append((g, h, n_keep, round(c.x, 5), round(c.y, 5)))
    print(f"buildings read {n_in:,}, inside CMA {n_keep:,}", flush=True)
    out = Path(a.out); total = 0
    for z, tiles in buckets.items():
        for (x, y), items in tiles.items():
            w, s, e, n = tile_bounds(x, y, z)
            feats = []
            for g, h, bid, cx, cy in items:
                # to tile-local integer coords (y down); MVT encoder takes quantize_bounds for us
                feats.append({"geometry": g.wkt, "properties": {"h": h, "cx": cx, "cy": cy}, "id": bid})
            data = mapbox_vector_tile.encode([{"name": "buildings", "features": feats}],
                                             default_options={"quantize_bounds": (w, s, e, n), "extents": EXTENT, "y_coord_down": False})
            p = out / str(z) / str(x); p.mkdir(parents=True, exist_ok=True)
            (p / f"{y}.pbf").write_bytes(data); total += 1
        print(f"z{z}: {len(tiles)} tiles", flush=True)
    meta = {"minzoom": ZMIN, "maxzoom": ZMAX, "layer": "buildings", "buildings": n_keep,
            "source": "Google Open Buildings v3 polygons + 2.5D Temporal 2023 heights (CC BY 4.0 / ODbL)"}
    (out / "meta.json").write_text(json.dumps(meta))
    print(f"wrote {total} tiles -> {out}")


if __name__ == "__main__":
    main()
