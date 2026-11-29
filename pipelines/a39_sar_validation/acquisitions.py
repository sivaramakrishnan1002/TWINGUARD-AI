"""A39 step 1: list Sentinel-1 GRD IW acquisitions over the CMA around each canonical event (Earth Engine, twinguard-ee).

    python -m pipelines.a39_sar_validation.acquisitions [--out pipelines/a39_sar_validation/A39_ACQUISITIONS.json]
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVENTS = {  # canonical runs (B75) and their model windows (UTC)
    "2015-12-01": {"run_id": "evt-20261116T122337Z-8844d4fa", "window": ["2015-11-30T00:00:00Z", "2015-12-02T00:00:00Z"]},
    "2021-11-11": {"run_id": "evt-20261124T040247Z-1cdb5d3e", "window": ["2021-11-10T00:00:00Z", "2021-11-12T00:00:00Z"]},
    "2023-12-03": {"run_id": "evt-20261124T125827Z-2ea578e2", "window": ["2023-12-02T00:00:00Z", "2023-12-04T00:00:00Z"]},
}
SEARCH_BEFORE_DAYS, SEARCH_AFTER_DAYS = 75, 14


def cma_geometry():
    import ee
    bnd = json.loads((ROOT / "data/raw/boundary/chennai_cma_boundary.geojson").read_text(encoding="utf-8"))
    return ee.FeatureCollection([ee.Feature(ee.Geometry(f["geometry"])) for f in bnd["features"]]).geometry()


def list_acquisitions(aoi, start: datetime, end: datetime) -> list[dict]:
    import ee
    col = (ee.ImageCollection("COPERNICUS/S1_GRD").filterBounds(aoi).filterDate(start.isoformat(), end.isoformat())
           .filter(ee.Filter.eq("instrumentMode", "IW")).filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV")))
    props = col.map(lambda im: ee.Feature(None, {
        "id": im.id(), "time": im.date().format("YYYY-MM-dd'T'HH:mm:ss'Z'"), "orbit": im.get("orbitProperties_pass"),
        "relorbit": im.get("relativeOrbitNumber_start"), "platform": im.get("platform_number"),
        "pols": im.get("transmitterReceiverPolarisation"),
        "aoi_cover": im.geometry().intersection(aoi, 100).area(100).divide(aoi.area(100))}))
    return [f["properties"] for f in props.getInfo()["features"]]


def main() -> None:
    import ee
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="twinguard-ee")
    ap.add_argument("--out", default=str(Path(__file__).parent / "A39_ACQUISITIONS.json"))
    a = ap.parse_args()
    ee.Initialize(project=a.project)
    aoi = cma_geometry()
    out = {}
    for key, ev in EVENTS.items():
        w0 = datetime.fromisoformat(ev["window"][0].replace("Z", "+00:00"))
        w1 = datetime.fromisoformat(ev["window"][1].replace("Z", "+00:00"))
        acq = list_acquisitions(aoi, w0 - timedelta(days=SEARCH_BEFORE_DAYS), w1 + timedelta(days=SEARCH_AFTER_DAYS))
        acq.sort(key=lambda r: r["time"])
        for r in acq:
            t = datetime.fromisoformat(r["time"].replace("Z", "+00:00"))
            r["hours_from_window_end"] = round((t - w1).total_seconds() / 3600, 1)
            r["aoi_cover"] = round(r["aoi_cover"], 3)
        out[key] = {**ev, "acquisitions": acq}
        print(key, len(acq))
        for r in acq:
            if r["hours_from_window_end"] > -24 * 20:
                print("  ", r["time"], r["orbit"], r["relorbit"], r["platform"], r["aoi_cover"], r["hours_from_window_end"])
    out["_meta"] = {"collection": "COPERNICUS/S1_GRD (IW, VV)", "search_days": [SEARCH_BEFORE_DAYS, SEARCH_AFTER_DAYS],
                    "listed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    Path(a.out).write_text(json.dumps(out, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
