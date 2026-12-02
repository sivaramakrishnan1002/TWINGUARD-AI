# TwinGuard AI service

Small FastAPI scaffold for the AI-service contract. `/health` reports that the process is up. `/layers` reads registered layers and their recorded row counts from `twinguard.dataset_catalog` using a read-only, short-timeout database connection. The service reads database credentials from the project-root `.env` file and never returns connection details. Forecast, uncertainty, impact, route and scenario are placeholders and return HTTP 501 until implemented.

From `D:\TIWNGUARD`, run this single command to serve locally only:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir services\ai-service --host 127.0.0.1 --port 8000
```

The interactive API description is at `http://127.0.0.1:8000/docs`; the generated OpenAPI document is at `http://127.0.0.1:8000/openapi.json`. The design contract is `docs\api\ai-service.yaml`.

## C4 v3 product API (`/v3`, B47)

`/v3` implements the C4 v3 contract (`docs/api/ai-service.yaml` § `x-c4-v3-product-api`, OD-2026-11-07 / CR-019): status, overview, weather, events, simulations (event, custom rainfall, forecast, what-if), depth frames, buildings, wards, three-state roads, route search, shelters, generated incidents, scenario resources, emergency plan, comparison and static layers. Code lives in `app/v3/`.

- **Engine.** When Lane A's A25 bundle is installed (`data/features/live/a25_static_v1`, override with `TWINGUARD_V3_A25_STATIC`), runs use `services.flood_engine.scenario.run_scenario` on the 120 m citywide grid or the 30 m focus grids. Otherwise they use the A06/A23 600 m grid through `services.flood_engine.solver`. Set `TWINGUARD_V3_ENGINE=a06` to pin the pilot. Lane A's engine is called, never edited.
- **Runs.** One run executes at a time, in a child process (`python -m app.v3.worker`), with at most 4 queued. Identical requests return `state: cached`. Runs, the weather cache and scenario resources are stored under `TWINGUARD_V3_RUNS`.
- **Open-Meteo.** Fetched only for a user-triggered `GET /v3/weather` or `mode=forecast` run. Responses are cached with at least 600 s between fetches; the API answers 429 with `Retry-After` otherwise. There is no background polling, and the unmounted `/live` draft's scheduler was removed.
- **Static bundle.** Roads, buildings and shelters come from `data/features/v3/product_static_v1`, rebuilt with `.\.venv\Scripts\python.exe services\ai-service\app\v3\build_static.py`.

Serve locally with the project data from `D:\TIWNGUARD`. This is the same app the packaged `/api/ai/` proxy targets, on `http://127.0.0.1:8000`:

```powershell
.\.venv\Scripts\python.exe servicesi-service
un_local.py
```

`run_local.py` sets the local defaults, and any of them can be overridden by an environment variable of the same name:
- `TWINGUARD_V3_RUNS` = `dataeatures3
uns`
- `TWINGUARD_V3_PRODUCT_STATIC` = `dataeatures3\product_static_v1`
- `TWINGUARD_LIVE_STATIC` = `dataeatures\live06_live_static_v1`
- `TWINGUARD_V3_A25_STATIC` = `dataeatures\live25_static_v1`
- `TWINGUARD_V3_DEVICE` = `auto`
- `TWINGUARD_LIVE_SCHEDULE_MIN` = `0`

`TWINGUARD_AI_HOST` and `TWINGUARD_AI_PORT` change the bind address. The Vite dev server proxies `/api/ai/*` to `http://127.0.0.1:8000` by default; set `TWINGUARD_AI_URL` before `npm run dev` only if the service runs elsewhere. In the Claude desktop app, the `.claude/launch.json` entry `ai-service` runs this same script.

In the packaged stack (`docker compose -f docker-compose.b11.yml up --build`), the UI reaches `/v3` same-origin at `http://127.0.0.1:8081/api/ai/v3/`. GET, POST and PUT are allowed only on that prefix.

**Limitations.** These are simplified local-inertial models with no storm-drain network and no hydraulic validation. Reservoir and tide what-ifs are forcing proxies. Road states, shelter capacities, incidents and resource plans are derived demo indicators, and incidents are labelled `generated`.

### GPU (optional, OD-2026-11-08)

`TWINGUARD_V3_DEVICE` can be `auto` (the default), `cuda` or `cpu`. `auto` uses CUDA only when it is available and the A25 engine's `run_scenario` accepts a `device` argument; otherwise runs use the CPU, and the A06 pilot is always CPU.
- **One GPU job at a time.** /v3 runs one simulation at a time, which fits the 4 GB card.
- **CPU fallback.** A CUDA error retries the run once on the CPU and is recorded in the run's `provenance.device.fallback_reason`.
- **Reporting.** `GET /v3/status` reports the requested and resolved device in `device`.
- **Docker.** The stack is CPU-only by default. To enable the GPU, install the NVIDIA Container Toolkit (or use Docker Desktop with WSL 2 GPU support), then run:

```powershell
docker compose -f docker-compose.b11.yml -f docker-compose.gpu.yml up --build
```

This builds the AI image with CUDA PyTorch (`--build-arg TWINGUARD_GPU=1`) and adds `gpus: all`.

### Keeping the service (and live mode) running

A service started from a Claude session (the app's preview runner or a session's shell) belongs to that session, so it stops when the session ends or the app restarts. For live forecast mode (3 h cycle), use one of these instead:

1. **Your own terminal (local, GPU):**
   ```powershell
   powershell -ExecutionPolicy Bypass -File services\ai-service\start_live.ps1 -Background
   ```
   - This starts `run_local.py` detached, so it survives closing the terminal. Settings: `TWINGUARD_V3_LIVE=1`, `TWINGUARD_V3_DEVICE=auto`, `TWINGUARD_V3_WORKER=auto` (persistent GPU worker).
   - It serves `http://127.0.0.1:8000` and logs to `data\features\v3\logs\ai-service-<timestamp>.log`.
   - `-Stop` stops it. Without `-Background`, it runs in the foreground (Ctrl+C stops it).
   - It refuses to start a second copy if something already answers on the port.
   - `start_live.bat` wraps the same options.
   - To start it at sign-in, add a Task Scheduler task "At log on" that runs that command.
2. **The packaged stack, always on:**
   ```powershell
   docker compose -p twinguard-b11 -f docker-compose.b11.yml -f docker-compose.always-on.yml up -d --build --wait
   ```
   - `restart: unless-stopped` brings the containers back after a crash, and whenever Docker Desktop starts.
   - Stop it with `docker compose -p twinguard-b11 -f docker-compose.b11.yml stop` (this keeps the containers and deletes no volumes).
   - The CPU image runs the 72 h live run on CPU (about 2.5–3 min); add `-f docker-compose.gpu.yml` for the CUDA image.
   - It binds `127.0.0.1:8000`, so run either option 1 or option 2, not both.

`GET /v3/live/status` shows whether the scheduler is enabled, its next cycle time and any `last_error`. `GET /v3/status` shows the device and worker.

### Citywide cell size (B59, CR-022)

- **User runs:** add `"cell_m": 30 | 60 | 90 | 120` to a citywide `POST /v3/simulations`. Without it, the run uses `TWINGUARD_V3_A25_CITYWIDE_M` (default 120). A stored run is always read on its own grid.
- **Live cycles:** use `TWINGUARD_V3_LIVE_CELL_M` on CUDA (default 30 on `citywide_30m_v2` since the CR-022 flip, B62; 120 returns to CR-021) and `TWINGUARD_V3_LIVE_CPU_CELL_M` without CUDA (default 60, never finer than the CUDA size). `GET /v3/live/status` reports `cell_size_m` and `cpu_fallback_cell_size_m`.
- **CR-022 (flipped in B62):** live runs at 30 m on CUDA by default. Evidence: `docs/trackb/B61_LIVE_30M_EVIDENCE_v2.json` (9eac18c), A31 0e2e241, A32 57e6151, and B60 cee0441 (UI mask and 3 m cap). `start_live.ps1 -Background -LiveCellM 120` returns to the CR-021 grid.
- **Large grids:** use the binary and tile operations (`depth.bin`, `flow.bin`, `depth-tiles`, `flow-tiles`, `tiles`) rather than JSON `/depth`.

### Live retention and priority (B61)

- **Retention:** the service keeps the last 16 live runs. Only the newest 4 keep their frame and flow files (`depth_cm.npy`, `flow_*.npy`, `frames.npz`, and the engine's `frames.npz`, `flow.npz` and `peak.npz`). Older live runs keep `run.json` and their summary; their frame, depth and flow endpoints answer 503. User runs (event, custom, forecast, what-if) are never pruned or trimmed.
- **User runs first:** a user-submitted run is queued ahead of a queued live run. A due scheduled or catch-up cycle waits while user runs are queued or running, for up to 30 min. A manual `POST /v3/live/refresh` does not wait.
- **A31 display mask:** `GET /v3/static/display-mask.bin` (bbox, stride) and `/v3/static/display-mask-tiles/{level}/{ty}/{tx}` serve the uint8 `cell_class` of the citywide 30 m grid as TGV3 kind 3. The tiles match the depth tiles one-to-one, and the header carries the classes, display rules and `depth_colour_cap_m` 3. The file comes from `TWINGUARD_V3_DISPLAY_MASK` (local default `data/features/simulation/a31_deep_cells_v1/display_mask_citywide_30m.npz`, mounted read-only in Docker). `cell_m` other than 30 → 404; file missing → 503.
- **30 m grid version:** citywide 30 m runs take `grid_version` `v1` (`citywide_30m`, A30) or `v2` (`citywide_30m_v2`, pit-filled per A31-PITFILL-v1). Without it they use `TWINGUARD_V3_GRID_30M` (default `v2`), and 30 m live cycles use `TWINGUARD_V3_LIVE_GRID_30M` (default `v2`); `start_live.ps1 -Grid30M v1|v2` sets both. The run's `grid` reports `grid_name` and `grid_version`; stored 30 m runs without it read as v1. Fetch the mask of the run's own grid with `display-mask.bin?grid_version=…` (default v1; v2 = A32 `display_mask_citywide_30m_v2.npz`, env `TWINGUARD_V3_DISPLAY_MASK_V2`).
- **Serving caches (B63):** depth frames (`depth_cm.tgzs`) and flow planes (`flow_<u|v|wse>.tgzs`, built on the first flow request) are stored as per-frame zlib blocks (TGZS) and decoded one frame at a time with a small cache. A 72 h 30 m live run takes about 64 MB instead of 2.8 GB, and every response is byte-identical. Runs stored earlier (`depth_cm.npy`, `flow_*.npy`) still load; `app.v3.frames.compact(run_dir)` converts one, checks each frame, then removes the `.npy`.
- **Forecast model spread (B66):** each live cycle records `forecast_spread` (C4 v3 LiveForecastSpread) on the run's `live` block, `/v3/live/latest` and `/v3/live/status` `latest`. It lists every fetched Open-Meteo model with its 72 h domain-mean total (citywide_120m active cells, engine `map_to_grid`) and its max hourly rate. Only `driving_model` (the first usable model, ECMWF IFS) drives the run; the others are context. `agreement` is `disagree` when max/max(min, 1 mm) > 3 or the range > 50 mm. It uses the snapshot already fetched (no extra upstream calls) and is null without the A25 bundle or for runs before B66.
- **Live members (B68 / CR-023):** after the headline run (ECMWF, 30 m) is published, each cycle runs the driest and median forecast models from `forecast_spread` as 60 m members, one after another under the live lock. Each member is driven by that model alone, saved from the snapshot already fetched. A role on the headline's own model is skipped ("same model as headline"), and so is a member that would end the cycle after 30 min ("cycle budget"; estimated from the headline's wall time × cell ratio × 1.5). Progress shows in the headline's `live.members` and `/v3/live/latest` `members`; member runs carry `live.member_of`. Members follow CR-022 retention (`member_runs`). `TWINGUARD_V3_LIVE_MEMBERS=0` turns them off.
- **9-tab data additions (B74):** `GET /v3/simulations/{id}` adds `provenance.stats` (active, wet and flooded cells at the peak; compute and wall seconds, null when not measured). New: `/wards/{ward_id}/series` (per-frame max depth, mean flooded depth, flooded area), `/evacuation` (people at ≥ `threshold_m`, default 0.5 m, greedily assigned to reachable shelters by walking time; ASSUMPTION), `GET /v3/reservoirs` (CFM-DSS snapshot + A28 nominal capacity in MCM, assumed release; FRL and 72 h projection null with reasons), `GET /v3/system` (Open-Meteo budget, source freshness, licences, facts — no confidence score) and `/v3/static/rivers` (build with `services/ai-service/build_static_rivers.py`). Live `forecast_spread.models[]` adds `hourly_mm` (72 values) and `next24_mm`.
- **Run catalogue (B75):** `GET /v3/simulations?view=catalogue` lists only the canonical event replays (one per event, citywide 30 m v2), the latest live forecast with its members, and the user's own completed custom/forecast/what-if runs of the last 24 h (at most 5). Those rows carry `catalogue_role` and `featured_label`, and the response adds `canonical` and `default_baseline_run_id`. The default listing is unchanged. Set a canonical replay with `python -m app.v3.catalogue set-canonical <run_id>` (run from `services/ai-service`, with `TWINGUARD_V3_RUNS` pointing at the store); `show` prints the mapping. Nothing is deleted.
- **Frame stats (B78):** each `frames[]` entry carries `max_depth_m`, `wet_cells` and `wet_area_km2` at full resolution (not the 1-in-4 sample). Wet means `depth_cm` >= 10. On the citywide 30 m grid only class 0 (plausible flood) of the run's own display mask counts (A31 for v1, A32 for v2), so rivers, tanks, channels, quarries and DEM pits are excluded and a frame's max can be lower than the summary's `max_depth_m`. On other grids every active cell counts. The worker writes `frame_stats.json` (values plus their basis: mask sha256, classes, threshold, cell size) right after the frames, before the run completes. A queued or running run has an empty `frames[]`, so there is never a partial row. All three fields are null when `frames_available` is false (B79) or the sidecar is missing; a failure to compute them never fails the run. Runs stored before B78: `python -m app.v3.frame_stats backfill` (canonical replays + live runs that still have frames; `--run-id`, `--force`), and `verify --out <file>` recomputes them independently. The service picks up a new sidecar without a restart. The TGV3 header is unchanged.
- **Citywide roads (B81, R1):** the A37 network `cma_drive_v1` (493,112 drivable CMA edges) is served from `TWINGUARD_V3_ROADS_CITY` (local default `data/features/v3/roads_citywide_v1`, mounted read-only in Docker; build with `python -m pipelines.a37_roads.build`).
  - `GET /v3/static/road-network`: RoadNetworkInfo (network version, edge count, classes, tile template).
  - `GET /v3/static/road-tiles/{z}/{x}/{y}.pbf`: A37's MVT tiles as stored (layer `roads`, feature id `edge_index`, z10–16, immutable cache). 204 for an empty tile in range, 404 outside it.
  - `GET /v3/simulations/{id}/roads.bin`: TGR1, the state and depth of every edge in network order at one frame or the peak. That is 3 bytes per edge, about 1.5 MB raw and 0.03–0.43 MB gzip. States follow JSON `/roads` and routing (`analysis.segment_states`: tunnels at half the threshold, bridges UNKNOWN), with NOT_IN_RUN_DOMAIN for edges outside the run grid (`edge_cells/<grid>.npz`). 503 when the run's frames are gone or the grid has no edge cells.
  - JSON `/roads` (bbox, 20,000 cap) is unchanged.
  - Routing already uses the whole graph: 20 random CMA OD pairs take p50 0.1–0.3 s after the first request per run (2–2.5 s, which builds and caches the router). Evidence: `tests/e2e/b81_roads_check.py`.

- **Alerts (B91):** after each live headline run is published, four rules compare it with the previous state:
  - `ward_risk_change`: a ward's peak risk level rises compared with the previous headline (the first cycle raises none);
  - `corridor_blocked`: at least 0.5 km of motorway, trunk or primary road per ward is blocked, or of the owner's named corridors (`TWINGUARD_V3_ALERT_CORRIDORS`, a JSON list of `{corridor_id, name, osmids}`);
  - `reservoir_storage`: CFM-DSS storage % on the A28 nominal capacity (an assumption) crosses 90 % or 100 % upward. Skipped when the snapshot's `source_date` is more than 48 h old;
  - `forecast_disagreement`: the forecast models start to disagree.

  Alerts are deduplicated for 6 h (rule + subject + level) and rate-limited to 20 per cycle and 40 per hour, highest severity first. They go to an append-only outbox `<runs>/_alerts/outbox-YYYY-MM.jsonl`, plus console and, only if the owner sets `TWINGUARD_V3_ALERT_WEBHOOK_URL`, an https webhook (one attempt, 5 s, no redirects; the URL is never shown or logged). SMS and WhatsApp are hard-disabled (M10). Every alert says "Generated from the model, not an official warning". `GET /v3/alerts` (since, rule, run_id, paging) and `GET /v3/alerts/status`. `TWINGUARD_V3_ALERTS=0` turns the engine off.
- **Observed rainfall and forecast skill (B84, B85, B102):**
  - `observed_rainfall` on event replays and `observed_so_far` on live runs read GPM IMERG files from `TWINGUARD_V3_IMERG` (A40/A48). The service makes no Earth Engine calls on requests.
  - `GET /v3/forecast-skill?reference=imerg|era5` compares past live cycles' 72 h model totals with IMERG or cached ERA5. Fetch ERA5 windows with `python -m app.v3.skill era5 out.json --fetch N`; API requests never call out.
  - The live loop runs Lane A's `python -m pipelines.a40_imerg.refresh` (A49) as a subprocess, at most once per 24 h and at startup when no refresh succeeded in the last 24 h. It runs only while no live cycle or simulation is running, in the background, with a 900 s timeout (`TWINGUARD_V3_IMERG_REFRESH_TIMEOUT_S`).
  - Its state shows as `sources.imerg` in `/v3/live/status` (with `latency_h`). Errors carry the exception type only. `TWINGUARD_V3_IMERG_REFRESH=0` turns it off; it is off in Docker.
- **Citizen reports (B93):** `POST /v3/reports` (JSON: lon, lat, water_level_class, optional observed_at, note and photo_base64) accepts no name, phone or e-mail.
  - Photos must be JPEG or PNG, at most 5 MB; pixel-bomb and polyglot files are refused. They are re-encoded without metadata (EXIF and GPS dropped) and capped at 2048 px.
  - Rate limits: 5 per hour per device and 200 per day. The device address is never stored.
  - Reports stay pending until moderated with the CLI: `python -m app.v3.reports pending | approve <id> | reject <id> --reason ...`.
  - `GET /v3/reports` lists approved ones only (location rounded to ~100 m, CITIZEN_REPORT, unverified), each compared with the live forecast covering its time. Storage is `<runs>/_reports/` (append-only); nothing is deleted.