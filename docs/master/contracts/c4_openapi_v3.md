# C4 v3 — product simulation and decision API (proposed)

**Status:** proposed and unfrozen. Contract-first design under CR-019 / OD-2026-11-07. The machine-readable source is `docs/api/ai-service.yaml`, top-level key `x-c4-v3-product-api` (OpenAPI 3.1 path items and component schemas, with an example for every response). All 19 operations are mounted by B47 (commit d5a45e9) and carry `x-current-runtime-status: 200` inside the section.

C4 v0 (frozen), v1 (CR-008) and v2 (CR-012) are unchanged. C7/C8 remain frozen. v3 is additive and lives under `/v3` on the AI service. The UI reaches it through the same-origin `/api/ai/` proxy (CR-018).

## Promotion rule

B47 moves an operation from `x-c4-v3-product-api.paths` into the top-level `paths` (with `x-current-runtime-status: 200`) only when it is mounted and its focused tests pass. `tests/ai_service/test_api.py` requires every top-level path to exist at runtime. Changing a field name, unit or enum needs an Integrator edit of this contract.

## Conventions

| Topic | Rule |
|---|---|
| Time | RFC 3339 UTC (`Z`). Date-only historical sources keep the C3 `source_date` semantics. |
| Units | Depth, height and tide in m; distance in m; duration in s; rainfall in mm per interval; flow in m³/s (1 m³/s = 35.3147 cusecs); area in km²; population in people |
| CRS | Grids use EPSG:32644 with the origin at the upper-left and row 0 at the north. GeoJSON and `LonLat` use WGS84. |
| Grid size | `GridSpec.cell_size_m` ∈ {30, 90, 100, 120, 600}. 600 m is the interim A06/A23 engine grid (88×69) served until A25 bundles exist. This additive change was made on 2026-11-07 at the request of Lane B and the UI session. |
| Nulls | `null` means unknown or outside the domain, never zero. A depth of `0` means modelled dry. |
| Provenance | Every result has `source_mode` ∈ {SIMULATED, MODEL_FORECAST, PUBLISHED_SNAPSHOT, SCENARIO_INPUT, REPLAY, STATIC_REFERENCE}. Incidents have `generated: true`. Resources are `SCENARIO_INPUT`. |
| Errors | `ApiError {detail, code, retry_after_s}` with codes 400, 404, 409 (run in progress or version conflict), 422, 429 (minimum interval not elapsed; `Retry-After` set) and 503 (no partial body) |
| UI | One "DEMO / SIMULATION" badge. `limitations` holds at most 5 short thesis notes. |
| Secrets | No endpoint accepts or returns the Google Map Tiles key. |

## Operations by tab

| Tab | Operation | Purpose |
|---|---|---|
| 1 Situation Overview | `GET /v3/overview`, `GET /v3/weather`, `GET /reservoirs/history` (existing, CR-017) | Aggregate of latest run, weather, reservoir, incident counts and top wards |
| 2 Flood Simulation | `GET /v3/events`, `POST /v3/simulations`, `GET /v3/simulations`, `GET /v3/simulations/{run_id}`, `GET /v3/simulations/{run_id}/depth`, `GET /v3/simulations/{run_id}/wards` | Event, custom-rainfall or forecast runs; timeline frames; depth grids; per-ward summaries |
| 3 Emergency Support | `GET /v3/simulations/{run_id}/incidents`, `GET /v3/simulations/{run_id}/shelters`, `GET`/`PUT /v3/scenario-resources`, `GET /v3/simulations/{run_id}/emergency-plan` | Generated incidents, shelter reachability and allocation, owner-set resources, greedy assignment |
| 4 Road Routing | `GET /v3/simulations/{run_id}/roads`, `POST /v3/routes` | Three-state edges (ASSESSED_PASSABLE / ASSESSED_BLOCKED / UNKNOWN). Route status is ASSESSED_PASSABLE, CONDITIONAL or NO_ROUTE, plus a dry baseline. |
| 5 What-if Simulation | `POST /v3/simulations` (`mode=what_if`), `GET /v3/simulations/{run_id}/comparison` | Rainfall %, reservoir release in m³/s, tide offset in m; deltas against the base run |
| 6 Reservoir Monitoring | `GET /reservoirs/history` (existing) | CFM-DSS public snapshot (`PUBLISHED_SNAPSHOT`) |
| 7 Digital Twin 3D City | `GET /v3/simulations/{run_id}/depth`, `GET /v3/simulations/{run_id}/buildings`, `GET /v3/static/{layer}` | Draped or extruded water surface, per-building max depth (382,294 OSM footprints, paged and bbox-filtered), ward/building/shelter/focus-area GeoJSON |
| All | `GET /v3/status` | Engine, queue and weather-cache state |

## Key request shapes

- `SimulationRequest`:
  - `mode` ∈ {event, custom, forecast, what_if}
  - `event_key`
  - `custom_rainfall {start_time_utc, interval_minutes ∈ {15, 30, 60}, values_mm[]}`
  - `what_if {base_run_id, rainfall_scale_pct 0–300, reservoir_release_m3s {CHEMBARAMBAKKAM|POONDI|PUZHAL|CHOLAVARAM: 0–3000}, tide_offset_m −1…2}`
  - `duration_hours` 6–72
  - `resolution` ∈ {citywide (90–120 m), focus (30 m)}
  - `focus_area` ∈ {VELACHERY, ADYAR, T_NAGAR, PORUR}
  - `frame_interval_minutes` ∈ {15, 30}
- `RouteSearchRequest` (renamed from `RouteRequest` on 2026-11-08, because C4 v1 owns that name):
  - `run_id`, `frame_index`
  - `origin` and `destination` as `LonLat`
  - `policy` ∈ {avoid_blocked, avoid_blocked_and_unknown, shortest_dry}
  - `profile` ∈ {car, emergency_vehicle, walk}
  - `blocked_depth_threshold_m` (default 0.3)

## Runtime rules

- One simulation runs at a time; at most 4 more can queue. An identical request or identical forcing returns `state: cached`.
- `mode=forecast` and `GET /v3/weather?refresh=true` fetch Open-Meteo on demand, subject to the 600 s minimum interval and response caching. There is no background polling, and the draft scheduler stays disabled.
- Depth frames are JSON arrays rounded to 0.01 m. B47 may add a binary Float32 variant only as an additive change to this contract.

## Change log

- **2026-11-07:** `GridSpec.cell_size_m` adds 600 (the interim A06/A23 grid).
- **2026-11-08:** `Comparison.delta` now uses `SummaryDelta`, with nullable fields and no minimums, so what-if decreases can be negative.
- **2026-11-08 promotion status:** all 19 operations are mounted by B47 (commit d5a45e9). Promotion into top-level `paths` waits on two things:
  - the runtime OpenAPI declaring each contract error response;
  - request-body models being named `SimulationRequest`, `RouteRequest` and `ResourceSet`, which `tests/ai_service/test_api.py` requires.
- **2026-11-08 promotion:**
  - The v3 `RouteRequest` schema is renamed `RouteSearchRequest`, because C4 v1's `/route` body already uses `RouteRequest`.
  - All 19 operations are copied into top-level `paths` with `x-current-runtime-status: 200`, after B47 declared the contract error responses and renamed its request models to the contract names (commit baa47f6).
  - The schemas stay under `x-c4-v3-product-api`.
  - The `test_api.py` runtime-parity test passes.
- **2026-11-08 device fields (OD-2026-11-08), additive and optional:**
  - `EngineStatus.device` = {requested auto|cuda|cpu, resolved cuda|cpu, name, cuda_available, gpu_jobs_max = 1}.
  - `Provenance.device` = {used cuda|cpu, name, fallback_reason}.
  - Requested by Lane B (B47).
- **2026-11-08 proposed flow operation (A27 → B49 → B48):**
  - `GET /v3/simulations/{run_id}/flow?frame_index=&stride=&resolution=&focus_area=` returns `FlowFrame`.
  - `FlowFrame` holds cell-centred u and v (m/s; u eastward, v northward, EPSG:32644), water-surface elevation (m, with its vertical datum), `wet_threshold_m`, and nulls outside the domain. Dry cells have u = v = 0 and wse = null.
  - It is listed under `x-c4-v3-product-api.proposed_paths`, not mounted. B49 moves it into the section's `paths` when mounted and tested; the Integrator then promotes it.
- **2026-11-08 flow alignment with A27 (b90c0c6):**
  - `GridSpec.cell_size_m` is relaxed from an enum to a positive number, because strided flow grids report `cell_size × stride` (e.g. 480 m at stride 4 on the 120 m grid).
  - The proposed flow operation now takes only `run_id`, `frame_index` and `stride`; focus runs have their own run IDs.
  - `FlowFrame` documents A27's int16 storage (0.01 units, −32768 NoData, per-cell `wse_offset_cm`). The API returns decoded values.
  - Validated against `products.flow_frame` output for the citywide 120 m and Velachery 30 m runs at strides 1, 2, 4 and 8.
- **2026-11-08 flow promoted:**
  - `GET /v3/simulations/{run_id}/flow` (`v3GetFlowFrame`) is mounted by B49 (commit 17bf87c) and moved from `proposed_paths` into the section's `paths` and the top-level `paths`, with `x-current-runtime-status: 200`.
  - The runtime still accepts optional `resolution`/`focus_area` query parameters that the contract does not define. B49 should drop them, or ask to add them.
  - The contract now has 20 operations.
- **2026-11-08 flow drift resolved:** B49 commit 9cb4054 removes the undocumented `resolution`/`focus_area` parameters. Runtime parameters are now `run_id`, `frame_index` and `stride`, and responses are 200/404/422/503, matching the contract. Tests: 170 passed.
- **2026-11-08 worker field (OD-2026-11-08c):** optional `EngineStatus.worker` = {mode persistent|per_run|inline, state warm|cold|starting|down, device cuda|cpu|null, pid, jobs_done, restarts, warmup}. Additive, matching B47 commit dec0abe.

- **2026-11-10 live mode (CR-021 / OD-2026-11-10), additive:**
  - **New operations:** `GET /v3/live/status` (`LiveStatus`), `GET /v3/live/latest` (`LiveLatest`) and `POST /v3/live/refresh` (202 `LiveRefreshAccepted`, 429, 503), under the new `planned_paths` key (not yet mounted; owner B51).
  - **New schemas:** `RunKind`, `SourceHealth`, `LiveError`.
  - **SimulationRun:** gains `run_kind`, `mode: live` and a `live` block.
  - **Overview:** gains `live`, and its `badge` is widened to LIVE FORECAST / REPLAY / WHAT-IF alongside DEMO / SIMULATION.
  - **Three-stage lifecycle:** `planned_paths` (contract-first, not mounted) → `proposed_paths` (mounted and tested by the lane) → `paths` (promoted by the Integrator).
  - **run_kind, not source_mode:** LIVE_FORECAST is a `run_kind`, not a `source_mode`. Results stay SIMULATED and inputs keep MODEL_FORECAST or PUBLISHED_SNAPSHOT.
- **2026-11-10 live operations promoted:** `GET /v3/live/status`, `GET /v3/live/latest` and `POST /v3/live/refresh` are mounted by B51 (d987199, 818c7fc) and moved from `planned_paths` into the section and top-level `paths` with status 200. The AI service now has 34 paths and 36 operations; 200 tests pass, including runtime parity.
- **2026-11-15 large-grid binary and tile delivery (B59, OD-2026-11-14), additive:**
  - **Operations:** `GET /v3/simulations/{run_id}/depth.bin` and `flow.bin` (bbox and stride; 4.2 M-cell cap returns 422); `depth-tiles/{level}/{ty}/{tx}` and `flow-tiles/{level}/{ty}/{tx}` (256x256 tiles, levels 0-4, 204 when dry); `tiles` (`TileIndex`).
  - **Format:** TGV3 binary. The header is magic, version, kind and a JSON header with the grid, window, encoding and times. Depth is uint16 mm (0 = dry, 65535 = outside the domain). Flow is three int16 planes (u, v, wse) at 0.01; -32768 = missing; wse uses the EGM2008 datum.
  - **Unchanged:** the JSON `/depth` and `/flow` operations.
  - **Sequencing deviation:** Lane B mounted these before sending the draft (8b8b758, 55b782e). They are read-only and additive, and the Integrator's runtime check matched every operationId and response. They are therefore recorded straight into `paths` (status 200) instead of `planned_paths`. Validator: 39 paths, 41 operations; tests: 209 passed, including parity.
- **2026-11-15 cell size (CR-022), additive and optional; drafted by Lane B before mounting:**
  - `SimulationRequest.cell_m` takes 30, 60, 90 or 120. It applies to citywide runs only; it returns 422 with `resolution=focus`; it defaults to the service setting (120); it is part of the cache key.
  - `LiveStatus.cell_size_m` and `LiveStatus.cpu_fallback_cell_size_m` are added.
  - `SimulationRun.grid.cell_size_m` remains the truth for each run.
  - The runtime accepts `cell_m` only after B61 mounts it.
- **2026-11-15 A31 display mask (B61, CR-022), drafted before mounting:**
  - **Operations:** `GET /v3/static/display-mask.bin` (cell_m = 30 only; bbox; stride 1-16; 404/422/503) and `GET /v3/static/display-mask-tiles/{level}/{ty}/{tx}` (cell-aligned 256x256 tiles at stride 2^level, one-to-one with the depth tiles; 204 when the whole tile is outside the grid).
  - **Format:** TGV3 kind 3 (mask), with a uint8 `cell_class` payload: 0 plausible, 1 water body, 2 channel, 3 quarry, 4 DEM artefact, 255 outside.
  - **Header:** `DisplayMaskHeader`, carrying the classes, the A31 `display_rules` and `depth_colour_cap_m` = 3.
  - **Status:** recorded under the new `draft_paths` stage. B47's test helper reads `planned_paths`, so unmounted operations can no longer sit there.
  - **Draft checks:** class counts 1,052,843 / 27,955 / 29,379 / 1,948 / 63,535 add up to A30's 1,175,660 active cells; with 1,235,540 outside they make the 1,760 x 1,370 grid.
- **2026-11-16 display mask promoted:** `display-mask.bin` and `display-mask-tiles` are mounted by B61 (eb58e97) and promoted from `draft_paths` to `paths` (status 200) after a runtime-parity check. The contract now has 41 paths and 43 operations; 236 tests pass.
  - **Corrections from Lane B's review:**
    - `cell_m` is a plain integer, default 30; values other than 30 return 404, not 422, as the runtime does.
    - The `DisplayMaskHeader` example grid is corrected to the real `citywide_30m` lattice: rows 1760, cols 1370, origin (390000, 1471620).
    - The header gains a `tile` object on tile responses.
- **2026-11-16 per-run 30 m grid version (B61), drafted before mounting:**
  - **Request:** `SimulationRequest.grid_version` (v1 | v2; 30 m citywide only, otherwise 422). The service default is v2 (`TWINGUARD_V3_GRID_30M`). It is part of the cache key; what-if runs inherit it.
  - **Run and live status:** `GridSpec.grid_name` and `grid_version` (stored 30 m runs without them read as v1). `LiveStatus.grid_version`. Provenance names the static grid.
  - **Display mask:** both operations gain the `grid_version` query (default v1, so their meaning is unchanged; 503 when that version's file is not installed). `DisplayMaskHeader` gains `grid_version` and `grid_name`; `source.task` is A31 or A32.
  - **Mask files:** v1 is `data/features/simulation/a31_deep_cells_v1/display_mask_citywide_30m.npz` (SHA-256 907ecb01…). v2 is **`data/features/simulation/a31_deep_cells_v1/display_mask_citywide_30m_v2.npz`** (A32, 57e6151, SHA-256 145ad2ee…). The `a31_deep_cells_v2/` intermediate was superseded and removed by Lane A.
  - **Status:** recorded; runtime acceptance once B61 mounts it. Tests: 219 passed.
- **2026-11-16 grid_version mounted:** B61 (01439a5) mounts every recorded grid-version field and the mask `grid_version` query. The Integrator checked the runtime OpenAPI (the request model has `grid_version`; both mask operations take it). There is no structural change: the fields already sat in promoted schemas and operations.
- **2026-11-17 live forecast-model spread (B66), additive and optional; drafted before mounting:**
  - **New schema** `LiveForecastSpread`:
    - the driving model;
    - per-model 72 h domain-mean total and maximum hourly rain, status, and whether the run used it;
    - min, max, range and ratio;
    - `agreement` (disagree when ratio > 3 or range > 50 mm), `source_mode` MODEL_FORECAST and the disclaimer.
  - **Where it appears:** `LiveLatest.forecast_spread` (so `LiveStatus.latest` too) and `SimulationRun.live.forecast_spread`. All are nullable; runs before B66 have null.
  - **Background:** Lane B found that every live run so far is driven by **ECMWF alone**. UKMO and ICON are fetched and then discarded, and on 2026-11-17 the models disagreed strongly (about 150 mm, 17 mm and 0 mm over 17–20 Nov in the coordinator's spot check). This field makes the single-model basis and the disagreement visible. Running extra model members would be a separate CR.
- **2026-11-17 live members (B68, CR-023), additive and optional; drafted before mounting:**
  - **New schema** `LiveMember`: role (driest or median), model and label, 60 m grid, state, `run_id` (null when skipped), `skipped_reason`, the B66 total, summary and device.
  - **Where it appears:** `SimulationRun.live.members[]` on the headline, `LiveLatest.members[]` (copied from the headline), and `SimulationRun.live.member_of` on each member run.
  - **Unchanged:** `/v3/live/latest` and `last_good_run_id` still point to the ECMWF 30 m headline. Members are reachable through the existing `/v3/simulations/{run_id}` operations.
- **2026-11-18 9-tab data additions (B74), additive; drafted before mounting:**
  - **Schemas:** `LiveForecastSpread.models[].hourly_mm` and `next24_mm`; `Provenance.stats`; new `WardSeries`, `Reservoir`/`ReservoirList`, `EvacuationPlan` and `SystemInfo`; a `rivers` value for `/v3/static/{layer}`.
  - **New operations** under `draft_paths`: `v3GetWardSeries`, `v3GetReservoirs`, `v3GetEvacuationPlan` and `v3GetSystemInfo`.
  - **Integrator corrections and rules:**
    - `Reservoir.capacity_mcm` is in **million cubic metres**. The draft quoted mcft figures (3,645 mcft = 103.2 MCM), so `capacity_mcft` and `capacity_basis` (assumption unless an authoritative table is cited) were added.
    - FRL and projected storage stay null with notes.
    - Evacuation uses a 0.5 m default threshold, labelled ASSUMPTION (a person rule; the 0.30 m road rule is for vehicles).
    - No confidence score anywhere.
- **2026-11-18 B74 promoted:** ward series, reservoirs, evacuation and system are mounted by B74 (eef203c) and promoted from `draft_paths` to `paths` (status 200) after a runtime-parity check; the `rivers` layer is mounted. The contract now has 45 paths and 47 operations; 267 tests pass.
- **2026-11-20 run catalogue (B75, OD-2026-11-20), additive; drafted before mounting:**
  - **Query:** `GET /v3/simulations` gains `view` (all | catalogue, default all, which is unchanged and byte-identical).
  - **SimulationRun:** gains `catalogue_role` and `featured_label`. Both are present ONLY in catalogue responses and omitted elsewhere.
  - **SimulationList:** gains `canonical` {event_key: run_id} and `default_baseline_run_id`.
  - **Catalogue contents:** 3 canonical 30 m v2 event replays, the latest live headline and its completed members, and up to 5 of the user's completed runs from the last 24 h.
  - **What-if baseline:** stays required. The UI picks defaults from `canonical` and `default_baseline_run_id`.
- **2026-11-29 frame availability (B79/B80, post-v1.1), additive; drafted before mounting:**
  - **Finding** (coordinator's full e2e recheck on 7d420d2: 99/104 on RTX 3050, all 5 failures on the What-if tab):
    - with no what-if in the last 24 h, the tab falls back to `whatif-20261124T130223Z-ec8b82d6`;
    - its baseline, live run `sim-20261124T124605Z-5f3d1c7e`, lost its frames to CR-022 retention;
    - `depth.bin` and `/comparison` therefore return 503 `unavailable`, and the panels show "—" with no reason. The summary Impact table still works.
  - **SimulationRun** gains `frames_available` (boolean) and `frames_removed_reason` (`live_retention` | null). Both are present in every SimulationRun response: detail, `view=all` and `view=catalogue`. This deliberately relaxes B75's byte-identical default-list rule for these two fields only.
  - **Unchanged:** every operation, the 503 `unavailable` for frame requests on a run without frames, and the required what-if baseline.
  - **Client rule (B80):** when the what-if run or its baseline has `frames_available=false`, do not request frame data or `/comparison`. Show a labelled reason and the summary comparison. Prefer a fallback what-if whose baseline still has frames, and offer "Run this scenario on today's forecast" (`POST /v3/simulations`, mode what_if, same modifiers, baseline = `default_baseline_run_id`).
- **2026-11-29 frame availability mounted:** B79 (f21f54c) serves `frames_available` and `frames_removed_reason` on every SimulationRun.
  - **Integrator check on live :8000:** pruned live run `sim-20261124T124605Z-5f3d1c7e` reports false/live_retention, and its `depth.bin` still returns 503; what-if `whatif-20261124T130223Z-ec8b82d6` reports true/null; all catalogue rows report true/null.
  - **Status:** promoted from DRAFT to mounted. Queued, running and failed runs report false/null. 81 contract and live tests pass.
- **2026-11-29 v1.2 drafts (OD-2026-11-29), additive; drafted before mounting:**
  - **R1 citywide roads (B81), in `draft_paths`:**
    - `v3GetRoadNetwork` `GET /v3/static/road-network` returns the new `RoadNetworkInfo` schema: network version, edge count, classes and the vector-tile template.
    - `v3GetRoadTile` `GET /v3/static/road-tiles/{z}/{x}/{y}.pbf` returns MVT tiles with `edge_index` as the feature id and `road_class_index`.
    - `v3GetRoadStatesBinary` `GET /v3/simulations/{run_id}/roads.bin` returns TGR1: a uint8 state and uint16 depth_cm per edge, in network order, for the whole city, with no bbox or cap.
    - The JSON `/roads` operation (bbox, 20,000-edge cap) is unchanged. The UI colours tiles through feature-state from `roads.bin`.
    - Lane B may refine the draft before mounting and sends the changes to the Integrator.
  - **B78 frame stats:** `Frame.max_depth_m`, `wet_cells` and `wet_area_km2` cover the full-resolution frame with the display mask applied. They sit in the frame list only; the TGV3 header is unchanged.
  - **Drafts Lane B writes and sends before mounting:** observed rainfall (B84), forecast skill (B85), reservoir releases (B87, only if data exists), the evacuation planner (B89), alerts and outbox (B91) and citizen reports (B93).
- **2026-11-29 B78 basis agreed with Lane B:**
  - **Cells counted:** class 0 only on grids with a display mask (A31 for v1, A32 for v2), which excludes water bodies, channels, quarries, class 4 and outside cells. All active cells count on grids without a mask.
  - **Definitions:** depth_cm >= 10 counts as wet; area = wet_cells x cell^2.
  - **Storage:** a `frame_stats.json` sidecar per run, with its basis recorded.
  - **Consequence:** the frame max can be lower than the summary peak, and the description says so.
- **2026-11-29 B78 mounted:** frame stats checked on :8000 after the 15:05 IST restart.
  - **Runs with stats:** canonical 2015 has 97/97 frames (max 7.49 m, peak wet 373.9 km2); all 3 canonical runs and the live headline and member are complete.
  - **Cleared run:** sim-20261124T124605Z-5f3d1c7e (frames_available=false) reports null.
  - **Gap:** user runs completed before B78 have null until Lane B backfills them.
  - **Status:** promoted from DRAFT to mounted.
- **2026-11-29 B81 draft refinements agreed (Lane B):**
  - **TGR1 header:** gains format, valid_time_utc, grid_name, counts, depth_nodata and source_mode. The layout is unchanged.
  - **RoadNetworkInfo:** contract fields only.
  - **State rule:** the service's /roads and /routes segment rule (tunnels at half the threshold; bridges and flyovers UNKNOWN), not A37's structure flag, so map, list and routes agree. On the Velachery bbox, 15,942/15,942 drivable edges agree with JSON /roads on 6 runs.
  - **Grids:** 60 m members use citywide_60m; a grid without an edge-cell file gives 503 with the reason.
  - **Tiles:** immutable plus ETag; 204 inside the range with no roads, 404 outside.
- **2026-11-29 B81 promoted:** `v3GetRoadNetwork`, `v3GetRoadTile` and `v3GetRoadStatesBinary` moved from `draft_paths` to `paths` after the runtime-parity check on :8000 (restarted 19:49 IST from d202b86).
  - **Network and tiles:** cma_drive_v1 with 493,112 edges. Tile 200 (immutable plus ETag), 204 for an empty tile, 404 out of range.
  - **roads.bin:** 2015 canonical 402 KB gzip (122,568 blocked at peak); live headline 164 KB; a cleared run returns 503 with the reason.
  - **Routing:** Ambattur -> Tambaram is found on live; the 2015 peak gives no_route with the dry baseline.
- **2026-11-29 B91 alerts drafted (Lane B proposal, Integrator review):**
  - **In `draft_paths`:** `v3ListAlerts` `GET /v3/alerts` and `v3GetAlertStatus` `GET /v3/alerts/status`.
  - **New schemas:** `Alert`, `AlertList`, `AlertStatus` and `AlertDelivery`. Ids follow `alr-YYYYMMDDTHHMMSSZ-<8 hex>`.
  - **Behaviour:** rules run after each live headline is published; there is no POST. Delivery is console plus a file outbox (append-only JSONL, rotated monthly, never deleted). The webhook is off unless the owner sets the URL. SMS and WhatsApp are hard-disabled (M10).
  - **Integrator refinements:**
    1. **Fresh snapshots only:** `reservoir_storage` fires only when the CFM-DSS snapshot's `source_date` is at most 48 h old; otherwise it is skipped and the skip is recorded. Storage_pct rests on the assumed A28 capacity, so `capacity_basis` is 'assumption'.
    2. **Webhook:** https URLs only, no redirects, 5 s timeout, one attempt, and the URL is never logged or returned.
    3. **Disclaimer:** a constant on every alert and list; severity has no 'critical'.
    4. **UI:** B92 already exists for the alert log panel; /v3/alerts is not API-only.
- **2026-11-29 B91 promoted:** `v3ListAlerts` and `v3GetAlertStatus` moved to `paths` after the :8000 check (restart 20:15 IST from 9575920).
  - **Status endpoint:** enabled; console and file enabled; webhook disabled and not configured; SMS and WhatsApp hard_disabled.
  - **List endpoint:** returns an empty list with the disclaimer; a malformed `since` gives 422. No cycle had run since the restart.
- **2026-11-29 B84/B85 drafted (Lane B proposal, Integrator review):**
  - **SourceMode** gains three values:
    - `OBSERVED_SATELLITE` (IMERG, not gauges);
    - `REANALYSIS` (ERA5 via the Open-Meteo archive; never shown as observed);
    - `DERIVED`.
  - **B84:** new `ObservedRainfall` on `SimulationRun.observed_rainfall`, for replays with an IMERG file. New `ObservedSoFar` on `LiveLatest.observed_so_far` and `SimulationRun.live.observed_so_far`, computed when read. The service reads only A40 files and never calls Earth Engine.
  - **B85:** `v3GetForecastSkill` `GET /v3/forecast-skill?reference=imerg|era5` returns `ForecastSkill`.
  - **Integrator corrections:**
    1. **ERA5 labelling:** the ERA5 reference is `REANALYSIS`, not an observation.
    2. **Computed caveat:** `small_sample_note` is computed from the sample (n and events reached), not a fixed "windows were dry". `events_in_sample` and `event_threshold_mm` are added.
    3. **Archive calls:** ERA5 archive calls are cached forever, capped at one batch a day and counted in the existing budget.
- **2026-11-30 B84 mounted:** checked on :8000 (restarted from 4848804).
  - **2023 canonical observed_rainfall:** OBSERVED_SATELLITE, permanent, 129.9 vs forcing 129.4 mm, event 279.3 mm, 96/96, exact attribution.
  - **live observed_so_far:** available=false with the measured latency of 50.5 h; the IMERG archive has not been refreshed since 28 Nov.
  - **What-if runs:** null.
  - **Status:** fields promoted from DRAFT. 6c7a42e (measured-latency reason, future images ignored) goes live at the next restart.
- **2026-11-30 B102 drafted:**
  - **LiveStatus.sources:** gains an optional `imerg` entry (SourceHealth). No new state values.
  - **SourceHealth:** gains `latency_h`.
  - **Rationale:** the refresh runs inside the product (live-loop subprocess) by the coordinator's decision, with no OS scheduled task.
- **2026-11-30 B85 and B102 promoted:** checked on :8000 (restart 12:33 IST from df8398b).
  - **`/v3/forecast-skill`:** imerg n=5, OBSERVED_SATELLITE / provisional, note computed; ECMWF +4.8, ICON +7.5, UKMO +21.8 mm; a bad reference gives 422.
  - **`sources.imerg`:** ok, latency_h 28.1, calls_today null.
  - **Budget:** open_meteo calls_today 777 includes the external-calls ledger.
  - **Schema additions:** `reference.run` and `min_window_age_h` (served by B85).
- **2026-11-30 B99 drafted:**
  - **`SimulationRun.superseded`** (nullable {superseded_by, superseded_at, label}) is present in every SimulationRun response.
  - **`SimulationList.superseded`** {run_id: label} appears in the catalogue view only; there is no new catalogue_role.
  - **Canonical switch:** 2023-12-03 now points to evt-20261130T064333Z-bda747ad. evt-20261124T125827Z-2ea578e2 is kept and protected from archiving.
- **2026-11-30 B103 drafted:** `SystemInfo.storage` {runs_archive {runs, bytes}, live_retention {keep_last, keep_frames}} is optional and computed on read (OD-2026-11-30b visibility).
- **2026-12-02 B99 mounted:** superseded fields committed in 19087f0. Integrator checked :8000: 2ea578e2 carries superseded (by bda747ad), and the catalogue map has its label. SystemInfo.storage (B103) is promoted after the next restart.
- **2026-12-02 B93 citizen reports drafted (Lane B proposal, Integrator review):**
  - **In `draft_paths`:**
    - `v3CreateReport` `POST /v3/reports`: JSON with an optional base64 photo; no personal fields; returns 202 pending.
    - `v3ListReports` `GET /v3/reports`: approved only.
    - `v3GetReportPhoto`.
  - **New schemas:** `CitizenReportCreate`, `CitizenReportAccepted`, `CitizenReport` and `CitizenReportList`.
  - **SourceMode** gains `CITIZEN_REPORT`.
  - **Moderation:** CLI only; nothing is deleted.
  - **Integrator corrections:**
    1. **Rate limit:** behind the Vite proxy or a tunnel every client shares one address. The per-address limit is used only where the client address is trustworthy (a direct connection, or a proxy header such as CF-Connecting-IP when the owner explicitly enables it). The 200 a day global cap always applies and is reported in the 429.
    2. **No UI moderation in v1.2:** B94 drops its moderation view and shows a pending-submission notice.
    3. **Privacy notice:** the submit form tells the user not to photograph faces or number plates, and that reports are unverified.
- **2026-12-02:** `ApiError.code` gains `too_large` (413) and `unsupported_media_type` (415), from B93 (3182b4e).
