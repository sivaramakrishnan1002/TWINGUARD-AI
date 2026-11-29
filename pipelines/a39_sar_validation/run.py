"""A39: score the canonical flood runs against Sentinel-1 SAR change-detection flood extents (extent only, not depth).

SAR flood map (Earth Engine, project twinguard-ee), computed on the common 30 m scoring grid (citywide_30m_v2:
EPSG:32644, origin 390000 E / 1471620 N, 1370 x 1760 cells) with ee.data.computePixels:
  * Collection COPERNICUS/S1_GRD, IW, VV (dB), the descending relative orbit 92 that covers the CMA.
  * Post-event image: the first acquisition after the model window (mosaic of that date's frames).
  * Reference: median of the same orbit's VV images from 1 Feb to 30 Apr of the event year (dry season). The
    November images before the events are already wet (Nov 2015 floods; monsoon onset late Oct 2021).
  * Both smoothed with a 50 m circular focal mean (speckle).
  * Flood: post <= -15 dB AND post - reference <= -3 dB.
  * Masked (not scored): permanent water (JRC GSW 1.4 occurrence >= 50 %), slope > 5 deg (Copernicus GLO-30), no SAR.
  * Built-up (ESA WorldCover v200 class 50): SAR misses flooding among buildings (double bounce, shadow). Excluded
    from the main score; reported per class as indicative only.
Model side: the canonical engine run's depth frame nearest the SAR time (the last frame when SAR is later); wet =
depth >= 0.10 m (the product flood threshold). Cells outside the model's active domain, display-mask water bodies and
channels (A32 classes 1-2) are not scored. Scores: POD = H/(H+M), FAR = F/(H+F), CSI = H/(H+M+F), bias = (H+F)/(H+M).

    python -m pipelines.a39_sar_validation.run [--refresh-sar]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).parent
STATIC = ROOT / "data/features/live/a25_static_v1"
GRID = "citywide_30m_v2"
RUNS = ROOT / "data/features/v3/runs"
CACHE = ROOT / "data/features/simulation/a39_sar_v1"
MASK_V2 = ROOT / "data/features/simulation/a31_deep_cells_v1/display_mask_citywide_30m_v2.npz"
FIG = ROOT / "docs/figures/a39_sar_validation"
FLOOD_M = 0.10
POST_DB, DIFF_DB, FOCAL_M = -15.0, -3.0, 50
JRC_OCCURRENCE, SLOPE_DEG = 50, 5.0
REL_ORBIT, ORBIT_PASS = 92, "DESCENDING"
LANDCOVER = {10: "tree cover", 20: "shrubland", 30: "grassland", 40: "cropland", 50: "built-up", 60: "bare / sparse",
             80: "permanent water", 90: "herbaceous wetland", 95: "mangroves"}
# SAR codes per cell
SAR_DRY, SAR_FLOOD, SAR_PERM_WATER, SAR_STEEP, SAR_NODATA = 0, 1, 2, 4, 5
EVENTS = {
    "2015-12-01": {"run_id": "evt-20261116T122337Z-8844d4fa", "post_date": "2015-12-06"},
    "2021-11-11": {"run_id": "evt-20261124T040247Z-1cdb5d3e", "post_date": "2021-11-16"},
    "2023-12-03": {"run_id": "evt-20261124T125827Z-2ea578e2", "post_date": None},
}
NO_SAR_2023 = ("No Sentinel-1 GRD scene intersects the CMA in COPERNICUS/S1_GRD between 2023-12-01 and 2024-01-15 "
               "(queried 2026-11-29); the nearest is 2023-11-30, before the event. Not scored.")


def grid_spec() -> dict:
    return json.loads((STATIC / GRID / "meta.json").read_text(encoding="utf-8"))["grid"]


def sar_image(post_date: str, year: int):
    import ee
    s1 = (ee.ImageCollection("COPERNICUS/S1_GRD").filter(ee.Filter.eq("instrumentMode", "IW"))
          .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
          .filter(ee.Filter.eq("relativeOrbitNumber_start", REL_ORBIT)).filter(ee.Filter.eq("orbitProperties_pass", ORBIT_PASS))
          .select("VV"))
    d0 = ee.Date(post_date)
    post_col = s1.filterDate(d0, d0.advance(1, "day"))
    ref_col = s1.filterDate(f"{year}-02-01", f"{year}-05-01")
    post = post_col.mosaic().focal_mean(FOCAL_M, "circle", "meters")
    ref = ref_col.median().focal_mean(FOCAL_M, "circle", "meters")
    diff = post.subtract(ref)
    flood = post.lte(POST_DB).And(diff.lte(DIFF_DB))
    perm = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0).gte(JRC_OCCURRENCE)
    # COPERNICUS/DEM/GLO30 is superseded by GLO30_2024_1 in EE; kept because it is the DEM release the engine bundles use
    dem = ee.ImageCollection("COPERNICUS/DEM/GLO30").select("DEM").mosaic().setDefaultProjection("EPSG:4326", None, 30)
    steep = ee.Terrain.slope(dem).gt(SLOPE_DEG)
    urban = ee.ImageCollection("ESA/WorldCover/v200").first().eq(50)
    valid = post.mask().And(ref.mask())
    code = (ee.Image(SAR_NODATA).where(valid, flood).where(valid.And(steep), SAR_STEEP).where(valid.And(perm), SAR_PERM_WATER)
            .rename("code").toUint8())
    return ee.Image.cat([code, urban.unmask(0).rename("urban").toUint8(),
                         post.multiply(10).round().unmask(-9999).rename("post_db10").toInt16(),
                         diff.multiply(10).round().unmask(-9999).rename("diff_db10").toInt16()]), \
        {"post_images": post_col.aggregate_array("system:index"), "ref_images": ref_col.aggregate_array("system:index"),
         "post_time": post_col.aggregate_min("system:time_start")}


def fetch_sar(key: str, post_date: str, project: str) -> dict:
    import ee
    ee.Initialize(project=project)
    g = grid_spec()
    img, info = sar_image(post_date, int(post_date[:4]))
    req = {"expression": img, "fileFormat": "NUMPY_NDARRAY",
           "grid": {"dimensions": {"width": g["cols"], "height": g["rows"]}, "crsCode": g["crs"],
                    "affineTransform": {"scaleX": g["cell_size_m"], "shearX": 0, "translateX": g["origin_x_m"],
                                        "shearY": 0, "scaleY": -g["cell_size_m"], "translateY": g["origin_y_m"]}}}
    arr = ee.data.computePixels(req)
    meta = ee.Dictionary(info).getInfo()
    meta["post_time_utc"] = datetime.fromtimestamp(meta.pop("post_time") / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"sar_{key}.npz"
    np.savez_compressed(path, code=arr["code"], urban=arr["urban"], post_db10=arr["post_db10"], diff_db10=arr["diff_db10"],
                        meta=np.array(json.dumps(meta)))
    return meta


def read_frame(npz: Path, name: str, k: int) -> np.ndarray:
    from services.flood_engine.products import _read_npz_frame
    with zipfile.ZipFile(npz) as zf:
        return _read_npz_frame(zf, name, k)


def scores(model_wet: np.ndarray, sar_flood: np.ndarray, sel: np.ndarray) -> dict:
    h = int((model_wet & sar_flood & sel).sum())
    m = int((~model_wet & sar_flood & sel).sum())
    f = int((model_wet & ~sar_flood & sel).sum())
    c = int((~model_wet & ~sar_flood & sel).sum())
    div = lambda a, b: round(a / b, 4) if b else None  # noqa: E731
    return {"cells": int(sel.sum()), "hits": h, "misses": m, "false_alarms": f, "correct_negatives": c,
            "pod": div(h, h + m), "far": div(f, h + f), "csi": div(h, h + m + f), "bias": div(h + f, h + m),
            "sar_flood_km2": round((h + m) * 0.0009, 2), "model_wet_km2": round((h + f) * 0.0009, 2)}


SENS_SAR = [(-15.0, -3.0), (-14.0, -2.0), (-16.0, -3.0), (-15.0, -4.0), (-18.0, -3.0)]
SENS_MODEL_M = [0.05, 0.10, 0.30, 0.50]


def sensitivity(depth: np.ndarray, sar: dict, sel: np.ndarray) -> dict:
    """Main-score sensitivity: SAR thresholds re-applied locally to the cached smoothed post / difference (dB x 10),
    and the model wet threshold. Only cells the SAR side classified (codes 0/1) are in ``sel``."""
    post, diff = sar["post_db10"].astype(np.float32) / 10, sar["diff_db10"].astype(np.float32) / 10
    out = {"sar_thresholds": [], "model_thresholds": []}
    wet10 = (depth != 65535) & (depth >= int(round(FLOOD_M * 100)))
    for pdb, ddb in SENS_SAR:
        sf = (post <= pdb) & (diff <= ddb)
        out["sar_thresholds"].append({"post_db": pdb, "diff_db": ddb, **scores(wet10, sf, sel)})
    sf0 = sar["code"] == SAR_FLOOD
    for m in SENS_MODEL_M:
        wet = (depth != 65535) & (depth >= int(round(m * 100)))
        out["model_thresholds"].append({"model_wet_m": m, **scores(wet, sf0, sel)})
    return out


def score_event(key: str, ev: dict, sar: dict, static: dict, mask_v2: np.ndarray) -> dict:
    run = json.loads((RUNS / ev["run_id"] / "run.json").read_text(encoding="utf-8"))
    eng = run["_engine_run_id"]
    frames = [datetime.fromisoformat(f["valid_time_utc"].replace("Z", "+00:00")) for f in run["frames"]]
    t_sar = datetime.fromisoformat(sar["meta"]["post_time_utc"].replace("Z", "+00:00"))
    k = int(np.argmin([abs((t - t_sar).total_seconds()) for t in frames]))
    peak_k = next(f["index"] for f in run["frames"] if f["valid_time_utc"] == run["summary"]["peak_time_utc"])
    npz = RUNS / "_a25" / eng / "frames.npz"
    active = static["active"]
    lc = static["landcover"]
    code, urban = sar["code"], sar["urban"].astype(bool)
    sar_flood = code == SAR_FLOOD
    base = active & np.isin(code, [SAR_DRY, SAR_FLOOD]) & ~np.isin(mask_v2, [1, 2])
    out = {"run_id": ev["run_id"], "engine_run_id": eng, "sar_time_utc": sar["meta"]["post_time_utc"],
           "sar_post_images": sar["meta"]["post_images"], "sar_reference_images": len(sar["meta"]["ref_images"]),
           "model_frame_index": k, "model_frame_time_utc": run["frames"][k]["valid_time_utc"],
           "hours_sar_after_model_frame": round((t_sar - frames[k]).total_seconds() / 3600, 1),
           "excluded_cells": {"model_inactive": int((~active).sum()), "sar_perm_water": int((active & (code == SAR_PERM_WATER)).sum()),
                              "sar_steep": int((active & (code == SAR_STEEP)).sum()), "sar_nodata": int((active & (code == SAR_NODATA)).sum()),
                              "display_mask_water_or_channel": int((active & np.isin(mask_v2, [1, 2])).sum()),
                              "built_up_main_score": int((base & urban).sum())}}
    for label, idx in (("nearest_frame", k), ("peak_frame_sensitivity", peak_k)):
        depth = read_frame(npz, "depth_cm", idx)
        wet = (depth != 65535) & (depth >= int(round(FLOOD_M * 100)))
        main = scores(wet, sar_flood, base & ~urban)
        per_class = {}
        for c, name in LANDCOVER.items():
            sel = base & (lc == c)
            if sel.sum() == 0:
                continue
            per_class[name] = {**scores(wet, sar_flood, sel), "indicative_only": c == 50}
        out[label] = {"frame_index": idx, "frame_time_utc": run["frames"][idx]["valid_time_utc"],
                      "main_excluding_built_up": main, "including_built_up_indicative": scores(wet, sar_flood, base),
                      "per_land_cover": per_class}
        if label == "nearest_frame":
            out["_maps"] = (wet, sar_flood, base, urban)
            out["sensitivity"] = sensitivity(depth, sar, base & ~urban)
    return out


def make_map(key: str, wet, sar_flood, base, urban, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap
    img = np.zeros(wet.shape, np.uint8)  # 0 not scored
    img[base & ~urban] = 1  # agree dry
    img[base & ~urban & wet & sar_flood] = 2
    img[base & ~urban & ~wet & sar_flood] = 3
    img[base & ~urban & wet & ~sar_flood] = 4
    img[base & urban] = 5
    cmap = ListedColormap(["#ffffff", "#e8e8e8", "#1f77b4", "#d62728", "#ff9f1c", "#b8b8c8"])
    fig, ax = plt.subplots(figsize=(7.2, 9.0), dpi=110)
    ax.imshow(img, cmap=cmap, vmin=0, vmax=5, interpolation="nearest")
    ax.set_axis_off()
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=c, label=l) for c, l in zip(cmap.colors[1:], [
        "dry in both", "hit (model and SAR wet)", "miss (SAR wet only)", "false alarm (model wet only)", "built-up (not scored)"])],
        loc="lower left", fontsize=8, framealpha=0.9)
    ax.set_title(f"A39 · {key}: model (nearest frame) vs Sentinel-1 flood extent", fontsize=10)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, format="webp" if path.suffix == ".webp" else None)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="twinguard-ee")
    ap.add_argument("--refresh-sar", action="store_true")
    ap.add_argument("--out", default=str(HERE / "A39_SAR_SCORES.json"))
    a = ap.parse_args()
    with np.load(STATIC / GRID / "static.npz", allow_pickle=False) as z:
        static = {"active": z["active"].astype(bool), "landcover": z["landcover"]}
    with np.load(MASK_V2, allow_pickle=False) as z:
        mask_v2 = z[z.files[0]] if "cell_class" not in z.files else z["cell_class"]
    result = {"task": "A39", "grid": GRID, "flood_threshold_m": FLOOD_M,
              "method": {"collection": "COPERNICUS/S1_GRD IW VV dB", "orbit": f"{ORBIT_PASS} relative orbit {REL_ORBIT}",
                         "reference": "median of the same orbit, 1 Feb - 30 Apr of the event year (dry season)",
                         "speckle": f"{FOCAL_M} m circular focal mean on post and reference",
                         "flood_rule": f"post <= {POST_DB} dB and post - reference <= {DIFF_DB} dB",
                         "masks": {"permanent_water": f"JRC/GSW1_4 occurrence >= {JRC_OCCURRENCE} %", "steep": f"slope > {SLOPE_DEG} deg (COPERNICUS/DEM/GLO30)",
                                   "built_up": "ESA/WorldCover/v200 class 50: excluded from the main score, reported per class as indicative only",
                                   "model_side": "cells outside the active domain and A32 display-mask classes 1-2 (water body, channel)"},
                         "scoring_grid": "citywide_30m_v2 (EPSG:32644, 30 m), SAR computed directly on this grid via ee.data.computePixels",
                         "model_frame": "frame nearest the SAR acquisition (the last frame when SAR is later); the peak frame is reported as a sensitivity",
                         "scores": "POD = H/(H+M), FAR = F/(H+F), CSI = H/(H+M+F), bias = (H+F)/(H+M); extent only, no depth claim"},
              "events": {}}
    for key, ev in EVENTS.items():
        if ev["post_date"] is None:
            result["events"][key] = {"run_id": ev["run_id"], "scored": False, "reason": NO_SAR_2023}
            continue
        cache = CACHE / f"sar_{key}.npz"
        if a.refresh_sar or not cache.exists():
            print(f"{key}: fetching SAR ...", flush=True)
            fetch_sar(key, ev["post_date"], a.project)
        with np.load(cache, allow_pickle=False) as z:
            sar = {"code": z["code"], "urban": z["urban"], "post_db10": z["post_db10"], "diff_db10": z["diff_db10"],
                   "meta": json.loads(str(z["meta"]))}
        r = score_event(key, ev, sar, static, mask_v2)
        wet, sf, base, urban = r.pop("_maps")
        fig = FIG / f"a39_{key}_model_vs_sar.webp"
        make_map(key, wet, sf, base, urban, fig)
        r["map"] = fig.relative_to(ROOT).as_posix()
        r["sar_cache"] = {"path": cache.relative_to(ROOT).as_posix(), "sha256": hashlib.sha256(cache.read_bytes()).hexdigest()}
        r["scored"] = True
        result["events"][key] = r
        mm = r["nearest_frame"]["main_excluding_built_up"]
        print(f"{key}: frame {r['model_frame_index']} ({r['hours_sar_after_model_frame']} h before SAR) POD {mm['pod']} FAR {mm['far']} "
              f"CSI {mm['csi']} bias {mm['bias']} | SAR {mm['sar_flood_km2']} km2, model {mm['model_wet_km2']} km2", flush=True)
    result["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    Path(a.out).write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
