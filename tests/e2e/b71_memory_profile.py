"""B71: memory and latency profile of the AI service process (read-only against the :8000 run store).

    .venv/Scripts/python.exe tests/e2e/b71_memory_profile.py <label> [run_id ...]

Imports the app in-process with live mode off (no scheduler, no GPU job, no upstream call), then requests the common
/v3 endpoints of each run twice, recording process working set / private bytes after each step, the response time,
and a sha256 of each body (to prove byte-identical outputs between code versions). Writes
docs/trackb/B71_MEMORY_<label>.json. Not collected by pytest.
"""
from __future__ import annotations

import ctypes
import gc
import hashlib
import json
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNS = ["evt-20261116T122337Z-8844d4fa"]  # Dec 2015 48 h, citywide_30m_v2 (the default 30 m replay)


class PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


_k32 = ctypes.WinDLL("kernel32")
_psapi = ctypes.WinDLL("psapi")
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
_psapi.GetProcessMemoryInfo.restype = wintypes.BOOL


def mem() -> dict:
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    if not _psapi.GetProcessMemoryInfo(_k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        raise OSError("GetProcessMemoryInfo failed")
    return {"ws_mb": round(pmc.WorkingSetSize / 2**20), "private_mb": round(pmc.PrivateUsage / 2**20),
            "peak_ws_mb": round(pmc.PeakWorkingSetSize / 2**20)}


def main() -> int:
    label = sys.argv[1]
    runs = sys.argv[2:] or DEFAULT_RUNS
    os.environ.update({"TWINGUARD_V3_LIVE": "0", "TWINGUARD_V3_LIVE_SCHEDULER": "0", "TWINGUARD_V3_WORKER": "per_run"})
    sys.path[:0] = [str(ROOT / "services" / "ai-service"), str(ROOT)]
    from run_local import DEFAULTS
    for key, value in DEFAULTS.items():
        os.environ.setdefault(key, str(value))
    os.environ["TWINGUARD_V3_LIVE"] = "0"
    steps = [{"step": "python start", **mem()}]
    from fastapi.testclient import TestClient

    from app import main as app_main
    steps.append({"step": "app imported", **mem()})
    client = TestClient(app_main.app)
    rows = []

    def hit(path, params=None):
        t = time.perf_counter()
        r = client.get(path, params=params)
        dt = round(time.perf_counter() - t, 3)
        return r, dt

    for path in ("/v3/status", "/v3/overview", "/v3/simulations", "/v3/static/wards"):
        r, dt = hit(path)
        rows.append({"path": path, "status": r.status_code, "s": dt, "sha256": hashlib.sha256(r.content).hexdigest()
                     if path not in ("/v3/status", "/v3/overview", "/v3/simulations") else None})
    steps.append({"step": "status/overview/list/wards", **mem()})
    for run_id in runs:
        base = f"/v3/simulations/{run_id}"
        doc = client.get(base).json()
        last = len(doc["frames"]) - 1
        mid = last // 2
        tiles = client.get(base + "/tiles", params={"frame_index": mid}).json()
        wet = [(lv["level"], *lv["wet_tiles"][0]) for lv in tiles["levels"] if lv["wet_tiles"]][:2]
        calls = [("", None), ("/tiles", {"frame_index": mid}), ("/depth.bin", {"frame_index": mid, "stride": 4}),
                 ("/depth.bin", {}), ("/wards", {"frame_index": mid}), ("/wards", {}), ("/roads", {"frame_index": mid}),
                 ("/buildings", {"frame_index": mid}), ("/shelters", {}), ("/incidents", {"min_severity": "warning"}),
                 ("/emergency-plan", {}), ("/flow.bin", {"frame_index": mid, "stride": 4})]
        calls += [(f"/depth-tiles/{lv}/{ty}/{tx}", {"frame_index": mid}) for lv, ty, tx in wet]
        calls += [(f"/flow-tiles/{lv}/{ty}/{tx}", {"frame_index": mid}) for lv, ty, tx in wet]
        for rep in ("cold", "warm"):
            for sub, params in calls:
                r, dt = hit(base + sub, params)
                rows.append({"run": run_id, "path": sub or "/", "params": params, "pass": rep, "status": r.status_code, "s": dt,
                             "bytes": len(r.content), "sha256": hashlib.sha256(r.content).hexdigest()})
                if rep == "cold":
                    steps.append({"step": f"{run_id[:20]} {sub or '/'} {json.dumps(params) if params else ''}".strip(), **mem()})
        steps.append({"step": f"{run_id[:20]} warm pass done", **mem()})
    gc.collect()
    steps.append({"step": "after gc", **mem()})
    out = ROOT / f"docs/trackb/B71_MEMORY_{label}.json"
    out.write_text(json.dumps({"label": label, "runs": runs, "steps": steps, "requests": rows}, indent=1), encoding="utf-8")
    for s in steps:
        print(f"{s['step'][:70]:70s} ws {s['ws_mb']:6d}  private {s['private_mb']:6d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
