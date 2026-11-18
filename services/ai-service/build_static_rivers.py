"""B74: build the rivers static layer (GET /v3/static/rivers) from the local OSM extract.

    .venv/Scripts/python.exe services/ai-service/build_static_rivers.py

Reads the named OSM ways listed in docs/OSM_WATERWAYS.md (Adyar River, Cooum, Kosasthalaiyar River, Buckingham Canal)
from data/raw/roads/southern-zone-latest.osm.pbf (read-only), clips them to the CMA study boundary
(data/raw/boundary/chennai_cma_boundary.geojson), simplifies them to ~10 m in EPSG:32644 and writes one feature per
river to data/features/v3/product_static_v1/rivers.geojson (git-ignored). © OpenStreetMap contributors (ODbL).
"""
from __future__ import annotations

import json
from pathlib import Path

import osmium
from pyproj import Transformer
from shapely.geometry import LineString, mapping, shape
from shapely.ops import linemerge, transform, unary_union

ROOT = Path(__file__).resolve().parents[2]
PBF = ROOT / "data/raw/roads/southern-zone-latest.osm.pbf"
BOUNDARY = ROOT / "data/raw/boundary/chennai_cma_boundary.geojson"
OUT = ROOT / "data/features/v3/product_static_v1/rivers.geojson"
TOLERANCE_M = 10.0
RIVERS = {  # way IDs from docs/OSM_WATERWAYS.md (requested names found in the extract)
    "Adyar River": ("river", [23110069, 178105896, 178105900, 202471872, 383852846]),
    "Cooum River": ("river", [202505379]),
    "Kosasthalaiyar River": ("river", [25395844, 30777996, 910151265, 910151277]),
    "Buckingham Canal": ("canal", [731551448, 822593959, 1080352339, 1080352340, 1127503334, 1492152598, 1492152599]),
}


class Ways(osmium.SimpleHandler):
    def __init__(self, wanted: set[int]):
        super().__init__()
        self.wanted, self.lines = wanted, {}

    def way(self, w) -> None:
        if w.id in self.wanted:
            coords = [(n.lon, n.lat) for n in w.nodes if n.location.valid()]
            if len(coords) >= 2:
                self.lines[w.id] = LineString(coords)


def main() -> int:
    wanted = {i for _, (_, ids) in RIVERS.items() for i in ids}
    handler = Ways(wanted)
    handler.apply_file(str(PBF), locations=True)
    missing = sorted(wanted - set(handler.lines))
    boundary = unary_union([shape(f["geometry"]) for f in json.loads(BOUNDARY.read_text(encoding="utf-8"))["features"]])
    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32644", always_xy=True).transform
    to_wgs = Transformer.from_crs("EPSG:32644", "EPSG:4326", always_xy=True).transform
    features = []
    for name, (kind, ids) in RIVERS.items():
        lines = [handler.lines[i] for i in ids if i in handler.lines]
        if not lines:
            continue
        union = unary_union(lines)
        merged = (linemerge(union) if union.geom_type == "MultiLineString" else union).intersection(boundary)
        if merged.is_empty:
            continue
        utm = transform(to_utm, merged).simplify(TOLERANCE_M, preserve_topology=False)
        geom = transform(to_wgs, utm)
        rounded = json.loads(json.dumps(mapping(geom)), parse_float=lambda v: round(float(v), 6))
        features.append({"type": "Feature", "geometry": rounded,
                         "properties": {"name": name, "name_en": name, "waterway": kind,
                                        "osm_way_ids": [i for i in ids if i in handler.lines],
                                        "length_km": round(utm.length / 1000.0, 2)}})
    doc = {"type": "FeatureCollection", "layer": "rivers", "source": "OpenStreetMap (local extract), clipped to the CMA study boundary",
           "source_mode": "STATIC_REFERENCE", "attribution": "© OpenStreetMap contributors (ODbL)",
           "simplify_tolerance_m": TOLERANCE_M, "missing_way_ids": missing, "features": features}
    OUT.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(features)} rivers, {OUT.stat().st_size // 1024} KB, missing ways {missing}")
    for f in features:
        print(f"  {f['properties']['name']}: {f['properties']['length_km']} km, {f['geometry']['type']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
