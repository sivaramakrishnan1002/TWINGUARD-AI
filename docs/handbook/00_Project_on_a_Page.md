# TwinGuard AI — project on a page

*Refreshed 17 Nov 2026 for v1.1 (B69) and 28 Nov 2026 for the 9-tab UI (B73); first refresh 10 Nov 2026 (B55). TwinGuard is a bachelor's final-year project (OD-2026-11-07), not an operational or research-grade service.* [repo: `docs/master/FINAL_YEAR_OWNER_DECISIONS.md`]

## What it is

A flood digital twin for Chennai:
- **Simulation:** it simulates flooding from rainfall and reservoirs, citywide at 30 m.
- **3D city:** it shows the water as a 3D surface on a 3D city — Mapbox GL JS with building heights from Google Open Buildings 2.5D (OD-2026-11-14). CesiumJS with Google Photorealistic 3D Tiles remains as the optional *Satellite 3D* view.
- **Decision support:** it turns depth into decision support: affected buildings and wards, three-state road access, routes, shelter reachability, generated incidents and a resource plan.
- **Live mode:** a 72 h forecast is refreshed automatically every 3 h, at 30 m on the GPU. Each live run shows how far the weather models agree, and two extra 60 m runs show the driest and median models. Archived events can be replayed, and what-if scenarios compared.

## Contribution (owner's wording, OD-2026-11-07 §6)

> "an integrated rainfall + reservoir → flood simulation → 3D digital twin → impact, three-state routing and shelter decision pipeline with what-if scenarios for Chennai" is the project's contribution.

The individual methods (local-inertial flood modelling, graph routing, shelter allocation) are established. The contribution is their integration into one labelled, end-to-end pipeline for Chennai.

## Status (28 Nov 2026, v1.1)

| Area | State |
|---|---|
| Engine | A25 local-inertial engine with the A26 CUDA backend, A27 flow export and A28 reservoir coupling. Citywide grids at 120, 90, 60 and **30 m** (A30); the default 30 m grid is `citywide_30m_v2`, pit-filled by rule A31-PITFILL-v1 (A31). 30 m nested focus areas remain. |
| API | C4 v3 `/v3`: 32 paths / 34 operations on the running service (28 Nov), including binary depth/flow frames and tiles (B59), the A31/A32 display mask (B61), per-run grid choice, live endpoints with the forecast-model spread (B66) and members (B68), ward series, evacuation, reservoirs, system info and rivers (B74), and the run catalogue (B75) |
| Live mode | Since CR-022 (B62): the headline run is ECMWF at 30 m on `citywide_30m_v2` (CUDA; 60 m on CPU). Measured: 72 h cycle in about 11–15 min on an RTX 3050 (B61, B68). Members at 60 m follow within a 30 min cycle budget (CR-023). |
| UI | 9 tabs (B72), each with its own dominant view: the 3D Mapbox city (limited to the study boundary) on Command Overview, Flood Simulation and Digital Twin Studio; 2D maps, charts and tables on the other six. Run pickers show only the 3 canonical events, today's live forecast and recent user runs (B75, B76). Final e2e: 104/104 on RTX 3050 and Iris Xe. |
| Gates | G1–G5 passed with caveats; Round 2 live stage passed with caveats (I27). v1.0 tagged; v1.1 follows the Round 5 review (I29). |
| Packaging | B11 Docker stack verified for the replay (B13) and live cycle (B53) |

## Labels you will see

- **Results:** every result is `SIMULATED`.
- **Inputs:** these keep their own class — `REPLAY` (archived event), `MODEL_FORECAST` (Open-Meteo), `PUBLISHED_SNAPSHOT` (CFM-DSS) or `SCENARIO_INPUT` (owner-set resources, what-if values, A28 assumed inflow). Static layers such as the display mask are `STATIC_REFERENCE`.
- **Incidents:** generated from the results and labelled as such.
- **Live runs:** every live run carries "Model forecast — not an official warning".
- **Building heights:** modelled 2.5D estimates (Google Open Buildings), labelled as such.

## Where to start

- [Architecture](03_Architecture_and_Tech_Stack.md) → [User Guide](18_User_Guide.md) → [Runbook](19_Runbook.md) → [Risks and Limitations](13_Risks_and_Limitations.md) → [Decision Log](04_Decision_Log.md) → [References and Attribution](16_References_and_Attribution.md).
- Chapters 05–11 record the earlier research phases (data, labels, Track B, Phases 2–3) and are kept as history.
