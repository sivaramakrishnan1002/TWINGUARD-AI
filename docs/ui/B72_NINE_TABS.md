# B72: nine tabs, each with its own dominant view

Owner request (2026-11-18): replicate `docs/ui/reference_images/owner_9tab_reference_20261118.webp`. Don't put the digital twin on every tab: each tab must be dominant in its own area. Brief: `docs/ui/CHATGPT_UI_REDESIGN_BRIEF.md` §3–5.

**Rule kept:** the full 3D Mapbox twin mounts only on **1 Command Overview**, **3 Flood Simulation** and **9 Digital Twin Studio & Data**. The other six tabs use purpose-built views:
- a lightweight canvas 2D map (`frontend/src/ui/product/flatmap.tsx`), which redraws only when its inputs or the view change (no animation loop);
- SVG charts;
- tables.

Every value comes from the C4 v3 API. Where the API has no field yet, the UI shows "—" with a tooltip giving the reason. No number is invented.

## Tabs

| # | Tab | Dominant view | Data (C4 v3) |
|---|---|---|---|
| 1 | Command Overview | 3D city (Mapbox) | run summary (max depth, flooded area, wards, people exposed), wards (risk counts), incidents (grouped alerts), live forecast spread, frames (timeline). City risk is **derived from the ward risk counts** and labelled so (HIGH if any ward is severe or ≥ 20 % are high; General's decision, no official rule). |
| 2 | Live Forecast & Weather | Model cards plus an hourly + cumulative rainfall chart (SVG) | `forecast_spread.models[]`: total, peak 1 h, and B74 `hourly_mm` / `next24_mm`; live status (updated, next, refresh); members (driest / median runs); `provenance.stats` (cycle time, active cells); `/status` (GPU); flood preview = the live run's peak frame on a 2D map. |
| 3 | Flood Simulation | 3D map player | run list (live / replays / what-ifs), new-run form (event / custom / forecast, duration, grid), map layers, per-frame extent / max depth / wards, inundation growth (sampled frames), depth legend with "Normal river / lake" and **"Uncertain (terrain data)"** (A31/A32 class 4, hatched ≥ 1 m; General's decision). |
| 4 | Ward Impact | 2D 200-ward choropleth | `/static/wards` shapes, `/wards` per frame (risk, depth, people, buildings, roads), zone filter, selected ward with shape and the **B74 ward series** (max and mean flooded depth over time), KPI strip from the run summary. |
| 5 | Road Network & Routing | 2D three-state road map | bundled OSM major roads (context), `/roads` for the box in view (passable / blocked / unknown), `POST /routes`: safe route (chosen policy, green) vs normal route (the API's dry baseline, amber), blocked roads (top by depth), road share donut. Opens on the Adyar → Anna Nagar quick pick, computed live. |
| 6 | Emergency & Shelters | 2D shelters / incidents / access map | `/incidents` (generated: true; critical / warning / watch counts), `/shelters` (reachable / cut off, demand / served / unserved / unreachable), `/scenario-resources` (SCENARIO_INPUT, editable) + `/emergency-plan` (assigned), **B74 `/evacuation`** (people to move, placed, **unplaced shown prominently**, targets with travel time and "conditional", and the API's ASSUMPTION basis). |
| 7 | What-if Scenario Lab | Three 2D extent panels: baseline / what-if / difference (newly flooded in red) | peak frame of each run, `/comparison`, both runs' summaries (Δ %), builder (rain %, release, tide, duration, grid → `POST /simulations` mode what_if), saved what-if runs. The insight sentence is computed from the two summaries. |
| 8 | Reservoirs & Rivers | 2D schematic: CMA boundary, rivers and the Buckingham Canal, reservoirs with storage % | **B74 `/static/rivers`** (OSM, ODbL), **B74 `/v3/reservoirs`** (level, storage, storage %, assumed capacity). FRL and the 72 h projection are null in the API, so they show "—" with the API's note. Published history trend is on request only (CFM-DSS, no polling). ≥ 90 % alert strip, derived and labelled. Coupling assumption note, 2015 replay. |
| 9 | Digital Twin Studio & Data | 3D city (Mapbox) | layer list with counts, **lighting presets** (Mapbox Standard day / dusk / night / dawn), water style (realistic animated / analysis), camera tour over the four focus areas, **B74 `/v3/system`** (sources with state and freshness, licences, weather-call budget, facts). Model confidence shows forecast agreement + grid + **"not validated against observed depths"** (no score). Also GPU, engine, quality tier, JS heap, selected object. |

Header on every tab (unchanged, already matched the reference): logo, Chennai, run badge, date/time IST, temperature, RH, wind. Then the 9-tab bar (two-line labels with icons) and the amber disclaimer strip.

## Performance (B70 rules)

- Only the active tab mounts; the 3D twin is created only on tabs 1, 3 and 9. The 2D tabs draw one canvas each, redrawn on change only, so tabs 2 and 4–8 put no load on the GPU when idle.
- Depth rasters for the 2D views are cached per frame (`WeakMap`) and drawn with one affine `drawImage`.
- Measured in the e2e (see Tests).
- Memory (27 Nov): Open Buildings 2.5D extrusion tiles hold about 4 MB of JS heap each. Three street-level views of a 30 m run kept about 400 MB of building tiles in Mapbox's off-screen cache, which was uncapped on the high tier and 160 tiles on medium. The tile cache is now 8 / 8 / 4 tiles (high / medium / low), and high-tier buildings start at z13 like medium. Frame caches hold 8 frames.
- A tier change now always applies: it waits for the map's own layers, not for `isStyleLoaded()`, which is false while tiles load. Flooded buildings are recoloured when building tiles finish loading.

## Tests

- UI unit tests: all nine tabs render with semantic navigation and one `aria-current`; panel names updated. Honesty checks kept: generated incidents, SCENARIO_INPUT resources, PUBLISHED_SNAPSHOT / freshness unknown, REPLAY labels, ASSUMPTION for reservoir coupling, "not validated against observed depths" in the Studio.
- e2e `tests/e2e/ui_7tabs_e2e.mjs` (filename kept for existing references) now tours **9 tabs**. Per tab:
  - the dominant view (3D twin only on 1 / 3 / 9; a 2D map or the forecast charts elsewhere);
  - 0 console errors;
  - layout share of the dominant view at 1366×768 and 1920×1080.

  New data checks:
  - overview frame and peak max depth, wards and derived city risk vs /v3;
  - simulation peak extent and frame wards vs /v3;
  - forecast card count vs live spread;
  - ward ranking vs the deepest /v3 ward, and the ward series drawn;
  - safe vs normal route compared;
  - what-if panels with km²;
  - /v3/reservoirs cards, the on-request trend, and the rivers request.
- **Final e2e, 27 Nov 2026 (live run 22:08 IST, Dec 2015 30 m v2 replay):**

  | GPU | Checks | JS heap at check | Peak (stage) | FPS idle / pan / playback |
  |---|---|---|---|---|
  | RTX 3050 | 104 / 104 | 350 MB | 428 MB (Royapuram street level) | 143.5 / 281.7 / 140.7 |
  | Iris Xe | 104 / 104 | 323 MB | 432 MB (Velachery street level) | 144.0 / 286.1 / 140.6 |

  The e2e now records the heap per stage (`heapByStage` in `e2e_results.json`). Large API bodies are reduced in the page: a 30 m depth frame is about 11 MB of JSON and stalled the CDP call.
- `tools/ui/capture_9tabs.mjs`: 1920×1080 capture of all nine tabs. It reports per tab whether the twin is mounted, the number of 2D maps, and the console errors.

## Screenshots

`docs/ui/screenshots/b72_9tabs/`: `NN_<tab>.webp` (1920×1080) and `NN_<tab>_vs_reference.webp` (owner tile beside the build). Captured on 27 Nov 2026 on the live forecast issued at 22:08 IST, at its peak frame 58 (`capture_9tabs.mjs … peak`). All 9 tabs had 0 console errors, and the twin was mounted only on tabs 1, 3 and 9 (`capture.json`). Made with `tools/ui/compose_b72_sbs.py`.

## Known gaps (shown as "—", never filled with made-up values)

- Forecast hourly chart and next-24 h totals: B74 fields arrive with the first live cycle after the API restart (older runs have null).
- Reservoir FRL and the +72 h projection: null in `/v3/reservoirs` (the API notes say why). Kannankottai-Thervoy Kandigai is not in `/v3/reservoirs`.
- Active cells / compute time: `provenance.stats` exists only for runs after B74.

## Honesty notes (27 Nov polish)

- Overview / Simulation "this frame" max depth and flooded area (B83, 29 Nov): the API's full-resolution per-frame values (`frames[i].max_depth_m`, `wet_area_km2`, B78). On 30 m grids these count display-mask class 0 only, so a frame max can be below the summary peak (2015 frame 50: 2.63 m, against a 3.11 m raster max). The Inundation Growth chart uses them too, with no depth downloads. Only when the fields are null (runs from before B78 whose frames were cleared) does the UI fall back to the loaded raster, labelled "≥ X m (1-in-4 cell sample)" or "~X km²".
- What-if: an older what-if (none in the last 24 h) is compared with the run it was built on, not with today's live run. The three panel areas use one definition (peak frame, cells ≥ 0.10 m, a sample estimate for 30 m runs). The run summaries stay in Impact Comparison.
- Reservoirs: every mapped reservoir has a card. Kannankottai-Thervoy Kandigai shows "—" because it is not in `/v3/reservoirs`. History loads once when the tab opens (no polling).

## B80: what-if whose flood frames were cleared (29 Nov)

Live retention keeps flood frames only for the newest 4 live forecasts. A what-if built on an older live run can therefore lose its baseline's frames, and `depth.bin`, tiles and `/comparison` then answer 503. Since B79, every `SimulationRun` carries `frames_available` and `frames_removed_reason`.

- The tab checks the flag on the what-if **and** on its baseline. For a run without frames it requests no depth, tiles or comparison, so there are no 503s and no console errors.
- The panel shows a labelled note, for example "Baseline flood frames were cleared by the automatic clean-up (only the newest 4 live forecasts keep them); summary comparison below". The affected panels say "frames cleared" instead of a bare "—". The Impact Comparison table (run summaries) stays.
- **Run this scenario on today's forecast** re-runs the same modifiers (rainfall, release, tide, duration) with today's default baseline (`default_baseline_run_id`).
- Default choice (`pickWhatIf` in `runs.ts`): recent scenarios first, then older ones. Within each group, a what-if whose own and baseline frames are both available wins.
- `?tab=what-if&scenario=<run_id>` opens a specific what-if.
- Tests: a unit test in `tests/ui/product/runs.test.mjs` (stale baseline not picked when a viewable one exists, plus the note text), and e2e step 10, which opens a stale what-if from the API and checks no cleared-run requests, the note, the table, the re-run action and 0 console errors.
