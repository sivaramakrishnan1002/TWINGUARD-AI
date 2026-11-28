# Architecture and technology stack

*Refreshed 17 Nov 2026 for v1.1 (B69; previous refresh 10 Nov 2026, B55) for the final-year product (OD-2026-11-07). The October design notes are kept in the [Decision Log](04_Decision_Log.md) and [Progress and Chronicle](09_Progress_and_Chronicle.md). This chapter describes what runs now.* [repo]

## The pipeline in one line

**Rainfall + reservoirs → flood simulation → 3D digital twin → impact, three-state routing and shelters → what-if comparison**, for Chennai. The owner records this integration as the project's contribution (OD-2026-11-07 §6). Every result is labelled `SIMULATED`, and inputs keep their own source class (`REPLAY`, `MODEL_FORECAST`, `PUBLISHED_SNAPSHOT`, `SCENARIO_INPUT`, `STATIC_REFERENCE`). [repo: `docs/master/FINAL_YEAR_OWNER_DECISIONS.md`, `docs/api/ai-service.yaml`]

```
 Open-Meteo forecast grid ─┐        CFM-DSS reservoir snapshot ─┐ (A28 storage rule, ASSUMPTION)
 (ECMWF, UKMO, ICON)       │                                     │
 IMERG/ERA5 event replay ──┼──► A25 flood engine (citywide 30/60/90/120 m, 30 m focus; CUDA or NumPy)
 user rainfall / what-if ──┘          │ depth frames, flow (u, v, wse), peak, ward/building/road products
                                      ▼
        AI service /v3 (FastAPI; run queue, persistent GPU worker, live scheduler with spread and members,
                        binary frames and tiles, compressed caches, A31/A32 display mask)
                                      │  same-origin /api/ai/  (nginx in the package, Vite proxy in development)
                                      ▼
   React UI: 9 tabs; Mapbox GL JS 3D city on 3 of them (Open Buildings heights, three.js water) · Cesium Satellite 3D option
```

## Components

| Component | What it does | Where |
|---|---|---|
| **Flood engine (A25/A26/A27/A28)** | A local-inertial shallow-water solver on the Copernicus GLO-30 surface DEM. Event, custom, forecast and what-if forcing; 1 or 3 parameter members. | `services/flood_engine/` (Lane A) |
| **Citywide grids (A30, A31)** | Citywide grids at 120, 90, 60 and 30 m (A30: 1,760 × 1,370 cells, 1.18 M active at 30 m), plus 30 m nested focus areas (Velachery, Adyar, T. Nagar, Porur). `citywide_30m_v2` is the 30 m grid with spurious DEM pits filled (rule A31-PITFILL-v1, 15,088 cells raised); it is the default 30 m grid. v1 stays selectable per run (`grid_version`). | `data/features/live/a25_static_v1/` (bundle, git-ignored) |
| **CUDA backend (A26)** | Optional PyTorch float32 solver with CUDA-graph time steps. It matches NumPy within tolerance (peak depth < 1 mm, flooded IoU ≥ 0.9995). NumPy stays the default and the fallback. | `services/flood_engine/hires_torch.py` |
| **Flow export (A27)** | Per-frame depth-averaged velocity `u`, `v` and water-surface elevation (EGM2008), cell-centred, int16 × 0.01. | `flow.npz` per run |
| **Reservoir coupling (A28)** | Rule `A28-RES-STORAGE-v1` turns the CFM-DSS storage percentage into an **assumed** outlet inflow: none below 90 % full, a linear ramp to 100 %, then 2 × Q_ctrl. It is never shown as an observed release. | `services/flood_engine/reservoir_coupling.py` |
| **AI service, C4 v3** | 32 paths / 34 operations (running service, 28 Nov): ward series, evacuation plan, reservoirs, system info and the rivers layer (B74), the run catalogue `view=catalogue` (B75), plus status, overview, weather, events, simulations (JSON depth and flow, **binary `depth.bin`/`flow.bin` and 256 × 256 cell-aligned tiles**, buildings, wards, roads, shelters, incidents, emergency plan, comparison), routes, scenario resources, static layers, the **display mask**, and live status/latest/refresh. Binary frames use the TGV3 format (uint16 mm depth; int16 u, v, wse). | `services/ai-service/app/v3/`, contract `docs/api/ai-service.yaml` |
| **Display mask (A31/A32, B61)** | One class per 30 m cell: plausible flood, water body, channel, quarry, DEM artefact, outside. The UI uses it to draw rivers and tanks as water features, hide quarries and hatch uncertain DEM pits. v1 (A31) belongs to `citywide_30m`, v2 (A32) to `citywide_30m_v2`; each run gets the mask of its own grid. | `GET /v3/static/display-mask.bin`, `/display-mask-tiles/…` |
| **Run manager** | One simulation at a time with up to 4 queued; **user-submitted runs go ahead of queued live runs** (B61). Identical requests return `cached`. Runs store depth and flow as **per-frame zlib (TGZS) caches**, read one frame at a time (B63): a 72 h 30 m live run takes about 64 MB instead of 2.8 GB, with byte-identical responses. | `app/v3/runs.py`, `app/v3/frames.py` |
| **Persistent GPU worker (OD-2026-11-08c)** | One long-lived child process warms CUDA once and frees cached GPU memory between jobs (one GPU job at a time on the 4 GB card). A crash or CUDA error triggers one CPU rerun with `fallback_reason` recorded. | `app/v3/gpu_worker.py` |
| **Live scheduler (CR-021, CR-022, CR-023)** | A 72 h citywide forecast every 3 h, plus start-up catch-up and manual refresh (at most once per 600 s). The **headline** run is ECMWF at 30 m on `citywide_30m_v2` on CUDA (60 m on CPU). Each run records the **forecast-model spread** (B66): every fetched model's 72 h rainfall over the city and whether the models agree. After the headline is published, **members** (B68) run the driest and median models at 60 m within a 30 min cycle budget. Keeps the last 16 live runs (frames and flow only for the newest 4), the last-good run and `last_error`, and counts Open-Meteo calls against a 5,000/day budget. | `app/v3/live.py` |
| **Decision products** | Three-state roads (passable / blocked / unknown; A21/A08 rule), scipy Dijkstra routes with a dry baseline, shelter reachability and allocation (assumed capacities), incidents generated from results (`generated: true`; aggregated to 120 m blocks on finer grids), and a greedy plan for owner-set resources (`SCENARIO_INPUT`). | `app/v3/analysis.py` |
| **UI (B48–B76)** | React, Vite and Tailwind; a dark control-room layout with **9 tabs** (B72), each with its own dominant view. The **Mapbox GL JS** 3D city (B60, B64: Open Buildings heights, a three.js water layer streamed from the depth tiles, the display mask, flooded buildings coloured by depth, flow particles, limited to the study boundary) mounts only on Command Overview, Flood Simulation and Digital Twin Studio. The other six tabs use a lightweight canvas 2D map, SVG charts and tables that redraw only on change. Run pickers use the B75 catalogue (B76). Cesium with Google Photorealistic 3D Tiles stays as *Satellite 3D*. Missing API fields show "—" with the reason. | `frontend/` (UI session); `docs/ui/B72_NINE_TABS.md` |
| **Building tiles (I28, B60)** | About 1.69 M CMA building footprints with heights, exported from Google Earth Engine (Open Buildings v3 footprints, 2.5D Temporal heights for 2023) and cut into vector tiles served by the UI. | `tools/ui/export_open_buildings_heights.py`, `tools/ui/build_building_tiles.py` |
| **Package (B11)** | Docker Compose: nginx frontend (`:8081`), AI service (`:8000`), backend (`:8080`). Bind-mounted read-only data (including the display masks) and one writable run store. Optional GPU and always-on overlays. | `docker-compose.b11.yml`, `docker-compose.gpu.yml`, `docker-compose.always-on.yml` |

**Memory (B71, 18 Nov 2026):** the service runs with one OpenBLAS thread and size-bounded caches. Measured on :8000: service peak during a live cycle 2,955 → 628 MB working set, idle after a cycle 3,297 → 252 MB, with byte-identical responses. The remaining peak is the engine worker during a 30 m GPU cycle (about 4.5 GB working set, 4.3 GB private). Part of the working set is the engine's memory-mapped frame stacks, which are file-backed and reclaimable; the private part (CUDA context, rain forcing, solver state) is not yet broken down. [repo: `docs/trackb/B71_CYCLE_before_cpu60.json`, `B71_CYCLE_after_gpu30.json`, `B71_MEMORY_before.json`, `B71_MEMORY_after.json`]

## Data flow of a live cycle

1. The scheduler fetches the Open-Meteo multi-model lattice (ECMWF IFS, UK Met Office 10 km, DWD ICON; about 297 counted calls).
2. It records the **forecast spread** from that one fetch: each model's 72 h total over the city and an agree/disagree flag. It then saves the ECMWF snapshot with the run.
3. It reuses the CFM-DSS reservoir snapshot if it is under 24 h old; otherwise it reads it once (2 requests).
4. The engine runs the 72 h headline at 30 m (`citywide_30m_v2`) with the A28 coupling on the persistent GPU worker. Measured on an RTX 3050 Laptop: about 11–15 min, 294 MB of GPU memory (B61, B68). Without CUDA it runs at 60 m on CPU.
5. The result is published as `run_kind: LIVE_FORECAST` (`mode: live`) with a `live` block: issue time, valid window, reservoir `source_date`, coupling rule, forecast spread and the disclaimer "Model forecast — not an official warning".
6. **Members:** the driest and median models run as 60 m members, each driven by that model alone (about 100 s each on the GPU). A member that would push the cycle past 30 min, or whose model is the headline's, is skipped with the reason recorded. The measured cycle of 17 Nov took 744 s in total.
7. The UI polls `GET /v3/live/status` every 60 s and switches to the new live run unless the user pinned another run.

## Technology

| Layer | Choice |
|---|---|
| Engine | Python 3.12, NumPy, SciPy (road connectivity), optional PyTorch 2.14.1 + CUDA 12.6 (`requirements-gpu.txt`) |
| API | FastAPI 0.162, Uvicorn, Pydantic 2 |
| UI | React, Vite, Tailwind; Mapbox GL JS (Standard style) with three.js custom layers; CesiumJS with Google Photorealistic 3D Tiles for *Satellite 3D* |
| Building data | Google Earth Engine (Open Buildings v3 polygons, Open Buildings 2.5D Temporal), exported once to git-ignored files; vector tiles built locally |
| Packaging | Docker Desktop 29.x, Compose, nginx 1.27 |
| Data | EPSG:32644 grids, WGS84 GeoJSON, run stores in `data/features/v3/` (git-ignored) |
| Earlier work | The PostgreSQL/PostGIS database, Kafka/Redis replay (Track B) and Spring backend remain from earlier phases. The product UI uses only the AI service. |

## What it is not

It is not an operational warning service. Model skill is not validated against observed depths, there is no storm-drain network, the live forecast is driven by one weather model, and building heights are modelled estimates. See [Risks and Limitations](13_Risks_and_Limitations.md).
