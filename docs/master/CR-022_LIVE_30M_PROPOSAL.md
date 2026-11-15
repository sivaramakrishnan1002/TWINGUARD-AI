# CR-022 — Live forecast mode at citywide 30 m (proposal)

**Status:** proposed by the Integrator on 2026-11-15. **Awaiting the owner's decision** (or the coordinator's, under the owner's "run by your order" delegation of OD-2026-11-10). If approved, it amends CR-021, which set the live run at 72 h citywide **120 m**. Nothing changes until it is approved.

## Evidence (A30, commit f525c43; `pipelines/a25_hires/A30_CITYWIDE_30M.md`)

| | 120 m (current live) | 60 m | 30 m |
|---|---|---|---|
| Grid | 440 × 343 | 880 × 685 | 1,760 × 1,370 (1.18 M active cells) |
| Dec 2015 48 h on GPU, end to end | — | about 97 s | **600 s** |
| Peak VRAM | 16 MB | 72 MB | 285 MB (about 600 MB with CUDA context) — fits 4 GB |
| 72 h live cycle, estimated | 18.3 s GPU / 154.6 s CPU | about 9 min on CPU | **about 15 min on GPU** |
| Outputs per 48 h run | — | — | `frames.npz` 61 MB + `flow.npz` 125 MB |

## Proposal

1. **Live resolution:** live cycles run at citywide **30 m on the GPU**. They fall back automatically to **60 m on CPU** when CUDA is unavailable or fails. Record which grid was used in `SimulationRun.grid` and `Provenance.device`. The 120 m grid stays the fallback of last resort.
2. **Schedule:** the 3 h cycle and the manual-refresh limit (600 s) are unchanged. A 15 min cycle leaves a wide margin and the no-overlap lock already exists. A manual refresh during a running cycle still returns `already_running`.
3. **Delivery:** the UI fetches 30 m frames through the B59 binary and tile operations (`depth.bin`/`flow.bin` with bbox and stride, or tiles). The JSON `/depth` at 30 m stays available but is not used by the map.
4. **Disk:** 16 retained live runs at 30 m are about 16 × (61 + 125) MB × 1.5 for 72 h ≈ **4.5 GB**. Reduce `keep_last` to **8** at 30 m (about 2.2 GB, one day), or keep 16 if the owner accepts about 4.5 GB. Lane B must measure the real 72 h sizes.

## Points to check before approval

- **Max depth 12.4 m at 30 m (against 7.8 m at 120 m).** The finer grid resolves more pits and channels. Lane A should confirm the deepest cells are real channel or tank beds, not DEM artefacts, before the UI colours them as flood.
- **GPU contention.** A 15 min live cycle can delay user-triggered what-if runs on the single persistent GPU worker. Queue rules apply, and the UI should show "live cycle running".

## Tasks if approved

- **B61 (Lane B):** a scheduler option `TWINGUARD_V3_LIVE_CELL_M=30` with the GPU-to-60 m CPU fallback, retention by size, tests, and a packaged check.
- **A31 (Lane A, small):** a sanity check of the deepest 30 m cells (top 0.1 %) against land cover and water bodies.
- **B60** (UI) consumes the result unchanged.
