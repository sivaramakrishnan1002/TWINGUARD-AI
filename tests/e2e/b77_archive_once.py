"""B77: archive the :8000 run store once, between live cycles, with before/after evidence.

    .venv/Scripts/python.exe tests/e2e/b77_archive_once.py

Waits until /v3/live/status is idle and no run is queued or running, records the plan (dry run) and the store size,
applies the plan (moves only), then checks that the catalogue, live endpoints and a canonical run still answer and
that an archived run is gone from the running service. Writes docs/trackb/B77_ARCHIVE_EVIDENCE.json.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
B = "http://127.0.0.1:8000/v3"


def get(path):
    try:
        with urllib.request.urlopen(B + path, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, None


def idle():
    s1, live = get("/live/status")
    s2, st = get("/status")
    return s1 == 200 and s2 == 200 and live.get("state") == "idle" and not st.get("running") and st.get("queue_length") == 0


def store_bytes(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else 0


def main() -> int:
    os.environ.setdefault("TWINGUARD_V3_RUNS", str(ROOT / "data/features/v3/runs"))
    sys.path[:0] = [str(ROOT / "services" / "ai-service"), str(ROOT)]
    from app.v3 import archive, config
    while not idle():
        time.sleep(20)
    store = config.runs_dir()
    rows = archive.plan()
    before = {"store_bytes": store_bytes(store), "runs": len(rows), "plan": rows}
    _, cat_before = get("/simulations?view=catalogue")
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    moved = archive.apply(rows)
    skipped = getattr(archive.apply, "skipped", [])
    time.sleep(2)
    after_rows = archive.plan()
    checks = {}
    for name, path in (("catalogue", "/simulations?view=catalogue"), ("live_status", "/live/status"), ("live_latest", "/live/latest"),
                       ("list", "/simulations?limit=50")):
        code, body = get(path)
        checks[name] = {"status": code}
        if name == "catalogue" and body:
            checks[name]["canonical"] = body.get("canonical")
            checks[name]["same_as_before"] = body == cat_before
        if name == "list" and body:
            listed = {r["run_id"] for r in body["runs"]}
            checks[name]["archived_still_listed"] = sorted(listed & {m["run_id"] for m in moved})
    for key, run_id in ((cat_before or {}).get("canonical") or {}).items():
        checks[f"canonical {key}"] = {"status": get(f"/simulations/{run_id}")[0]}
    if moved:
        checks["archived run"] = {"run_id": moved[0]["run_id"], "status": get(f"/simulations/{moved[0]['run_id']}")[0]}
    evidence = {"task": "B77", "rule": "OD-2026-11-24", "applied_at": started, "store": str(store), "archive": str(archive.archive_dir()),
                "before": {"store_bytes": before["store_bytes"], "runs": before["runs"], "summary": archive._summary(rows)},
                "moved": moved, "moved_bytes": sum(m["bytes"] for m in moved), "skipped": skipped,
                "after": {"store_bytes": store_bytes(store), "runs": len(after_rows), "summary": archive._summary(after_rows),
                          "archive_bytes": store_bytes(archive.archive_dir())},
                "checks": checks, "plan_before": rows}
    (ROOT / "docs/trackb/B77_ARCHIVE_EVIDENCE.json").write_text(json.dumps(evidence, indent=1), encoding="utf-8")
    print(json.dumps({k: evidence[k] for k in ("applied_at", "moved_bytes", "skipped", "checks")}, indent=1))
    print("moved", len(moved), "store", before["store_bytes"] // 2**20, "->", evidence["after"]["store_bytes"] // 2**20, "MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
