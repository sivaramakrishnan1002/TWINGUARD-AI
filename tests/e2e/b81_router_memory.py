"""B81: service memory across roads.bin and routes on several runs (in-process), with the router cache's own count.

    .venv/Scripts/python.exe tests/e2e/b81_router_memory.py [out.json]

Windows only (private bytes via psapi). Same request mix as b81_roads_check.py: roads.bin and 5 routes per run on the
3 canonical runs, the latest live headline and a 60 m member, then the canonical runs again.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import gc
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "services" / "ai-service"), str(ROOT)]
import run_local  # noqa: E402

for key, value in {**run_local.DEFAULTS, **run_local.THREAD_DEFAULTS}.items():
    os.environ.setdefault(key, str(value))
os.environ["TWINGUARD_V3_LIVE"] = "0"
os.environ["TWINGUARD_V3_INLINE_WORKER"] = "1"


class PMC(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


def mem() -> dict:
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    k32.GetCurrentProcess.restype = wt.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(PMC), wt.DWORD]
    if not psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        raise OSError("GetProcessMemoryInfo failed")
    return {"ws_mb": round(pmc.WorkingSetSize / 2**20), "private_mb": round(pmc.PrivateUsage / 2**20),
            "peak_ws_mb": round(pmc.PeakWorkingSetSize / 2**20)}


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs/trackb/B81_ROUTER_MEMORY.json"
    import numpy as np
    from fastapi.testclient import TestClient
    from app import main as app_main
    from app.v3 import router
    c = TestClient(app_main.app)
    steps = [{"step": "start", **mem()}]
    runs = c.get("/v3/simulations", params={"limit": 50}).json()["runs"]
    live = [r for r in runs if r.get("mode") == "live" and r["frames_available"]]
    canon = list(json.loads((ROOT / "data/features/v3/runs/_catalogue.json").read_text())["canonical"].values())
    ids = canon + [next(r["run_id"] for r in live if r["grid"]["cell_size_m"] == 30),
                   next(r["run_id"] for r in live if r["grid"]["cell_size_m"] == 60)] + canon
    net = np.load(ROOT / "data/features/v3/roads_citywide_v1/network.npz")
    rng = np.random.default_rng(81)
    pick = rng.choice(len(net["mid_lon"]), size=10, replace=False)
    for rid in ids:
        assert c.get(f"/v3/simulations/{rid}/roads.bin").status_code == 200
        for a, b in zip(pick[:5], pick[5:]):
            body = {"run_id": rid, "frame_index": 0, "origin": {"lon": float(net["mid_lon"][a]), "lat": float(net["mid_lat"][a])},
                    "destination": {"lon": float(net["mid_lon"][b]), "lat": float(net["mid_lat"][b])}}
            assert c.post("/v3/routes", json=body).status_code == 200
        gc.collect()
        steps.append({"step": rid, **mem(), "routers": router.ROUTERS.stats(), "derived": router.DERIVED.stats()})
        print(steps[-1], flush=True)
    result = {"task": "B81", "measured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "steps": steps,
              "router_cache_bound": {"max_entries": router.ROUTERS.size, "max_bytes": router.ROUTERS.max_bytes}}
    out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
