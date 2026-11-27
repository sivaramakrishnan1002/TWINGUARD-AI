"""B71: sample the memory of the running :8000 service and its engine worker(s) through one live cycle.

    .venv/Scripts/python.exe tests/e2e/b71_cycle_memory.py <label>

Waits until /v3/live/status is running (or samples the cycle already running), then every 2 s records working set and
private bytes of every python process running run_local.py or app.v3.worker, until the live state is idle. Read-only:
it starts nothing and stops nothing. Writes docs/trackb/B71_CYCLE_<label>.json. Not collected by pytest.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PS = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -match "
      "'run_local|app\\.v3\\.worker' } | ForEach-Object { $p = Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue; "
      "if ($p) { '{0} {1} {2} {3}' -f $_.ProcessId, $p.WorkingSet64, $p.PrivateMemorySize64, "
      "($(if ($_.CommandLine -match 'worker') {'worker'} else {'service'})) } }")


def status() -> dict:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/v3/live/status", timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as error:  # noqa: BLE001
        return {"state": f"unreachable ({type(error).__name__})"}


def sample() -> list[dict]:
    out = subprocess.run(["powershell", "-NoProfile", "-Command", PS], capture_output=True, text=True, timeout=60).stdout
    rows = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 4:
            rows.append({"pid": int(parts[0]), "ws_mb": int(parts[1]) >> 20, "private_mb": int(parts[2]) >> 20, "role": parts[3]})
    return rows


def vram_mib() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
        return int(out.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main() -> int:
    label = sys.argv[1]
    skip_pid = int(sys.argv[2]) if len(sys.argv) > 2 else None  # wait for a service other than this PID (a restart)

    def service_pid():
        pids = [r["pid"] for r in sample() if r["role"] == "service" and r["ws_mb"] > 10]
        return pids[0] if pids else None
    while skip_pid is not None and service_pid() in (skip_pid, None):
        time.sleep(15)
    idle_before = sample()
    while status().get("state") != "running":
        time.sleep(10)
    st = status()
    started, samples = now(), []
    while True:
        rows = sample()
        st = status()
        samples.append({"at": now(), "rows": rows, "vram_mib": vram_mib(), "running_run_id": st.get("running_run_id")})
        if st.get("state") != "running":
            break
        time.sleep(2)
    time.sleep(20)
    ui_requests = []
    if "--ui-requests" in sys.argv:  # I29: replay the UI's first requests on the new live run, sampling after each
        run_id = (status().get("latest") or {}).get("run_id")
        base = f"http://127.0.0.1:8000/v3/simulations/{run_id}"
        paths = ["/v3/status", "/v3/simulations?limit=50", "/v3/static/wards?limit=5000", "/v3/simulations?view=catalogue",
                 "/v3/live/status", base + "/depth.bin?frame_index=0&layer=depth_mean&stride=4",
                 base + "/roads?frame_index=0&bbox=80.19792,12.95883,80.24388,13.00417", base + "/wards?frame_index=0",
                 base + "/shelters?frame_index=0&capacity_factor=1", base + "/incidents?frame_index=0&min_severity=warning",
                 base + "/flow?frame_index=0&stride=4", base + "/flow?frame_index=72&stride=4", base + "/flow.bin?frame_index=72&stride=2",
                 base + "/tiles?frame_index=72", base + "/wards/1/series", base + "/evacuation"]
        for path in paths:
            url = path if path.startswith("http") else "http://127.0.0.1:8000" + path
            t = time.time()
            try:
                with urllib.request.urlopen(url, timeout=300) as r:
                    code, size = r.status, len(r.read())
            except Exception as error:  # noqa: BLE001
                code, size = f"error {type(error).__name__}", 0
            rows = sample()
            ui_requests.append({"path": path.replace(base, "{run}").replace("http://127.0.0.1:8000", ""), "status": code,
                                "bytes": size, "seconds": round(time.time() - t, 2),
                                **{f"{role}_{key}": sum(x[key] for x in rows if x["role"] == role)
                                   for role in ("service", "worker") for key in ("ws_mb", "private_mb")}})
    idle_after = sample()

    def peak(role, key):
        vals = [sum(r[key] for r in s["rows"] if r["role"] == role) for s in samples]
        return max(vals) if vals else None

    totals = [sum(r["private_mb"] for r in s["rows"]) for s in samples]
    phases: dict = {}  # per run executing (headline, then members): first/last sample, peaks per role, VRAM
    for s in samples:
        rid = s.get("running_run_id") or "between runs"
        ph = phases.setdefault(rid, {"first": s["at"], "last": s["at"], "samples": 0, "peak": {}})
        ph["last"], ph["samples"] = s["at"], ph["samples"] + 1
        for role in ("service", "worker"):
            for key in ("ws_mb", "private_mb"):
                v = sum(r[key] for r in s["rows"] if r["role"] == role)
                ph["peak"][f"{role}_{key}"] = max(ph["peak"].get(f"{role}_{key}", 0), v)
        if s.get("vram_mib") is not None:
            ph["peak"]["gpu_vram_mib"] = max(ph["peak"].get("gpu_vram_mib", 0), s["vram_mib"])
    series = [{"at": s["at"], "run": s.get("running_run_id"), "vram_mib": s.get("vram_mib"),
               **{f"{role}_{key}": sum(r[key] for r in s["rows"] if r["role"] == role)
                  for role in ("service", "worker") for key in ("ws_mb", "private_mb")}} for s in samples]
    doc = {"label": label, "cycle_started": started, "cycle_ended": now(), "cell_size_m": st.get("cell_size_m"),
           "latest_run": (st.get("latest") or {}).get("run_id"), "device": (st.get("latest") or {}).get("device"),
           "idle_before": idle_before, "idle_after": idle_after,
           "peak": {"service_ws_mb": peak("service", "ws_mb"), "service_private_mb": peak("service", "private_mb"),
                    "worker_ws_mb": peak("worker", "ws_mb"), "worker_private_mb": peak("worker", "private_mb"),
                    "total_private_mb": max(totals) if totals else None,
                    "gpu_vram_mib": max((s["vram_mib"] for s in samples if s["vram_mib"] is not None), default=None)},
           "samples": len(samples), "phases": phases, "series": series, "ui_requests": ui_requests,
           "service_pids": sorted({r["pid"] for s in samples for r in s["rows"] if r["role"] == "service" and r["ws_mb"] > 10})}
    (ROOT / f"docs/trackb/B71_CYCLE_{label}.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(json.dumps({k: doc[k] for k in ("cycle_started", "cycle_ended", "cell_size_m", "device", "peak", "idle_after")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
