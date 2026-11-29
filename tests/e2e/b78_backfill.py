"""B78: backfill frame_stats.json on the local :8000 store, then verify it against a full-resolution read.

    .venv/Scripts/python.exe tests/e2e/b78_backfill.py [docs/trackb/B78_FRAME_STATS_EVIDENCE.json]

Uses the same settings as services/ai-service/run_local.py. CPU only, reads frames one at a time, adds one sidecar
file per run; nothing is moved or deleted. The running service picks the files up without a restart once B78 is live.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "services" / "ai-service"), str(ROOT)]
import run_local  # noqa: E402

for key, value in {**run_local.DEFAULTS, **run_local.THREAD_DEFAULTS}.items():
    os.environ.setdefault(key, str(value))
os.environ["TWINGUARD_V3_LIVE"] = "0"  # never start a scheduler from this script

from app.v3 import frame_stats  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs/trackb/B78_FRAME_STATS_EVIDENCE.json"
    root = Path(os.environ["TWINGUARD_V3_RUNS"])
    targets = frame_stats.default_targets(root, frame_stats._docs(root))
    written = frame_stats.backfill(targets)
    checked = frame_stats.verify([r["run_id"] for r in written if r["result"] in ("written", "skipped")
                                  and r.get("reason") != "no frames"])
    evidence = {"task": "B78", "store": str(root), "targets": targets, "backfill": written,
                "definition": {"wet_threshold_m": 0.10, "mask_classes_counted": [0],
                               "note": "citywide 30 m: own grid's display mask (A31 v1 / A32 v2), class 0 only; other grids: all active cells"},
                "verify": checked}
    out.write_text(json.dumps(evidence, indent=1), encoding="utf-8")
    print(json.dumps({"targets": len(targets), "backfill": [(r["run_id"], r["result"], r.get("seconds"), r.get("reason")) for r in written],
                      "verify": [(r["run_id"], r.get("frames"), r.get("mismatched_frames"), r.get("peak_frame_max_depth_m"),
                                  r.get("summary_max_depth_m"), r.get("largest_full_minus_stride4_gap_m")) for r in checked]}, indent=1))
    return 0 if all(r["result"] != "failed" for r in written) and all(not r.get("mismatched_frames") for r in checked) else 1


if __name__ == "__main__":
    sys.exit(main())
