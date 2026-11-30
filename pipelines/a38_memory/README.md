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

## Still open

- **Lane B worker change:** the worker must skip its torch warmup and set the switch. The Integrator coordinates this with the coordinator.
- **Startup overhead:** the child's torch import and CUDA init for a 30 m run and for a short 120 m run.
- **Acceptance:** a B71-sampler live cycle after a coordinator restart.
