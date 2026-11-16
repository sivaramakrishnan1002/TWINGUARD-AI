# B61: 30 m live measurement (CR-022 condition a)

**Result:** condition (a) passes on `citywide_30m_v2`. The live default is still 120 m. The flip waits for condition (c): the A31/A32 display mask and the 3 m colour cap must be in the UI that displays live runs (B60).

## Method

- `tests/e2e/b61_live_30m_cycle.py --grid v2` runs one real `LiveScheduler` cycle. It goes through forecast → reservoir → engine → publish, in-process, on CUDA, in the isolated store `data/features/v3/runs_b61`.
- **Inputs:** the newest Open-Meteo snapshot and the CFM-DSS snapshot from the :8000 live store, so the cycle makes no upstream call. The clock is pinned to the snapshot time.
- **Schema check:** after the cycle, every `/v3` output of the run is fetched and checked against C4 v3.

## Results

| | v2 (evidence for CR-022) | v1 (reference) |
|---|---|---|
| Run | `sim-20261116T055317Z-56b6bc85` | `sim-20261116T053424Z-6a57c295` |
| Grid | `citywide_30m_v2` (A31-PITFILL-v1), 1,760 × 1,370 | `citywide_30m` |
| Cycle wall time (3 h budget = 10,800 s) | 707.5 s | 739.1 s |
| Engine solve / post-processing | 640.8 s / 40.3 s | 673.8 s / 22.8 s |
| Mass balance (relative) | 2e-6 | 3e-6 |
| VRAM: engine peak / whole GPU | 294 MB / 1,604 MiB | 294 MB / 1,647 MiB |
| /v3 outputs schema-valid | 27 / 27 | 27 / 27 |
| Frames / max depth | 145 / 3.06 m | 145 / 2.98 m |
| Disk per run | 2.88 GB | 2.87 GB |
| Other GPU load | headless Chrome rasteriser (~24 %), no simulation job | first ~8 s overlapped :8000's catch-up cycle |

## Storage

Most of the 2.88 GB per run is uncompressed serving data:

- `depth_cm.npy`: 0.70 GB;
- `flow_u/v/wse.npy`: 2.1 GB, built on the first flow request;
- the engine's compressed outputs: 63 MB.

Retention keeps frames and flow only for the newest 4 live runs (3005ffe), so 30 m live needs about 11.5 GB. Older live runs keep the run document and summary.

## CR-022 conditions

- **(a) Measured 72 h 30 m live run:** PASS. Evidence in `B61_LIVE_30M_EVIDENCE_v2.json`.
- **(b) A31 GO:** met (0e2e241).
- **(c) Mask and 3 m cap in the UI:** not yet. B60 is running.

These are also in place:

- user runs go before live cycles (3005ffe);
- the 60 m CPU fallback (3037909);
- the per-grid mask: v1 from A31, v2 from A32 (eb58e97, 01439a5).

**Flip:** a separate commit will set `TWINGUARD_V3_LIVE_CELL_M` to default 30, with grid v2 already the default.

**Before the flip:** run 30 m live with `start_live.ps1 -Background -LiveCellM 30`.
