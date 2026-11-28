# TwinGuard AI — Final Report

**An integrated rainfall + reservoir → flood simulation → 3D digital twin → impact, three-state routing and shelter decision pipeline with what-if scenarios for Chennai**

Bachelor's final-year project · Chennai Metropolitan Area · Report version: **v1.1** (A33, 17 November 2026); v1.0 was Round 4 (A29)

---

## 1. Summary

TwinGuard AI is a working flood digital twin for Chennai. The pipeline:
1. Takes rainfall, either historical (IMERG/ERA5), user-defined, or a live numerical weather forecast (Open-Meteo), plus the public CFM-DSS reservoir state.
2. Simulates flooding with a local-inertial shallow-water engine over the **whole CMA at 30 m** (1.18 M active cells, on a 4 GB laptop GPU), with 60/90/120 m grids and 30 m focus areas, on CPU or GPU.
3. Turns the depth and flow fields into impacts on buildings, people, roads and wards.
4. Classifies every road edge as passable, blocked or unknown, and computes routes and shelter reachability.
5. Shows the results in a nine-tab interface: a Mapbox 3D city twin (1.69 M buildings with Open Buildings 2.5D heights, 3D water, flow particles) on three tabs and purpose-built 2D views on the other six. It is backed by a versioned API, with what-if scenarios and an automatic 30 m live-forecast cycle that reports forecast-model disagreement.

The project contribution is the **integration**. In the owner's wording (OD-2026-11-07), it is *"an integrated rainfall + reservoir → flood simulation → 3D digital twin → impact, three-state routing and shelter decision pipeline with what-if scenarios for Chennai."* The individual components build on established methods (§10). The project does not claim validated forecast or depth accuracy; §11 states the evidence limits.

**What changed since v1.0** (Rounds 4–5; §9):
- **Citywide 30 m:** a 30 m grid over the whole CMA, run on the GPU (A30), with a deep-cell check and a pit-filled v2 grid plus display masks (A31/A32).
- **Mapbox 3D city twin:** Google Open Buildings 2.5D heights, 30 m water drawn as a 3D surface, flow particles and depth-coloured buildings (I28, B60, B64), with binary/tiled delivery (B59).
- **Live mode at 30 m on the GPU:** CR-022, B61/B62, with compressed serving caches (B63).
- **Model disagreement made visible:** the forecast-model spread and extra 60 m model members (B66/B67, CR-023/B68).
- **Nine-tab interface:** the owner's nine-tab layout (OD-2026-11-18, B72/B76), with the 3D twin on three tabs only.
- **Low-end performance:** UI quality tiers (B70), bounded service memory (B71) and engine-worker memory (A35/A36). It is measured on an integrated Intel GPU as well as the RTX 3050.

Evidence status by review gate (`docs/master/GATE_G*_REPORT.md`):

| Gate | Scope | Decision |
|---|---|---|
| G0 | Contracts C1–C8 frozen | Ready ([G0 report](master/GATE_G0_REPORT.md)) |
| G1 | Label acceptance and depth contract | PASS with caveats ([G1](master/GATE_G1_REPORT.md)) |
| G2 | Risk map, fair baselines, out-of-event evaluation | PASS with caveats ([G2](master/GATE_G2_REPORT.md)) |
| G3 | Replay connected to the twin | PASS with caveats ([G3](master/GATE_G3_REPORT.md)) |
| G4 | Forecast-through-shelter chain and API | PASS with caveats after B47 ([G4](master/GATE_G4_REPORT.md)) |
| G5 | Packaged end-to-end product replay | PASS with caveats after B50 ([G5](master/GATE_G5_REPORT.md)) |
| Round 2 | Live forecast mode with reservoir coupling | PASS with caveats ([I27 review](master/ROUND2_LIVE_REVIEW.md)) |

## 2. System overview

```mermaid
flowchart LR
  R1[IMERG / ERA5 event rainfall<br/>REPLAY] --> F[Forcing builder]
  R2[Open-Meteo 3-model forecast grid<br/>MODEL_FORECAST] --> F
  R3[User / what-if rainfall<br/>SCENARIO_INPUT] --> F
  CFM[CFM-DSS reservoir snapshot<br/>PUBLISHED_SNAPSHOT] --> RC[A28 coupling rule<br/>ASSUMPTION]
  F --> E[A25/A26 flood engine<br/>120 m citywide · 30 m focus · CPU or CUDA]
  RC --> E
  E --> P[Depth frames · A27 flow u,v,WSE]
  P --> I[Impacts: buildings, people, wards]
  P --> RT[Three-state roads + routing]
  P --> SH[Shelter reachability + allocation]
  I & RT & SH --> API[C4 v3 /v3 API · 36 operations]
  API --> UI[9-tab UI<br/>Mapbox 3D twin on 3 tabs · 2D views on 6]
  LIVE[Live scheduler · 3 h cycle] --> F
```

Every value carries a `source_mode` (SIMULATED, MODEL_FORECAST, PUBLISHED_SNAPSHOT, SCENARIO_INPUT, REPLAY, STATIC_REFERENCE). No simulated or assumed value is presented as observed.

## 3. Data and labels (G1)

- **Study area:** the 1,187 km² Chennai Metropolitan Area (older CMA boundary), EPSG:32644.
- **Terrain:** Copernicus GLO-30, conditioned with burned channels for the Adyar, Cooum, Kosasthalaiyar and Buckingham Canal ([conditioning metadata](../data/processed/terrain_cleaned/conditioning_metadata.json)).
- **Other inputs:**
  - land cover: ESA WorldCover 2021;
  - population: WorldPop 2021;
  - OpenStreetMap: 382,294 building footprints, 566,307 road segments, plus hospitals and shelters;
  - GCC wards: 200 wards (DataMeet/Transparent Chennai, CC BY-SA 2.5 IN).
- **Raw-data integrity:** 157 raw files (30.5 GB) are hash-audited, with 157/157 matches at every gate and at this report (§11).
- **Labels:** a pre-registered acceptance rule was applied to SAR-derived flood labels. The SAR rule did **not** pass (24 Nov 2015 IoU 0.0013, tier D), so only the official UNOSAT November 2015 references enter the usable label view: 10,419 records, of which 8,414 are event-flood and 2,005 baseline-water ([G1 report](master/GATE_G1_REPORT.md) G1.3–G1.4; [label acceptance](LABEL_ACCEPTANCE.md)).
- **Depth fields** follow the frozen C1 contract (Float32 metres, EPSG:32644, 30 m, NoData −9999; [depth contract](DEPTH_FIELD_CONTRACT.md)).

## 4. Susceptibility model and out-of-event check (G2)

Models were evaluated with 5-fold spatial GroupKFold on 3 km blocks with a one-block buffer, at the true prevalence, against eight calibrated baselines.

| Result | Value | Evidence |
|---|---|---|
| Phase 9B ensemble vs terrain-logistic baseline | PR-AUC +0.183 ± 0.054, better in 5/5 folds | [Phase 9B v2](PHASE9B_MODEL_UPGRADE_V2.md), [metrics](PHASE9B_V2_METRICS.json) |
| Phase 9C exposure-free model (pooled) | PR-AUC 0.219, against elevation 0.069, waterway distance 0.074 and random 0.063 | [Phase 9C final](PHASE9C_ADDENDUM_CR004_FINAL.md), [model card](MODEL_CARD_SUSCEPTIBILITY_CR004.md) |
| Out-of-event cross-check against the Dec 2023 NRSC map | PR-AUC 0.121 (lift 2.76), ROC-AUC 0.778 on 574,018 cells (prevalence 0.0438) | [2023 out-of-event check](PHASE9C_OUT_OF_EVENT_2023.md) |
| Risk map | 4 display classes inside the radar-observable mask; physical score elsewhere; MVT tiles z8–12 | [Phase 10 risk map](PHASE10_RISK_MAP_CR004.md) |

Figures: [risk map](figures/phase10_risk_map_cr003_v3.png), [Phase 9C addendum](figures/phase9c_addendum_cr004_v6.png), [2023 NRSC overlay](figures/nrsc_2023_dec07_geopdf_overlay.png).

## 5. Historical replay into the twin (G3)

Archived rain and reservoir records were replayed through Kafka, the consumer, Redis and Prometheus:
- 120/120 producer acknowledgements per pass;
- 170 unique messages consumed (60 rain, 60 reservoir, 50 alerts) with 0 rule errors;
- zero consumer lag (runs `a68fb84f…`, `0985c9e7…`; [Track B runbook](trackb/RUNBOOK.md)).

The replay persisted idempotently into twin tables in an isolated PostgreSQL database. Reservoir dates keep C3 date-only semantics, with no invented measurement time ([G3 report](master/GATE_G3_REPORT.md)).

## 6. Forecast → simulation → impact → routing → shelters (G4)

**Research chain at 600 m (A05–A10).** The first-generation chain ran 300 deterministic hindcast runs (3 events × 5 rainfall scenarios × 20 parameter members), with maximum mass-balance error 0.591% ([Phase 11](PHASE11_FORECAST_BATCH2.md)).

| Stage | Key result | Evidence |
|---|---|---|
| A05 hindcast, 2015-12-02 window | 351.54 mm in 72 h; 59.76 km² ≥ 0.10 m at 72 h | `data/features/forecast/batch2_v1/forecast_summary.json` |
| A06 simulation | Within-episode map reproduction IoU 0.139 ± 0.048 (24 Nov 2015) | [Phase 12](PHASE12_SIMULATION.md) |
| A07 impact, 2015, 48 h, 0.30 m screen | 221,131 people and 734 km of road in screened cells | [Phase 13 v4](PHASE13_IMPACT_BATCH2_V4.md), `batch2_v4_contract` |
| A08 time-dependent graph | 1,071,656 directed arcs, 71.73% mapped to depth cells | [routing graph](ROUTING_GRAPH_BATCH2.md) |
| A09 route comparison (OSSE) | 216 records; uncertainty-aware routing had 0/15 held-out failures | [routing](ROUTING_BATCH2.md), `revision_3` |
| A10 shelter allocation | 540 cases; at capacity factor 1, 136,975 served of 4.84 M modelled demand | [shelters](SHELTER_ALLOCATION_BATCH2.md), `batch2_v3` |

**Three-state routing (A21).** Each road edge is `ASSESSED_PASSABLE`, `ASSESSED_BLOCKED` or `UNKNOWN`. Routes through unknown edges are emitted only as `CONDITIONAL / NEEDS VERIFICATION`. On 108,000 primary OD cases, route availability rises from a fail-closed 8.1–18.3% to 98.0–99.7% when conditional routes are included (cluster-bootstrap 95% intervals). 85.88% of all cases need verification. A greedy queue covers all 92,750 conditional cases by verifying 50 road arcs ([three-state routing](ROUTING_THREE_STATE_BATCH3.md); commit f33797b).

**API.** The C4 v3 API (B47, commit d5a45e9) serves the chain as 19 operations: simulations, depth, wards, buildings, roads, routes, shelters, incidents, emergency plan, what-if comparison and static layers. It later grew to 36 operations with flow and live mode ([C4 v3 contract](master/contracts/c4_openapi_v3.md); `docs/api/ai-service.yaml`).

## 7. High-resolution GPU flood engine, flow and live coupling (A25–A28)

**Engine (A25, commit a4b2cbc).**
- **Solver:** the NumPy local-inertial solver of Bates et al. (2010), with the sea as a fixed-stage boundary (tide offset), river channels conveying reservoir releases, per-cell rain, and 15/30 min frames.
- **Grids:** citywide 120 m (440 × 343, 77,296 active cells) and 90 m (136,096 cells); 30 m focus areas Velachery, Adyar, T. Nagar and Porur (200 × 200 each), nested inside the citywide run.
- **Outputs:** per-building maximum depth for all 382,294 footprints; per-ward summaries for the 200 GCC wards; per-frame three-state road states; shelter reachability.

| Run (Dec 2015 event unless noted) | Grid | Flooded ≥ 0.10 m | Buildings ≥ 0.10 m | Mass balance | run_id |
|---|---|---:|---:|---:|---|
| 48 h citywide | 120 m | 406.7 km² | 94,034 | 1e-6 | `evt-20261107T120140Z-b0df587c` |
| 48 h citywide, 2021-11-11 | 120 m | 241.6 km² | 52,261 | 2e-6 | `evt-20261107T120550Z-acee1c29` |
| 48 h citywide, 2023-12-03 | 120 m | 233.5 km² | 52,870 | 0 | `evt-20261107T172118Z-1f3e8383` |
| 48 h focus Velachery | 30 m | 15.3 km² | 11,210 | 8.1e-5 | `evt-20261107T172655Z-b8175ee2` |
| What-if: rain 130%, Chembarambakkam 850 m³/s, tide +0.5 m | 120 m | 481.0 km² | 113,535 | 1.8e-5 | `whatif-20261108T045006Z-3e52ff0a` |

Source: [A25 report](../pipelines/a25_hires/REPORT.md); `data/features/simulation/a25_runs_v1/batch_summary.json`. Building heights come from OSM `height` (61), `building:levels` × 3.2 m (8,348) or a documented type/area estimate (373,885).

**GPU backend (A26, commits 887d089, a64cc30, 943ae77).**
- **Implementation:** an optional torch float32 CUDA path. Each time step runs as one replayed CUDA graph, with NumPy as default and automatic fallback.
- **Speed (RTX 3050 Laptop, 4 GB):**
  - 24 h citywide: 17.1 s against 62.8 s on CPU;
  - 48 h citywide (2021 event): 12.8 s of solve, 1.0 ms per step;
  - 72 h live forecast: 18.3 s against 154.6 s on CPU;
  - peak VRAM 4–30 MB.
- **Agreement with CPU:** identical step counts and mass balance; mean peak-depth difference under 1 mm; flooded-extent IoU ≥ 0.9995.

Source: [GPU benchmark](FLOOD_ENGINE_GPU_BENCHMARK.md).

**Flow fields (A27, commit b90c0c6).**
- **Output:** per-frame cell-centred depth-averaged velocity (u east, v north) and water-surface elevation (EGM2008), stored next to the depth frames at about 2× their size.
- **Use:** they drive the UI's flowing-water animation through `GET /v3/simulations/{run_id}/flow` (B49).
- **Example:** peak speed 3.4 m/s in the Velachery channels at frame 60 of `evt-20261108T093021Z-a4857cea`.

Source: [A27 notes](../pipelines/a25_hires/A27_FLOW.md).

**Reservoir coupling (A28, commit bf50c38).**
- **Why a rule is needed:** CFM-DSS publishes daily level and storage but no releases. Rule `A28-RES-STORAGE-v1` converts storage into an assumed outlet inflow, labelled as an assumption.
- **The rule:** zero below 90% of capacity; a linear ramp to Q_ctrl at 100%; then 2 × Q_ctrl. Q_ctrl is Chembarambakkam 170, Poondi 140, Puzhal 60 and Cholavaram 30 m³/s.
- **Missing or stale snapshots** (> 48 h) give zero inflow.
- **Live-style check (2026-11-10):** real forecast (0.5 mm over 72 h) and real snapshot (15–73% full, so 0 m³/s). Mass balance 1e-6. A no-rain control stayed near-dry (0.014 km²).

Source: [A28 rule](../pipelines/a25_hires/A28_RESERVOIR_COUPLING.md).

## 8. Product: 3D control room and live forecast mode

**User interface (v1.1: B72/B76, commits 6d4430b, a3dcf42; v1.0: B48/B52).** The v1.1 interface has the owner's nine tabs (OD-2026-11-18):

1. Command Overview ([screenshot](ui/screenshots/b72_9tabs/01_overview.webp))
2. Live Forecast & Weather ([screenshot](ui/screenshots/b72_9tabs/02_forecast.webp))
3. Flood Simulation ([screenshot](ui/screenshots/b72_9tabs/03_simulation.webp))
4. Ward Impact ([screenshot](ui/screenshots/b72_9tabs/04_wards.webp))
5. Road Network & Routing ([screenshot](ui/screenshots/b72_9tabs/05_routing.webp))
6. Emergency & Shelters ([screenshot](ui/screenshots/b72_9tabs/06_emergency.webp))
7. What-if Scenario Lab ([screenshot](ui/screenshots/b72_9tabs/07_what-if.webp))
8. Reservoirs & Rivers ([screenshot](ui/screenshots/b72_9tabs/08_reservoirs.webp))
9. Digital Twin Studio & Data ([screenshot](ui/screenshots/b72_9tabs/09_twin.webp))

- **Where the 3D twin appears:** the Mapbox 3D twin mounts only on tabs 1, 3 and 9. The other tabs use a dominant view of their own: forecast charts, a 200-ward choropleth, the three-state road map, the shelter and access map, baseline / what-if / difference panels, and the river and reservoir schematic. Each tab is shown beside the owner's reference ([Overview example](ui/screenshots/b72_9tabs/01_overview_vs_reference.webp); all nine in [B72](ui/B72_NINE_TABS.md)).
- **Empty values stay empty:** values the API does not provide show "—" and are never made up. These are the reservoir FRL and +72 h projection, and the forecast hourly series on runs older than B74 ([B72 known gaps](ui/B72_NINE_TABS.md)).
- **v1.0 interface:** seven tabs on CesiumJS with Google Photorealistic 3D Tiles. Screenshots:
  - the seven tabs: [01](ui/screenshots/01_situation_overview.webp)–[07](ui/screenshots/07_digital_twin_3d_city.webp);
  - [modelled flow](ui/screenshots/14_flow_modelled_velocity.webp);
  - [30 m focus run](ui/screenshots/18_focus_run_after_t24.webp);
  - [live overview](ui/screenshots/20_live_overview.webp);
  - [live badge](ui/screenshots/21_live_badge_status.webp).

**Live forecast mode (CR-021; B51 commits d987199 and 818c7fc; B53 commit bb6e690).**
- **Cycle:** every 3 h, with start-up catch-up. Each cycle fetches the three-model Open-Meteo forecast, reuses a CFM-DSS snapshot under 24 h old, applies A28, runs 72 h citywide (GPU when available), and publishes the latest live run.
- **Manual refresh:** allowed at most once per 600 s.
- **Retention and fallback:** keeps 16 runs; serves the last good run when a cycle fails.
- **Packaged verification:** catch-up run `sim-20261110T120422Z-1a781dbd` (277 s on CPU) and manual run `sim-20261110T121126Z-979f9524` (286 s). Open-Meteo usage stayed under the self-imposed 5,000-call daily budget ([B53 report](trackb/B53_LIVE_CYCLE_REPORT.md)).
- **Disclaimer:** every live view shows "Model forecast — not an official warning".

**Packaged end-to-end replay (G5).**
- **Path:** the archived 2015-12-01 event goes through the packaged stack: nginx → `/v3` → A25 engine → UI.
- **Primary run:** `evt-20261108T152128Z-59eba744`. A fresh in-container CPU computation took 161.2 s (`evt-20261108T152132Z-49db828b`).
- **API checks:** all seven `/v3` outputs returned 200 and were schema-valid and hashed. A repeat request returned byte-identical results.
- **Failure handling:** errors failed closed (404/422/503/409).
- **UI evidence:** packaged UI screenshots of Tabs 2 and 7: [flood simulation](ui/screenshots/17_g5_packaged_flood_simulation.webp), [digital twin](ui/screenshots/17_g5_packaged_digital_twin.webp).
- Sources: [G5 report](master/GATE_G5_REPORT.md), [B13 scenario](trackb/B13_E2E_SCENARIO.md).

## 9. Citywide 30 m GPU twin and live 30 m (v1.1, Rounds 4–5)

**Citywide 30 m grid (A30, commit f525c43).**
- **Grid:** native GLO-30 resolution over the whole CMA, 1,760 × 1,370 cells with 1,175,660 active (bundle `citywide_30m`; a 60 m grid was built alongside).
- **Dec 2015, 48 h on the RTX 3050 (run `evt-20261114T163242Z-9ddd951d`):**
  - 57,893 steps (mean CFL time step 2.99 s);
  - solve 568.6 s, 599.5 s end to end;
  - peak VRAM 285 MB, so the 4 GB card has ample room and no tiling is needed;
  - mass balance 1.2e-4.
- **Host memory:** large frame and flow stacks spill to memory-mapped files, so the run fits in about 2 GB of free RAM.
- **Against the Velachery 30 m focus run** (same window): flooded IoU 0.89, depth correlation 0.90.

Source: [A30 report](../pipelines/a25_hires/A30_CITYWIDE_30M.md).

**Deep-cell check and pit-filled grid (A31/A32, commits 0e2e241, dc15f1b, 57e6151).**
- **What the deep cells are:** the deepest 0.1% of 30 m cells (1,176 cells, all ≥ 4.68 m) are mostly real water features: channels 50%, permanent water bodies 28%, quarries 1.5% (including the 12.41 m maximum, an unnamed OSM quarry polygon). DEM artefacts make up 10% and plausible low land 10%.
- **The fix:** a versioned pit-filled grid `citywide_30m_v2` (rule A31-PITFILL-v1, 15,088 cells raised) removes about 90% of the deep artefact tail. DEM-artefact cells in the deepest 0.1% fall from 119 to 11; cells ≥ 3 m deep in the v1 artefact class fall from 931 to 132. Mass balance and runtime are unchanged (run `evt-20261115T110348Z-6e1c8924`, mass balance 1.3e-4, 593 s).
- **Display masks:** per-cell masks for v1 and v2 (classes: water body, channel, quarry, DEM artefact) let the UI draw rivers and tanks as water, hide quarries, flag pits ≥ 1 m as uncertain, and cap the colour scale at 3 m. For the v2 mask, class-4 cells ≥ 3 m number 215.

Sources: [A31/A32 report](../pipelines/a25_hires/A31_DEEP_CELLS.md); masks under `data/features/simulation/a31_deep_cells_v1/` (v2 SHA-256 `145ad2ee…`).

**Dec 2015 replay on the v2 grid.** The default 30 m replay in the UI is `evt-20261116T122337Z-8844d4fa` (engine `evt-20261116T122338Z-6e1c8924`, CUDA, 97 frames). Engine summary: maximum depth 12.41 m, flooded area 449.5 km², 116,771 buildings, 2,248,746 people. The `/v3` product summary for the same run reports 416.3 km², 106,321 buildings and 2,075,013 people, because it takes the peak over the saved 30-minute frames rather than the engine's within-frame peak.

**Mapbox 3D city twin (I28, B60, B64; commits 40c601c, cee0441, 9ce1447).**
- **Buildings:** Google Open Buildings 2.5D heights for 1,902,869 buildings (1,685,600 inside the CMA), served as 1,237 vector tiles (z12–15).
- **Water:** the 30 m depth is drawn as a 3D water surface, using the B59 binary tiles (256 × 256 cells, uint16 mm; commits 8b8b758, 55b782e, ba09bc8).
- **Display rules:** the A31/A32 mask is applied per grid version, depth colours are capped at 3 m, and the map is restricted to the CMA boundary.
- **Effects:** flow particles from the A27 velocities, and flooded buildings coloured by depth.
- **Tests:** end-to-end checks pass 79/79 on both the RTX 3050 and an Intel Iris Xe iGPU, covering mask, cap, attribution, no key in API calls, and ≥ 30 fps ([B64](ui/B64_MAPBOX_FOLLOWUPS.md); [B60](ui/B60_MAPBOX_TWIN.md)).
- **Screenshots:** [30 m Velachery street level](ui/screenshots/b60_mapbox_twin/08_30m_velachery_street_level.webp), [Adyar on v2](ui/screenshots/b60_mapbox_twin/10_digital_twin_30m_v2_adyar.webp), [boundary-only overview](ui/screenshots/b64_mapbox_followups/01_overview_widest_boundary_only.webp), [flooded buildings at dusk](ui/screenshots/b64_mapbox_followups/03_velachery_street_dusk_flooded_buildings.webp), [flow particles](ui/screenshots/b64_mapbox_followups/04_30m_street_particles_buildings.webp), [Adyar river water by mask](ui/screenshots/b64_mapbox_followups/05_adyar_mask_river_water.webp).

**Live forecast at 30 m (CR-022; B61/B62/B63, commits 4f5d533, 70f5930, 3347f73).**
- **Default:** the live default is now 72 h citywide 30 m on `citywide_30m_v2` (CUDA), falling back to 60 m on CPU.
- **First real 30 m cycle:** `sim-20261117T041149Z-87b2db92` (engine `sim-20261117T041206Z-7114a441`), 04:11–04:26 UTC on 17 Nov, 14 min 37 s within the 3 h cycle.
  - Forcing: ECMWF IFS 122.3 mm domain mean over 72 h.
  - Engine: 61,701 steps, solve 769 s, peak VRAM 294 MB, mass balance 3e-6.
  - Result: 260.3 km² flooded, 76,039 buildings affected.
  - Reservoirs: rule A28-RES-STORAGE-v1 applied, 0 m³/s release.
  - Evidence: [B61 evidence](trackb/B61_LIVE_30M_EVIDENCE_v2.json).
- **Compressed caches (B63):** per-frame zlib serving caches shrink a 72 h live run from 2,807 MB to 63.7 MB, with all 54 responses byte-identical ([B63 evidence](trackb/B63_CACHE_EVIDENCE.json)).

**Forecast-model spread and members (B66/B67; CR-023/B68; commits 7de9f4f, b06676a, 6427515, 80a068a).**
- **Spread:** every live run now reports each model's 72 h total and whether the models agree. The UI shows the driving model and the agree/disagree state on every tab.
- **Members:** an extra 60 m run for the driest and the median model follows the headline run.
- **Real cycle `sim-20261117T102708Z-757954bb`** (10:27–10:39 UTC, 744 s against an 1,800 s budget):
  - ECMWF, UKMO and ICON totals were all 0.0 mm (agree);
  - headline: ECMWF 30 m in 643 s, 294 MB;
  - median member: ICON 60 m in 101 s, 74 MB;
  - whole-GPU peak 509 MiB.
- **ECMWF wet-to-dry change:** the 04:11 UTC ECMWF forecast of 122 mm had been replaced upstream by a dry one by 09:16 UTC. Six hours apart, the same live product went from 260 km² flooded to 0.04 km².

Sources: [B68 evidence](trackb/B68_LIVE_MEMBERS_EVIDENCE.json); [B67 spread](ui/B67_FORECAST_SPREAD.md); screenshots: [spread banner](ui/screenshots/b67_forecast_spread/01_overview_live_spread_banner.webp), [header chip](ui/screenshots/b67_forecast_spread/02_emergency_live_header_chip.webp).

**Nine tabs and low-end performance (B70, B71, B72, A35, A36).** All numbers were measured on mains power. Battery performance is not claimed: that measurement pair did not complete.

| Measure | RTX 3050 laptop GPU | Intel Iris Xe (integrated) | Source |
|---|---|---|---|
| Nine-tab e2e checks | 104 / 104 | 104 / 104 | [B72](ui/B72_NINE_TABS.md) (6d4430b) |
| FPS idle / pan / playback | 143.5 / 281.7 / 140.7 | 144.0 / 286.1 / 140.6 | [B72](ui/B72_NINE_TABS.md) |
| JS heap peak (30 m street level) | 428 MB | 432 MB | [B72](ui/B72_NINE_TABS.md) |
| 30 m street-level playback, before → after B70 | 40 → 58 FPS | 56 → 63 FPS (auto), 124 FPS (Low tier) | [B70](ui/B70_PERFORMANCE.md) (8208cd8) |

- **GPU load from 2D tabs:** only the active tab mounts. Tabs 2 and 4–8 draw one 2D canvas, redrawn only on change, so they put no load on the GPU when idle. All nine tabs had 0 console errors in the capture ([capture.json](ui/screenshots/b72_9tabs/capture.json)).
- **AI service:** through a 30 m live cycle, the service peaked at 136 MB working set and 106 MB private. After the UI's first requests it held 662 MB working set ([B71 re-sample](trackb/B71_CYCLE_i29_937a079.json); commits 05de814, 937a079, f43e117). Before B71 it peaked at 2,955 MB during a cycle ([B71](trackb/B71_MEMORY_before.json)).
- **Engine worker:** on a live 72 h 30 m cycle, peak private memory fell from 4,323 to 2,635 MB, with bit-identical outputs. The worker's working set is mostly file-backed frame pages ([A35](../pipelines/a25_hires/A35_MEMORY.md); [live sample](trackb/B71_CYCLE_b74_a35_gpu30.json); commits d5d8593, 844e6a0).
  - The in-process torch/CUDA floor is about 1.5 GB idle and 2.3 GB after the first solve.
  - Reading flow frames from a 30 m run's flow file now adds about 0.4 GB instead of 2.4 GB ([A36](../pipelines/a25_hires/A36_FLOW_FRAMES.md); 6937f2d).

## 10. Contribution and related work

Each component builds on prior work:
- local-inertial inundation modelling (Bates et al., 2010);
- depth–disruption functions for road speed (Pregnolato et al., 2017);
- flood-aware evacuation routing and shelter planning (Li et al., 2025; An et al., 2025);
- verification of uncertain lifeline roads (Li, Song & Li, 2026; Pan et al., 2026), as identified in the A21 literature review ([routing literature](literature/ROUTING_UNKNOWN_EVIDENCE_2025_2026.md)).

The project's contribution is the **integration** of these steps into one versioned, provenance-labelled pipeline for Chennai: rainfall (historical, user, or live three-model forecast, with model spread), public reservoir state, a CPU/GPU flood engine running the **whole CMA at 30 m** (and 60–120 m), impacts on 382,294 OSM buildings (1.69 M Open Buildings drawn in 3D) and 200 wards, three-state routing, shelter reachability, what-if scenarios, and a 3D digital twin. It runs end to end on a single laptop GPU. The A21 review did not establish novelty for the three-state routing step on its own; the contribution claimed here is the integrated system, not a new component method.

## 11. Limitations

1. **Validation.** The susceptibility model and engine are calibrated on a single November 2015 event. The out-of-event check uses an unaccepted 2023 map. There are no observed depths or road outcomes, so accuracy is not validated.
2. **Forecast and model disagreement.** Each live headline run is driven by one deterministic model (ECMWF IFS). Spread and 60 m members are context, not a calibrated ensemble. Model forecasts can change sharply between issues: on 17 Nov, ECMWF went from 122 mm to 0 mm within six hours. Live output is a model forecast, not an official warning, and its skill is unmeasured.
3. **Terrain and hydraulics.**
   - The model uses the 30 m GLO-30 *surface* DEM, with no storm drains, so ponding and flooded extents are upper-end.
   - The v2 pit fill (A31-PITFILL-v1) and the display mask are documented heuristics; the deepest remaining cells are real water bodies, channels and quarries.
4. **Assumptions and estimates.**
   - Building heights are Open Buildings 2.5D estimates (OSM heights in the engine are mostly estimated).
   - Reservoir outlet inflows (A28), shelter capacities and road thresholds are labelled assumptions.
5. **Deployment.**
   - The packaged checks ran on CPU, and the GPU container image is not built.
   - Map tokens (Mapbox, Cesium) live in git-ignored local files, so bundles must not be published as built.
6. **Performance and display.**
   - All performance figures were measured on mains power. The on-battery Iris Xe measurement is still open; the owner will take it later ([B70](ui/B70_PERFORMANCE.md)).
   - On 30 m runs, the Command Overview's "this frame" maximum depth is read from a 1-in-4 cell sample. It is labelled as a lower bound ("≥ X m"); the run's peak comes from the full summary. A true per-frame maximum is planned after v1.1 (B78; [B72](ui/B72_NINE_TABS.md)).
   - The live engine worker still peaks at about 2.6 GB of private memory: 2,635 MB in the A35 sample, 2,627 MB in the I29 re-sample. Most of that is the in-process torch/CUDA floor (about 1.5 GB idle, 2.3 GB after the first solve); going lower would need the GPU work moved out of process ([A35](../pipelines/a25_hires/A35_MEMORY.md); [I29 re-sample](trackb/B71_CYCLE_i29_937a079.json)).
   - Reading a late frame of a large 30 m flow file through the engine's own `flow_frame` takes up to about 9 s. The service uses its per-frame planes instead ([A36](../pipelines/a25_hires/A36_FLOW_FRAMES.md)).

## 12. Reproducibility

- **Code:** each component is committed with its task; commits are cited above, and the gate reports list the test commands.
- **Data products:** under `data/features/` (git-ignored), with manifests and SHA-256 hashes.
- **Commands:**
  - static bundles: `python -m pipelines.a25_hires.build_static`;
  - acceptance runs: `python -m pipelines.a25_hires.run_batch`;
  - GPU benchmark: `python -m pipelines.a25_hires.benchmark_gpu`;
  - live check: `python -m pipelines.a25_hires.live_check`;
  - 30 m grids: `python -m pipelines.a25_hires.build_static --resolutions 30 60 --grids-only`;
  - pit-filled v2: `python -m pipelines.a25_hires.build_static --pitfill-v2`;
  - deep-cell check and v2 mask: `python -m pipelines.a25_hires.deep_cell_check [--v2-mask]`.
- **Report checks (A29, 2026-11-10):**
  - Lane A engine tests: `pytest tests/flood_engine tests/phase12_openmeteo_grid` — see the A29 closeout in `docs/master/STATE.json`.
  - Raw audit: `python tools/audit_raw_logs.py` → 157/157 hash matches.
  - No new science runs were made for this report.
- **v1.1 checks (A33, 2026-11-17; A34, 2026-11-28):** recorded in the A33 and A34 closeouts. No new science runs; the v1.1 numbers come from the cited runs and evidence files.

## References

- An, G., Wang, Z., Qu, M., Hu, S. (2025). Integrated optimization of emergency evacuation routing for dam failure-induced flooding: a coupled flood–road network modeling approach. *Applied Sciences* 15(8), 4518. doi:10.3390/app15084518
- Bates, P. D., Horritt, M. S., Fewtrell, T. J. (2010). A simple inertial formulation of the shallow water equations for efficient two-dimensional flood inundation modelling. *Journal of Hydrology* 387, 33–45. doi:10.1016/j.jhydrol.2010.03.027
- Li, C., Jiang, C., Chen, J., Lam, M. Y., Xia, J., Ahmadian, R. (2025). An overview of flood evacuation planning: models, methods, and future directions. *Journal of Hydrology* 656, 133026. doi:10.1016/j.jhydrol.2025.133026
- Li, H., Song, X., Li, Y. (2026). Bayesian active verification of lifeline roads for risk aware emergency logistics with trucks and drones. *Discover Artificial Intelligence* 6, 962. doi:10.1007/s44163-026-02033-1
- Pan, X., Mohammadi, N., Taylor, J. E. (2026). Positioning road-level flood sensing for disruption assessment based on uncertainties and Bayesian networks. *Reliability Engineering & System Safety*, 113592. doi:10.1016/j.ress.2026.113592
- Pregnolato, M., Ford, A., Wilkinson, S. M., Dawson, R. J. (2017). The impact of flooding on road transport: a depth-disruption function. *Transportation Research Part D* 55, 67–81. doi:10.1016/j.trd.2017.06.020
- Data sources: Copernicus GLO-30 DEM; ESA WorldCover 2021; WorldPop 2021; © OpenStreetMap contributors (ODbL); GPM IMERG; ERA5; Open-Meteo (CC BY 4.0); Tamil Nadu CFM-DSS public dashboard; GCC wards (DataMeet/Transparent Chennai, CC BY-SA 2.5 IN); UNOSAT; NRSC.
