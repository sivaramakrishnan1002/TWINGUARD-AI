# User guide — the 9 tabs

*Added 10 Nov 2026 (B55); refreshed 17 Nov 2026 (B69) and 28 Nov 2026 for the 9-tab product (B73). The UI opens on the latest **live forecast**. Screenshots are linked, not copied: [9 tabs (B72)](../ui/screenshots/b72_9tabs/), each with a side-by-side against the owner's reference (`NN_<tab>_vs_reference.webp`); earlier sets in [`docs/ui/screenshots/`](../ui/screenshots/README.md).* [repo: `docs/ui/B72_NINE_TABS.md`, B72/B76 commits 6d4430b, a3dcf42; `docs/ui/screenshots/b72_9tabs/capture.json`]

## Before you start

- **The header (every tab)** shows the logo, Chennai, the run badge, the date and time (IST), temperature, humidity and wind. Below it are the 9-tab bar and the amber disclaimer strip.
- **The badge** shows what you are looking at:

  | Badge | Meaning |
  |---|---|
  | **LIVE FORECAST · HH:MM IST** | The automatic 3-hourly forecast run (`run_kind` LIVE_FORECAST), with its Open-Meteo issue time |
  | **REPLAY** | One of the three canonical event replays (Dec 2015, Nov 2021, Dec 2023) |
  | **WHAT-IF** | A what-if run built on a base run |
  | **CUSTOM / FORECAST** | User rainfall, or an on-demand forecast run |

- **The permanent note** "Model forecast — not an official warning" appears on every tab.
- **Run pickers (B76):** they list only the catalogue:
  - the three event timelines (**Chennai floods · Dec 2015**, **Chennai heavy rain · Nov 2021**, **Cyclone Michaung · Dec 2023**), all citywide 30 m on the pit-filled grid;
  - today's live forecast and its 60 m members;
  - your own runs from the last 24 h.

  Older live forecasts and test runs are not offered (they are archived; see [Runbook](19_Runbook.md)). A what-if defaults to the same event's replay, or to the live forecast.
- **Missing values** show "—" with a tooltip saying why (for example, reservoir FRL is not published). The UI never fills a gap with an invented number.
- **The 3D city** is mounted only on tabs 1, 3 and 9. The other six tabs use a lightweight 2D map, charts or tables, so they put no load on the GPU while idle.

## The 3D city (tabs 1, 3 and 9)

- **Modes:** *3D City* (tilted, buildings with heights), *2D Map* (top-down) and *Satellite 3D* (Cesium with Google imagery and terrain).
- **Study boundary only:** outside the CMA is covered, the edge has a cyan outline, and place names come from the project gazetteer.
- **Buildings:** Google Open Buildings 2.5D heights (modelled estimates). At street zoom, flooded buildings are coloured by the simulated depth at the building: blue 0.15–0.5 m, orange 0.5–1 m, red above 1 m.
- **Water:** a 3D surface at the simulated depth. **The colour scale is capped at 3 m**; click the ground to see the true value. Flow particles show the modelled flow direction from zoom 12.5.
- **Legend on 30 m runs:** flood depth; "Normal river / lake" for permanent water bodies and channels (drawn as water features, not flood depth); quarries hidden; **"Uncertain (terrain data)"** hatched where a DEM pit is at least 1 m deep. Each run uses the mask of its own grid (A31 for v1, A32 for v2).
- **Attribution:** Mapbox and OpenStreetMap, "Buildings: Google Open Buildings 2.5D (CC BY 4.0)" and "Flood: TwinGuard simulation (SIMULATED)".

## 1 Command Overview

- **The view:** the 3D city at the current frame.
- **Headline numbers** from the run summary: maximum depth, flooded area, wards affected, people exposed. "This frame" maximum depth on a 30 m run is read from a 1-in-4 cell sample, so it reads "≥ X m (1-in-4 cell sample)".
- **City risk:** derived from the ward risk counts and labelled as derived. It is HIGH if any ward is severe or at least 20 % are high. This is a project rule, not an official one.
- **Also on the tab:** grouped alerts (generated incidents), the forecast-model spread (agree / disagree banner), and the timeline.

Screenshot: [01_overview](../ui/screenshots/b72_9tabs/01_overview.webp) · [vs reference](../ui/screenshots/b72_9tabs/01_overview_vs_reference.webp).

## 2 Live Forecast & Weather

- **Model cards:** one per Open-Meteo model (ECMWF IFS, UK Met Office 10 km, DWD ICON), each with its 72 h total, peak hourly rate and next-24 h total. The card of the model that drives the run is marked.
- **Rainfall chart:** hourly and cumulative rain per model over the 72 h window.
- **Live status:** when it was updated, the next cycle, and the Refresh button (at most once per 10 min).
- **Members:** the driest and median models as 60 m runs, with any skip reason.
- **Run facts and preview:** cycle time and active cells (`provenance.stats`), the GPU, and a 2D preview of the live run's peak extent.

Screenshot: [02_forecast](../ui/screenshots/b72_9tabs/02_forecast.webp) · [vs reference](../ui/screenshots/b72_9tabs/02_forecast_vs_reference.webp).

## 3 Flood Simulation

- **The view:** a 3D map player.
- **Running:** pick a run (live, a canonical replay or a what-if), or start a new one (event, custom rainfall or forecast; duration; grid). Runs you submit go ahead of a queued live cycle.
- **Map layers:** per-frame extent, maximum depth and wards.
- **Inundation chart:** growth over sampled frames.
- **Depth legend:** as for the 3D city above.

Screenshot: [03_simulation](../ui/screenshots/b72_9tabs/03_simulation.webp) · [vs reference](../ui/screenshots/b72_9tabs/03_simulation_vs_reference.webp).

## 4 Ward Impact

- **The view:** a 2D choropleth of the 200 GCC wards.
- **Per ward, per frame:** risk, depth, people, buildings and roads. A zone filter is available.
- **Selecting a ward:** shows its shape and its time series (maximum and mean flooded depth per frame).
- **KPI strip:** from the run summary.

Screenshot: [04_wards](../ui/screenshots/b72_9tabs/04_wards.webp) · [vs reference](../ui/screenshots/b72_9tabs/04_wards_vs_reference.webp).

## 5 Road Network & Routing

- **The view:** a 2D three-state road map. Roads are passable, blocked (at 0.30 m or more; tunnels at half that) or unknown (for example bridges), for the area in view.
- **Routing:** compares the *safe* route (green, the chosen policy) with the *normal* route (amber, the dry baseline). A route through unknown roads is **CONDITIONAL**.
- **Also shown:** the most deeply blocked roads, and a donut of the road share in each state.
- **Default:** the tab opens on the Adyar → Anna Nagar quick pick, computed live.

Screenshot: [05_routing](../ui/screenshots/b72_9tabs/05_routing.webp) · [vs reference](../ui/screenshots/b72_9tabs/05_routing_vs_reference.webp).

## 6 Emergency & Shelters

- **The view:** a 2D map of shelters, incidents and access.
- **Incidents:** generated from the results and labelled as generated, with critical, warning and watch counts.
- **Shelters:** reachable or cut off, with demand, served, unserved and unreachable people. Capacities are *assumed*.
- **Resources:** boats, teams and vehicles are owner-set scenario inputs (`SCENARIO_INPUT`, editable). A greedy plan assigns them to incidents.
- **Evacuation plan:**
  - people to move per ward (depth at least 0.5 m, an assumption), shelter targets with walking time, and routes marked "conditional";
  - the **unplaced** people are shown prominently. On the Dec 2015 replay the assumed capacities place only about 9 % of people;
  - the API's ASSUMPTION basis is shown: decision support, not an evacuation order.

Screenshot: [06_emergency](../ui/screenshots/b72_9tabs/06_emergency.webp) · [vs reference](../ui/screenshots/b72_9tabs/06_emergency_vs_reference.webp).

## 7 What-if Scenario Lab

- **The view:** three 2D panels: baseline, what-if, and the difference, with newly flooded areas in red.
- **Comparison:** each run's summary with the change in %, and an insight sentence computed from the two summaries.
- **Builder:** rainfall 0–300 %, reservoir release (assumed), tide offset, duration and grid. A what-if keeps its base run's grid.
- **Saved runs:** your saved what-if runs are listed.
- **Comparing older what-ifs:** an older what-if is compared with the run it was built on.

Screenshot: [07_what-if](../ui/screenshots/b72_9tabs/07_what-if.webp) · [vs reference](../ui/screenshots/b72_9tabs/07_what-if_vs_reference.webp).

## 8 Reservoirs & Rivers

- **The view:** a 2D schematic of the CMA boundary, the Adyar, Cooum and Kosasthalaiyar rivers and the Buckingham Canal (OSM, ODbL), and the reservoirs coloured by storage %.
- **Cards:** one per reservoir (Chembarambakkam, Poondi, Puzhal, Cholavaram), with the CFM-DSS level, storage, storage % and nominal capacity. The data is `PUBLISHED_SNAPSHOT`, dated only. Kannankottai-Thervoy Kandigai also has a card, showing "—", because the API does not cover it.
- **Not shown as numbers:** FRL and the 72 h projection show "—" with the API's note. FRL figures conflict between sources, and A28 models no storage trajectory.
- **History:** the published history loads once when the tab opens; there is no polling.
- **Alerts and coupling:** a strip flags reservoirs at 90 % or more (derived, labelled). The A28 outlet inflow is labelled **ASSUMPTION**, never a release.

Screenshot: [08_reservoirs](../ui/screenshots/b72_9tabs/08_reservoirs.webp) · [vs reference](../ui/screenshots/b72_9tabs/08_reservoirs_vs_reference.webp).

## 9 Digital Twin Studio & Data

- **The view:** the full 3D city.
- **Controls:** layer list with counts; lighting presets (day, dusk, night, dawn); water style (realistic animated or analysis); a camera tour of the four focus areas.
- **System panel:** sources with state and freshness, licences, the weather-call budget and system facts.
- **"Model confidence":** shows only facts: forecast agreement, the grid, and **"not validated against observed depths"**. There is no score.
- **Diagnostics:** GPU, engine, quality tier, JS heap and the selected object.

Screenshot: [09_twin](../ui/screenshots/b72_9tabs/09_twin.webp) · [vs reference](../ui/screenshots/b72_9tabs/09_twin_vs_reference.webp).

## Performance

The final 9-tab e2e (27 Nov 2026, live run 22:08 IST and the Dec 2015 30 m v2 replay) passed 104 of 104 checks on both an RTX 3050 and an Intel Iris Xe. All 9 tabs had 0 console errors. [repo: `docs/ui/B72_NINE_TABS.md`]

| GPU | JS heap at check | Peak heap (stage) | FPS idle / pan / playback |
|---|---|---|---|
| RTX 3050 | 350 MB | 428 MB (Royapuram street level) | 143.5 / 281.7 / 140.7 |
| Iris Xe | 323 MB | 432 MB (Velachery street level) | 144.0 / 286.1 / 140.6 |

**Not yet measured:** the Iris Xe running on battery. The owner will measure it later; the figures above are on mains power.

On the service side (B71 and follow-ups): the AI service idles at about 250 MB and stays near 100–640 MB through a 30 m live cycle and the UI's first requests. See [Architecture](03_Architecture_and_Tech_Stack.md) and [Runbook](19_Runbook.md).
