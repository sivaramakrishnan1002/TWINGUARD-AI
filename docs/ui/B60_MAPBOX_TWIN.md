# B60: Mapbox 3D city twin (centre map on all 7 tabs)

Owner decision OD-2026-11-14/15: the digital twin's centre map moves to Mapbox GL JS with real building heights and the
flood as 3D water ("build this for entire chennai"); Cesium stays as the optional **Satellite 3D** mode. Reference: the
I28 prototype (`frontend/city-3d.html`, `frontend/src/proto/city3d.ts`, commit 40c601c), which this task integrates.

## What is on screen

- **Modes**: *3D City* (Mapbox, tilted, buildings) · *2D Map* (Mapbox, top-down, no extrusions) · *Satellite 3D*
  (Cesium, Google imagery and terrain, unchanged). Without `VITE_MAPBOX_TOKEN` the stage falls back to Cesium for all modes.
- **Basemap**: Mapbox Standard, dusk light preset, Mapbox's own 3D objects off, POI and transit labels off.
- **Buildings**: Google Open Buildings 2.5D heights (CC BY 4.0) as fill-extrusions from our vector tiles
  (`/tiles/buildings/{z}/{x}/{y}.pbf`, layer `buildings`, property `h`, z12-15, ~1.69 M buildings in the CMA). Lighter
  level of detail on integrated GPUs (from zoom 13 instead of 12).
- **Flood water**: `FloodWaterLayer` (three.js custom layer, `frontend/src/ui/twin/mapbox/waterLayer.ts`) streams the
  run's B59 depth tiles for the tiles in view: `/v3/simulations/{id}/tiles` (wet tiles per level and frame) and
  `depth-tiles/{level}/{ty}/{tx}?frame_index=` (TGV3 uint16 mm). Level by zoom (level 0 = the run's own cells, each level
  doubles the cell size), at most 12 tiles in view (8 on integrated GPUs); tiles are cached and the next frame is
  prefetched during playback. Each tile is a 256 x 256 lattice of cell centres (edge tiles smaller); only quads touching
  wet cells are drawn, at depth + 0.3 m with ripples. 30 m (A30) and 120 m runs, live and replay, all use the same path.
- **Colour**: shallow cyan to deep blue, **capped at 3 m**; a click on the ground shows the simulated value.
- **A31 / A32 display mask** (`pipelines/a25_hires/A31_DEEP_CELLS.md` item 1): classes 1-2 (water body, channel) are
  drawn as river / tank water "level above normal" in a muted teal with their own legend entry; class 3 (quarry) is
  hidden; class 4 (DEM artefact) only from 1 m, hatched ("DEM pit, uncertain"). The mask is read from
  `GET /v3/static/display-mask.bin?cell_m=30&grid_version=v1|v2` (B61, contract 3c57c2f); until that is mounted, the v1
  (A31) mask comes from `frontend/public/tiles/a31_display_mask.bin` (`tools/ui/export_display_mask.py`). A v2 run never
  borrows the v1 mask.
- **Grid version**: citywide 30 m runs show "30 m v1" or "30 m v2 (pit-filled)" from `SimulationRun.grid.grid_version`
  (stored 30 m runs without it are v1) in the run picker and Run Details, with the mask source (A31 / A32).
- **Overlays** (GeoJSON layers): 3-state roads (passable roads quiet, blocked bold), ward outlines and the searched ward,
  relief shelters (from zoom 12), generated incidents (the 60 most severe; `min_severity=warning` on 30 m runs), routes
  (selected green, alternatives violet dashed), the focus-run box. Click any of them for the inspector.
- Run picker, LIVE / REPLAY / WHAT-IF / CUSTOM badges, timeline, area search, home / zoom / tilt / north tools and the
  what-if baseline/scenario switch work as before; the map is one shared Mapbox map re-parented between tabs.
- Attribution: Mapbox logo and attribution, plus "Buildings: Google Open Buildings 2.5D (CC BY 4.0) · Flood: TwinGuard
  simulation (SIMULATED)".

## Data path changes

- `client.depth()` reads grids above 1 M cells (citywide 30 m: 1760 x 1370) from `depth.bin?stride=4` (53 KB gzipped)
  instead of the 11.4 MB JSON frame; the panels' depth statistics are then of that 120 m lattice (`display_stride: 4`).
- `client.incidents()` asks for `min_severity=warning` on those grids.

## Generated static data (git-ignored, regenerate)

| Path | Built by | Notes |
| --- | --- | --- |
| `frontend/public/tiles/buildings/{z}/{x}/{y}.pbf` | `python tools/ui/build_building_tiles.py --out frontend/public/tiles/buildings` (input from `tools/ui/export_open_buildings_heights.py`) | 1,237 tiles, 94 MB, uncompressed protobuf |
| `frontend/public/tiles/a31_display_mask.bin` | `python tools/ui/export_display_mask.py` | 2.4 MB TGV3 kind 3; only until B61 serves the mask |

Vite serves `public/tiles` with a 404 for missing tiles (`staticTiles` in `vite.config.ts`); the build copies it into
`dist`, and nginx serves `/tiles/` with `try_files $uri =404` so a missing tile is an empty area, never `index.html`.

## Verification

`tests/e2e/ui_7tabs_e2e.mjs` (see `docs/ui/screenshots/b60_mapbox_twin/`): map painted on every tab and mode, 3D City
pitch / 2D top-down / Satellite 3D = Cesium, buildings rendered with heights, the 30 m run's water drawn from depth tiles
(citywide and street level, level 0), water follows the timeline, 30 m playback FPS, plus all earlier B52-B58 checks.
Unit tests: `tests/ui/product/mapbox.test.mjs` (TGV3 decode, binary depth path, incident cap, grid version).

Results (2026-11-16, `docs/ui/screenshots/b60_mapbox_twin/`): **72/72 on the RTX 3050 and 72/72 on the Intel Iris Xe**;
30 m street-level playback 58.7 fps (RTX) / 137.5 fps (iGPU), tab switching 118 / 112.6 fps, idle 144 fps on both.

Default 30 m replay: `evt-20261116T122337Z-8844d4fa` (citywide_30m_v2, A32 mask). The v1 run `evt-20261115T062921Z-8b50c455`
stays selectable and uses the A31 mask.

Not done / left:
- optional in the brief: flow particles from flow tiles; colouring flooded buildings by depth at the building;
- the Digital Twin tab's "3D Rendering" panel still lists the Cesium settings (GPU tier, x3 water exaggeration, Google
  imagery), which describe Satellite 3D only;
- the I28 prototype files (`frontend/city-3d.html`, `src/proto/`) are left as they are (one TypeScript error from their CDN
  `three` import; they are not part of the app build).
