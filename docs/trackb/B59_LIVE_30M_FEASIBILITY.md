# B59 — Live mode at 30 m citywide: feasibility and proposal

**Lane B, 2026-11-15.** This is input for an Integrator decision (a CR is needed before live mode changes). Live mode stays at 120 m until then.

## Measured

| Run | Grid | Device | Wall time | Solve | Notes |
|---|---|---|---|---|---|
| A30 `evt-20261114T163242Z-9ddd951d` (Lane A) | 30 m citywide, 48 h | cuda:0, CUDA graph | 599.5 s | 568.6 s (57,893 steps, 9.8 ms/step) | Peak VRAM 285 MB (torch); mass balance 1.2e-4 |
| A30 `evt-20261115T060654Z-d9c6e4f9` (Lane A) | 60 m citywide, 48 h | cuda:0 | 97.1 s | 70.0 s (25,848 steps) | 72 MB VRAM |
| **B59 through `/v3`** `evt-20261115T061300Z-37889c9e` | 30 m citywide, 24 h (1,760 × 1,370, 49 frames) | cuda, no fallback | **235 s** | 206 s; init 5.5 s; post-processing 12.8 s | All endpoints answered (below) |
| Live today (CR-021) | 120 m citywide, 72 h | cuda, persistent worker | 17 s warm | about 9 s | — |

Endpoint timings on the 30 m `/v3` run:
- `depth.bin` full frame: 189 ms
- tile index: 23 ms
- depth tile: 10 ms
- flow tile: 13 ms
- `/wards`: 181 ms
- `/shelters`: 1.5 s
- `/roads` (bbox): 250 ms
- `/routes`: found
- `/incidents`: 3.4 s
- `flow.bin`: 3.8 s on first access (one-time sidecar conversion), then tens of ms

## Cost of a 72 h live cycle at 30 m (every 3 h)

| Item | GPU (RTX 3050) | CPU fallback |
|---|---|---|
| Engine wall time | about 14–15 min (1.5 × the 48 h steps); 72 h is not yet measured | 75–90 min at 30 m: **not viable**. 60 m: about 9 min |
| Share of the 3 h cycle | about 8 % | — |
| Disk per run | depth stack (uint16) about 700 MB + engine frames about 90 MB + flow about 190 MB; flow planes add about 2.1 GB once flow is first requested | same |
| Disk for the 16 kept live runs | about 16 GB, rising to about 49 GB if flow is opened on every run (103 GB free) | — |
| Open-Meteo | unchanged, about 297 calls per cycle (same lattice) | — |
| Queue effect | one 15-min engine slot every 3 h. User runs submitted meanwhile wait (single run queue, one GPU job). | — |

## Proposal

**Feasible: run the live cycle at 30 m citywide on the GPU.** This agrees with Lane A's recommendation. It needs four conditions, to be agreed in a CR:

1. **CPU fallback at 60 m.** When CUDA is unavailable, or a CUDA run falls back, the live cycle runs at 60 m (about 9 min), never 30 m on CPU (75–90 min).
2. **Retention by size.** Keep the last 16 live runs as now. Beyond the newest 4, drop the large derived files (`depth_cm.npy`, `flow_*.npy`); they are rebuilt from the engine output on next access. That keeps live storage at about 6 GB instead of 16–49 GB.
3. **User runs first.** When user runs are queued, the scheduled live cycle waits (up to 30 min) instead of starting, so interactive what-if and event runs are not blocked behind a 15-min live run.
4. **Measure 72 h once.** Run one real 72 h 30 m cycle on the GPU before switching, and record wall time, VRAM and disk.

**Alternative, if the owner prefers responsiveness:** a 60 m live cycle (about 2–3 min on GPU) with 30 m runs on demand.

## Observation for the UI and incidents

At 30 m, generated incidents now use fixed 120 m blocks, so their thresholds keep the ground meaning they had at 120 m (commit after 55b782e). Even so, the 30 m model shows many more flooded blocks than the 120 m model shows flooded cells: 13,701 against 2,348 building-flooding incidents for the Dec 2015 24 h run. This is a real resolution effect, not an encoding artefact. The response is 4.5 MB of JSON. Suggestion for the UI: on fine-grid runs, default the incident layer to `min_severity=warning` and load markers by viewport.
