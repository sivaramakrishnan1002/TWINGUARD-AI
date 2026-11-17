# User guide — the 7 tabs

*Added 10 Nov 2026 (B55); refreshed 17 Nov 2026 for v1.1 (B69). The UI opens on the latest **live forecast**. Screenshots are linked, not copied: [`docs/ui/screenshots/`](../ui/screenshots/README.md), [Mapbox twin (B60)](../ui/screenshots/b60_mapbox_twin/README.md), [boundary view and follow-ups (B64)](../ui/screenshots/b64_mapbox_followups/README.md), [forecast spread (B67)](../ui/screenshots/b67_forecast_spread/README.md).* [repo: B48/B52/B60/B64/B67 commits; `docs/ui/B60_MAPBOX_TWIN.md`, `docs/ui/B64_MAPBOX_FOLLOWUPS.md`, `docs/ui/B67_FORECAST_SPREAD.md`]

## Before you start

- **The badge (header and map)** shows what you are looking at:

  | Badge | Meaning |
  |---|---|
  | **LIVE FORECAST · HH:MM IST** | The automatic 3-hourly forecast run (`run_kind` LIVE_FORECAST), with its Open-Meteo issue time |
  | **REPLAY** | An archived event (Dec 2015, Nov 2021, Dec 2023) re-simulated from saved rainfall |
  | **WHAT-IF** | A what-if run built on a base run |
  | **CUSTOM / FORECAST** | User rainfall, or an on-demand forecast run |
  | **DEMO / SIMULATION** | Shown only before any run is known |

- **The permanent note** "Model forecast — not an official warning" appears on every tab.
- **The live bar** shows "Updated HH:MM IST · next HH:MM", health dots for Open-Meteo and CFM-DSS, and a **Refresh** button (at most once per 10 min). If a cycle fails, a `last_error` banner appears and the last good run stays on screen.
- **Following live:** picking a replay or what-if run *pins* it. "Back to live forecast" follows live again.
- **Grid label:** citywide 30 m runs show **"30 m v2 (pit-filled)"** or **"30 m v1"** in the run picker and Run Details, with the mask source (A32 or A31). Stored 30 m runs without a version are v1. The default 30 m replay is Dec 2015 on v2.

Screenshots: [20_live_overview](../ui/screenshots/20_live_overview.webp), [21_live_badge_status](../ui/screenshots/21_live_badge_status.webp), [21_switch_to_replay](../ui/screenshots/21_switch_to_replay.webp), [21_back_to_live](../ui/screenshots/21_back_to_live.webp).

## The map (all tabs)

The centre map is one Mapbox 3D twin shared by all 7 tabs (B60).

- **Modes:** *3D City* (tilted, buildings with heights), *2D Map* (top-down) and *Satellite 3D* (Cesium with Google imagery and terrain). Without a Mapbox token the map falls back to Cesium for every mode.
- **Study boundary only (B64):** everything outside the CMA study boundary is covered, the boundary has a glowing cyan outline, and place names come from the project gazetteer. You cannot pan or zoom out past the boundary. Home fits the whole boundary.
- **Buildings:** Google Open Buildings 2.5D heights (modelled estimates). At street zoom, flooded buildings are coloured by the simulated depth at the building: blue 0.15–0.5 m, orange 0.5–1 m, red above 1 m.
- **Water:** a 3D surface at the simulated depth, shallow cyan to deep blue. **The colour scale is capped at 3 m**; click the ground to see the true simulated value. The water follows the timeline. Short streaks (flow particles) show the modelled flow direction from zoom 12.5 (switched by the "High-quality animated water" toggle).
- **Mask legend (30 m runs):**

  | Legend entry | Meaning |
  |---|---|
  | Flood depth | Plausible flooded land, drawn as water at its depth |
  | River / tank water — level above normal | Permanent water bodies and channels (muted teal). Shown as water features, not as flood depth. |
  | (not drawn) | Quarries are hidden |
  | DEM pit — uncertain (hatched) | Cells that are probably elevation-model artefacts; shown only where the depth is at least 1 m |

  Each run uses the mask of its own grid: A31 for v1, A32 for v2.
- **Overlays:** three-state roads, ward outlines, shelters, generated incidents (the 60 most severe), routes and the focus-run box. Click any of them for details.
- **Attribution** stays visible: Mapbox and OpenStreetMap, "Buildings: Google Open Buildings 2.5D (CC BY 4.0)" and "Flood: TwinGuard simulation (SIMULATED)".

Screenshots: [09_overview_30m_v2_default](../ui/screenshots/b60_mapbox_twin/09_overview_30m_v2_default.webp), [01_overview_widest_boundary_only](../ui/screenshots/b64_mapbox_followups/01_overview_widest_boundary_only.webp), [03_velachery_street_dusk_flooded_buildings](../ui/screenshots/b64_mapbox_followups/03_velachery_street_dusk_flooded_buildings.webp), [05_adyar_mask_river_water](../ui/screenshots/b64_mapbox_followups/05_adyar_mask_river_water.webp).

## Live forecast: model spread and members

Each live cycle fetches three weather models (ECMWF IFS, UK Met Office Global 10 km, DWD ICON Global), but **the live run is driven by ECMWF only**.

- **Spread banner (Overview, live runs):** when the models disagree — one model's 72 h total is more than 3 times another's, or they differ by more than 50 mm — an amber banner says so. For example: "Forecast models disagree: ECMWF 148 mm, UK Met Office 38 mm, ICON 0.4 mm. This run uses the wettest model (ECMWF)." When they agree, a quiet info line is shown instead. Per-model chips show each 72 h total and the maximum hourly rate.
- **Header chip (every tab):** "Models agree" or "Models disagree", with the full sentence as a tooltip.
- **Members:** below the banner, the driest and median models appear as extra 60 m runs, with flooded area, maximum depth and an "Open run" link. A member can be skipped, with the reason shown: "same model as headline" or "cycle budget".
- Replays and runs from before 17 Nov show no banner.

Screenshots: [01_overview_live_spread_banner](../ui/screenshots/b67_forecast_spread/01_overview_live_spread_banner.webp), [02_emergency_live_header_chip](../ui/screenshots/b67_forecast_spread/02_emergency_live_header_chip.webp).

## 1 Situation Overview

The latest run's headline numbers: maximum depth, flooded area, buildings affected, population exposed, roads blocked and wards affected. It also shows Chennai weather (Open-Meteo, cached at most every 10 min), reservoir context, incident counts by severity, the most affected wards and, on live runs, the forecast spread and members.
Screenshots: [01_situation_overview](../ui/screenshots/01_situation_overview.webp), [10_tab_overview](../ui/screenshots/b64_mapbox_followups/10_tab_overview.webp).

## 2 Flood Simulation

Run a simulation and play it back. Choose an archived event, enter custom rainfall (15/30/60 min intervals), or start a forecast run; then use the timeline to play the depth frames. Per-ward summaries are shown. Runs are queued, and an identical request returns the cached run. A run you submit goes ahead of a queued live cycle.
Screenshots: [02_flood_simulation](../ui/screenshots/02_flood_simulation.webp), [11_tab_simulation](../ui/screenshots/b64_mapbox_followups/11_tab_simulation.webp), [08_30m_velachery_street_level](../ui/screenshots/b60_mapbox_twin/08_30m_velachery_street_level.webp).

## 3 Emergency Support

- **Shelters:** reachability and allocation. Capacities are *assumed*; the capacity factor can be 0.5, 1 or 2.
- **Incidents:** generated from the run's results and labelled as generated. On 30 m runs they are grouped into 120 m blocks.
- **Resources:** boats, teams and vehicles are owner-set scenario inputs (`SCENARIO_INPUT`), and a greedy assignment plan pairs them with incidents. This is decision support, not dispatch.

Screenshots: [03_emergency_support](../ui/screenshots/03_emergency_support.webp), [12_tab_emergency](../ui/screenshots/b64_mapbox_followups/12_tab_emergency.webp).

## 4 Road Routing

Roads are shown in three states: passable, blocked (at 0.30 m or more; tunnels at half that) and unknown (for example bridges). Route search compares three policies — *avoid blocked*, *avoid blocked and unknown* and *shortest dry* — against a dry baseline. A route through unknown roads is **CONDITIONAL**.
Screenshots: [04_road_routing](../ui/screenshots/04_road_routing.webp), [13_tab_routing](../ui/screenshots/b64_mapbox_followups/13_tab_routing.webp).

## 5 What-if Simulation

Modify a base run: rainfall from 0–300 %, reservoir releases of 0–3,000 m³/s per reservoir (assumed scenario inputs), and a tide offset from −1 to 2 m. The comparison shows the changes against the base, overall and by ward. A what-if keeps its base run's grid (cell size and 30 m version).
Screenshots: [05_what_if_simulation](../ui/screenshots/05_what_if_simulation.webp), [14_tab_what_if](../ui/screenshots/b64_mapbox_followups/14_tab_what_if.webp).

## 6 Reservoir Monitoring

The CFM-DSS public dashboard snapshot (`PUBLISHED_SNAPSHOT`, date-only `source_date`). In live runs, the A28 outlet inflow is labelled **ASSUMPTION**, never as a release.
Screenshots: [06_reservoir_monitoring](../ui/screenshots/06_reservoir_monitoring.webp), [15_tab_reservoirs](../ui/screenshots/b64_mapbox_followups/15_tab_reservoirs.webp).

## 7 Digital Twin 3D City

The full-screen view of the map above, with layer controls (buildings by depth class, roads, shelters, incidents, wards, animated water) and a "3D Rendering" panel showing the Mapbox settings (renderer, GPU tier, level of detail). *Satellite 3D* switches to Cesium with Google Photorealistic 3D Tiles, where the water is draped or extruded and the Google logo and attribution stay visible.
Screenshots: [16_tab_twin](../ui/screenshots/b64_mapbox_followups/16_tab_twin.webp), [10_digital_twin_30m_v2_adyar](../ui/screenshots/b60_mapbox_twin/10_digital_twin_30m_v2_adyar.webp), [07_digital_twin_3d_city](../ui/screenshots/07_digital_twin_3d_city.webp) (Cesium, v1.0).
