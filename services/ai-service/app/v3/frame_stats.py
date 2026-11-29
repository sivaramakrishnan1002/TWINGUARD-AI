"""B78 backfill: write ``frame_stats.json`` (full-resolution per-frame max depth and wet area) for stored runs.

New runs get the file at write time (worker.py). This CLI fills it in for runs written before B78:

    python -m app.v3.frame_stats backfill            # canonical replays + live runs that still have frames
    python -m app.v3.frame_stats backfill --all       # every completed run that still has frames (user runs too)
    python -m app.v3.frame_stats backfill --run-id <id> [--run-id <id> ...] [--force]
    python -m app.v3.frame_stats verify --out <evidence.json> [--run-id ...]

It reads the store folder directly (no run manager, so no GPU worker starts) and only adds the sidecar file; nothing
is moved or deleted. The running service picks the file up on the next request (mtime check), without a restart.
``verify`` recomputes every frame independently (float metres from the stack, display mask re-read) and compares it
with the sidecar; it also records the 1-in-4 stride sample the UI used before B78, for comparison, and the largest
frame wet area against the summary's flooded_area_km2 (an envelope over all frames, >= 0.15 m on land, no display mask:
a different definition, so only a plausibility check).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

from . import catalogue, config
from . import frames as frames_mod


def _docs(root: Path) -> dict[str, dict]:
    out = {}
    for path in sorted(root.iterdir()):
        if path.is_dir() and not path.name.startswith("_") and (path / "run.json").exists():
            try:
                out[path.name] = json.loads((path / "run.json").read_text(encoding="utf-8"))
            except ValueError:
                continue
    return out


def _has_frames(root: Path, doc: dict) -> bool:
    return (doc.get("state") == "completed" and not doc.get("_slimmed")
            and any((root / doc["run_id"] / name).exists() for name in ("depth_cm.tgzs", "depth_cm.npy", "frames.npz")))


def default_targets(root: Path, docs: dict[str, dict]) -> list[str]:
    """Canonical replays (B75 catalogue) and every live run whose frames are retained."""
    canonical = [v["run_id"] if isinstance(v, dict) else v for v in catalogue.load()["canonical"].values()]
    live = [r for r, d in docs.items() if d.get("mode") == "live"]
    return [r for r in dict.fromkeys(canonical + live) if r in docs and _has_frames(root, docs[r])]


def _grid(doc: dict):
    from .router import _grid_doc  # same grid resolution as the API uses for a stored run
    return _grid_doc(doc)


def backfill(run_ids: list[str], force: bool = False) -> list[dict]:
    root = config.runs_dir()
    docs = _docs(root)
    report = []
    for run_id in run_ids:
        doc = docs.get(run_id)
        row = {"run_id": run_id}
        if not doc or not _has_frames(root, doc):
            report.append({**row, "result": "skipped", "reason": "no frames"})
            continue
        if (root / run_id / frames_mod.STATS_FILE).exists() and not force:
            report.append({**row, "result": "skipped", "reason": "already has frame_stats.json"})
            continue
        t0 = time.perf_counter()
        try:
            stats = frames_mod.write_stats(root / run_id, _grid(doc), (doc.get("grid") or {}).get("grid_version"))
        except Exception as error:  # noqa: BLE001 - report and continue with the next run
            report.append({**row, "result": "failed", "reason": f"{type(error).__name__}: {error}"})
            continue
        n = len(stats["frames"])
        if n != len(doc.get("frames") or []):
            report.append({**row, "result": "failed", "reason": f"{n} stats rows for {len(doc.get('frames') or [])} frames"})
            (root / run_id / frames_mod.STATS_FILE).unlink(missing_ok=True)
            continue
        report.append({**row, "result": "written", "frames": n, "seconds": round(time.perf_counter() - t0, 1),
                       "mask": stats["mask"], "cells_counted": stats["cells_counted"]})
    return report


def verify(run_ids: list[str]) -> list[dict]:
    """Independent full-resolution recomputation against the sidecar, per run."""
    root = config.runs_dir()
    docs = _docs(root)
    out = []
    for run_id in run_ids:
        doc = docs[run_id]
        stats = frames_mod.read_stats(root / run_id)
        if not stats:
            out.append({"run_id": run_id, "result": "no frame_stats.json"})
            continue
        grid = _grid(doc)
        include = np.asarray(grid.active, bool)
        mask = stats.get("mask")
        if mask:
            with np.load(config.display_mask_path(mask["grid_version"]), allow_pickle=False) as z:
                include = include & (z["cell_class"] == 0)
        stack = frames_mod.load(root / run_id)["depth_mean"]
        km2 = float(grid.cell_size_m) ** 2 / 1e6
        mismatches, rows, peak = 0, [], (-1.0, None)
        for i in range(len(stack)):
            depth = np.asarray(stack[i], np.float32)  # float m, NaN outside: a different path from the cm writer
            vals = depth[include & np.isfinite(depth)]
            ref_max = round(float(vals.max()), 2) if vals.size else 0.0
            ref_wet = int(np.count_nonzero(vals >= 0.0999))  # cm-exact: depths are multiples of 0.01 m
            got = stats["frames"][i]
            ok = (abs(got["max_depth_m"] - ref_max) < 1e-6 and got["wet_cells"] == ref_wet
                  and abs(got["wet_area_km2"] - round(ref_wet * km2, 6)) < 1e-9)
            mismatches += 0 if ok else 1
            sub = depth[::4, ::4][include[::4, ::4]]
            sub = sub[np.isfinite(sub)]
            sample_max = round(float(sub.max()), 2) if sub.size else 0.0
            if ref_max > peak[0]:
                peak = (ref_max, i)
            rows.append({"index": i, "max_depth_m": got["max_depth_m"], "ref_max_depth_m": ref_max, "wet_cells": got["wet_cells"],
                         "ref_wet_cells": ref_wet, "wet_area_km2": got["wet_area_km2"], "stride4_sample_max_m": sample_max})
        del stack
        sample_gap = max(r["max_depth_m"] - r["stride4_sample_max_m"] for r in rows) if rows else None
        out.append({"run_id": run_id, "mode": doc.get("mode"), "event": (doc.get("request") or {}).get("event_id"),
                    "grid": (doc.get("grid") or {}).get("grid_name"), "frames": len(rows), "mismatched_frames": mismatches,
                    "mask": mask, "cells_counted": stats.get("cells_counted"), "peak_frame": peak[1], "peak_frame_max_depth_m": peak[0],
                    "max_wet_area_km2": max(r["wet_area_km2"] for r in rows) if rows else None,
                    "peak_extent_frame": max(range(len(rows)), key=lambda j: rows[j]["wet_area_km2"]) if rows else None,
                    "summary_flooded_area_km2": (doc.get("summary") or {}).get("flooded_area_km2"),
                    "peak_extent_vs_summary_flooded": (round(max(r["wet_area_km2"] for r in rows) / doc["summary"]["flooded_area_km2"], 3)
                                                       if rows and (doc.get("summary") or {}).get("flooded_area_km2") else None),
                    "largest_full_minus_stride4_gap_m": round(sample_gap, 2) if sample_gap is not None else None,
                    "summary_max_depth_m": (doc.get("summary") or {}).get("max_depth_m"),
                    "frames_sample": [rows[j] for j in sorted({0, len(rows) // 2, peak[1] or 0, len(rows) - 1})]})
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.v3.frame_stats")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("backfill", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--run-id", action="append", default=[])
        p.add_argument("--all", action="store_true", help="every completed run that still has frames")
        if name == "backfill":
            p.add_argument("--force", action="store_true")
        else:
            p.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    root = config.runs_dir()
    docs = _docs(root)
    targets = args.run_id or ([r for r, d in docs.items() if _has_frames(root, d)] if args.all else default_targets(root, docs))
    if args.cmd == "backfill":
        result = {"store": str(root), "targets": targets, "runs": backfill(targets, args.force)}
    else:
        result = {"store": str(root), "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "definition": {"wet_threshold_m": frames_mod.WET_CM / 100.0, "mask_classes_counted": list(frames_mod.MASK_CLASSES_COUNTED)},
                  "runs": verify(targets)}
        if args.out:
            args.out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps(result, indent=1))
    failed = [r for r in result["runs"] if r.get("result") == "failed" or r.get("mismatched_frames")]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
