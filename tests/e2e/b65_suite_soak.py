"""B65: run the gate suite (tests/master + tests/ai_service + tests/packaging) N times in a row and record, per run,
the result, duration and whether the :8000 live scheduler was running a cycle at the start and end of the run.

    .venv/Scripts/python.exe tests/e2e/b65_suite_soak.py [N=10]

Writes docs/trackb/B65_SUITE_SOAK.json. Not collected by pytest.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs/trackb/B65_SUITE_SOAK.json"
SUITE = ["tests/master", "tests/ai_service", "tests/packaging"]


def live_state() -> dict:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/v3/live/status", timeout=5) as r:
            doc = json.loads(r.read().decode("utf-8"))
        return {"state": doc.get("state"), "running_run_id": doc.get("running_run_id")}
    except Exception as error:  # noqa: BLE001 - :8000 may be down; recorded as such
        return {"state": f"unreachable ({type(error).__name__})", "running_run_id": None}


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    runs = []
    for i in range(1, n + 1):
        start_live, started = live_state(), datetime.now(timezone.utc)
        t = time.perf_counter()
        proc = subprocess.run([sys.executable, "-m", "pytest", *SUITE, "-q", "-p", "no:cacheprovider"], cwd=ROOT,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        seconds = round(time.perf_counter() - t, 1)
        end_live = live_state()
        tail = [line for line in proc.stdout.splitlines() if re.search(r"passed|failed|error", line)][-1:]
        failed = [line for line in proc.stdout.splitlines() if line.startswith(("FAILED", "ERROR"))]
        runs.append({"run": i, "started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"), "seconds": seconds,
                     "exit_code": proc.returncode, "summary": tail[0] if tail else None, "failed": failed,
                     "live_at_start": start_live, "live_at_end": end_live,
                     "during_live_cycle": start_live["state"] == "running" or end_live["state"] == "running"})
        print(json.dumps(runs[-1]), flush=True)
        OUT.write_text(json.dumps({"task": "B65", "suite": SUITE, "runs": runs}, indent=2), encoding="utf-8")
    ok = all(r["exit_code"] == 0 for r in runs)
    first_fail = next((i for i, r in enumerate(runs) if r["exit_code"] != 0), len(runs))
    doc = {"task": "B65", "suite": SUITE, "runs": runs, "all_passed": ok, "consecutive_passes_from_start": first_fail,
           "runs_during_live_cycle": sum(r["during_live_cycle"] for r in runs)}
    OUT.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    print(json.dumps({k: doc[k] for k in ("all_passed", "consecutive_passes_from_start", "runs_during_live_cycle")}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
