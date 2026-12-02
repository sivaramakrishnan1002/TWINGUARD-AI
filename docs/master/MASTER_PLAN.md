# TwinGuard master plan

## Vision and locked stack

Build an auditable flood digital twin for the Chennai Metropolitan Area. Current evidence uses the provisional older CMA boundary (about 1,187 km²). The repository's stack is authoritative: Python pipelines, PostgreSQL 18.6/PostGIS 3.6.2, FastAPI AI-service, Docker Compose; UI uses React/TypeScript/Tailwind/MapLibre and Java 21/Spring Boot. Maven tests and the locked-dependency frontend build have recorded passing evidence; business API/data integration remains gated by task completion and service readiness.

<!-- CURRENT STATE START -->

## Current coordinated state (generated)

- G0: `ready`; C1-C8: frozen at v0.
- Gate status: G0 `ready` ([report](GATE_G0_REPORT.md)); G1 `ready` ([report](GATE_G1_REPORT.md)); G2 `ready` ([report](GATE_G2_REPORT.md)); G3 `ready` ([report](GATE_G3_REPORT.md)); G4 `ready` ([report](GATE_G4_REPORT.md)); G5 `ready` ([report](GATE_G5_REPORT.md)); G6 `ready` ([report](GATE_G6_REPORT.md)); G7 `merged_into_G9`; G8 `merged_into_G9`; G9 `not_started`.
- Running tasks: B82, A41, B93, B101, I32.
- Selector-ready tasks: A: A44, A46, A50; B: B86, B89, B92, B97, B104, B109, B110, B111; I: none.

<!-- CURRENT STATE END -->

## Contributions and hypotheses

| ID | Intended contribution | Hypothesis |
|---|---|---|
| C1 | SAR-aware flood extent and depth uncertainty | H1: SAR features improve flood extent over static terrain/context features. |
| C2 | Rainfall and reservoir forecast | H2: hydrology and reservoir context improve forecast skill. |
| C3 | Impact, routing and shelter decisions | H3: time-varying depth improves safe routing and shelter ranking. |
| C4 | Integrated, uncertainty-aware digital twin | H4: uncertainty propagation improves decision reliability; H5: counterfactual decisions are more robust. |

These are proposed tests, not findings. Track B has no observed release decisions; daily storage data ends Dec 2020 per its report. Claims remain provisional until preregistered evaluation and independent events.

## Lanes

| Lane | Scope | Current evidence |
|---|---|---|
| A | labels, depth, forecasting, simulation, impact, routing, decisions, experiments and CR-006 visualization data | A01-A20 completion evidence is recorded; no Lane A task is currently running. |
| B | reservoir/replay platform, twin integration, AI/API services and product UI | G0 is ready. B08, B11, B17, B18, B21-B26 are complete with their recorded evidence/caveats. C9 remains proposed and unfrozen. B13 remains blocked pending a distinct mounted backend/UI historical REPLAY slice beyond B9 and B18/I08. B27 is blocked pending I21, CR-011 owner approval and verified date-only fixture evidence. No live operation is implied. |
| I | contracts, shared files, gates, API projections and release integration | G0 is formally ready; C1-C8 are frozen at v0. I16/CR-009, I17, I19/CR-010 and I20 completed. I21 is ready to review the proposed B13 C4 v2 API/change control. I08 completed with caveats; C9 remains proposed and unfrozen. I04 is blocked_manual pending the recorded release/tag and backup decisions. |

## Task catalogue

| ID | Task | Lane | Depends on | Status |
|---|---|---|---|---|
| F1–F12 | Foundation phases 1–9 and tools | I | — | See STATE.json; F7–F12 caveats recorded. |
| A01–A20 | Batch 1, Batch 2 and science roadmap | A | As specified in STATE.json and lane spec | See generated task catalogue below. |
| B01–B27 | Track B and product platform | B | As specified in STATE.json and Track B spec | See generated task catalogue below. |
| I01–I21 | Gate checks, requirements, contract versioning, release, CR-006, CR-008, CR-009/010, CR-011 and API projection coordination | I | See STATE.json | See generated task catalogue below. |
| M1–M8 | Human actions | M | External/manual | Listed in NEXT.md. |

## Gate calendar (relative to project day 1)

| Gate | Target | Required outcome |
|---|---:|---|
| G0 | day 2 | Contracts frozen and versions/evidence recorded. |
| G1 | day 6–10 | Accepted labels and depth contract. |
| G2 | day 10–12 | Models and risk map. |
| G3 | day 12–15 | Track B replay connected to twin. |
| G4 | day 22–25 | Forecast-to-shelter API. |
| G5 | day 28–32 | End-to-end replay test: archived input -> engine -> /v3 -> packaged UI (CR-020). |
| G6 | day 34–38 | Validation, docs and v1.0 release. |

Gate days are planning targets, not calendar commitments. No gate is declared passed without evidence and checks in GATES.md.

## Lane reports outside `docs/`

Some lane reports live with their owned code, because their lanes do not own `docs/`:

- **A25** high-resolution flood engine (120/90 m citywide, 30 m focus; commit a4b2cbc): [pipelines/a25_hires/REPORT.md](../../pipelines/a25_hires/REPORT.md)
- **A27** per-frame flow velocity and water-surface export (engine 2.1.0 `flow.npz`; commit b90c0c6): [pipelines/a25_hires/A27_FLOW.md](../../pipelines/a25_hires/A27_FLOW.md)
- **A28** live reservoir coupling rule A28-RES-STORAGE-v1 (ASSUMPTION; commit bf50c38): [pipelines/a25_hires/A28_RESERVOIR_COUPLING.md](../../pipelines/a25_hires/A28_RESERVOIR_COUPLING.md)
- **A30** citywide 30 m and 60 m grids (commit f525c43): [pipelines/a25_hires/A30_CITYWIDE_30M.md](../../pipelines/a25_hires/A30_CITYWIDE_30M.md)
- **A31** deepest 30 m cells check, GO with display mask (commit 0e2e241): [pipelines/a25_hires/A31_DEEP_CELLS.md](../../pipelines/a25_hires/A31_DEEP_CELLS.md)
- **A26** optional CUDA flood-engine backend (2.25-3.67x on the RTX 3050; commit 887d089): [docs/FLOOD_ENGINE_GPU_BENCHMARK.md](../FLOOD_ENGINE_GPU_BENCHMARK.md)
- **G5** scope revised to the product pipeline: [CR-020](CR-020_G5_PRODUCT_PIPELINE_REPLAY.md), [reassessment](G5_REASSESSMENT_2026-11-08.md)


<!-- TASK TABLE START -->

| ID | Task | Lane | Depends on | Status |
|---|---|---|---|---|
| F1 | Phase 1 research | I | — | done |
| F2 | Phase 2 collection | I | — | done |
| F3 | Phase 3 features/fix-up | I | — | done |
| F4 | Phase 4 alignment/cell table | I | — | done |
| F5 | Phase 5 DB/migrations 001-012 | I | — | done |
| F6 | Phase 6 views/vector tiles | I | — | done |
| F7 | Phase 7 twin/API/AI/design | I | — | done_with_caveats |
| F8 | Docker clone | I | — | done_with_caveats |
| F9 | Handbook v1 | I | — | done_with_caveats |
| F10 | Tools setup | I | — | done_with_caveats |
| F11 | Phase 8 SAR pilot | I | — | done_with_caveats |
| F12 | Phase 9 pilot | I | — | done_with_caveats |
| A01 | Label rework T1-T5 | A | — | done_with_caveats |
| A02 | Depth fields T6 | A | A01 | done_with_caveats |
| A03 | Phase 10 without out-of-event validation | A | A03b, A03c, A04b | done_with_caveats |
| A03b | SAR diagnostic, Label Strategy V2, PDF georeferencing prep and digitised-label loader | A | A01, A02, A04b | done_with_caveats |
| A03c | Depth uncertainty scenarios and probabilistic depth classes | A | A02, A04b | done_with_caveats |
| A04 | Phase 9b model upgrade | A | A01 | done_with_caveats |
| A04b | Phase 9C: urban label censoring, independent point validation, spatial conformal fix | A | A04 | done_with_caveats |
| A04c | Phase 9C urban physical susceptibility layer | A | A04b | done_with_caveats |
| A03d | GeoPDF map labels and 2023 out-of-event check | A | A03b, A04b | done_with_caveats |
| A04d | Calibrated SAR candidate labels (diagnostic acceptance gate) | A | A03b, A04b | done_with_caveats |
| A05 | Phase 11 forecast and hindcast wrapper | A | A06 | done_with_caveats |
| A06 | Phase 12 local-inertial shallow-water simulation | A | A02, A04c, A03d | done_with_caveats |
| A07 | Phase 13 ensemble impact analysis | A | A05, A06, A02 | done_with_caveats |
| A08 | Time-dependent flood-aware routing graph | A | A07 | done_with_caveats |
| A09 | Phase 15 routing decision comparison | A | A05, A08 | done_with_caveats |
| A10 | Phase 16 shelter allocation | A | A07, A08, A09 | done_with_caveats |
| A11 | Phase 17 descriptive hazard, exposure, and access-loss layers (no vulnerability ranking) | A | A07, A10 | done_with_caveats |
| A12 | Phase 18 explainability and parameter sensitivity | A | A04, A04d, A06 | done_with_caveats |
| A13 | Phase 22 decision lab and H2–H5 experiments | A | A05, A09, A10, A11, A12 | done_with_caveats |
| A14 | Phases 19-21 experiments | A | A01, A03d, A04, A04d, A05 | done_with_caveats |
| A15 | Phase 25 validation | A | A05, A06, A09 | done_with_caveats |
| A16 | MLflow | A | — | done_with_caveats |
| A17 | Paper/report | A | A15 | done_with_caveats |
| B01 | Track B Part 1 | B | — | done_with_caveats |
| B02 | Streaming/monitoring B6-B10 | B | B01, M1 | done_with_caveats |
| B03 | Twin link/API | B | B01 | done_with_caveats |
| B04 | UI-1 | B | M3 | done_with_caveats |
| B05 | UI-2 | B | B04 | done_with_caveats |
| B06 | UI-3 | B | B05, B03 | done_with_caveats |
| B07 | UI-4 | B | B06, A07, A09, B15, I05 | done_with_caveats |
| B08 | AI real endpoints | B | A05, A07, A09, A13, B15, B16, I05, I13, I14 | done_with_caveats |
| B09 | Spring gateway | B | M2 | done_with_caveats |
| B10 | Monitoring and CI | B | B02 | done_with_caveats |
| B11 | Full-stack packaging | B | B04, B08, B09 | done_with_caveats |
| B12 | Docs | B | — | done |
| B13 | E2E scenario: packaged replay -> engine -> /v3 -> UI (G5, CR-020) | B | B02, B03, B04, B05, B06, B07, B08, B09, B11, B15, I05, B18, I21, B27, B28, I22, A25, A27, B47, B49 | done_with_caveats |
| B14 | Professional live-ready UI redesign (design-only) | B | — | done_with_caveats |
| I01 | Gate checks | I | — | done_with_caveats |
| I02 | Requirements merge | I | B01 | done_with_caveats |
| I03 | Contract versioning | I | — | done_with_caveats |
| I04 | Release/backups | I | I01 | done |
| M1 | Pull Track B Docker images | M | — | done |
| M2 | Install Maven | M | — | done |
| M3 | Approve UI npm/network | M | — | done_with_caveats |
| M4 | Create GitHub repo/push | M | — | blocked_manual |
| M5 | Install MLflow | M | — | done_with_caveats |
| M6 | Optional PDF georeferencing | M | — | parked |
| M7 | Census/licence checks | M | — | done_with_caveats |
| M8 | Mentor review dates | M | — | parked |
| I05 | Reconcile OpenAPI projections with C4-C8 evidence | I | A07, A09, B02, B15, I06, B16 | done_with_caveats |
| A18 | C1 T6 GeoTIFF metadata conformance repair | A | A02 | done_with_caveats |
| A19 | C2 accepted-label GeoJSON export and serialization tests | A | A01 | done_with_caveats |
| B15 | Align route and impact DTOs to completed C7/C8 outputs | B | A07, A09, B02, B16 | done_with_caveats |
| I06 | Publish C5 Layer catalogue OpenAPI projection | I | B02 | done_with_caveats |
| B16 | Repair and verify C4/C5 service DTO and catalogue serialization | B | B02, I06 | done_with_caveats |
| A20 | 3D flood scenario time-series and visualization readiness | A | A15 | done_with_caveats |
| I07 | Define post-G0 3D scenario display contract | I | A20, I05 | done_with_caveats |
| B17 | Serve versioned flood scenario visualization assets | B | A20, I07, B08, B09, B15 | done_with_caveats |
| B18 | 3D flood scenario timeline and map visualization | B | B17, B05, B06, B07, B14, B21, I19, B23, B24, I20 | done_with_caveats |
| I08 | End-to-end acceptance for 3D flood scenario replay | I | A20, I07, B17, B18 | done_with_caveats |
| B19 | Preserve date-only reservoir time semantics through replay and persistence | B | B02, B03 | done_with_caveats |
| I09 | Reconcile C3 date-only timestamp contract and gate evidence | I | B19, I01 | done_with_caveats |
| I10 | Apply approved C3 date-only contract policy and gate evidence | I | B19, I09 | done_with_caveats |
| B20 | Verify isolated PostgreSQL persistence compatibility for C3 date-only records | B | B03, B19 | done_with_caveats |
| I11 | Reconcile C3 persistence compatibility evidence after B20 | I | B20, I10 | done_with_caveats |
| I12 | Final G0 evidence reassessment and gate closure | I | A07, A09, A13, A16, A18, A19, B02, B09, B15, B16, B20, I01, I05, I06, I11, M5 | done_with_caveats |
| I13 | Reconcile root and Lane A dependency pins for the G0 gate | I | I02, A16, M5 | done_with_caveats |
| I14 | CR-008: reconcile B08 artifact selectors under change control | I | A07, A09, B15, I05 | done_with_caveats |
| I15 | Reconcile OpenAPI runtime annotations after B08 | I | B08, I14, I05 | done_with_caveats |
| I16 | CR-009 C9 read-only route activation change-control review | I | I07, B17 | done_with_caveats |
| B21 | Mount approved C9 read-only catalog and detail routes | B | B08, B09, B11, B17, I07, I16, I17 | done_with_caveats |
| I17 | Complete CR-009 catalog duplicate-identity response mapping | I | I16, B17 | done_with_caveats |
| B22 | Reconcile B11 packaging checks after C9 route mounts | B | B11, B21 | done |
| I18 | Define browser and raster delivery prerequisites for B18 | I | A20, I07, B17, B21, B22 | done_with_caveats |
| I19 | Project approved C9 raster delivery projection | I | I18 | done_with_caveats |
| B23 | Serve exact A20 scenario GeoTIFF assets read-only | B | A20, I18, I19, B17, B21, B22 | done_with_caveats |
| B24 | Allow the packaged B18 UI origin to read approved AI scenario assets | B | B21, B22, B23 | done_with_caveats |
| I20 | Reconcile C9 raster runtime projection after package verification | I | I19, B24 | done_with_caveats |
| B25 | Repair AI image Rasterio libexpat runtime dependency | B | B11, B23 | done |
| B26 | Display authoritative gate state in the packaged UI | B | B18, I08 | done_with_caveats |
| I21 | CR-011 B13 replay API and change-control review | I | B08, B09, B11, B15, B18, B19, B26, I05, I08, I20 | done_with_caveats |
| B27 | B13 source-backed date-only observation replay vertical slice | B | B08, B09, B11, B15, B18, B19, B26, I05, I08, I20, I21, B28, I22 | done_with_caveats |
| B28 | B13 source-backed date-only replay fixture evidence | B | B09, B19 | done_with_caveats |
| I22 | CR-012 API projection for date-only observation replay | I | B28, I21 | done_with_caveats |
| B29 | Frontend product experience - centralized DEMO/SIMULATED mode | B | B14, B18, B27 | done_with_caveats |
| B30 | Refine B29 frontend visual design from user reference | B | B29 | done_with_caveats |
| A21 | Evaluate three-state evidence-aware flood routing and novelty | A | A08, A09, A13, A15, A10 | done_with_caveats |
| B31 | Flood operations control-room UI refinement | B | B29, B30 | done_with_caveats |
| B32 | High-fidelity TwinGuard product UI | B | B29, B30, B31 | done_with_caveats |
| B33 | Reference-inspired flood control-room UI | B | B29, B30, B31, B32 | done_with_caveats |
| I23 | Map live-data integration flow against frozen contracts | I | — | done_with_caveats |
| B34 | Inventory live-source readiness and evidence gaps | B | — | done |
| B35 | Define fixture-only ingestion adapter and offline behavior tests | B | I23, B34 | done |
| B36 | Add explicit source and freshness states to the UI adapter boundary | B | B33, I23, B34, B35 | done_with_caveats |
| I24 | Prepare rainfall and reservoir source authorization decision package | I | I23, B34, B35, B36 | done_with_caveats |
| B37 | Professor-facing TwinGuard demo UI refinement | B | B33, B36, B18, I08, I24 | done_with_caveats |
| B38 | Verify IMD rainfall and weather source readiness | B | B34, I24 | done_with_caveats |
| B39 | Verify official Tamil Nadu reservoir source readiness | B | B34, I24 | done_with_caveats |
| B40 | Implement authorized IMD rainfall/weather connector | B | B38 | parked |
| B41 | Implement bounded public CFM-DSS reservoir snapshot connector | B | B39 | done_with_caveats |
| B42 | Prove observation-triggered recomputation through API and UI | B | B37, B40, B41 | parked |
| B43 | Connect Open-Meteo Chennai weather-model context to the product UI | B | B34, B35, B36, B37, I23, I24 | done_with_caveats |
| A22 | Assess Open-Meteo Chennai weather-model rainfall for a versioned flood run | A | A05, A06, B43 | done_with_caveats |
| A23 | Assess spatial Open-Meteo rainfall forcing over A06 domain | A | A22, A05, A06, B43 | done_with_caveats |
| I25 | Define additive CFM-DSS reservoir snapshot API projection | I | B41, I23, I24 | done_with_caveats |
| B44 | Mount read-only CFM-DSS reservoir snapshot API | B | I25, B41 | done_with_caveats |
| B45 | Connect CFM reservoir snapshots to the product UI | B | B44, B36, B37 | done_with_caveats |
| A24 | G4 repair: versioned shelter-allocation result schema and A05 forecast artifact selector evidence | A | A05, A10 | parked |
| I26 | G4 repair: CR-019 additive read-only forecast and shelter API projection | I | A24 | parked |
| B46 | G4 repair: mount read-only saved forecast and shelter-allocation endpoints | B | I26, A24, B08 | parked |
| A25 | High-resolution flood simulation for 3D (citywide 90-120 m, 30 m focus areas, buildings, wards) | A | A23, A10, A21 | done_with_caveats |
| B47 | Simulation and decision API (C4 v3) | B | B08, B44, B45 | done_with_caveats |
| B48 | Reference-design UI with Google Photorealistic 3D Tiles (7 tabs) — ui session | B | B45, B37 | done_with_caveats |
| A27 | Per-frame flow velocity and water-surface export for UI flow animation | A | A25 | done |
| A26 | Optional CUDA backend for services/flood_engine (OD-2026-11-08) | A | A25 | done |
| B49 | Serve per-frame flow (GET /v3/simulations/{run_id}/flow) | B | A27, B47 | done |
| B50 | Packaged-UI G5 screenshots (Tabs 2 and 7 on the B11 nginx package) — ui session | B | B13 | done |
| A28 | Live reservoir coupling and forecast-run checks (CR-021) | A | A25, A26, A27 | done |
| B51 | Live forecast scheduler and /v3/live endpoints (CR-021) | B | B47, B49, B44, A26 | done |
| B52 | Live-first UI: smart badge, live status, refresh and auto-switch (CR-021) - ui session | B | B51 | done |
| B53 | Round 2 verification: one full live cycle on the packaged stack (CR-021) | B | A28, B51, B52 | done_with_caveats |
| I27 | Round 2 live-stage review (CR-021) | I | B53 | done_with_caveats |
| B54 | Packaged live-UI screenshots (18_live_*) - ui session | B | B52, B53 | done |
| A29 | Round 4: final report and paper refresh (G6) | A | A17, A28, B53, I27 | done |
| B55 | Round 4: handbook refresh (architecture, user guide, runbook, attribution) | B | B53, I27 | done |
| B56 | UI performance + layout rework + e2e test - ui session | B | B54 | done_with_caveats |
| B57 | Fix 'Shelter unreachable: nan' incident titles for unnamed shelters | B | B47 | done |
| A30 | Citywide 30 m static bundle and Dec 2015 GPU run at 30 m (OD-2026-11-14) | A | A25, A26, A27, A28 | done |
| B59 | Large-grid /v3 delivery: binary/tiled depth and flow, C4 v3 draft, live-mode feasibility (OD-2026-11-14) | B | B47, B49, B51 | done_with_caveats |
| I28 | Citywide Open Buildings height export, vector tiles and 3D water prototype (General session, OD-2026-11-14) | I | — | done |
| B60 | Integrate the Mapbox 3D twin (Open Buildings heights, 3D water) into the main app on all tabs - ui session | B | A30, B59, I28 | done_with_caveats |
| A31 | Sanity check of the deepest 30 m cells (CR-022 gate) | A | A30 | done |
| B61 | Per-run cell size and 30 m live scheduler switch (CR-022) | B | B59, A30 | done_with_caveats |
| A32 | Display mask for citywide_30m_v2 (A31 follow-up) | A | A31 | done |
| B62 | CR-022 flip: live default to 30 m (grid v2) | B | B61, B60 | done |
| B63 | Shrink 30 m live serving caches (storage, CR-022 follow-up) | B | B61 | done |
| B64 | Mapbox twin follow-ups: flow particles, depth-coloured buildings, attribution, mask/cap tests - ui session | B | B60 | done |
| B65 | Harden flaky live/cache tests ('live run missing' race) | B | B62, B63 | done |
| B66 | Show forecast-model spread on live runs (LiveForecastSpread) | B | B62 | done |
| B67 | Live forecast-model disagreement banner (and later member display) - ui session | B | B64 | done |
| B68 | CR-023 extra 60 m forecast-model members on live runs | B | B65 | done |
| A33 | v1.1: final report and paper update since v1.0 | A | A32, B68, B67 | done |
| B69 | v1.1: handbook and sources update since v1.0 | B | B68, B67 | done |
| I29 | v1.1 release review and local tag | I | A33, A34, A35, B69, B70, B71, B72, B73, B74, B75, B76 | done |
| B70 | Low-end GPU and memory optimisation of the UI - ui session | B | B67, B68 | done_with_caveats |
| B71 | AI-service memory reduction (idle and live-cycle peak) | B | B67, B68 | done |
| A34 | v1.1 performance note in the final report and paper (after B70/B71) | A | A33, B70, B71, B72 | done |
| B72 | 9-tab UI redesign to the owner's reference - ui session | B | B70 | done_with_caveats |
| B73 | Handbook update for the 9-tab UI (v1.1) | B | B72, B71 | done |
| B74 | API additions for the 9-tab UI data gaps (contract-first) | B | B66, B68 | done_with_caveats |
| A35 | Measure then reduce the engine worker's 30 m peak private memory (about 4.3 GB) | A | A30, B71 | done |
| B75 | Canonical event replays (2015/2021/2023) and a /v3 run catalogue view | B | B74 | done |
| B76 | UI run pickers and baselines limited to the catalogue view - ui session | B | B75 | done |
| B77 | Run-store archive per OD-2026-11-24 (reversible; no deletes) | B | B75 | done |
| A36 | Bound products.flow_frame memory (stream large flow sidecars per frame) | A | A35 | done |
| B78 | Post-v1.1: full-resolution per-frame max depth and wet area in depth frames | B | B72 | done |
| B79 | Serve SimulationRun.frames_available / frames_removed_reason (post-v1.1) | B | — | done |
| B80 | What-if tab: handle baselines without frames, plus an e2e case (post-v1.1) - ui session | B | B79 | done |
| A37 | R1: citywide drivable road network, per-grid edge cells and road vector tiles | A | — | done |
| B81 | R1: serve citywide road states (roads.bin, road network, road tiles) and citywide routing | B | A37 | done |
| B82 | R1: citywide road states and routing in the UI - ui session | B | B81 | running |
| B83 | True per-frame max depth and wet area in the UI (B78) - ui session | B | B78 | done |
| A38 | Engine worker peak private memory below 2 GB (v1.1 limitation 3) | A | — | done |
| A39 | Validation against Sentinel-1 SAR flood extents (Dec 2015, Nov 2021, Nov 2023) | A | — | done_with_caveats |
| A40 | GPM IMERG V07 rainfall extraction via Earth Engine (events and live window) | A | — | done |
| B84 | Observed satellite rainfall (IMERG) in replays and as "observed so far" in live mode | B | A40 | done |
| B85 | Per-model forecast skill table (ECMWF, UKMO, ICON vs IMERG and Open-Meteo archive) | B | A40, A48 | done |
| B86 | Observed rainfall and forecast skill in the UI - ui session | B | B84, B85 | not_started |
| A41 | Storm-drainage sink (parameterised, ASSUMPTION), calibrated on 2015 | A | A39 | running |
| A42 | Astronomical tide boundary at the Adyar, Cooum, Ennore and Kovalam outlets | A | A41 | not_started |
| B87 | Reservoir releases: ingest CFM-DSS outflow or surplus if published, else keep the labelled A28 rule | B | — | done_with_caveats |
| A43 | v1.2 Phase 1: final report and paper update | A | A37, A38, A39, A40, A41, A42, A47, B78, B81, B82, B83, B84, B85, B86, B87, B99 | parked |
| B88 | v1.2 Phase 1: handbook update | B | A37, A38, A39, A40, A41, A42, A47, B78, B81, B82, B83, B84, B85, B86, B87, B99 | parked |
| I30 | v1.2 Phase 1 closeout (gate G7): full e2e, pytest, secret scan, docs review | I | A43, B88 | parked |
| B89 | Evacuation planner: capacity vs exposure per ward, time-dependent safe routes, evacuation order | B | B81 | ready |
| B90 | Evacuation planner in the UI - ui session | B | B89, B82 | not_started |
| B91 | Alert rule engine with an outbox and pluggable notifiers | B | — | done |
| B92 | Alert log panel in the UI - ui session | B | B91 | ready |
| B93 | Citizen flood reports: POST, local store, moderation, map layer, model comparison | B | — | running |
| B94 | Citizen reports in the UI (map layer, submit form, moderation view) - ui session | B | B93 | not_started |
| B95a | Phone layout (375 px) for the existing 9 tabs - ui session | B | — | done_with_caveats |
| B95b | Mobile field-team features at 375 px (nearest shelter, safe route, flooded roads, alerts) - ui session | B | B82, B90, B92, B95a | not_started |
| A44 | City-agnostic pipeline: Chennai constants moved into a city config | A | — | not_started |
| B96 | City config in the AI service (read config/cities/<city>.yaml) | B | A44 | not_started |
| B97 | Deployment readiness: GPU Docker image and a cloud deployment guide | B | — | ready |
| A45 | v1.2 Phase 2: final report and paper update | A | B89, B90, B91, B92, B93, B94, A44, B96, B97, I30, B95a, B95b | parked |
| B98 | v1.2 Phase 2: handbook update | B | B89, B90, B91, B92, B93, B94, A44, B96, B97, I30, B95a, B95b | parked |
| I31 | v1.2 release (gate G8): final checks, secret scan, local tag v1.2 | I | A45, B98 | parked |
| M9 | On-battery Iris Xe performance measurement | M | — | done |
| M10 | SMS / WhatsApp provider account for alert delivery (B91 adapters stay disabled until then) | M | — | parked |
| M11 | Cloud account and hosting cost decision (B97 guide) | M | — | parked |
| M12 | MoUs with GCC, TNSDMA and IMD | M | — | blocked_manual |
| M13 | Official data access: IMD station (gauge) data beyond IMERG, and WRD / CFM-DSS reservoir outflow data | M | — | blocked_manual |
| M14 | CFM-DSS outflow: allow a once-daily read of the dashboard history route, and confirm what 'Total Outflow' means | M | — | parked |
| A46 | Optional: Dec 2023 extent check with cloud-screened Sentinel-2 MNDWI (labelled, not SAR) | A | A39 | not_started |
| A47 | New 72 h Dec 2023 canonical replay on citywide_30m_v2 (OD-2026-11-29c) | A | A40 | done |
| B99 | Switch the 2023 canonical to the A47 72 h run; label 2ea578e2 superseded (OD-2026-11-29c) | B | A47 | done |
| A48 | IMERG verification window extraction (17-28 Nov and onward) for B85 forecast skill | A | A40 | done |
| B100 | Routing latency: build policy matrices lazily; new frame/profile route under 1.5 s | B | B81 | done |
| A49 | Daily IMERG archive refresh (opt-in command and runbook; scheduling is the coordinator's call) | A | A48 | done |
| B101 | Wire the A38 GPU child process as default (gpu_worker: no torch warmup; per-grid rule) (OD-2026-11-30) | B | A38 | running |
| B102 | Daily IMERG refresh from the AI service live loop (subprocess; no OS scheduled task) | B | A49, B84 | done |
| B103 | Live retention archives instead of deleting; forecast-skill history file (OD-2026-11-30b) | B | B77, B85 | done |
| B104 | Free alert notifiers: Telegram bot, own SMTP email, ntfy (B91 follow-up, OD-2026-12-02) | B | B91 | ready |
| B105 | Browser notifications for new alerts in the UI (B92 follow-up, OD-2026-12-02) - ui session | B | B92 | not_started |
| B106 | Free map fallback: MapLibre with free no-key tiles when no Mapbox token; hide the Google 3D Tiles layer - ui session | B | B82 | ready |
| A50 | FABDEM terrain as default ground model, channels re-burned; A/B vs GLO-30 on all 3 events | A | A39 | not_started |
| A51 | Buildings as obstacles: Open Buildings footprints as subgrid porosity or blocked cells in the 30 m grid | A | A50 | not_started |
| A52 | Infiltration from ESA WorldCover + SoilGrids (SCS-CN or Green-Ampt), labelled | A | A50 | not_started |
| A53 | Lakes, tanks and wetlands as storage (Velachery, Pallikaranai, Chembarambakkam spill path) | A | A50 | not_started |
| A54 | Automatic calibration (Manning n, drainage, infiltration) against 2015/2021/2023 SAR with held-out-event validation | A | A41, A42, A50, A51, A52, A53 | not_started |
| A61 | New canonical replays with the final engine (2015, 2021, 2023) for set-canonical | A | A54 | not_started |
| A55 | Hot-start continuity in the engine: start a run from a saved state (depth, velocity), advanced with observed IMERG rain | A | A41 | not_started |
| A58 | Street-detail water: downscale the 30 m water surface onto a finer surface so water follows streets | A | A50 | not_started |
| A56 | AI flood emulator (U-Net or similar) trained on our own engine runs, with a validation table vs physics | A | A54 | not_started |
| A57 | Flood susceptibility model retrained on all three events with leave-one-event-out validation | A | A61 | not_started |
| A60 | Final report and paper (single source), novelty section, DOCX/PDF regenerated | A | A41, A42, A44, A50, A51, A52, A53, A54, A55, A56, A57, A58, A61, B101, B104, B105, B106, B107, B108, B109, B112, B113, B117, B118, B119, B120, B121, B122, B123, B124, B125, B126, B86, B89, B90, B92, B93, B94, B95b, B96, B97, I32, B82 | not_started |
| B107 | Hot-start live loop: each cycle starts from the previous cycle state advanced with IMERG | B | A55, B101 | not_started |
| B108 | Ensemble flood probability: ECMWF ENS (51 members, Open-Meteo ensemble API, free) at 120 m, probability tiles | B | B101 | not_started |
| B109 | Per-model rain bias correction (quantile mapping against IMERG history from the B85/B103 skill history) | B | B103 | not_started |
| B110 | ECMWF AIFS as a fourth forecast model, if Open-Meteo provides it free | B | — | not_started |
| B111 | IMERG Early for "observed so far" (lower latency), if free without a card | B | B102 | not_started |
| B112 | Serve the AI emulator for near-instant what-ifs (labelled EMULATED) | B | A56 | not_started |
| B113 | Serve street-detail water tiles (A58) for any run frame | B | A58 | not_started |
| B117 | Switch canonical runs to the final-engine replays (A61); old ones superseded | B | A61 | not_started |
| B116 | Final handbook (single pass), master and DOCX rebuilt | B | A41, A42, A44, A50, A51, A52, A53, A54, A55, A56, A57, A58, A61, B101, B104, B105, B106, B107, B108, B109, B112, B113, B117, B118, B119, B120, B121, B122, B123, B124, B125, B126, B86, B89, B90, B92, B93, B94, B95b, B96, B97, I32, B82 | not_started |
| B125 | Performance foundation: Web Workers for binary decoding, progressive tile streaming - ui session | B | B82 | not_started |
| B120 | Smooth GPU interpolation between frames (no jumps) - ui session | B | B125 | not_started |
| B121 | Flow particles and streamlines from the velocity frames - ui session | B | B125 | not_started |
| B122 | Realistic water shader and building waterlines - ui session | B | B120 | not_started |
| B123 | Rain particles where the forecast rains, and a storm sky - ui session | B | B125 | not_started |
| B124 | Split-screen compare (forecast vs observed, before/after what-if) and guided hotspot tours - ui session | B | B125 | not_started |
| B118 | Ensemble flood probability in the UI - ui session | B | B108 | not_started |
| B119 | Street-detail water rendering in the twin - ui session | B | B113, B122 | not_started |
| B126 | Emulated what-ifs in the UI (instant preview, physics confirm) - ui session | B | B112 | not_started |
| I32 | Novelty register: claims, prior-art check with citations, evidence, status | I | — | running |
| I33 | Final gate G9 and release tag v2.0-final | I | A60, B116, I32 | not_started |

<!-- TASK TABLE END -->
