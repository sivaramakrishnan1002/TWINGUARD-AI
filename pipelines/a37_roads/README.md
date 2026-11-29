# A37 (R1, v1.2): citywide drivable road network `cma_drive_v1`

**Owner defect (OD-2026-11-29, R1):** road states were coloured only around Velachery–Guindy. The citywide graph already existed (566,307 segments). The gap was delivery: the UI asks `/roads` for a focus bbox, and `/roads` builds GeoJSON capped at 20,000 features.

A37 supplies the static network, the per-grid cells and the vector tiles. B81 (Lane B) serves them through the C4 v3 draft: `RoadNetworkInfo`, `roads.bin` (TGR1) and `road-tiles`.

## Build

```
python -m pipelines.a37_roads.build            # all outputs, tiles z10-16
python -m pipelines.a37_roads.build --no-tiles # network + edge cells only
```

Output (git-ignored): `data/features/v3/roads_citywide_v1/`.

| File | Content |
|---|---|
| `network.npz` | One row per edge; `edge_index` = row position. Columns: `source_index` (row in `shared/roads.npz`), `road_class_index`, `length_m`, `structure`, `ward_id`, `osmid`, `mid_lon/lat`, `mid_x/y` (EPSG:32644), `line_offsets` + `line_lonlat` (WGS84 geometry), `classes`, `network_version`. |
| `edge_cells/<grid>.npz` | `edge_cell` int32 [edge_count]: the flat cell index of the edge midpoint on that grid, -1 outside the active domain. Grids: citywide_30m_v2, citywide_30m, citywide_60m, citywide_90m, citywide_120m and the four focus_30m grids. |
| `tiles/{z}/{x}/{y}.pbf` | MVT. Layer `roads`; feature `id` = `edge_index`; properties `edge_index` (for the Mapbox `promoteId`) and `road_class_index`. Extent 4096; z10–16. |
| `tiles/index.json` | Every tile with bytes and feature count, plus per-zoom totals. |
| `manifest.json` | RoadNetworkInfo fields, choices, counts, coverage, the Velachery check, and sha256 of every file (tiles as one tree hash). |

Small evidence (committed): `A37_ROADS_EVIDENCE.json`.

## Choices

- **Drivable classes:**
  - Included: motorway, trunk, primary, secondary and tertiary (each with its `_link`), residential, living_street, unclassified, service and road (untyped).
  - Excluded: track, path, footway, pedestrian, steps and cycleway.
  - Service roads are kept: they are the access lanes to many shelters and hospitals.
- **CMA clip:** an edge is kept when its midpoint is inside `data/raw/boundary/chennai_cma_boundary.geojson`. Segments are not split.
- **Fixed edge order:** ascending `shared/roads.npz` index. `product_static_v1/roads.npz` has the same segment order (lengths, offsets, coordinates and classes are identical), so `source_index` also indexes Lane B's segments, and the old `/roads` `e:<i>` ids.
- **Depth sampling:** each edge reads the depth of its midpoint cell. That cell is the engine's own `road_cell` (`build_static.cell_index` on `mid_x/mid_y`), so states computed from a frame with `edge_cell` equal the engine's A21 `road_states` for the same edges. The test checks this on 30 m v2, 60 m and 120 m.
  - **Unknown:** structures (bridges and flyovers) are UNKNOWN, as in A21.
  - **Served states:** the service's segment rule is authoritative (`analysis.segment_states`, as used by `/roads`, `/routes` and B81's roads.bin), not `network.structure` with the engine rule. They differ in two ways: the service blocks the 241 tunnels at half the depth threshold, where `network.structure` marks them UNKNOWN; and the service treats the product's 19 extra bridges (`seg_structure` 2) as structures, which `network.structure` misses. `edge_cell` (the depth cell) is the same in both.
  - **Outside the domain:** `edge_cell = -1` maps to NOT_IN_RUN_DOMAIN in TGR1.
- **Tile zooms by class:** a class first appears at:
  - z10: motorway, trunk, primary (and links);
  - z12: secondary, tertiary (and links);
  - z13: residential, living_street, unclassified, road;
  - z14: service.

  Every class is present from z14 to z16, and Mapbox over-zooms beyond z16. Lines are clipped to each tile plus a 16-unit buffer, so they join without seams.

  At low zooms the MVT encoder drops segments shorter than one tile unit (about 10 m at z10). The index counts the features actually encoded and reports the dropped ones per zoom (`features_dropped_subunit`). At z16 every edge is drawn except 47 zero-length OSM segments (each ≤ 0.78 m long, below one z16 tile unit). They are listed in `tiles_maxzoom_undrawable_edges` and keep their edge cells and roads.bin states.

## Checks

Recorded in `A37_ROADS_EVIDENCE.json`:

- Edge counts and length per class.
- Domain share per grid.
- CMA coverage: the share of 1 km cells inside the CMA that contain an edge.
- Tile sizes per zoom.
- **Velachery:** every drivable segment in 80.196–80.245 E, 12.958–13.005 N is in the network.
  - The owner's 14,665-edge count could not be reproduced from the source tables with a simple bbox rule. The bbox holds 16,634 segments by first vertex, and `/roads` on 30 m v2 selects 16,040.
  - So the check covers the whole bbox, which contains any such subset.

Tests: `tests/flood_engine/test_a37_roads.py`.
