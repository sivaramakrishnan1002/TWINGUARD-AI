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

### Step 1 (d5d8593)

`forcing.grid_fields` builds only the chosen field as float32, in chunks.

### Step 2

The chosen field is a lazy `forcing.LatticeRain`:

- **Storage:** every domain cell takes its nearest lattice point's value, so the field is a [hours × points] float32 table plus one int32 index per cell. For the ensemble mean, the table is over the distinct (nearest point per model) combinations. The dense 662 MB field is never built.
- **Frames:** built per forcing interval, byte-identical to the old dense field. Both solvers keep it lazy. The CPU solver now caches the rate field per interval, as the GPU solver already did.
- **Other uses:** the forcing sha256 is hashed frame by frame (same bytes, same digest). `[a:b]`, `* scale` (what-if) and `.sum(axis=0)` (summary) give results identical to the dense array.
- **Per-model statistics:** same float64 reductions in the same order.
- **`map_to_grid`:** signature and output unchanged (Lane B's `live.py` and `simulate.py`).

## Evidence

### Forcing phase

Script: `a35_forcing_memory.py`. Results: `A35_FORCING_MEMORY.json`.

Conditions: citywide_30m_v2; cached Open-Meteo snapshot; CPU; no network; Windows GetProcessMemoryInfo peaks; one subprocess per variant.

| Case | Pre-A35 private increase | After step 1 | After step 2 | Rain field and stats |
|---|---:|---:|---:|---|
| 1 model (the live cycle) | +4,424 MB | +872 MB | +83 MB | bit-identical |
| 3 models | +7,963 MB | +1,021 MB | +101 MB | bit-identical |

### End to end, short run

Script: `a35_short_run.py`. Results: `A35_E2E_SHORT.json`.

The run: 30 m v2, 6 h, CUDA, pre-A35 engine vs current.

- **Outputs:** frames, flow and peak array digests, the forcing sha256 and the summary are identical.
- **Memory:**

  | | Pre-A35 | Current |
  |---|---:|---:|
  | Peak private | 4,366 MB | 3,240 MB |
  | Peak working set | 3,886 MB | 1,514 MB |

- **Where the remaining private memory goes:**

  | Component | Private memory |
  |---|---:|
  | Python + NumPy | 500 MB |
  | torch import | +720 MB |
  | CUDA warmup | +230 MB |
  | 30 m bundle | +100 MB |
  | **Baseline total** | **≈ 1.55 GB** (matches B71's worker idle of 1,528 MB) |
  | First GPU solve (one time; later solves in the same process don't grow it) | +~770 MB |
  | Per run: solve | +0.2–0.4 GB |
  | Per run: post-processing | +~0.5 GB |

- **Target:** the ≤ 2 GB private target isn't reachable for an in-process torch-CUDA worker. Its floor is about 2.3 GB of committed private memory. Physical memory (working set) stays at about 1.1–1.5 GB.

### Tests

`tests/flood_engine/test_a35_memory.py` covers:

- the dense field, frames, slices, the axis-0 sum, scaling, the frame-by-frame hash and the stats, all equal to the pre-A35 code, for each model choice and the ensemble mean, with NaN cells;
- CPU and GPU solver outputs identical with lazy and dense rain.

## Still to do

The first live cycle after the :8000 restart, sampled B71-style by Lane B, is the end-to-end 72 h evidence.
