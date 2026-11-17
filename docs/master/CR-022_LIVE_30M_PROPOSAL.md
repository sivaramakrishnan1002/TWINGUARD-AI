# CR-022 — Live forecast mode at citywide 30 m (proposal)

**Status: APPROVED 2026-11-15 (OD-2026-11-15)** by the coordinator under the owner's delegation ("do the best decision and run"), with the four conditions in the decision record below.

*Original proposal text follows.* If approved, it amends CR-021, which set the live run at 72 h citywide **120 m**. Nothing changes until it is approved.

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

## Decision record (2026-11-15, confirmed directly by the coordinator)

**Decision-maker:** the coordinator ("General"), acting on the owner's delegation. The owner's words: "do the best decision and run". The owner has repeatedly delegated technical ordering and decisions ("choose yourself the best decision", "run by your order"). **CR-022 is APPROVED** with these conditions (they supersede the Integrator's provisional terms recorded earlier the same day):

1. A **60 m CPU fallback** (120 m as last resort).
2. **Size-based retention:** large derived files (frames, flow, binary or tile caches) are kept only for the **newest 4 live runs**. Older live runs keep their summary and run document.
3. **User-submitted runs take priority** over a scheduled live cycle.
4. **One measured 72 h, 30 m live run must pass** before the default flips. Pass means within the 3 h cycle (about 15 min expected, about 8 %), mass balance ≤ 1 %, VRAM within 4 GB, and all /v3 outputs schema-valid.

**Additional Integrator gate (the coordinator may waive it):** A31's check of the deepest 30 m cells (max 12.4 m against 7.8 m) returns GO, so that DEM artefacts are not drawn as flood.

The Open-Meteo budget is unchanged. Live mode stays at 120 m until condition 4 (and A31, unless waived) passes. Tasks: A31 (Lane A) and B61 (Lane B). Contract: `SimulationRequest.cell_m` and the `LiveStatus` cell-size fields are recorded (additive).

## A31 result (2026-11-15)

**GO** (commit 0e2e241; `pipelines/a25_hires/A31_DEEP_CELLS.md`), on condition that the UI applies the A31 display mask and a 3 m colour cap. The deep tail is mostly real water: channels 50 %, water bodies 28 %, quarries 1.5 %. DEM artefacts are about 10 %. The 12.41 m maximum is an unnamed OSM quarry polygon (the earlier "Pallavaram" label was a guess; corrected by A31 follow-up dc15f1b), and real-land depth p99 is 2.11 m.

The default flip now needs all three of:
1. the measured 72 h, 30 m run (condition 4);
2. A31 GO (met);
3. the mask and cap present in the UI that shows live runs (B60). B61 serves the mask through an additive contract operation, drafted first.

Lane A's stats-exclusion rule and the pit-filled `citywide_30m_v2` bundle are proposals only and are not blockers.

## A31 follow-up and grid choice (2026-11-16)

**A31 follow-up (dc15f1b, within A31):**
- The top-20 deepest locations are now named. The 12.41 m maximum is an unnamed OSM quarry polygon.
- New grid **`citywide_30m_v2`** (rule `A31-PITFILL-v1`): non-water cells at least 2 m below their 7 × 7 median are raised to median − 0.5 m (15,088 cells). Water bodies, channels and quarries are protected. v1, its runs, `shared/` and the manifest are unchanged.
- **Dec 2015 48 h on v2** (`evt-20261115T110348Z-6e1c8924`): 593 s on GPU, 285 MB VRAM, mass balance 1.3e-4. DEM artefacts in the deepest 0.1 % fall from 119 to 11 (maximum 9.49 → 5.39 m); former artefact cells ≥ 3 m fall from 931 to 132; flooded area 447.8 → 449.5 km².

**Decision (the coordinator, under the owner's delegation; the Integrator concurs):**
- **Grid:** `citywide_30m_v2` is the 30 m grid for **live mode** and the **default 30 m replay**. v1 stays available and selectable, with all its runs preserved.
- **GO:** A31's GO stands.
- **Display:** the display mask and the 3 m colour cap still apply. For v2 runs the UI must use a **v2 display mask**, because the DEM-artefact class changes after pit filling; classes 1–3 are the same.
- **Follow-ups:**
  - **A32 (Lane A):** the v2 display mask.
  - **B61 (Lane B):** a per-run grid choice in the contract (draft first), serving the mask for the grid actually used, and flipping the live default to 30 m v2 under the existing conditions.

## Gate status (2026-11-16)

- **(a) Measured 72 h, 30 m run: PASS, on v2.**
  - Run `sim-20261116T055317Z-56b6bc85` (`citywide_30m_v2`), in an isolated store with zero upstream calls and no overlapping simulation.
  - Cycle wall 707.5 s against the 10,800 s budget; mass balance 2e-6; engine VRAM peak 294 MB (whole GPU 1,604 MiB).
  - 27/27 /v3 outputs are schema-valid; no Google key.
  - Evidence: `docs/trackb/B61_LIVE_30M_EVIDENCE_v2.json`. The v1 run also passed (`_v1.json`).
- **(b) A31 GO:** met (0e2e241). The v2 mask (A32, 57e6151) is served per grid (B61, 01439a5).
- **(c) Mask and 3 m cap in the UI that shows live runs:** **not met.** B60 is running and its mask work is uncommitted.
- **Flip:** Lane B makes it as one separate commit naming the evidence once (c) lands. The live default then becomes 30 m on grid v2.
- **Storage note:** each 30 m live run is about 2.88 GB. Almost all of that is uncompressed serving caches (depth_cm 0.70 GB plus flow_u/v/wse 2.1 GB); the engine's own outputs are 63 MB. Newest-4 retention therefore holds about 11.5 GB. The D: drive has 96 GB free, so this fits. Compressing or trimming the caches is a recommended but non-blocking improvement.

**(c) met 2026-11-16:** B60 (cee0441) applies the per-grid A31/A32 display mask and the 3 m colour cap in the UI that shows live runs. All three conditions are now met, and B62 (the flip) is ready for Lane B.

## Implemented (2026-11-17)

B62 (70f5930) sets the live default to 30 m on `citywide_30m_v2` (CUDA), with the 60 m CPU fallback. On `:8000` the first 30 m v2 live cycle, `sim-20261117T041149Z-87b2db92`, took 14 min 37 s on CUDA with no fallback, published 145 frames, applied A28 and reported no error. `/v3/live/status` reports 30 / v2 / 60.

B63 (3347f73) compresses the serving caches with no change to any response (byte-identical by sha256). A 72 h 30 m live run now takes about 64 MB, and newest-4 retention about 255 MB.

Caveat: the live and cache tests are intermittently flaky in full-suite runs ("live run missing"). The Integrator reproduced it, and B65 is registered to fix it.
