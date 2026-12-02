"""A38: run the torch/CUDA solve in a short-lived child process, so the calling process never imports torch.

Why: torch + the CUDA context commit ~1 GB of host private memory on import and init and another ~0.5-0.9 GB on the
first solve (kernel modules, allocator pools). On Windows none of it is returned while the process lives, so a
long-lived worker that ran one GPU job idles at ~1.5 GB and peaks at ~2.6 GB in a 30 m live cycle (A35, I29). With
this switch the child holds torch only for the solve and exits; the caller keeps the static bundle, the forcing and
post-processing.

Opt-in: TWINGUARD_GPU_SUBPROCESS=1 (default off). Used by scenario.run_scenario for runs without a nested boundary
(citywide runs, including the live cycle); focus runs keep the in-process path because their boundary is a callable.
Results are byte-identical: the child runs the same hires_torch.run on the same arrays (A38 tests).

Protocol (files under the member's spill_dir/_gpu_job/):
  grid.npz, rain.pkl, params.json  -> child:  python -m services.flood_engine.gpu_runtime <job_dir>
  child stdout: "@@A38 progress <f>" lines, then "@@A38 done"; result.json + one .npy per array (large frame
  stacks stay the child's memmaps in spill_dir, which the parent opens read-write)
  python -m services.flood_engine.gpu_runtime --probe  -> {"ok": bool, "info": str|None}
"""
from __future__ import annotations

import json
import os
import pickle
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

ENV = "TWINGUARD_GPU_SUBPROCESS"
MARK = "@@A38 "
ROOT = Path(__file__).resolve().parents[2]
_PROBE: dict = {}
ARRAYS = ("frames_cm", "peak_m", "peak_frame", "peak_speed_mps", "flow_u", "flow_v", "flow_wse")


def enabled() -> bool:
    return os.environ.get(ENV, "0").strip() == "1"


MAX_CELL_ENV = "TWINGUARD_GPU_SUBPROCESS_MAX_CELL_M"
DEFAULT_MAX_CELL_M = 60  # OD-2026-11-30 cut (A38_CYCLE_EVIDENCE.json): 30/60 m in the child, 90/120 m stay warm in-process


def use_child(cell_m: float) -> bool:
    """True when the switch is on and the grid is fine enough that the child's start-up cost is small against the run
    (measured: 60 m 72 h +7.4 s / 6 %; 120 m 6 h +5-6 s / 60-75 % steady, so 120 m keeps the warm in-process path)."""
    if not enabled():
        return False
    try:
        limit = float(os.environ.get(MAX_CELL_ENV, DEFAULT_MAX_CELL_M))
    except ValueError:
        limit = DEFAULT_MAX_CELL_M
    return float(cell_m) <= limit


def _env() -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(ROOT), env.get("PYTHONPATH", "")) if p)
    return env


def available(timeout_s: float = 180.0) -> tuple[bool, str | None]:
    """hires_torch.available() evaluated in a child process (cached for this process), so torch is never imported here."""
    if "result" not in _PROBE:
        try:
            p = subprocess.run([sys.executable, "-m", "services.flood_engine.gpu_runtime", "--probe"], cwd=str(ROOT), env=_env(),
                               capture_output=True, text=True, timeout=timeout_s)
            line = next((x for x in p.stdout.splitlines() if x.startswith(MARK)), None)
            doc = json.loads(line[len(MARK):]) if line else {"ok": False, "info": f"probe failed (exit {p.returncode})"}
        except (OSError, subprocess.TimeoutExpired, ValueError) as error:
            doc = {"ok": False, "info": f"probe failed ({type(error).__name__})"}
        _PROBE["result"] = (bool(doc.get("ok")), doc.get("info"))
    return _PROBE["result"]


def _write_job(job: Path, grid, rain, rain_interval_s, duration_s, frame_s, kw: dict, device: str, spill_dir: Path) -> None:
    job.mkdir(parents=True, exist_ok=True)
    np.savez(job / "grid.npz", z=np.asarray(grid.z), active=np.asarray(grid.active), boundary=np.asarray(grid.boundary),
             mann=np.asarray(grid.mann), porosity=np.asarray(grid.porosity), infiltration_mm_h=np.asarray(grid.infiltration_mm_h),
             cell_m=np.float64(grid.cell_m))
    with open(job / "rain.pkl", "wb") as f:
        pickle.dump(rain, f, protocol=5)
    params = {"rain_interval_s": float(rain_interval_s), "duration_s": float(duration_s), "frame_s": float(frame_s),
              "device": device, "spill_dir": str(spill_dir),
              "kw": {"stage_m": float(kw.get("stage_m", 0.0)), "inflows": [list(map(float, x)) for x in (kw.get("inflows") or [])],
                     **{k: kw[k] for k in ("max_dt", "cfl", "record_flow") if k in kw}}}
    (job / "params.json").write_text(json.dumps(params), encoding="utf-8")


def run(grid, rain, rain_interval_s: float, duration_s: float, frame_s: float, *, spill_dir, device: str = "cuda:0",
        progress=None, boundary_stage_fn=None, threads=None, timeout_s: float | None = None, **kw):
    """Drop-in for hires_torch.run (same arguments) that solves in a child process. Raises on any child failure, so the
    caller's CUDA -> CPU fallback still applies."""
    from .hires import HiresResult
    if boundary_stage_fn is not None:
        raise ValueError("gpu_runtime.run does not support a nested boundary (callable); use hires_torch.run")
    if spill_dir is None:
        raise ValueError("gpu_runtime.run needs a spill_dir")
    spill_dir = Path(spill_dir)
    job = spill_dir / "_gpu_job"
    _write_job(job, grid, rain, rain_interval_s, duration_s, frame_s, kw, device, spill_dir)
    t0 = time.perf_counter()
    err_path = job / "stderr.txt"
    with open(err_path, "w", encoding="utf-8", errors="replace") as err:
        proc = subprocess.Popen([sys.executable, "-m", "services.flood_engine.gpu_runtime", str(job)], cwd=str(ROOT), env=_env(),
                                stdout=subprocess.PIPE, stderr=err, text=True, bufsize=1)
        done = [False]

        def reader():
            for line in proc.stdout:  # type: ignore[union-attr]
                if line.startswith(MARK + "progress ") and progress:
                    try:
                        progress(float(line.split()[-1]))
                    except ValueError:
                        pass
                elif line.startswith(MARK + "done"):
                    done[0] = True
        th = threading.Thread(target=reader, daemon=True)
        th.start()
        try:
            rc = proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise RuntimeError(f"GPU child timed out after {timeout_s} s")
        th.join(timeout=10)
    if rc != 0 or not done[0]:
        tail = err_path.read_text(encoding="utf-8", errors="replace")[-600:]
        raise RuntimeError(f"GPU child failed (exit {rc}): {tail}")
    res = json.loads((job / "result.json").read_text(encoding="utf-8"))
    arrays = {}
    for name in ARRAYS:
        info = res["arrays"].get(name)
        if info is None:
            arrays[name] = None
        elif info["memmap"]:  # large frame stacks: the child's spill files, opened read-write (scenario edits wse in place)
            arrays[name] = np.load(info["path"], mmap_mode="r+")
        else:
            arrays[name] = np.load(info["path"])
    diag = dict(res["diagnostics"])
    diag["gpu_subprocess"] = {"wall_s": round(time.perf_counter() - t0, 2), **res["child"]}
    return HiresResult(arrays["frames_cm"], res["frame_minutes"], arrays["peak_m"], arrays["peak_frame"], arrays["peak_speed_mps"],
                       diag, arrays["flow_u"], arrays["flow_v"], arrays["flow_wse"])


def peak_private_mb() -> float | None:
    """Peak private commit of this process in MB (Windows GetProcessMemoryInfo); None elsewhere."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] +                    [(n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                                  "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                                                  "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]
    c = PMC()
    c.cb = ctypes.sizeof(c)
    k32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    if not psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        return None
    return round(c.PeakPagefileUsage / 2**20, 1)


# ------------------------------------------------------------------------------------------------ child side
def _child(job: Path) -> int:
    t = time.perf_counter()
    from . import hires_torch
    from .hires import HiresGrid
    params = json.loads((job / "params.json").read_text(encoding="utf-8"))
    init = hires_torch.warmup(params["device"])
    with np.load(job / "grid.npz", allow_pickle=False) as g:
        grid = HiresGrid(g["z"], g["active"], g["boundary"], g["mann"], g["porosity"], g["infiltration_mm_h"], float(g["cell_m"]))
    with open(job / "rain.pkl", "rb") as f:
        rain = pickle.load(f)  # written by the parent for this job (own run directory)
    kw = dict(params["kw"])
    kw["inflows"] = [(int(r), int(c), float(q)) for r, c, q in kw.get("inflows", [])]
    last = [-1.0]

    def prog(f: float) -> None:
        if f - last[0] >= 0.005 or f >= 1.0:
            last[0] = f
            print(f"{MARK}progress {f:.4f}", flush=True)
    r = hires_torch.run(grid, rain, params["rain_interval_s"], params["duration_s"], params["frame_s"], progress=prog,
                        device=params["device"], spill_dir=Path(params["spill_dir"]), **kw)
    arrays = {}
    for name in ARRAYS:
        a = getattr(r, name)
        if a is None:
            arrays[name] = None
        elif isinstance(a, np.memmap):
            a.flush()
            arrays[name] = {"memmap": True, "path": str(a.filename)}
        else:
            p = job / f"{name}.npy"
            np.save(p, a)
            arrays[name] = {"memmap": False, "path": str(p)}
    (job / "result.json").write_text(json.dumps({"frame_minutes": [int(x) for x in r.frame_minutes], "diagnostics": r.diagnostics,
                                                 "arrays": arrays, "child": {"init": init, "seconds": round(time.perf_counter() - t, 2), "pid": os.getpid(),
                                                                       "peak_private_mb": peak_private_mb()}},
                                                default=float), encoding="utf-8")
    print(f"{MARK}done", flush=True)
    return 0


def _probe() -> int:
    from .hires_torch import available as torch_available
    ok, info = torch_available()
    print(MARK + json.dumps({"ok": bool(ok), "info": info}), flush=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--probe":
        raise SystemExit(_probe())
    raise SystemExit(_child(Path(sys.argv[1])))
