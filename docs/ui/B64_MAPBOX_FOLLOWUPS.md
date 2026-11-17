# B64: Mapbox twin follow-ups and the study-boundary view

Follows B60 (`docs/ui/B60_MAPBOX_TWIN.md`). Scope: the Integrator's B60 leftovers plus the owner's request "our map is
showing more than our boundary, only show map of our decided boundary".

## Only the decided boundary (owner request)

- **Outside mask**: an inverted polygon (the world with the CMA study boundary as holes, the same boundary the Cesium clip
  uses) painted opaque in the app background (`#040d16`) in Mapbox Standard's `top` slot, emissive 1 so the light preset
  does not change it. It covers the basemap's land, roads, the sea and POIs outside the CMA.
- **Labels**: the Standard basemap draws its place and road labels above every custom slot, so outside names (Tiruvallur,
  Pulicat, Thiruporur...) could not be masked. Basemap place and road labels are turned off and the map draws its own
  labels from the project gazetteer (CMA only): curated localities always, ranks 1-4 appearing with zoom.
- **Outline**: a glowing cyan line on the CMA edge (blurred glow plus a crisp line), as in the Cesium view.
- **Camera**: `maxBounds` = the study bbox (79.984, 12.832 -> 80.366, 13.311) plus 0.06 deg; `minZoom` = the top-down fit of
  that bbox (recomputed on resize), so the user cannot zoom out past the boundary filling the view. Home and the default
  view fit the boundary (45 deg tilt in 3D City, top-down in 2D Map).
- Our own layers (buildings, water, wards, routes, shelters, incidents) are already inside the CMA. Satellite 3D (Cesium)
  keeps its own clip.

## B60 leftovers

- **Attribution** visible by default (not only behind the (i) toggle): "Buildings (c) Google Open Buildings 2.5D
  (CC BY 4.0) . Flood: TwinGuard simulation (SIMULATED) | (c) Mapbox (c) OpenStreetMap".
- **Flooded buildings coloured by depth**: building tiles are rebuilt with a stable feature id and the centroid (cx, cy)
  per building (`tools/ui/build_building_tiles.py`; regenerate with `--out frontend/public/tiles/buildings`). At street zoom
  (>= 14), after each drawn frame or camera move, the drawn water depth at each rendered building's centroid sets
  `feature-state d`; the extrusion colour follows the twin's depth classes (blue 0.15-0.5 m, orange 0.5-1 m, red > 1 m)
  with a glow. Work runs in batches of 3,000 so playback does not stall.
- **Flow particles**: short streaks advected through the modelled velocity of the B59 flow tiles (u, v; x40 speed so slow
  sheet flow reads), respawned in wet moving cells, from zoom 12.5; 5,000 on discrete GPUs, 1,800 on integrated, none on
  software rendering. They follow the "High-quality animated water" layer toggle.
- **Brighter default look**: buildings lighter with emissive 0.42 (flooded 0.8) and stronger ambient occlusion, so the city
  reads as 3D at dusk; water brighter cyan to blue and more opaque. Dusk stays the default (it suits the dark UI; day washes
  the water out against white buildings).
- **Digital Twin "3D Rendering" panel** shows the Mapbox settings (renderer, GPU tier, level of detail, water, buildings,
  basemap); the Cesium settings only when there is no Mapbox token.
- **Prototype**: `frontend/src/proto/city3d.ts` imports `three` from npm (the CDN import was the one TypeScript error).
- **Display mask**: the interim static A31 export and `tools/ui/export_display_mask.py` are retired; both masks come from
  `GET /v3/static/display-mask.bin?cell_m=30&grid_version=v1|v2` (B61).
- **Quality tiers** are shared (`frontend/src/ui/twin/mapbox/quality.ts`): buildings from zoom 12 / 13 / 14, water tiles in
  view 12 / 8 / 6, particles 5,000 / 1,800 / 0 for high / standard / low.

## Tests

`tests/e2e/ui_7tabs_e2e.mjs` adds:
- outside the CMA boundary renders the mask colour (Tiruvallur, 79.91 E 13.14 N, when on screen, else the canvas corner);
- no labels outside the study area (own labels inside, basemap labels off);
- the v2 run requests its own display mask (`grid_version=v2`);
- depth colours capped at 3 m (shader uniform and legend);
- display mask applied at the Adyar river mouth: water-body / channel cells drawn as river water and never as flood, no
  quarry drawn, no DEM pit shallower than 1 m drawn;
- flow particles on the water at street level; flooded buildings coloured by depth.

Results and screenshots: `docs/ui/screenshots/b64_mapbox_followups/`.
