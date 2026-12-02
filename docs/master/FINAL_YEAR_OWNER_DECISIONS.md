# Final-year architecture rebaseline — owner decisions requested

**Status:** awaiting authorized project-owner and domain-owner decisions. This is a request, not an approval. It does not authorize implementation, live feed access, API exposure, data acquisition, credential use, gate changes, release, or deployment. See [architecture rebaseline](FINAL_YEAR_ARCHITECTURE_REBASELINE.md) and CR-013.

Please record a decision and evidence for each item. “Unknown / defer” is valid and keeps dependent work blocked. Do not treat silence as approval.

| ID | Decision needed | Options / evidence requested | Blocks |
|---|---|---|---|
| D1 | Authoritative study boundary and vertical reference | Name/version/hash of boundary; vertical datum; transformation/geoid source and validation. The current older CMA boundary and GLO-30 DSM are provisional and insufficient as a verified hydraulic terrain base. | Final domain, terrain, boundary conditions, city-scale metrics |
| D2 | Rainfall source and access | Approve replay-only source(s), or identify an authorized gauge/IMD source, owner, terms, cadence, timestamp/timezone semantics, credentials custodian, and permitted retention. | Ingestion and forcing |
| D3 | Reservoir source and access | Identify authoritative source owner and provide written license/access, measurement-time/timezone semantics, level/storage/release/gate units and cadence. If not available, approve a clearly bounded replay-only input and prohibit claims about unobserved release. | Reservoir forcing and live-style update |
| D4 | Flood validation references and rights | Identify held-out events with licensed, date-matched observed extent and preferably depth; provide coverage, resolution, units, uncertainty, hashes, and permission. Confirm permissions for UNOSAT/HDX, SAR, and PDF-derived labels. | Scientific validation and any performance claim |
| D5 | Model domain and physical scope | Approve what hydrology/hydraulics are in scope; drainage/culverts and external catchment assumptions; simplified-model disclosure; independent domain reviewer. | Lane A model specification |
| D6 | Resolution, time step, thresholds, and failure criteria | Approve only after benchmark/stability/convergence results; name domain reviewer and preregistration process. Candidate targets in the plan are discussion values, not accepted criteria. | Lane A acceptance and G5/G6 criteria proposals |
| D7 | Hardware and runtime budget | Identify available CPU/GPU/RAM/storage, allowed environment, budget, target scenario area and update latency; reconcile prior conflicting GPU availability records by fresh owner evidence. | Feasibility benchmark and package design |
| D8 | Prototype source mode | Approve replay-only demonstration, or identify which live feed may be used and the explicit authorization, terms, rate limits, secret handling and rollback boundary. Replay is the default until approved. | Lane B ingestion work |
| D9 | UI audience and deployment boundary | Local examiner-only package or another specified audience; network binding, authentication, accessibility standard, data/privacy constraints. Public deployment is not presumed. | Backend/UI packaging and security review |
| D10 | Novelty claim review | Assign literature-review owner, databases/search window/inclusion criteria, and independent reviewer. Approve or reject the provisional uncertainty-aware coupling hypothesis only after review. | Final research novelty statement |
| D11 | Gate/change-control route | Decide whether this remains a planning proposal under existing gates or needs a separately versioned gate proposal. Any change to G5/G6 or frozen contracts requires formal change control; no change is requested here. | Future task registration and gate acceptance |

## Required response record

For each D1–D11, record `approved`, `rejected`, or `deferred`; decision-maker and date; exact source/permission evidence; scope and exclusions; affected owners; and follow-up task IDs. A decision does not itself satisfy implementation acceptance or a gate. After decisions, the Integrator must register narrowly scoped tasks with explicit owners, outputs, dependencies, acceptance criteria, evidence paths, and conflict checks before implementation starts.


## Scoped owner decision recorded 2026-11-06

- **D2 approved in part:** Open-Meteo Forecast API (`/v1/forecast`) for Chennai model-derived current weather context and hourly precipitation in the local educational prototype, under its published non-commercial terms and CC BY 4.0 attribution. This does not authorize an IMD/gauge source or use as a validated rainfall observation.
- **D8 approved in part:** the UI may retrieve this public weather-model context directly by HTTPS GET with no credentials, no persistence, at most every 30 minutes while Overview is active. This does not authorize a continuously recomputed flood model or operational outputs.
- **D3 remains deferred:** no reservoir source selected or authorized.

See [CR-014](CR-014_OPEN_METEO_WEATHER_CONTEXT.md) for endpoint fields, timestamp meanings, terms, evidence, and exclusions. The project owner authorized this limited source/use in the instruction “okay proceed with open metro source.”

## OD-2026-11-07 — Bachelor's final-year product rebaseline (recorded 2026-11-07)

**Decision-maker:** project owner, relayed through the coordinator session. Recorded by the Integrator. Implemented under [CR-019](CR-019_PRODUCT_REBASELINE_UI_API.md).

1. **Project scope:** TwinGuard is a bachelor's final-year project. It is not an operational or research-grade service.
2. **Target product:** the owner's 13 reference UI images, as 7 tabs in a dark control-room style: 1 Situation Overview, 2 Flood Simulation, 3 Emergency Support, 4 Road Routing, 5 What-if Simulation, 6 Reservoir Monitoring, 7 Digital Twin 3D City.
3. **3D:** Google Photorealistic 3D Tiles through CesiumJS.
   - The owner supplies the Map Tiles API key in `frontend/.env.local` as `VITE_GOOGLE_MAPS_API_KEY`. It is never committed (git-ignored via `*.local`), and no API endpoint returns or accepts it.
   - Internet access at demo time is acceptable.
   - Google attribution and the Google logo must stay visible, as Google's terms require.
4. **Caveat policy (relaxed):**
   - `done_with_caveats` counts as done.
   - The UI shows one small "DEMO / SIMULATION" badge instead of long limitation text. There are no "unproven/not validated" banners on every card.
   - Reports keep only a short Limitations section for the thesis. Earlier gate reports remain as historical evidence.
5. **Still binding:**
   - No fabricated value may be shown as observed. Every result carries a `source_mode`.
   - Emergency resources (boats, teams, vehicles) are owner-set scenario inputs (`SCENARIO_INPUT`).
   - Incidents and alerts are generated from simulation results and labelled as generated.
6. **Novelty claim (thesis wording):** "an integrated rainfall + reservoir → flood simulation → 3D digital twin → impact, three-state routing and shelter decision pipeline with what-if scenarios for Chennai" is the project's contribution. This supersedes D10's pending literature-review gate for thesis wording.
7. **Open-Meteo retrieval:** this replaces CR-015's "one snapshot, no polling" limit.
   - On-demand Open-Meteo fetches are allowed for user-triggered runs, with response caching and a minimum interval of 600 s (10 min).
   - There is no background polling.
   - Published Open-Meteo terms, CC BY 4.0 attribution and rate limits still apply.

**Follow-up tasks:**
- A25: high-resolution simulation for 3D (Lane A).
- B47: simulation and decision API (Lane B).
- B48: reference-design UI with Google 3D Tiles (ui session).
- The G4 repair chain A24/I26/B46 is superseded.
- Contract: C4 v3 in `docs/api/ai-service.yaml` § `x-c4-v3-product-api`, summarised in `contracts/c4_openapi_v3.md`.

## OD-2026-11-08 — GPU use (recorded 2026-11-08; answers D7 for hardware)

**Decision-maker:** project owner, relayed through the coordinator session. Recorded by the Integrator.

- **Hardware:** NVIDIA GeForce RTX 3050 Laptop GPU, 4 GB VRAM, driver 621.01. This is the owner's evidence, and it supersedes earlier conflicting records. For example, A10 recorded that `nvidia-smi` lacked permissions and that the venv PyTorch build had no CUDA.
- **Policy:** use the GPU whenever it helps. **CPU must remain a supported fallback.** Every GPU path selects the device at runtime and falls back cleanly when CUDA is unavailable, and tests must pass on CPU-only machines.
- **Permitted per lane:**
  - Lane A may add an optional CUDA backend (PyTorch or CuPy) to `services/flood_engine/`.
  - Lane B may add a device option and a GPU job queue in `/v3`. Because of the 4 GB VRAM, keep one GPU job at a time and make no new API contract fields without an Integrator contract edit.
  - The UI may request a high-performance WebGL context.
- **Dependencies:** the Integrator reconciles any new pins (for example, a CUDA PyTorch or CuPy wheel) when lanes report them. GPU wheels go in an optional requirements file or an extra so that the CPU install stays unchanged. Lanes run `pip check` and record the exact wheel and CUDA versions.

## OD-2026-11-08b — G5 scope revised (recorded 2026-11-08)

**Decision-maker:** project owner ("B"), relayed through the coordinator session. Recorded by the Integrator.

- **Revised G5:** G5 becomes the product-pipeline end-to-end check: an archived event input goes through an engine run, `/v3` and the packaged UI.
- **CR-012:** its POONDI date-only replay is kept only as an optional secondary check.
- **Records:** CR-020 and the revised B13 acceptance in `STATE.json`.

**A26 GPU benchmark (OD-2026-11-08 follow-up):** Lane A's A26 (commit 887d089) measures 2.25-3.67x end-to-end speed-up on the RTX 3050 Laptop GPU.
- **Match with NumPy:** mass balance <= 6e-5, peak-depth differences < 1 mm, flooded IoU >= 0.9995.
- **Memory:** peak VRAM 4-30 MB.
- **Fallback:** NumPy remains the default and fallback.
- **Dependencies:** none beyond `requirements-gpu.txt`.
- **Report:** `docs/FLOOD_ENGINE_GPU_BENCHMARK.md`.

## OD-2026-11-08c — Persistent GPU engine worker (recorded 2026-11-08)

**Decision-maker:** the coordinator session, under the owner's delegation, relayed to the Integrator.

- **Decision:** the AI service keeps a persistent engine worker warm, so runs skip CUDA start-up. Lane B implemented it in B47 commits dec0abe and df96bf2.
- **Setting:** `TWINGUARD_V3_WORKER` = `persistent` | `per_run` | `auto`. The default `auto` resolves to persistent when runs resolve to CUDA, otherwise per-run.
- **Fallback:** CPU remains the supported fallback (OD-2026-11-08).
- **Measured:** a warm 48 h citywide run takes 17 s end to end, against 31 s cold. tests/ai_service: 148 passed.
- **Figures to cite (2026-11-10):** use the benchmarked numbers from `docs/FLOOD_ENGINE_GPU_BENCHMARK.md` and A28, as A29 does: 12.8 s GPU solve for the warm 48 h citywide 2021 run, and 18.3 s on GPU against 154.6 s on CPU end to end for a 72 h live run. The 17 s / 31 s figures above are Lane B's earlier service-level end-to-end timings (B47), not benchmark results.
- **Contract:** additive optional `EngineStatus.worker` {mode, state, device, pid, jobs_done, restarts, warmup} in C4 v3.

## OD-2026-11-10 — Live forecast mode (recorded 2026-11-10)

**Decision-maker:** the project owner delegated this to the coordinator session ("run by your order"), which relayed it to the Integrator. Implemented under [CR-021](CR-021_LIVE_FORECAST_MODE.md).

- **Live cycle:** every 3 h, with catch-up at start-up. Fetch the Open-Meteo forecast grid (A23 multi-model) and reuse or refresh the CFM-DSS reservoir snapshot. Run the engine for 72 h citywide at 120 m (GPU when available, CPU fallback) and publish the result as the latest live run.
- **Limits:**
  - The reservoir snapshot is refreshed at most once a day.
  - Manual "Refresh now" is allowed at most once per 600 s.
  - No overlapping runs; keep the last 16 live runs.
  - Respect Open-Meteo's free-tier limits (scheduler budget 5,000 calls/day); use no credentials.
- **UI:** a run-dependent badge (LIVE FORECAST with the run time / REPLAY / WHAT-IF) replaces the fixed DEMO badge. The permanent note "Model forecast — not an official warning" is always shown.
- **Amends, for live mode only:**
  - OD-2026-11-07's no-background-polling rule.
  - CR-016/CR-017's on-demand-only, no-retention and no-recomputation limits for the reservoir source.
  - **Reservoir coupling:** storage is turned into outlet inflow only through A28's documented assumption rule, labelled as an assumption and never shown as an observed release.
- **Still binding:** no fabricated value shown as observed; generated incidents labelled; no credentials; C3 date-only semantics for the reservoir `source_date`.

## OD-2026-11-10b — G6 checklist: recommended defaults accepted (recorded 2026-11-10)

**Decision-maker:** project owner. Their reply to "Accept the recommended G6 defaults?" was: **"choose best"**. The coordinator session relayed it, interpreting it as acceptance of the recommended defaults in [G6_OWNER_DECISION_CHECKLIST.md](G6_OWNER_DECISION_CHECKLIST.md).

- **I04 (release):**
  - Create a local annotated tag `v1.0` on the final docs/master commit, after `verify_state` and `gate_check G6` pass.
  - **No database dump.** No G1–G5 or Round 2 work wrote to the shared `twinguard` database.
  - Docker images stay local; any shared build uses URL-restricted tokens.
  - **No push** by any session.
- **M4 (GitHub):** a private remote, carrying code, docs and evidence only (never `data/`, `.env*`, images, `backups/` or run stores). **The owner creates the remote and pushes after a secret scan.** Sessions add no remote and never push.
- **M7 (licences):** the 14-source licence and attribution table in the checklist §3 is accepted as recorded. The CFM-DSS reservoir dashboard is marked **"cited as source, no published terms"**, and CR-016/CR-021 bounds apply.
- **M8 (mentor review):** an owner action, not blocking G6. The owner schedules two dates: a draft review now and the final demo.
- **B40 and B42:** parked as superseded by the Open-Meteo live cycle (CR-021). No gauge or IMD observations are ingested, and recomputation driven by incoming observations is out of scope; both are noted in the Limitations.

## OD-2026-11-14 — Citywide realistic 3D twin with Mapbox and Open Buildings heights (recorded 2026-11-14)

**Decision-maker:** project owner, relayed by the coordinator session ("General (fork)"). The owner's words, in order:
- "the current style i did not satisfied"
- "why building are not height levels … those reference images looks like a real flood in the city"
- "it looks good, but … i need to build this for entire chennai our boundary fully, so first change it for all chennai then we move further"

1. **Centre map:**
   - The digital-twin centre map moves from CesiumJS to **Mapbox GL JS** (Standard 3D style). Cesium stays as an optional satellite view.
   - The owner created a free Mapbox token, stored as `VITE_MAPBOX_TOKEN` in git-ignored `frontend/.env.local` (covered by `*.local`). It is never committed and never sent to `/api/ai`.
   - Mapbox public tokens are visible client-side, so any shared build uses a URL-restricted token (as for Google and Cesium; see OD-2026-11-10b).
2. **Building heights:**
   - Heights come from **Google Open Buildings 2.5D Temporal (2023)**, with footprints from **Open Buildings v3** (confidence ≥ 0.7), exported through Google Earth Engine project `twinguard-ee` (registered for non-commercial Community-tier use, no billing).
   - The export goes to `data/features/buildings/ob_heights_cma/` (git-ignored) via `tools/ui/export_open_buildings_heights.py`.
   - Licence: Open Buildings is CC BY 4.0 / ODbL. It is added to the M7 sources table along with Mapbox and Earth Engine terms.
3. **Flood rendering:** a **3D water surface at the simulated depth**, drawn as a three.js custom layer in Mapbox. The prototype is `frontend/city-3d.html` (Velachery 30 m run).
4. **Resolution target:** **30 m flood detail for the whole CMA boundary.**
5. **Superseded:** the unregistered "night-control-room" Cesium restyle brief. The Cesium UI from B48/B56 stays until B60 replaces the centre map.
6. **Still binding:** run_kind/source_mode labels, generated/ASSUMPTION markers, the disclaimer "Model forecast — not an official warning", and visible attribution for Mapbox, OpenStreetMap, Google Open Buildings and any Google or Cesium layer. No fabricated value is shown as observed. Building heights are modelled 2.5D estimates, labelled as such.

## OD-2026-11-15 — Live mode at citywide 30 m (recorded 2026-11-15)

**Decision-maker:** the coordinator ("General"), acting on the owner's delegation. The owner's words: "do the best decision and run" (also "choose yourself the best decision", "run by your order").
- **Decision:** CR-022 is approved. Live cycles run citywide at 30 m on CUDA, with:
  1. a 60 m CPU fallback;
  2. large derived files kept only for the newest 4 live runs;
  3. user runs ahead of scheduled live cycles;
  4. one measured 72 h, 30 m run passing before the default flips.
- **Additional gate:** the Integrator's A31 check of the deepest cells, which the coordinator may waive.
- **Unchanged:** the Open-Meteo budget and all other CR-021 rules.

## OD-2026-11-17 — Forecast-model spread and extra live members (recorded 2026-11-17)

**Decision-maker:** the coordinator ("General"), under the owner's delegation. Owner's words: "do as your wish i need to finish it all properly".
1. **Show the spread:** the forecast-model spread (B66, `LiveForecastSpread`) is shown on live runs. The UI must make model disagreement visible with a banner (B67). Background: live runs are ECMWF-only, while ECMWF gave about 150 mm and ICON 0 mm for 17–20 Nov.
2. **Extra members:** [CR-023](CR-023_LIVE_MODEL_MEMBERS.md) is approved at lower priority, after B65, B64 and B66. It adds two extra 60 m members (driest and median model) per live cycle. Conditions:
   - a cycle stays ≤ 30 min;
   - members are labelled per model;
   - the deterministic ECMWF 30 m run stays the headline;
   - the Open-Meteo budget is unchanged.

## OD-2026-11-17b — Round 5 close-out and v1.1 release (recorded 2026-11-17)

**Decision-maker:** the coordinator ("General"), under the owner's delegation ("do as your wish i need to finish it all properly").
- **Close-out tasks:** A33 (final report and paper update), B69 (handbook and sources update) and I29 (v1.1 release review).
- **Tag:** `v1.1` is tagged locally by the Integrator after A33, B69 and a final e2e pass. `v1.0` stays as tagged.
- **Push:** the **coordinator** pushes to the remote `twinguard-ai-demo` (https://github.com/sivaramakrishnan1002/TWINGUARD-AI) after a secret scan. No other session pushes.
- **Remote visibility:** the coordinator's notes record that this remote is **public by the owner's choice (2026-11-11)** and that `v1.0` is already pushed there. This supersedes OD-2026-11-10b §M4's "private remote" recommendation. Because the remote is public, the pre-push secret scan is mandatory, covering the full history being pushed. Never push `data/`, `.env*`, images, run stores or backups.

## OD-2026-11-17c — Mentor review dates (M8) closed (recorded 2026-11-17)

**Decision-maker:** project owner, relayed verbatim by the coordinator: "delete mentor dates i will handle that".

- **Decision:** M8 is **handled by the owner outside the project and is not tracked**.
- **Effect on the release:** it is removed from the open items and from release gating. It does not block I29 or the `v1.1` tag.
- **Records:** earlier decision records that mention M8 (OD-2026-11-10b, the G6 checklist §4, `GATE_G6_REPORT.md`) are kept unchanged as history.

## OD-2026-11-17d — Low-end performance before v1.1 (recorded 2026-11-17)

**Decision-maker:** project owner, relayed verbatim by the coordinator: "optimise the system to run without any lagging and seamlessly even at low laptop graphics and less memory usage".
- **Tasks:**
  - B70 (UI): low-end GPU and memory optimisation, target ≥ 30 FPS on the Intel Iris Xe on battery for pan, playback and tab switching, and a JS heap under about 400 MB.
  - B71 (Lane B): AI-service memory, idle RSS from about 3.2 GB to about 1–1.5 GB, a lower cycle peak, byte-identical outputs.
- **Sequencing:** I29 (the v1.1 review, secret scan and tag) is **held until B70 and B71 land**, so v1.1 includes the optimisation. A33 and B69 get a one-line performance note if needed.

## OD-2026-11-18 — 9-tab UI redesign (recorded 2026-11-18)

**Decision-maker:** project owner, relayed by the coordinator. Owner's words: "try to replicate this completely, dont provide digital twin on every tab like now, only place it where ever required … each tab has to be dominant in their area".
- **Design:** the UI is redesigned to **9 tabs** following `docs/ui/reference_images/owner_9tab_reference_20261118.webp` and the brief `docs/ui/CHATGPT_UI_REDESIGN_BRIEF.md`.
- **3D twin:** it appears only on Command Overview, Flood Simulation and Digital Twin Studio. The other tabs get dedicated 2D maps, charts and tables, each dominant in its own area.
- **Data:** all of it comes from the real `/v3` API. Data the new panels need but the API lacks (e.g. reservoir trend history, ward depth over time, inundation growth series, evacuation plan details) is listed by the UI, routed by the coordinator, and added contract-first by Lane B.
- **Unchanged:** the honesty rules (badges, disclaimer, the mask, the 3 m cap, attribution, generated labels).
- **v1.1:** it now waits for B70, B71 and **B72**. The final report and handbook are updated for the 9-tab product (A34, B73).

## OD-2026-11-18b — 9-tab data rules (recorded 2026-11-18)

**Decision-maker:** the coordinator, under the owner's delegation, for B72.
- **City Risk:** derived from ward risk counts, and labelled as derived.
- **"Uncertain" legend:** means display-mask class 4 (DEM artefact).
- **No model-confidence number** anywhere.
- **API gaps:** handled contract-first by Lane B as **B74**. Until it lands, B72 shows "—" for those panels. v1.1 also waits on B74.

## OD-2026-11-20 — Show only historical events and today's live forecast (recorded 2026-11-20)

**Decision-maker:** project owner, relayed by the coordinator. Owner's words: "show only the previous incidents like 2015, 2021 and 2023 different time lines and only todays live forecast not our previous simulations forecast why we have to store that".
- **Canonical runs:** 30 m v2 replays for the **Dec 2015** (exists: `evt-20261116T122337Z-8844d4fa`), **Nov 2021** and **Dec 2023** events.
- **Catalogue:** a catalogue view in `/v3/simulations` containing only the canonical event replays, the latest live run and recent user runs. UI run pickers and baselines are limited to that view.
- **Storage:** newest-4 live retention (CR-022) stays. **No hard deletes** until a pruning rule is recorded: Lane B first lists the old non-canonical runs with their sizes, then the coordinator records a rule.
- **Process:** contract first. v1.1 waits on B75 (Lane B) and B76 (UI).

## OD-2026-11-24 — Run-store pruning rule (recorded 2026-11-24)

**Decision-maker:** the coordinator, under the owner's delegation. The rule follows the owner's request to show only the 3 past floods plus today's live run, and the owner's question about keeping old forecasts (OD-2026-11-20). Input: `docs/trackb/B75_STORE_INVENTORY.json` (67 runs, 2.56 GB after the byte-identical compaction freed 2.7 GB).

**KEEP** in the run store:
- the 3 canonical event runs: 2015-12-01 `evt-20261116T122337Z-8844d4fa`, 2021-11-11 `evt-20261124T040247Z-1cdb5d3e`, 2023-12-03 `evt-20261124T125827Z-2ea578e2`;
- live runs under CR-022 retention (the newest 4 in full) and their members;
- user runs (what-if and custom) younger than 7 days.

**ARCHIVE** (move, never delete) to `data/features/v3/runs_archive/` (git-ignored):
- non-canonical event replays (13 runs, about 625 MB);
- failed or interrupted runs (8);
- user runs older than 7 days;
- the stray live run outside retention.

**Hard deletion** of the archive is only ever the owner's manual call and is never automated. Implementation: B77 (Lane B), reversible, with a restore script, and listed in the runbook.

## OD-2026-11-29 — v1.2 programme: build all future updates (recorded 2026-11-29)

**Decision-maker:** the owner ("start doing everything and finish all"), relayed by the coordinator. The Integrator registers the tasks contract-first and dispatches them to the lanes as each becomes ready. It reports to the coordinator only blockers, owner-needed items and phase completions.

**Priority 0, R1 (owner-reported defect):** the 3D overview colours road states only around Velachery–Guindy (14,665 edges in 80.196–80.245 E, 12.958–13.005 N).
- The Integrator found that the citywide graph already exists: `product_static_v1/roads.npz` has 566,307 segments over 79.99–80.35 E, 12.83–13.31 N.
- The limit comes from delivery. The UI asks `/roads` for a focus bbox (Velachery by default), and `/roads` builds per-feature GeoJSON capped at 20,000 edges.
- **Tasks:**
  - A37: a drivable CMA graph with classes, per-grid edge cells, and road geometry tiles;
  - B81: compact citywide road states and citywide routing;
  - B82: citywide display.

**Phase 1, engineering with open data (no accounts):**
- B78: true per-frame max and wet area, then B83 in the UI.
- A38: engine worker memory below 2 GB.
- A39: Sentinel-1 SAR validation for 2015, 2021 and 2023, reporting hit rate, false-alarm rate and CSI (Earth Engine `twinguard-ee`, authorised).
- A40 then B84: GPM IMERG V07 observed rainfall, labelled OBSERVED_SATELLITE.
- B85: per-model forecast skill. B86 shows it and the observed rainfall in the UI.
- A41: a parameterised storm-drainage sink, labelled ASSUMPTION and calibrated so the 2015 scores don't get worse.
- A42: astronomical tide at the Adyar, Cooum, Ennore and Kovalam outlets.
- B87: CFM-DSS outflows if they are published, otherwise the labelled A28 rule.
- A43 and B88: report, paper and handbook. I30 closes the phase (gate G7).

**Phase 2, product features:**
- B89 then B90: evacuation planner.
- B91 then B92: alert rule engine with an outbox and notifiers. Console, webhook and file-outbox adapters are included; SMS and WhatsApp stay disabled until the owner provides an account.
- B93 then B94: citizen reports, stored locally, with moderation, unverified labelling and EXIF stripped.
- B95: mobile view at 375 px.
- A44 and B96: city-agnostic configuration.
- B97: GPU Docker image and a cloud deployment guide, with no tokens in bundles.
- A45 and B98: report, paper and handbook. I31 closes the phase (gate G8) and tags v1.2 locally; the coordinator pushes.

**Rules:**
- The live 3 h cycle and the canonical runs keep working throughout.
- Engine changes (A41, A42) ship behind switches that are off by default. Live and canonical runs flip only after an Integrator review of their scores, on the coordinator's word. Canonical runs are never rewritten in place.
- Lane sessions never restart `:8000`; the coordinator does.
- Each phase ends with the full e2e (0 console errors), pytest, a full-history secret scan, and handbook, report and paper updates.
- No hard deletes and no Docker volume operations. Nothing reaches an external service unless the owner configures it.

**Owner-only, tracked but not blocking:**
- M9: the on-battery Iris Xe measurement;
- M10: an SMS or WhatsApp provider account;
- M11: a cloud account and its cost;
- M12: MoUs with GCC, TNSDMA and IMD;
- M13: IMD station data access.

## OD-2026-11-29b — CFM-DSS outflow: not read (M14 answered NO) (recorded 2026-11-29)

**Decision-maker:** the coordinator, under the owner's delegation ("choose best decision").

**Decision:** no session calls the CFM-DSS dashboard route `/Master/GetHistoricalDataForReservoir`. It is undocumented, gated by a token taken from the page, and has no published terms.
- A28 stays as the labelled ASSUMPTION for reservoir releases.
- B87 closes as done_with_caveats, recording that published outflow is not ingested.
- M14 is closed.
- **Future source:** "request official outflow data access from WRD / CFM-DSS" is added to the owner-only data items (M13; M12 covers MoUs).

## OD-2026-11-29c — New 72 h canonical 2023 replay (recorded 2026-11-29)

**Decision-maker:** the coordinator, under the owner's delegation.

**Reason:** the canonical 2023 run `evt-20261124T125827Z-2ea578e2` is 48 h (2 Dec 00Z – 4 Dec 00Z). It holds 129.4 of the 279.1 mm event and misses Michaung's heaviest UTC day, 4 Dec, with 149.7 mm (A40 finding).

**Decision:**
- **A47 (Lane A):** a NEW 72 h Dec 2023 replay on `citywide_30m_v2` covering 4 Dec, submitted through the API between live cycles, with no restart.
- **B99 (Lane B):** sets the new run as canonical (`catalogue set-canonical`). The old run is kept and never rewritten, and it is labelled superseded.
- **Phase 1 docs (A43, B88):** update every citation of the 2023 run ID and its numbers in the report, paper and handbook, and any screenshots that show 2023.
- **A39:** 2023 is re-scored only if a Sentinel-1 scene falls inside the new window. A39 found none between 2023-12-01 and 2024-01-15, so this is expected to be noted rather than re-scored.

## OD-2026-11-30 — Run GPU solves in a short-lived child process (A38) (recorded 2026-11-30)

**Decision-maker:** the coordinator, under the owner's delegation. This supersedes the 8 Nov warm-worker choice for 30 m runs.

**Evidence (A38, e6ed887), 72 h 30 m v2:**
- outputs identical (sha256);
- wall time 811 → 794 s;
- worker peak private 3,085 → 1,382 MB; child 1,893 MB; both alive ≤ 2,084 MB;
- worker after the run 1,749 → 47 MB, which frees about 1.7 GB between runs.

**Rule:**
- `TWINGUARD_GPU_SUBPROCESS` is ON by default for 30 m runs: the live headline, replays and 30 m what-ifs.
- For 60 m and 120 m runs (live members, quick what-ifs), the warm in-process path is kept only if Lane A's measured child startup overhead exceeds ~15 % of their run time or 10 s. Otherwise the child is used for everything.
- **Integrator note:** the warm path loads torch into the worker again. Live members are 60 m and run every 3 h cycle, so a warm 60 m path would bring the worker back to ~1.5 GB every cycle. Lane A reports the worker's resident memory over a whole cycle under each option so the cut is judged on that too.
- **Docs:** the reported peak is the "both alive" maximum (worker plus child), not the worker alone.

**Tasks:** Lane A measures the overhead and picks the cut (A38). B101 (Lane B) wires the default and skips the torch warmup when the switch is on; the change is applied at a coordinator restart between cycles.

## OD-2026-11-30b — Live retention archives, never deletes (recorded 2026-11-30)

**Decision-maker:** the coordinator, under the owner's delegation. Consistent with OD-2026-11-24.

**Decision:**
- Live runs beyond the newest 16 are **moved to `data/features/v3/runs_archive/`** using B77's mechanism, instead of being permanently deleted by the scheduler (`live.py` `delete_run`, since B51/CR-021).
- No `delete_run` call remains on the scheduler path.
- CR-022's trimming of large files beyond the newest 4 is unchanged.
- Deleting archive content stays the owner's manual call.
- The runs_archive size stays visible, in `/v3/system` or the runbook.
- The append-only forecast skill history (`<runs>/_skill/cycles.jsonl`) is added, so B85's sample keeps growing.

**Task:** B103 (Lane B).

## OD-2026-12-02 — Free-of-cost tools and services only (recorded 2026-12-02)

**Decision-maker:** the owner (policy), relayed by the coordinator.

**Policy:** only free tools and services; nothing paid. Nothing in v1.2 may add a paid API, a trial, or an account that requires a credit card.

**Alerts:**
- **M10 (SMS/WhatsApp providers):** closed as replaced; the paid providers are dropped.
- **Free notifier channels:**
  - Telegram bot (the owner creates the token);
  - email over the owner's own SMTP (e.g. a Gmail app password);
  - ntfy (self-hosted or a free public topic);
  - browser notifications in the UI.
- **Secrets:** every secret lives only in the git-ignored `.env.local`.
- **Defaults:** all channels are off until the owner configures them.
- **Tasks:** B104 (service notifiers) and B105 (UI browser notifications), as B91/B92 follow-ups.

**Hosting:**
- **M11 (cloud account and cost):** closed as "no paid hosting".
- **B97 deployment guide covers:**
  - (a) the local laptop (launcher), the primary option;
  - (b) free sharing via Cloudflare Tunnel or Tailscale, free tiers with no card;
  - (c) a CPU-only Docker image (60 m fallback) for free CPU hosts.
- **GPU Docker image:** still built and documented for anyone with their own GPU.

**Dependency audit:**
- **Handbook:** each dependency's free basis is documented in the handbook (B88), with anything not free flagged.
- **Mapbox:** free tier of 50,000 map loads a month; add a usage note.
- **MapLibre fallback:** a MapLibre GL fallback with free, no-key tiles when no Mapbox token is set (B106).
- **Google Photorealistic 3D Tiles:** Google Maps Platform needs a billing account with a card, so the layer is REMOVED entirely (UI option and all key handling; coordinator clarification, 2026-12-02), with no own-key option (B106). The handbook table records the removal.
- **Free, with terms to state:** Cesium ion community, Earth Engine non-commercial, Open-Meteo non-commercial, Google Open Buildings (CC BY 4.0), OSM (ODbL), GPM IMERG, ERA5.

**Unchanged:** M12 and M13 (official MoUs and data access) stay; they cost nothing.

## OD-2026-12-02b — One final release, v2.0-final (recorded 2026-12-02)

**Decision-maker:** the owner, relayed by the coordinator.

**Decision:** no more version-by-version work. Build the FINAL project as one release: all remaining v1.2 work plus every advancement listed here. Protect and strengthen the novelty, adding new novelty where found, and maintain the report throughout.
- **Constraints:** free of cost only (OD-2026-12-02); runnable on the laptop (RTX 3050 4 GB, with CPU fallback).
- **Release:** tag `v2.0-final`. Gates G7 and G8 merge into one final gate, **G9**.

**Accuracy (Lane A, contract-first where served):**
- A50: FABDEM terrain with channels re-burned; adopted only if no score gets worse.
- A51: buildings as obstacles (porosity).
- A52: infiltration (ESA WorldCover + SoilGrids).
- A41 and A42: drainage and tides.
- A53: lakes, tanks and wetlands as storage.
- A54: automatic calibration with held-out-event validation, then new canonical replays (A61, switched in by B117).

**Prediction:**
- Hot start: A55 (engine) and B107 (live loop).
- B108: ECMWF ENS 51-member flood probability.
- B109: per-model rain bias correction.
- B110: ECMWF AIFS, if free.
- B111: IMERG Early, if free with no card.
- AI flood emulator: A56 (training) and B112 (serving).
- A57: susceptibility retrained with leave-one-event-out validation.

**Visuals (UI, with Lane B serving data):**
- Street-detail water: A58, B113, B119.
- B120: smooth interpolation between frames.
- B121: flow particles and streamlines.
- B122: realistic water shader and building waterlines.
- B123: rain particles and a storm sky.
- B124: split-screen compare and guided hotspot tours.
- B125: Web Workers and progressive streaming.
- B118: ensemble probability layer.
- B126: emulated what-ifs.

**Novelty:** `docs/NOVELTY_REGISTER.md` (I32) records each claim: what it is, why it is new, prior art compared (with citations), evidence and status. A regression that weakens an existing claim blocks G9.

**Report:**
- Every task's finish includes its report, paper or handbook delta. Lane A edits FINAL_REPORT.md and PAPER_DRAFT.md. Lane B edits the handbook, except 18_User_Guide.md, which the UI owns. Lane B and UI also write `docs/report_inputs/<TaskID>.md`, which Lane A merges into the report.
- FINAL_REPORT.md is the single source: methods; data with a free-basis and licence table; validation before/after; novelty linked to the register; limitations; future work.
- DOCX and PDF are regenerated at G9.
- A60, B116 and I33 supersede A43, A45, B88, B98, I30 and I31.

**Operations:** no restarts from lanes; GPU jobs one at a time between live cycles; canonical runs never rewritten; nothing deleted; no paid APIs; secrets only in `.env.local`.

## OD-2026-12-02c — Public repository as priority evidence (recorded 2026-12-02)

**Decision-maker:** the owner, relayed by the coordinator.

**Decision:**
- The GitHub repository `sivaramakrishnan1002/TWINGUARD-AI` (remote `twinguard-ai-demo`) stays **PUBLIC**.
- `docs/NOVELTY_REGISTER.md` records each claim's first public commit hash and date on that remote, checked by a read-only fetch.
- The coordinator keeps pushing milestone commits so the public timestamps stay current; only the coordinator pushes.
- **Before every push:** the full-history secret scan and the free-only and no-data checks still apply.
