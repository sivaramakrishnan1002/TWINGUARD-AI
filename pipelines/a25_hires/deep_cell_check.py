#!/usr/bin/env python
"""A31: classify the deepest 0.1 % of cells of a citywide 30 m run (read-only; no run output is changed).

Classes (first match wins):
  water_body       WorldCover permanent water (80) or OSM lake/tank/reservoir/basin/wetland polygon
  channel          A25 burned river channel, OSM waterway line within 1 cell, or OSM river/canal polygon
  quarry           OSM landuse=quarry polygon (real excavation; ponding is physical but not "flood")
  dem_artefact     DEM sink >= 1 m deep (depression-fill depth), local pit >= 2 m below the 7x7 median,
                   a bridge/structure road cell, or a building-canyon pit (>= 50 % building cover, pit >= 1 m)
  plausible_flood  none of the above (low-lying ground)
Writes data/features/simulation/a31_deep_cells_v1/{summary.json, deep_cells.csv}.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import rasterio
import shapely
from rasterio.features import rasterize
from rasterio.transform import Affine
from scipy import ndimage

from pipelines.a25_hires.build_static import RIVER_WAYS
from services.flood_engine.scenario import StaticBundle

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "data/features/live/a25_static_v1"
RUNS = ROOT / "data/features/simulation/a25_runs_v1"
FILL = ROOT / "data/processed/terrain_cleaned/depression_fill_depth_m.tif"
OSM = ROOT / "data/features/osm/chennai_osm_features.gpkg"
OUT = ROOT / "data/features/simulation/a31_deep_cells_v1"
BUCKINGHAM = [731551448, 822593959, 1080352339, 1080352340, 1127503334, 1492152598, 1492152599]
CLASSES = ("water_body", "channel", "quarry", "dem_artefact", "plausible_flood")


PBF = ROOT / "data/raw/roads/southern-zone-latest.osm.pbf"


def extract_water_polygons(out_path: Path) -> dict:
    """Read-only bbox read of OSM water/wetland/reservoir/basin/quarry polygons from the raw PBF (data/raw untouched)."""
    df = pyogrio.read_dataframe(PBF, layer="multipolygons", columns=["osm_id", "osm_way_id", "name", "natural", "landuse", "other_tags"],
                                where="natural='water' OR natural='wetland' OR landuse IN ('reservoir','basin','quarry') "
                                      "OR other_tags LIKE '%\"water\"=>%'", bbox=(79.98, 12.83, 80.37, 13.32))

    def cls(r):
        o = r.other_tags if isinstance(r.other_tags, str) else ""
        if r.landuse == "quarry":
            return "quarry"
        if r.natural == "wetland":
            return "wetland"
        if r.landuse in ("reservoir", "basin") or "reservoir" in o:
            return "reservoir_or_basin"
        if '"water"=>"river"' in o or '"water"=>"canal"' in o:
            return "river_or_canal"
        return "lake_or_tank"
    df["water_class"] = df.apply(cls, axis=1)
    df = df.to_crs("EPSG:32644")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df[["osm_id", "osm_way_id", "name", "water_class", "geometry"]].to_file(out_path, driver="GPKG")
    return {"polygons": int(len(df)), "by_class": df.water_class.value_counts().to_dict()}


def _raster(geoms, shape, transform, all_touched=True):
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return np.zeros(shape, bool)
    return rasterize([(g, 1) for g in geoms], out_shape=shape, transform=transform, fill=0, all_touched=all_touched, dtype="uint8").astype(bool)


CLASS_CODE = {"plausible_flood": 0, "water_body": 1, "channel": 2, "quarry": 3, "dem_artefact": 4}


def classify_cells(landcover, lake, river, burned, waterway, quarry, fill, pit, bridge, building_cover) -> np.ndarray:
    """Per-cell class code (CLASS_CODE), first match wins: water_body > channel > quarry > dem_artefact > plausible."""
    code = np.zeros(np.shape(landcover), np.uint8)
    rules = [((landcover == 80) | lake, 1), (burned | waterway | river, 2), (quarry, 3),
             ((fill >= 1.0) | (pit >= 2.0) | bridge | ((building_cover >= 0.5) & (pit >= 1.0)), 4)]
    for mask, c in rules:
        code[(code == 0) & mask] = c
    return code


def run(run_id: str, water_polygons: Path, top_fraction: float = 0.001, grid: str = "citywide_30m", out: Path | None = None) -> dict:
    out = Path(out) if out else OUT
    b = StaticBundle(STATIC, grid)
    g = b.grid
    transform = Affine(g["cell_size_m"], 0, g["origin_x_m"], 0, -g["cell_size_m"], g["origin_y_m"])
    shape = (g["rows"], g["cols"])
    a = b.a
    act = a["active"].astype(bool)
    with np.load(RUNS / run_id / "peak.npz") as p:
        peak = p["depth_mean"].astype(np.float64)
    with rasterio.open(FILL) as ds:
        if (ds.height, ds.width) != shape or abs(ds.transform.c - g["origin_x_m"]) > 1e-6:
            raise SystemExit("depression-fill raster is not on the citywide_30m lattice")
        fill = ds.read(1).astype(np.float64)
        fill = np.where((fill == ds.nodata) | ~np.isfinite(fill), 0.0, fill)
    z = a["z"].astype(np.float64)
    med = ndimage.median_filter(np.where(act, z, np.nan_to_num(np.nanmedian(z[act]))), size=7)
    pit = med - z  # > 0: below the 7x7 neighbourhood median
    building_cover = 1.0 - a["porosity"].astype(np.float64)

    ww = pyogrio.read_dataframe(OSM, layer="waterways", columns=["osmid", "waterway"])
    ww["osmid"] = pd.to_numeric(ww.osmid, errors="coerce")
    burn_ids = [i for ids in RIVER_WAYS.values() for i in ids] + BUCKINGHAM
    burned = _raster(ww[ww.osmid.isin(burn_ids)].geometry, shape, transform)
    waterway = ndimage.binary_dilation(_raster(ww.geometry, shape, transform), iterations=1)
    wp = gpd.read_file(water_polygons)
    poly = {c: _raster(wp[wp.water_class.isin(cs)].geometry, shape, transform, all_touched=False)
            for c, cs in {"lake": ["lake_or_tank", "reservoir_or_basin", "wetland"], "river": ["river_or_canal"], "quarry": ["quarry"]}.items()}
    with np.load(STATIC / "shared/roads.npz") as r:
        structure, off, ll = r["structure"], r["line_offsets"], r["line_lonlat"]
    from rasterio.warp import transform as warp
    sidx = np.flatnonzero(structure)
    lines = []
    for i in sidx:
        c = ll[off[i]:off[i + 1]]
        if len(c) >= 2:
            x, y = warp("EPSG:4326", "EPSG:32644", c[:, 0].tolist(), c[:, 1].tolist())
            lines.append(shapely.LineString(np.column_stack([x, y])))
    bridge = _raster(lines, shape, transform)

    vals = peak[act & np.isfinite(peak)]
    thr = float(np.quantile(vals, 1 - top_fraction))
    deep = act & np.isfinite(peak) & (peak >= thr)
    rows, cols = np.nonzero(deep)
    lc = a["landcover"]
    cls = np.full(len(rows), "plausible_flood", dtype=object)
    reason = np.full(len(rows), "", dtype=object)

    def assign(mask, name, why):
        sel = (cls == "plausible_flood") & mask[rows, cols]
        cls[sel] = name
        reason[sel] = why

    assign((lc == 80) | poly["lake"], "water_body", "WorldCover water or OSM lake/tank/reservoir/wetland")
    assign(burned | waterway | poly["river"], "channel", "burned channel / OSM waterway / river polygon")
    assign(poly["quarry"], "quarry", "OSM quarry")
    assign(fill >= 1.0, "dem_artefact", "DEM sink >= 1 m (depression fill)")
    assign(pit >= 2.0, "dem_artefact", "local pit >= 2 m below 7x7 median")
    assign(bridge, "dem_artefact", "bridge/structure road cell")
    assign((building_cover >= 0.5) & (pit >= 1.0), "dem_artefact", "building-canyon pit")
    lon, lat = a["cell_lon"][rows, cols], a["cell_lat"][rows, cols]
    df = pd.DataFrame({"row": rows, "col": cols, "lon": lon, "lat": lat, "peak_depth_m": peak[rows, cols].round(3),
                       "bed_m": z[rows, cols].round(2), "fill_depth_m": fill[rows, cols].round(2), "pit_below_median_m": pit[rows, cols].round(2),
                       "landcover": lc[rows, cols], "building_cover": building_cover[rows, cols].round(2), "ward_id": a["ward_id"][rows, cols],
                       "class": cls, "reason": reason}).sort_values("peak_depth_m", ascending=False)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "deep_cells.csv", index=False)
    by = {c: {"cells": int((df["class"] == c).sum()), "share": round(float((df["class"] == c).mean()), 4),
              "max_depth_m": round(float(df.loc[df["class"] == c, "peak_depth_m"].max()), 2) if (df["class"] == c).any() else None,
              "median_depth_m": round(float(df.loc[df["class"] == c, "peak_depth_m"].median()), 2) if (df["class"] == c).any() else None}
          for c in CLASSES}
    top100 = df.head(100)["class"].value_counts().to_dict()
    land_ok = act & np.isfinite(peak)
    artefact_cells = np.zeros(shape, bool)
    artefact_cells[df.loc[df["class"].isin(["dem_artefact", "quarry"]), "row"], df.loc[df["class"].isin(["dem_artefact", "quarry"]), "col"]] = True
    masked = np.where(artefact_cells | (lc == 80) | poly["lake"], np.nan, peak)
    plaus_max = float(np.nanmax(np.where(land_ok, masked, np.nan)))
    summary = {"run_id": run_id, "grid": grid, "active_cells": int(act.sum()), "top_fraction": top_fraction,
               "threshold_m": round(thr, 3), "deep_cells": int(len(df)), "max_depth_m": round(float(df.peak_depth_m.max()), 2),
               "by_class": by, "top_100_by_class": top100,
               "max_depth_after_masking_water_quarry_artefacts_m": round(plaus_max, 2),
               "cells_gt_3m": int(np.nansum(peak[act] > 3)), "cells_gt_5m": int(np.nansum(peak[act] > 5)),
               "layers": {"fill": str(FILL.relative_to(ROOT)), "water_polygons": "OSM PBF multipolygons (natural=water/wetland, landuse=reservoir/basin/quarry, water=*)",
                          "waterways": "OSM waterways (gpkg)", "bridges": "shared/roads.npz structure flag"}}
    code = classify_cells(lc, poly["lake"], poly["river"], burned, waterway, poly["quarry"], fill, pit, bridge, building_cover)
    code = np.where(act, code, 255).astype(np.uint8)  # 255 = outside domain
    np.savez_compressed(out / f"display_mask_{grid}.npz", cell_class=code, classes=np.array(list(CLASS_CODE)),
                        note=np.array("A31 display mask: 0 plausible flood, 1 permanent water body, 2 river/canal channel, 3 quarry, 4 DEM artefact (pit/sink/bridge/canyon), 255 outside"))
    land = act & np.isfinite(peak) & (code == 0)
    q = np.quantile(peak[land], [0.5, 0.9, 0.99, 0.999]) if land.any() else [np.nan] * 4
    summary["all_cells_by_class"] = {c: int((code == k).sum()) for c, k in CLASS_CODE.items()}
    summary["plausible_land_depth_quantiles_m"] = {"p50": round(float(q[0]), 3), "p90": round(float(q[1]), 3), "p99": round(float(q[2]), 3), "p999": round(float(q[3]), 3),
                                                   "max": round(float(np.nanmax(peak[land])), 2)}
    summary["plausible_land_cells_gt_3m"] = int((peak[land] > 3).sum())
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="evt-20261114T163242Z-9ddd951d")
    ap.add_argument("--grid", default="citywide_30m")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--water-polygons", type=Path, default=OUT / "osm_water_polygons.gpkg")
    a = ap.parse_args()
    if not a.water_polygons.exists():
        print(json.dumps({"extracted": extract_water_polygons(a.water_polygons)}))
    print(json.dumps(run(a.run_id, a.water_polygons, grid=a.grid, out=a.out), indent=1))


if __name__ == "__main__":
    main()
