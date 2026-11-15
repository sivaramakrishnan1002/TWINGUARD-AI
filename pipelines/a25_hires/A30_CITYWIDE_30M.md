# A30 — Citywide 30 m flood grid

**Task:** A30 (OD-2026-11-14, registered in fef54ec). **Engine:** `twinguard-flood-engine/2.1.0`, unchanged numerics.

**Bundle:** `data/features/live/a25_static_v1/citywide_30m/` (and `citywide_60m/`), built with `python -m pipelines.a25_hires.build_static --resolutions 30 60 --grids-only`. Grids-only mode adds grids without touching `shared/` or `manifest.json`, whose SHA-256 is cited as G5 evidence; it was verified byte-identical after the build.

## Grids

| Grid | Rows × cols | Active cells | Sea-boundary cells | Bundle |
|---|---|---:|---:|---:|
| `citywide_30m` | 1,760 × 1,370 (native GLO-30) | 1,175,660 | 1,878 | 17.4 MB |
| `citywide_60m` | 880 × 685 | 302,653 | 1,804 | 7.8 MB |
| `citywide_120m` (A25) | 440 × 343 | 77,296 | 1,039 | 3.3 MB |

The layout matches the other grids: DEM, roughness, porosity from building coverage, infiltration, population, ward id, building/road/arc/shelter cell indices, reservoir inflow cells and the sea-boundary mask. The 30 m grid covers the whole CMA boundary.

## Dec 2015 replay, 48 h, 30-minute frames, GPU (RTX 3050 Laptop, 4 GB, CUDA graph)

| | Citywide 30 m | Citywide 60 m | Citywide 120 m | Focus 30 m Velachery |
|---|---:|---:|---:|---:|
| run_id | `evt-20261114T163242Z-9ddd951d` | `evt-20261115T060654Z-d9c6e4f9` | `evt-20261107T120140Z-b0df587c` (CPU) | `evt-20261107T172655Z-b8175ee2` |
| Steps (mean CFL dt) | 57,893 (2.99 s) | 25,848 (6.69 s) | 11,827 (14.6 s) | 51,801 |
| GPU solve | **568.6 s** (9.8 ms/step) | 70.0 s (2.7 ms/step) | 21.2 s (A26 benchmark) | — |
| End-to-end wall time | **599.5 s** (10.0 min) | 97.1 s | 36–43 s on GPU | — |
| Peak VRAM (torch) | **285 MB** (≈ 600 MB in `nvidia-smi` with the CUDA context) | 72 MB | 16 MB | 4 MB |
| Mass balance | 1.2e-4 | 1e-6 | 1e-6 | 8.1e-5 |
| Flooded ≥ 0.10 m | 447.8 km² | 426.1 km² | 406.7 km² | 15.3 km² (6 × 6 km) |
| Max depth | 12.41 m | 11.71 m | 7.84 m | 9.77 m |
| Buildings ≥ 0.10 m | 114,502 | 103,814 | 94,034 | 11,210 |
| People exposed | 2,226,758 | 2,023,128 | 1,793,134 | 132,830 |

- **Fits in 4 GB:** yes, with large margin. The whole 1.18 M-cell grid and its working arrays need about 0.3 GB of VRAM, so no tiling or float16 is needed.
- **Host memory:** the 97-frame depth stack and the three flow stacks (about 1.9 GB) are spilled to memory-mapped files when they exceed 256 MB (`hires.alloc_frames`). The machine had about 2 GB of free RAM.
- **Outputs:** `frames.npz` 61 MB, `flow.npz` 125 MB.

**Citywide 30 m against the Velachery 30 m focus run.** Over the focus window (36,124 cells, same 30 m lattice):
- flooded area 13.8 km² citywide against 15.3 km² nested;
- maximum depth 9.49 m against 9.77 m;
- flooded IoU 0.89, peak-depth correlation 0.90, mean absolute difference 0.16 m.

The focus run's edges come from the 120 m parent, which accounts for the difference.

**Resolution effect.** Finer grids resolve narrow channels and depressions, so flooded area grows (+10% from 120 m to 30 m) and maximum depth rises. Cells deeper than 3 m go from 479 at 120 m to 7,010 at 30 m: GLO-30 surface pits and burned channels that coarser grids average out. Ward risk saturates more at 30 m (191 severe wards against 161), because the classes were tuned on 120 m.

## Live mode (one cycle must finish well within 3 h)

| Grid, 72 h forecast | GPU | CPU (NumPy, 8 threads) |
|---|---:|---:|
| 30 m | ≈ 14–15 min (estimated from 9.8 ms/step × 1.5 × 57,893 steps) | ≈ 75–90 min (51 ms/step, measured on 30 simulated minutes) |
| 60 m | ≈ 2.5 min | ≈ 9 min (13.9 ms/step) |
| 120 m | 18.3 s (A28 measured) | 154.6 s (A28 measured) |

**Recommendation:** citywide 30 m is feasible for live mode on the GPU, at about 15 minutes per 3-hour cycle. A 60 m-plus-urban-core hybrid is not needed. Use 60 m as the CPU fallback when CUDA is unavailable, to keep refreshes responsive; 30 m on CPU also fits in 3 h, but with less headroom.

## Usage

```python
run_scenario(static_root, runs_root, mode="event", event_key="2015-12-01", duration_hours=48, citywide_cell_m=30, device="cuda")
# also mode="what_if" / "custom" / "forecast" with reservoir_snapshot=... (A28 coupling unchanged)
```

The CLI flag is `--cell-m 30|60|90|120`. Focus runs and the 120/90 m paths are unchanged.

**Tests:** `tests/flood_engine/test_a30_citywide30.py`. The spill path is checked identical to the in-RAM path on CPU and GPU, the spill folder is removed after a run, and grid selection is checked.

## Limitations

- The DEM is a surface model with no drains, so 30 m exposes more DEM pits (local depths of 10 m or more).
- Ward risk classes need retuning for 30 m.
- The 72 h live times are estimates from the 48 h measurement; actual times depend on forecast rain.
