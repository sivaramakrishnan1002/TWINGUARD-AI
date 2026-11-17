# B64: study-boundary view and Mapbox follow-ups (2026-11-17)

`node tests/e2e/ui_7tabs_e2e.mjs http://localhost:5173/ <outDir>` on the dev stack, with the GPU idle (no live cycle running).

| GPU | Result | FPS (idle / pan / playback / 30 m street level / tab switching) |
| --- | --- | --- |
| RTX 3050 Laptop (`e2e_results_rtx.json`) | **79 passed, 0 failed** | 135.5 / 140.8 / 133.5 / 93.6 / 97.9 |
| Intel Iris Xe (`--use-adapter-luid`, `e2e_results_igpu.json`) | **79 passed, 0 failed** | 143.9 / 288 / 134.3 / 129.4 / 114.4 |

New checks: outside the CMA renders the mask colour; no labels outside the study area; the v2 run requests the v2 display
mask; colours capped at 3 m (shader and legend); the display mask applied at the Adyar river mouth (water / channel cells
drawn as river water, never as flood; no quarry; no DEM pit under 1 m); flow particles on the water; flooded buildings
coloured by depth. Runs made while a 30 m live cycle was computing on the GPU, or with a stale headless Chrome left
rendering, were slower and timed out (see `tools/ui/cdp.mjs`, which now reaps its Chrome on exit).

| File | View |
| --- | --- |
| `01_overview_widest_boundary_only.webp`, `02_emergency_widest_boundary_only.webp` | Widest zoom: only the CMA, cyan edge, own labels |
| `03_velachery_street_dusk_flooded_buildings.webp` | Brighter dusk look, flooded buildings by depth class |
| `04_30m_street_particles_buildings.webp` | 30 m v2 run at street level with flow particles |
| `05_adyar_mask_river_water.webp` | Adyar river mouth: A32 mask, channel drawn as river water |
| `10_tab_overview.webp` ... `16_tab_twin.webp` | All 7 tabs |
