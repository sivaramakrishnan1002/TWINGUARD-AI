# A35: engine worker host memory (measure, then reduce)

## Finding

B71 measured the engine worker at about 4.3 GB of private memory during a 30 m 72 h GPU live cycle, against 1.5 GB idle (docs/trackb/B71_CYCLE_after_gpu30.json).

The frame stacks are not the cause. Since A30 they are file-backed memmaps under `runs/.spill-<run_id>/`.

The cause is the forecast-forcing build in `scenario.build_forcing` (mode=forecast). For each model it held:

- `forcing.map_to_grid`: a float64 field of 96 h × 2.41 M cells (1.85 GB);
- an `np.where` copy (72 h, float64);
- an `astype(float32)` copy;
- the forcing hash's `tobytes()` copy.

## Change (results unchanged)

- **`forcing.grid_fields`** builds only the chosen field (one model or the ensemble mean) as float32 [72 h, rows, cols]. It streams over chunks of 100,000 cells, with NaN set to 0. It computes the per-model coverage and the domain-mean total with the same float64 reductions, in the same order as before.
- **`scenario.build_forcing`** uses it.
- **Forcing hash:** the forcing sha256 now reads the array through a memoryview, so there is no `tobytes()` copy and the digest is identical.
- **`map_to_grid`** keeps its signature and output, since Lane B's `live.py` and `simulate.py` still call it.

## Evidence

Measurement script: `a35_forcing_memory.py`. Results: `A35_FORCING_MEMORY.json`.

Conditions: citywide_30m_v2 grid; cached Open-Meteo snapshot; CPU only; no network; Windows GetProcessMemoryInfo peaks; one subprocess per variant.

| Case | Old: private increase in the forcing phase | New | Old time | New time | Rain field and stats |
|---|---:|---:|---:|---:|---|
| 1 model (the live cycle) | +4,424 MB | +872 MB | 4.7 s | 3.2 s | bit-identical |
| 3 models | +7,963 MB | +1,021 MB | 21.9 s | 9.2 s | bit-identical |

Tests: `tests/flood_engine/test_a35_memory.py` checks that the field bytes, the stats and the forcing hash are equal to the old code across chunk sizes and model choices, including the ensemble mean and NaN cells.

## Still to do

- **End-to-end check:** re-measure the worker's per-phase peak on one 30 m GPU 72 h run. This needs a GPU window from the coordinator, and the :8000 worker must be restarted to load the change.
- **Next item if needed:** the float32 rain field itself (662 MB) can be served lazily from the model lattice, if the end-to-end peak is still above 2 GB.
