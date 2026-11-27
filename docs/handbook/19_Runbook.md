# Runbook

*Added 10 Nov 2026 (B55); refreshed 17 Nov 2026 for v1.1 (B69). All commands run from the repository root `D:\TIWNGUARD`. No keys or tokens appear in this handbook: the UI's Mapbox and Cesium tokens live in the git-ignored `frontend/.env.local` (`VITE_MAPBOX_TOKEN`, Cesium ion), and the API never accepts or returns them.* [repo: `services/ai-service/README.md`]

## Choose one way to run it

Run **exactly one live scheduler at a time**. The local launcher and the packaged stack each keep their own Open-Meteo call counter, and both bind `127.0.0.1:8000`. To run both, set `TWINGUARD_V3_LIVE=0` on one of them and remove its `:8000` host port.

### A. One click: service, UI and browser

Double-click `start_twinguard.bat` in the repository root, or run:

```powershell
powershell -ExecutionPolicy Bypass -File start_twinguard.ps1
```

- **What it does:**
  - starts the AI service through `start_live.ps1 -Background`, if nothing answers on `:8000`, and waits for `/health`;
  - starts the UI dev server on `http://localhost:5173`;
  - opens the browser.
- **First run:** installs the UI dependencies (`npm ci`).
- **Missing token:** warns if `frontend\.env.local` is missing.
- **Options:** `-Stop` stops the UI and the AI service, `-NoBrowser` skips the browser, and `-UiPort` sets the UI port.
- **Logs:** `data\features\v3\logs\`.

### B. Local AI service only (GPU)

```powershell
powershell -ExecutionPolicy Bypass -File services\ai-service\start_live.ps1 -Background
```

- **What it starts:** the AI service on `http://127.0.0.1:8000`, with live mode on, `TWINGUARD_V3_DEVICE=auto` and `TWINGUARD_V3_WORKER=auto` (persistent GPU worker when CUDA is available).
- **Options:**

  | Option | Effect |
  |---|---|
  | `-LiveCellM 30\|60\|90\|120` | Live cell size on CUDA (`TWINGUARD_V3_LIVE_CELL_M`; default 30) |
  | `-CitywideM 30\|60\|90\|120` | Default citywide cell size of user runs without `cell_m` (default 120) |
  | `-Grid30M v1\|v2` | 30 m grid version for user runs and live cycles (default v2) |
  | `-NoLive` | Live mode off |
  | `-Port <n>` | Port (default 8000) |
  | `-Stop` | Stops the service and its GPU worker |

- **Detached:** it survives closing the terminal. A service started from a Claude session instead stops when that session ends.
- **Logs:** `data\features\v3\logs\ai-service-<timestamp>.log`.
- **Second copies:** it refuses to start one if something already answers on the port.
- **Auto-start:** add a Task Scheduler "At log on" task that runs the same line.
- **UI in development:** run `npm run dev` in `frontend/`. The Vite proxy sends `/api/ai/*` to `127.0.0.1:8000`; set `TWINGUARD_AI_URL` only if the service runs elsewhere.

### C. Packaged stack (B11)

```powershell
docker compose -p twinguard-b11 -f docker-compose.b11.yml up -d --build --wait
```

- **Ports:** UI at `http://127.0.0.1:8081` (nginx proxies `/api/ai/` to the AI container), AI at `:8000`, backend at `:8080`.
- **Mounts:** grids, bundles and the display masks are read-only; `data/features/v3/runs` is the only writable mount.
- **Stop:** `docker compose -p twinguard-b11 -f docker-compose.b11.yml stop`. Never use `down -v`, and never delete volumes.
- **Always on:** add `-f docker-compose.always-on.yml` (`restart: unless-stopped`, live on).
- **GPU:** add `-f docker-compose.gpu.yml`. This builds the AI image with CUDA PyTorch (`TWINGUARD_GPU=1`, pin `torch==2.14.1` from cu126, kept in step with `requirements-gpu.txt`) and requests `gpus: all`. It needs the NVIDIA Container Toolkit (Docker Desktop with WSL 2 GPU support). CPU stays the default; the CPU image runs live cycles at the 60 m fallback.

## Memory

After B71 the service idles at about 250 MB and the GPU worker at about 460 MB (working set); during a 30 m GPU cycle the worker peaks near 4.5 GB, partly file-backed frame stacks that Windows can reclaim under memory pressure. `run_local.py` and the Docker image set `OPENBLAS_NUM_THREADS=1`; if you start the service another way, set it yourself, or numpy and scipy each reserve about 500 MB. Evidence: `docs/trackb/B71_CYCLE_after_gpu30.json`.

## The service stops when the laptop sleeps

The local service does not survive sleep reliably. Several times in Round 5, `:8000` was found down after the laptop had slept.

- **Check:** `curl http://127.0.0.1:8000/health`.
- **If it is down:** start it again with option A or B.
- **Missed cycles:** a cycle overdue at start-up runs at once as a catch-up.

## Restarting `:8000` safely

A restart loads whatever code is in the working tree, so commit changes before restarting.

1. Wait until nothing is running: `GET /v3/live/status` → `state: idle`, and `GET /v3/status` → `running: false`, `queue_length: 0`. A restart mid-cycle loses that cycle, and a running user run is marked failed ("interrupted by a service restart").
2. Stop: `start_live.ps1 -Stop`.
3. Start: `start_live.ps1 -Background`, with the same options as before.
4. Check `/health`, then `/v3/live/status`: `cell_size_m` 30, `grid_version` v2 and `cpu_fallback_cell_size_m` 60 on a GPU machine.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `TWINGUARD_V3_LIVE` | `1` | `0` disables live mode: no scheduler, and `/v3/live/latest` and `/refresh` return 503 |
| `TWINGUARD_V3_LIVE_CELL_M` | `30` | Live cell size on CUDA (CR-022, B62). `120` returns to the CR-021 grid. |
| `TWINGUARD_V3_LIVE_CPU_CELL_M` | `60` | Live cell size without CUDA; never finer than the CUDA size |
| `TWINGUARD_V3_LIVE_GRID_30M` | `v2` | 30 m grid version of live cycles (`citywide_30m_v2`, pit-filled) |
| `TWINGUARD_V3_LIVE_MEMBERS` | `1` | `0` turns the CR-023 members off (headline only) |
| `TWINGUARD_V3_A25_CITYWIDE_M` | `120` | Citywide cell size of user runs that do not give `cell_m` |
| `TWINGUARD_V3_GRID_30M` | `v2` | 30 m grid version of user runs that do not give `grid_version` |
| `TWINGUARD_V3_DISPLAY_MASK` | `data/features/simulation/a31_deep_cells_v1/display_mask_citywide_30m.npz` | A31 mask for v1. The A32 mask for v2 (`display_mask_citywide_30m_v2.npz`) is read from the same folder unless `TWINGUARD_V3_DISPLAY_MASK_V2` is set. |
| `TWINGUARD_V3_DEVICE` | `auto` | `auto`, `cuda` or `cpu` |
| `TWINGUARD_V3_WORKER` | `auto` | `persistent`, `per_run` or `auto` (persistent when CUDA resolves) |
| `TWINGUARD_V3_RUNS` | `data/features/v3/runs` | Run store (runs, live state, weather cache, resources) |
| `TWINGUARD_V3_A25_STATIC` | `data/features/live/a25_static_v1` | A25 bundle; without it the service falls back to the 600 m A06 pilot |
| `TWINGUARD_V3_WEATHER_MIN_INTERVAL_S` | `600` | Minimum seconds between Open-Meteo fetches for the weather panel and forecast runs |

## Live cycle, members and retention

- **Order:** the headline run (ECMWF, 30 m v2) is published first. The members — the driest and median models at 60 m — follow under the same live lock.
- **Budget:** a member is skipped when the cycle would pass 30 min. The estimate is the headline's wall time × (30/60)² × 1.5. A member whose model is the headline's is also skipped, and both reasons are shown. Measured on 17 Nov: headline 643 s, one member 101 s, whole cycle 744 s.
- **User runs first:** a user-submitted run goes ahead of a queued live run. A due scheduled cycle waits up to 30 min while user runs are queued or running; a manual refresh does not wait.
- **Retention:** the last 16 live runs are kept, but only the **newest 4** keep their frames and flow. Older live runs keep their run document and summary, and their frame and flow endpoints return 503. Members are pruned with their cycle. User runs (event, custom, forecast, what-if) are never pruned.
- **Storage:** depth and flow caches are compressed per frame (`depth_cm.tgzs`, `flow_<u|v|wse>.tgzs`; B63). A 72 h 30 m live run takes about 64 MB. Runs stored before B63 keep their `.npy` caches until converted with `app.v3.frames.compact(run_dir)`.
- **First flow request:** building a run's flow cache takes about 10–20 s on 30 m runs. Later requests are fast.

## Archiving old runs (B77, OD-2026-11-24)

The pickers show only the canonical event replays, today's live forecast and recent user runs (B75). Older runs can be **moved** out of the store; nothing is ever deleted by the service.

| Kept | Archived |
|---|---|
| The 3 canonical replays (Dec 2015, Nov 2021, Dec 2023) | Non-canonical event replays (older 120/90/60 m and v1 30 m runs, tests) |
| The current live headline, live runs inside the CR-022 retention and their members | Failed or interrupted runs |
| User runs younger than 7 days, and any queued or running run | User runs older than 7 days; live runs outside retention |

Run from `services\ai-service`:

```powershell
..\..\.venv\Scripts\python.exe -m app.v3.archive plan          # dry run: what would move, with sizes
..\..\.venv\Scripts\python.exe -m app.v3.archive apply --yes   # move per the plan
..\..\.venv\Scripts\python.exe -m app.v3.archive restore <run_id>
..\..\.venv\Scripts\python.exe -m app.v3.archive list
```

- **Where:** runs move to `data\features\v3\runs_archive\` (git-ignored), with their engine output and a `_manifest.json` of sha256 hashes. `restore` checks every file and refuses on a mismatch.
- **Live service:** the running service notices moves and restores without a restart.
- **Locked runs:** a move is an atomic rename. A run the service still has open (an old memory-mapped file) is skipped with a reason; run `apply` again after a restart.
- **Refusals:** canonical runs, the live headline and queued or running runs never move.
- **Daily job:** off by default. Set `TWINGUARD_V3_ARCHIVE_DAILY=1` before starting the service, and the live scheduler then archives user runs older than 7 days once a day, between cycles.
- **Deleting the archive** is only ever the owner's manual decision.

## Open-Meteo budget

- **Free tier:** the published figure is 10,000 calls a day. The scheduler stops before **5,000 counted calls per UTC day** and returns 503 on refresh, while keeping the last good run.
- **Usage:** one live cycle counts about 297 location-calls (99 lattice points × 3 models). Eight scheduled cycles a day use about 2,400, plus any manual refreshes. The forecast spread and the members reuse that fetch, so they make no extra calls.
- **Where to check:** `GET /v3/live/status` → `sources.open_meteo.calls_today`.
- **CFM-DSS:** read at most once a day (2 requests).
- **Credentials:** none are used for either source.

## Building heights and tiles (Earth Engine)

The building tiles are generated once and git-ignored. To regenerate them:

1. **Authenticate once:** `earthengine authenticate`. This uses the non-commercial Earth Engine project `twinguard-ee` (Community tier, no billing; OD-2026-11-14).
2. **Export footprints and heights:**
   ```powershell
   .venv\Scripts\python.exe tools\ui\export_open_buildings_heights.py --bbox 79.984,12.832,80.366,13.311 --step 0.015 --tiles-dir data/features/buildings/ob_heights_cma --workers 6
   ```
   - Footprints come from Open Buildings v3 (confidence ≥ 0.7), heights from Open Buildings 2.5D Temporal (2023).
   - The export resumes: existing tiles are skipped.
3. **Build the vector tiles:**
   ```powershell
   .venv\Scripts\python.exe tools\ui\build_building_tiles.py --out frontend\public\tiles\buildings
   ```
   This produces about 1,240 tiles and 94 MB, served by Vite and nginx under `/tiles/buildings/`.

The display masks come from Lane A's A31 and A32 work, under `data/features/simulation/a31_deep_cells_v1/` (`display_mask_citywide_30m.npz` for v1, `display_mask_citywide_30m_v2.npz` for v2). The API serves them; the UI no longer reads them from disk.

## Health checks

| Check | Command |
|---|---|
| Service | `curl http://127.0.0.1:8000/health` |
| Engine, device and worker | `curl http://127.0.0.1:8000/v3/status` (`device.resolved`, `worker.state` = warm, `running`, `queue_length`) |
| Live mode | `curl http://127.0.0.1:8000/v3/live/status` (`state`, `cell_size_m`, `grid_version`, `next_scheduled_at`, `last_error`, `sources`) |
| Latest live run | `curl http://127.0.0.1:8000/v3/live/latest` (404 before the first run; `forecast_spread`, `members`) |
| Display mask | `curl -o NUL -w "%{http_code}" "http://127.0.0.1:8000/v3/static/display-mask.bin?grid_version=v2"` (200) |
| Packaged through nginx | Same paths under `http://127.0.0.1:8081/api/ai/` |

## Common situations

| Symptom | Cause and fix |
|---|---|
| The UI shows fixtures or "API unavailable" | Nothing on `:8000`, often after the laptop slept. Start option A or B. |
| A live cycle missed its slot | The machine was asleep or the service was down. On start-up the overdue cycle runs at once as `scheduled`, or as `catch_up` if more than 6 h late. |
| `last_error` with `fetch_forecast` | An Open-Meteo outage or the budget was reached. The last good run is still served, and the next cycle retries. |
| A second Refresh gives 429 | Manual refresh is limited to once per 600 s (`Retry-After` is set). |
| "Models disagree" banner | Expected when the weather models differ (B66). The run uses ECMWF only; the members show the driest and median models. |
| A member shows "cycle budget" or "same model as headline" | Expected skips (CR-023); the headline is never skipped. |
| A frame or flow endpoint returns 503 "removed by retention" | An older live run; only the newest 4 keep frames and flow. |
| `display-mask.bin?grid_version=v2` returns 503 | The A32 mask file is missing next to the v1 mask, or the service predates 4f5d533; restart it. |
| GPU not used | `GET /v3/status` → `device.cuda_available` false, or `worker.mode` per_run. Check the NVIDIA driver and the CUDA PyTorch install (`pip install -r requirements-gpu.txt`). Without CUDA, live runs at 60 m. |
| "â€”" instead of "—" in a terminal | The client decoded UTF-8 as cp1252. The server sends `application/json; charset=utf-8`. |

## Tests

```powershell
.venv\Scripts\python.exe -m pytest -q tests\master tests\ai_service tests\packaging
.venv\Scripts\python.exe tools\validate_api_contracts.py
.venv\Scripts\python.exe tools\audit_raw_logs.py
```

- **Isolation:** `tests/ai_service/conftest.py` keeps the real live scheduler off during tests and waits for background work after each test (B65). The suite does not touch a running `:8000`.
- **Soak:** `tests/e2e/b65_suite_soak.py` runs the suite repeatedly. In Round 5 it passed 10 of 10 runs, 3 of them during a live cycle.
- **Packaged-stack scripts:** `tests/e2e/b13_product_replay.py` and `tests/e2e/b53_live_cycle.py` need the packaged stack.
- **Measurement scripts:** `tests/e2e/b61_live_30m_cycle.py` (one measured 30 m live cycle in an isolated store) and `tests/e2e/b63_cache_compaction.py` (cache size and byte-identity check).
