# CR-023 — Extra forecast-model members on live runs

**Decision: APPROVED 2026-11-17 (OD-2026-11-17)** by the coordinator ("General") under the owner's delegation. Owner's words: "do as your wish i need to finish it all properly". Lower priority: it runs after B65 (flaky tests), B64 (UI follow-ups) and B66 (spread).

## Background

Live runs are driven by ECMWF IFS alone. UKMO 10 km and ICON global are fetched and then discarded (Lane B finding, 2026-11-17). On the first 30 m live run (`sim-20261117T041149Z-87b2db92`; 260 km² flooded, 1.47 M people exposed) the models disagreed strongly. The coordinator's direct check at Open-Meteo gave ECMWF about 150 mm and ICON 0 mm for 17–20 Nov. B66 shows the *rainfall* spread; CR-023 adds *flood* members, so the disagreement is visible in depth and extent too.

## Scope

- **Members:** in each live cycle, besides the deterministic ECMWF 30 m run, run **two extra members at 60 m** on CUDA. One uses the driest model of those fetched and one the median model, chosen from the B66 spread (`domain_mean_total_mm`). If fewer than 3 models are usable, run what exists and record why.
- **Budget:** a whole cycle must stay **≤ 30 min**; about 21 min is estimated (Lane B, +6 min). If a cycle would exceed it, skip members, never the headline run, and record the skip.
- **Labelling:** each member is clearly labelled with its model, grid (60 m) and role (driest / median). Members are never shown as observed and never replace the headline.
- **Headline:** the **deterministic ECMWF 30 m run stays the headline** live run, for the map, `/v3/live/latest` and alerts. Members are context for uncertainty.
- **Upstream calls:** the Open-Meteo budget is unchanged. Members reuse the snapshot already fetched; no extra upstream calls.
- **Contract:** additive and drafted first. For example, `SimulationRun.live.members[]` = {run_id, model, label, role, cell_size_m 60, grid_version, summary (max depth, flooded km², exposed)}, plus the corresponding `LiveLatest` fields. Members stay addressable through the existing `/v3/simulations/{run_id}/*` operations. Lane B sends the draft to the Integrator before mounting.
- **Retention:** member runs follow CR-022 retention (B63 caches) and are pruned with their live cycle.

## Tasks

- **B68 (Lane B):** member runs in the live scheduler, the contract draft first, tests, and one measured cycle (≤ 30 min, VRAM within 4 GB).
- **B67 (UI):** the B66 spread banner, and later the member display (B68). The banner comes first, after B64.

## Implemented (2026-11-17)

B66 (7de9f4f) and B68 (6427515, 80a068a) were observed on the real `:8000` cycle of 10:27–10:39Z. Evidence: `docs/trackb/B68_LIVE_MEMBERS_EVIDENCE.json`.
- **Cycle:** 744 s against the 1,800 s budget. Headline: ECMWF 30 m v2, 643 s, 294 MB VRAM. Median member: ICON 60 m, 101 s, 74 MB. Whole-GPU peak 509 MiB.
- **Spread:** all three models 0.0 mm (agree). ECMWF's earlier wet forecast had been replaced upstream.

**Caveats:**
- The driest member was skipped on an all-zero tie because of name ordering. This is fixed in 80a068a with a regression test, but a two-member real cycle has not yet been observed; it needs the next `:8000` restart.
- The "disagree" banner path is proven by tests only so far.
