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
             (artefact_rule(fill, pit, bridge, building_cover), 4)]
    for mask, c in rules:
        code[(code == 0) & mask] = c
    return code


def artefact_rule(fill, pit, bridge, building_cover) -> np.ndarray:
    """Class-4 (DEM artefact) criterion, shared by the v1 classification and the A32 v2 mask."""
    return (fill >= 1.0) | (pit >= 2.0) | bridge | ((building_cover >= 0.5) & (pit >= 1.0))


def local_pit(z: np.ndarray, act: np.ndarray, window: int = 7) -> np.ndarray:
    """Depth below the ``window`` x ``window`` neighbourhood median (> 0 = below)."""
    med = ndimage.median_filter(np.where(act, z, np.nan_to_num(np.nanmedian(z[act]))), size=window)
    return med - z


def bridge_mask(shape, transform) -> np.ndarray:
    """Cells touched by bridge/tunnel/structure road segments (shared/roads.npz ``structure`` flag)."""
    from rasterio.warp import transform as warp
    with np.load(STATIC / "shared/roads.npz") as r:
        structure, off, ll = r["structure"], r["line_offsets"], r["line_lonlat"]
    lines = []
    for i in np.flatnonzero(structure):
        c = ll[off[i]:off[i + 1]]
        if len(c) >= 2:
            x, y = warp("EPSG:4326", "EPSG:32644", c[:, 0].tolist(), c[:, 1].tolist())
            lines.append(shapely.LineString(np.column_stack([x, y])))
    return _raster(lines, shape, transform)


def build_v2_mask(v1_mask: Path | None = None, v1_grid: str = "citywide_30m", v2_grid: str = "citywide_30m_v2",
                  out: Path | None = None) -> dict:
    """A32: v2 display mask. Classes 1-3 (water body, channel, quarry) and 255 are copied from the v1 mask unchanged.
    Class 4 is recomputed on the pit-filled v2 DEM: the local-pit and building-canyon rules on v2 z, the sink rule with
    the original sink depth reduced by the A31 raise (max(0, fill - (z_v2 - z_v1))), and bridges unchanged.
    The v1 mask file is only read."""
    import hashlib
    v1_mask = Path(v1_mask) if v1_mask else OUT / "display_mask_citywide_30m.npz"
    out = Path(out) if out else OUT / "display_mask_citywide_30m_v2.npz"
    with np.load(v1_mask, allow_pickle=False) as m:
        c1 = m["cell_class"].copy()
    b1, b2 = StaticBundle(STATIC, v1_grid), StaticBundle(STATIC, v2_grid)
    if c1.shape != b2.shape or b1.shape != b2.shape:
        raise SystemExit("v1 mask, v1 grid and v2 grid must share a lattice")
    g = b2.grid
    transform = Affine(g["cell_size_m"], 0, g["origin_x_m"], 0, -g["cell_size_m"], g["origin_y_m"])
    act = b2.a["active"].astype(bool)
    z1, z2 = b1.a["z"].astype(np.float64), b2.a["z"].astype(np.float64)
    with rasterio.open(FILL) as ds:
        fill = ds.read(1).astype(np.float64)
        fill = np.where((fill == ds.nodata) | ~np.isfinite(fill), 0.0, fill)
    fill2 = np.maximum(0.0, fill - np.maximum(0.0, z2 - z1))
    cand = artefact_rule(fill2, local_pit(z2, act), bridge_mask(b2.shape, transform), 1.0 - b2.a["porosity"].astype(np.float64))
    return _write_v2_mask(c1, cand, act, v1_mask, out, v2_grid, hashlib)


def _write_v2_mask(c1, cand, act, v1_mask, out, v2_grid, hashlib) -> dict:
    c2 = c1.copy()
    free = np.isin(c1, (0, 4))  # only plausible/artefact cells can change
    c2[free] = np.where(cand[free] & act[free], 4, 0).astype(np.uint8)
    if not np.array_equal(c2[~free], c1[~free]):
        raise AssertionError("classes 1-3 and outside cells must be identical to v1")
    names = {0: "plausible_flood", 1: "water_body", 2: "channel", 3: "quarry", 4: "dem_artefact", 255: "outside"}
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, cell_class=c2, classes=np.array(list(CLASS_CODE)),
                        note=np.array(f"A32 v2 display mask ({v2_grid}): 0 plausible flood, 1 water body, 2 channel, 3 quarry, "
                                      "4 DEM artefact recomputed after the A31 pit fill, 255 outside; classes 1-3 identical to v1"))
    info = {"mask": out.as_posix() if not out.is_relative_to(ROOT) else out.relative_to(ROOT).as_posix(), "grid": v2_grid,
            "sha256": hashlib.sha256(out.read_bytes()).hexdigest(), "v1_mask_sha256": hashlib.sha256(Path(v1_mask).read_bytes()).hexdigest(),
            "counts": {names[k]: int((c2 == k).sum()) for k in names}, "v1_counts": {names[k]: int((c1 == k).sum()) for k in names},
            "changed_cells": int((c1 != c2).sum()),
            "transitions": {"dem_artefact->plausible_flood": int(((c1 == 4) & (c2 == 0)).sum()),
                            "plausible_flood->dem_artefact": int(((c1 == 0) & (c2 == 4)).sum())},
            "classes_1_3_identical": True}
    out.with_suffix(".json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    return info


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
    bridge = bridge_mask(shape, transform)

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
    ap.add_argument("--v2-mask", action="store_true", help="A32: build display_mask_citywide_30m_v2.npz from the v1 mask")
    a = ap.parse_args()
    if a.v2_mask:
        print(json.dumps(build_v2_mask(), indent=1))
        return
    if not a.water_polygons.exists():
        print(json.dumps({"extracted": extract_water_polygons(a.water_polygons)}))
    print(json.dumps(run(a.run_id, a.water_polygons, grid=a.grid, out=a.out), indent=1))


if __name__ == "__main__":
    main()
