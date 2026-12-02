# A38: engine worker peak private memory under 2 GB

## Where the memory goes

Measured with `probe.py` in a fresh process, with `OPENBLAS_NUM_THREADS=1` and short 30 m v2 GPU solves:

| Stage | Private memory |
|---|---:|
| Python + NumPy | 18 MB |
| `import torch` | 733 MB |
| CUDA context | +232 MB |
| 30 m v2 bundle | +118 MB |
| First solve | about +880 MB (about +750 MB with CUDA graphs off) |
| `torch.cuda.empty_cache()` | −300 MB |

- **Module loading:** `CUDA_MODULE_LOADING=LAZY` is already the effective default. EAGER commits 4.4 GB.
- **Consequence:** in-process, the floor is about 1.6–1.9 GB before the forcing and post-processing. Trimming in place cannot bring a 30 m live run under 2 GB.

## Change (engine; opt-in, default off)

`services/flood_engine/gpu_runtime.py` and `scenario.run_scenario`, enabled with `TWINGUARD_GPU_SUBPROCESS=1`:

- **The solve runs in a child process:** the CUDA solve of a run without a nested boundary (citywide runs, including the live cycle) runs in a short-lived child, `python -m services.flood_engine.gpu_runtime <job>`.
- **The caller never imports torch:** the CUDA check also runs in a child, cached per process.
- **Results come back through files:**
  - Large frame stacks stay the child's memmaps in the member spill folder; the parent opens them read-write and releases them at cleanup as before.
  - Small arrays come back as `.npy`.
  - Progress comes back on stdout.
- **Fallback unchanged:** any child failure raises, so the existing CUDA → CPU fallback still applies.
- **Focus runs:** their boundary is a Python callable, so they keep the in-process path.

Tests (`tests/flood_engine/test_a38_memory.py`):
- byte-identical arrays for plain and A35 lattice rain;
- identical `frames.npz`, `flow.npz` and `peak.npz` from `run_scenario` with and without the switch;
- torch is absent from the calling process with the switch on;
- spill files are released.

## 72 h 30 m v2 GPU run, in-process vs child (`measure.py` → `A38_MEMORY_EVIDENCE.json`)

Each variant ran in a fresh process, with forcing from the cached Open-Meteo snapshot.

| | In-process | GPU child |
|---|---:|---:|
| Calling process peak private | 3,085 MB | **1,382 MB** |
| Child peak private | – | 1,893 MB |
| Both alive (parent during the solve + child peak) | – | ≤ 2,084 MB |
| Calling process after the run | 1,749 MB | 47 MB |
| Wall time | 811 s | 794 s (−2.2 %) |
| frames / flow / peak digests | identical | identical |

## Child start-up overhead and the cut (OD-2026-11-30; `measure_cycle.py overhead` → `A38_CYCLE_EVIDENCE.json`)

Each case ran first through the child (cold: torch import + CUDA init inside the child), then warm in-process, in the same fresh process.

| Case | Child | Warm in-process | Overhead |
|---|---:|---:|---:|
| 60 m 72 h forecast (a live member) | 129.2 s | 121.8 s | **+7.4 s (6.1 %)** |
| 120 m 6 h custom run (a short what-if), first child run | 23.1 s | 7.8 s | +15.3 s, includes the one-off CUDA probe |
| 120 m 6 h, repeat child runs (steady) | 12.3–13.7 s | 7.8 s | **+4.5–5.9 s (58–75 %)** |

**The coordinator's rule:** keep the warm in-process path only where the child adds more than about 15 % of the run time or 10 s.

**The cut:**
- **30 m and 60 m runs use the child.**
- **90 m and 120 m runs keep the warm in-process path.** They are short (120 m: 6 h in 7.8 s), so the child's 5–6 s is 60–75 % of the run. 90 m was not measured; it is cut with 120 m because its runs are also short.

**Setting:**
- In the engine: `TWINGUARD_GPU_SUBPROCESS_MAX_CELL_M`, default 60, with `TWINGUARD_GPU_SUBPROCESS=1`.
- Function: `gpu_runtime.use_child(cell_m)`.
- Test: `test_cell_size_cut`.

## Worker memory over a whole live cycle (`measure_cycle.py cycle`)

A fresh process ran a 30 m v2 72 h headline (child) and two 60 m 72 h members.

| | Members warm in-process | Members in the child (the cut) |
|---|---:|---:|
| Worker peak private | 2,403 MB | **1,030 MB** |
| Worker private after the cycle | 1,423 MB (torch stays loaded) | **47 MB** |
| Worker working set after the cycle | 987 MB | 63 MB |
| Cycle wall time | 1,043 s | 1,040 s |

- **A warm 60 m path** would reload torch into the worker every 3 h cycle and keep about 1.4 GB resident. With the cut, the worker drops back to about 47 MB after each cycle.
- **The total peak** is set by the 30 m headline: the worker (≤ 1,382 MB in the 72 h run) and its child (1,893 MB) alive together reach **≤ 2,084 MB**. That is the honest whole-system peak. The worker alone stays under 2 GB.
- **What-if runs at 120 m** still load torch into the worker, as before. The memory stays until the worker restarts.

## Still open (not A38)

- **B101 (Lane B):** wire the worker. Skip the warmup when the switch is on and set `TWINGUARD_GPU_SUBPROCESS=1`.
- **A B71-sampler live cycle after a coordinator restart:** confirms the numbers on :8000.
