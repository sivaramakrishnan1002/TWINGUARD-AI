# A31 — Sanity check of the deepest 30 m cells

**Run:** `evt-20261114T163242Z-9ddd951d` (Dec 2015, 48 h, citywide 30 m, GPU; A30). Maximum depth is 12.41 m, against 7.84 m at 120 m. **Script:** `python -m pipelines.a25_hires.deep_cell_check` (read-only; no run output is changed). **Outputs:** `data/features/simulation/a31_deep_cells_v1/`:
- `summary.json`;
- `deep_cells.csv` (each cell with location, depth, bed, sink depth, pit depth, land cover, ward, class and reason);
- `display_mask_citywide_30m.npz` (a per-cell class for the whole grid);
- `osm_water_polygons.gpkg` (1,567 OSM lake/tank, reservoir/basin, wetland, river/canal and quarry polygons, extracted read-only from the raw PBF).

## Method

The deepest 0.1% of active cells (1,176 cells, every cell ≥ 4.68 m peak depth) were classified. The first matching rule wins:

1. **Water body:** WorldCover permanent water, or an OSM lake/tank/reservoir/basin/wetland polygon.
2. **Channel:** an A25 burned river channel (Adyar, Cooum, Kosasthalaiyar, Buckingham Canal), an OSM waterway within one cell, or an OSM river/canal polygon.
3. **Quarry:** an OSM `landuse=quarry` polygon.
4. **DEM artefact:**
   - a DEM sink at least 1 m deep (A06 depression-fill depth);
   - a local pit at least 2 m below the 7 × 7 median;
   - a bridge or structure road cell;
   - or a building-canyon pit (building cover ≥ 50% and pit ≥ 1 m).
5. **Plausible low-lying flood:** none of the above.

## Result

| Class | Deep cells | Share | Median depth | Max depth | Share of the top 100 |
|---|---:|---:|---:|---:|---:|
| River or canal channel | 590 | 50.2% | 5.52 m | 8.78 m | 64 |
| Permanent water body | 333 | 28.3% | 5.40 m | 12.11 m | 18 |
| Quarry | 18 | 1.5% | 8.20 m | **12.41 m** (the run maximum) | 10 |
| DEM artefact (114 pits, 5 sinks) | 119 | 10.1% | 5.27 m | 9.49 m | 6 |
| Plausible low-lying flood | 116 | 9.9% | 5.17 m | 7.50 m | 2 |

- **Named locations:**
  - the maximum, 12.41 m, is a quarry near Pallavaram (80.074 E, 12.947 N);
  - 12.11 m is the Adyar estuary backwater (ward 173), WorldCover water;
  - the deepest artefact, 9.49 m, is a Velachery pit (ward 179) whose bed is −4.7 m, 11 m below its neighbourhood.
- **The plausible cells** are mostly at the edges of mapped water: the median distance to an OSM water polygon is 53 m, with 27 clusters. The largest cluster (43 cells, up to 6.7 m, near 80.152 E, 12.933 N, outside GCC) is a tank margin or a partly mapped tank.
- **Real land cells over the whole grid** (class "plausible", 1,052,843 cells): median peak depth 0.02 m, p90 0.72 m, p99 2.11 m, p99.9 3.37 m, maximum 7.49 m.
- **The 7,010 cells deeper than 3 m:**
  - 52% mapped water (1,188 water body, 2,459 channel);
  - 1% quarry (61);
  - 13% DEM artefact (931);
  - 34% land (2,371).

**Interpretation.** The deep tail at 30 m is **not a solver failure** (mass balance 1.2e-4). About 80% of it is water standing in mapped rivers, canals, lakes, tanks and quarries. At 30 m these features are resolved as individual cells, whereas 120 m averages them away. In channels, the reported depth also includes the 2 m bed burn of the A25 conditioning. DEM artefacts drive about 10% of the tail and about 13% of the cells deeper than 3 m. They are a small share of the grid's flooded cells, but they are prominent because they are deep.

## Proposed handling (no existing output is changed)

1. **Display mask (available now).** `display_mask_citywide_30m.npz` gives `cell_class` per cell on the `citywide_30m` lattice: 0 plausible, 1 water body, 2 channel, 3 quarry, 4 DEM artefact, 255 outside. The UI and API should:
   - **water body and channel (1, 2):** draw as river/tank water ("water level above normal"), with a separate legend entry, not as flood depth;
   - **quarry (3):** hide;
   - **DEM artefact (4):** show only if depth is ≥ 1 m, hatched or labelled "DEM pit — uncertain" (8,902 such cells);
   - **colour scale:** cap at 3 m (≥ 3 m in one class), with the true value in the tooltip.
2. **Statistics (versioned, not silent).** Flooded area, buildings affected and ward risk currently exclude only WorldCover water. A versioned rule (`wards/summary v2`) should also exclude classes 1–3, and report class-4 cells separately as "uncertain". Apply it only to new runs under a bumped version label.
3. **Engine bundle (proposed `citywide_30m_v2`, not built).** Raise DEM cells that are ≥ 2 m below their 7 × 7 median and not mapped water to median − 0.5 m (or apply a depression fill capped at 1 m), and keep the channel burn. Rerun Dec 2015 and compare. This needs its own task and must not replace v1 outputs.

## Decision

**GO for the 30 m live default**, on condition that the UI applies the display mask and the 3 m colour cap above (item 1). The deep tail is explained by real water features (~80%) and a small share of DEM artefacts. It does not reflect an instability, and the 30 m extent agrees with the nested Velachery focus run (flooded IoU 0.89; A30). Items 2 and 3 are improvements, not blockers.
