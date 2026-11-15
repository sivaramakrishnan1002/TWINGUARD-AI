"""Export building footprints with estimated heights from Google Open Buildings (via Earth Engine).

Footprints: GOOGLE/Research/open-buildings/v3/polygons (confidence >= MIN_CONF).
Heights:    GOOGLE/Research/open-buildings-temporal/v1, band building_height (m), YEAR mosaic, mean over each footprint.
Each tile is written to <tiles-dir>/<i>_<j>.geojson (resumable: existing tiles are skipped); a building belongs to the
tile that contains its centroid. Properties: h (m), conf, area (m²). Output lives under data/ (git-ignored).

Requires a one-time `earthengine authenticate` and a non-commercial EE project (default twinguard-ee).
Usage:
  python tools/ui/export_open_buildings_heights.py --bbox 79.984,12.832,80.366,13.311 --step 0.015 \
      --tiles-dir data/features/buildings/ob_heights_cma --workers 6
"""
import argparse, json, math, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import ee

MIN_CONF = 0.70
YEAR = 2023


def export_tile(w, s, e, n, out: Path, temporal):
    reg = ee.Geometry.Rectangle([w, s, e, n])
    polys = (ee.FeatureCollection("GOOGLE/Research/open-buildings/v3/polygons")
             .filterBounds(reg).filter(ee.Filter.gte("confidence", MIN_CONF)))
    polys = polys.map(lambda f: f.set("cx", f.geometry().centroid(1).coordinates().get(0), "cy", f.geometry().centroid(1).coordinates().get(1)))
    polys = polys.filter(ee.Filter.And(ee.Filter.gte("cx", w), ee.Filter.lt("cx", e), ee.Filter.gte("cy", s), ee.Filter.lt("cy", n)))
    withh = temporal.reduceRegions(collection=polys, reducer=ee.Reducer.mean().setOutputs(["h"]), scale=4, tileScale=4)
    withh = withh.select(["h", "confidence", "area_in_meters"], ["h", "conf", "area"])
    for attempt in range(4):
        try:
            url = withh.getDownloadURL(filetype="geojson")
            with urllib.request.urlopen(url, timeout=900) as r:
                fc = json.load(r)
            break
        except Exception:
            if attempt == 3: raise
            time.sleep(5 * (attempt + 1))
    feats = [f for f in fc["features"] if f.get("geometry")]
    tmp = out.with_suffix(".part"); tmp.write_text(json.dumps({"type": "FeatureCollection", "features": feats})); tmp.replace(out)
    return len(feats)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", required=True, help="west,south,east,north")
    ap.add_argument("--tiles-dir", required=True)
    ap.add_argument("--step", type=float, default=0.015, help="tile size in degrees")
    ap.add_argument("--project", default="twinguard-ee")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    ee.Initialize(project=a.project)
    temporal = (ee.ImageCollection("GOOGLE/Research/open-buildings-temporal/v1")
                .filter(ee.Filter.calendarRange(YEAR, YEAR, "year")).select("building_height").mosaic())
    w, s, e, n = map(float, a.bbox.split(","))
    nx, ny = math.ceil((e - w) / a.step), math.ceil((n - s) / a.step)
    d = Path(a.tiles_dir); d.mkdir(parents=True, exist_ok=True)
    jobs = []
    for i in range(nx):
        for j in range(ny):
            out = d / f"{i:03d}_{j:03d}.geojson"
            if out.exists(): continue
            jobs.append((w + i * a.step, s + j * a.step, min(e, w + (i + 1) * a.step), min(n, s + (j + 1) * a.step), out))
    print(f"{nx * ny} tiles, {len(jobs)} to fetch", flush=True)
    done = total = 0
    with ThreadPoolExecutor(a.workers) as pool:
        futs = {pool.submit(export_tile, *j, temporal): j for j in jobs}
        for f in as_completed(futs):
            done += 1
            try: total += f.result()
            except Exception as ex: print("FAILED", futs[f][4].name, str(ex)[:200], flush=True)
            if done % 20 == 0 or done == len(jobs): print(f"{done}/{len(jobs)} tiles, {total:,} buildings", flush=True)


if __name__ == "__main__":
    sys.exit(main())
