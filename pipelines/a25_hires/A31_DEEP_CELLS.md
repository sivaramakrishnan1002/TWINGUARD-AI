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
  - the maximum, 12.41 m, is in an unnamed OSM quarry polygon at 80.074 E, 12.947 N;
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

## Addendum (2026-11-16): named top-20 locations and the applied pit-fill fix (v2)

### Top 20 deepest distinct locations (v1 run)

The deepest 0.1% falls into 181 connected clusters. Below is the deepest cell of each of the 20 deepest clusters, named from the containing or nearest OSM feature (`data/features/simulation/a31_deep_cells_v1/top20_locations.csv`).

| # | Depth m | Lon | Lat | Class | Likely feature | Ward |
|---:|---:|---:|---:|---|---|---|
| 1 | 12.41 | 80.07370 | 12.94653 | quarry | unnamed OSM quarry polygon (named Tiruneermalai Quarry is 3.5 km away) | outside GCC |
| 2 | 12.11 | 80.27512 | 13.01309 | water body | on Adyar River / Whale Island | 173 XIII Adyar |
| 3 | 10.62 | 80.12505 | 12.97112 | quarry | unnamed OSM quarry polygon | outside GCC |
| 4 | 10.43 | 80.07507 | 12.94735 | quarry | unnamed OSM quarry polygon (same pit as #1) | outside GCC |
| 5 | 9.49 | 80.22185 | 12.97306 | dem artefact | near Pallikaranai Marsh | 179 XIII Adyar |
| 6 | 9.15 | 80.23603 | 12.85727 | water body | on Buckingham Kaalvaai / Thaali Kulam | outside GCC |
| 7 | 8.98 | 80.19181 | 13.02613 | water body | on Adyar River / Ramapuram Eri | 158 XII Alandur |
| 8 | 8.39 | 80.13769 | 12.99531 | channel | on Adyar River | outside GCC |
| 9 | 8.37 | 80.13264 | 13.25379 | channel | on Kosasthalaiyar River | outside GCC |
| 10 | 8.36 | 80.11157 | 12.95101 | quarry | Tiruneermalai Quarry (quarry) | outside GCC |
| 11 | 8.24 | 80.12444 | 12.98767 | channel | on Adyar River | outside GCC |
| 12 | 8.13 | 80.17605 | 13.02337 | channel | on Adyar River | 156 XII Alandur |
| 13 | 7.74 | 80.26325 | 13.19019 | dem artefact | near Kamarajapuram Pond | 18 II Manali |
| 14 | 7.50 | 80.23189 | 12.94732 | dem artefact | near Pallikaranai Marsh | 189 XIV Perungudi |
| 15 | 7.50 | 80.12891 | 13.21201 | plausible flood | near Sholavaram Lake | outside GCC |
| 16 | 7.22 | 80.24802 | 13.00813 | water body | on Buckingham Kaalvaai / IIT Lake | 175 XIII Adyar |
| 17 | 6.88 | 80.11322 | 12.95237 | quarry | Tiruneermalai Quarry (quarry) | outside GCC |
| 18 | 6.83 | 80.30570 | 13.15558 | dem artefact | near Thyagarajaswami Koil Tank | 11 I Thiruvottiyur |
| 19 | 6.79 | 80.20437 | 13.07771 | water body | on கூவம் ஆறு / Tower park pond | 100 VIII Annanagar |
| 20 | 6.70 | 80.30243 | 13.23641 | dem artefact | near Ennore Creek | outside GCC |

### Fix applied as a new versioned grid: `citywide_30m_v2` (rule `A31-PITFILL-v1`)

- **Build:** `python -m pipelines.a25_hires.build_static --pitfill-v2`, with `citywide_30m` as the source.
- **Rule:** raise a DEM cell to the 7 × 7 median − 0.5 m when it is ≥ 2 m below that median and **not** a mapped water body, channel or quarry (A31 mask classes 1–3).
- **Effect:** 15,088 cells raised (1.3% of active cells), median +2.17 m, max +16.5 m. All other arrays are identical to v1. The bundle SHA-256 starts `434cedb7`, and `meta.json` records the rule, its parameters and the parent bundle hash.
- **Untouched:** `citywide_30m` (v1), its runs, `shared/` and `manifest.json`.
- **Selection:** `run_scenario(..., citywide_cell_m=30, citywide_grid="citywide_30m_v2")` (CLI `--grid citywide_30m_v2`). The grid is part of the request key; the default stays v1.

**Re-run on GPU:** Dec 2015, 48 h, 30-minute frames, run `evt-20261115T110348Z-6e1c8924`. Live mode was idle and the GPU free.

| | v1 `9ddd951d` | v2 `6e1c8924` |
|---|---:|---:|
| Steps (mean dt) | 57,893 (2.99 s) | 57,628 (3.00 s) |
| GPU solve / end to end | 568.6 / 599.5 s | 562.1 / 593.1 s |
| Peak VRAM | 285 MB | 285 MB |
| Mass balance | 1.2e-4 | 1.3e-4 |
| Flooded ≥ 0.10 m | 447.8 km² | 449.5 km² |
| Max depth | 12.41 m (quarry) | 12.41 m (same quarry, protected) |
| DEM-artefact cells in the deepest 0.1% | 119 (max 9.49 m) | **11 (max 5.39 m)** |
| v1-artefact cells ≥ 3 m | 931 | **132** (max 4.96 m) |
| All cells > 3 m | 7,010 | 6,463 |
| Real-land p99 / p99.9 | 2.11 / 3.37 m | 2.14 / 3.40 m |

Deep-cell classification of the v2 run: `data/features/simulation/a31_deep_cells_v2/`. Its top 100 cells are now 69 channel, 19 water body, 10 quarry and 2 land; no DEM artefact remains.

### Updated decision

**GO for the 30 m live default, preferably on `citywide_30m_v2`.**
- **Why v2:** v2 removes about 90% of the deep DEM-artefact tail at no cost in mass balance or runtime.
- **What still applies:** the UI display mask (water bodies and channels drawn as water, quarries hidden) and the 3 m colour cap remain recommended for v2. The deep tail is now real water features.
- **If the UI keeps v1:** the original condition (display mask, plus the hatched artefact class) still applies.
- **Choosing v2** as the live grid is the Integrator's and Lane B's call: set `citywide_grid="citywide_30m_v2"` on live runs.

## A32 addendum (2026-11-16): display mask for `citywide_30m_v2`

**File:** `data/features/simulation/a31_deep_cells_v1/display_mask_citywide_30m_v2.npz`. It holds `cell_class` (uint8) on the `citywide_30m_v2` lattice: 1,760 × 1,370, with the same origin and row-major order as that bundle's `static.npz`.
- **SHA-256:** `145ad2ee6a68d88b7a63995a9999666a486ac3824eb75274b35128054e8dc1be`.
- **Metadata:** recorded in the matching `.json`.
- **Build:** `python -m pipelines.a25_hires.deep_cell_check --v2-mask` (`build_v2_mask`).
- **v1 mask:** `display_mask_citywide_30m.npz` is unchanged, SHA-256 `907ecb012006d245…`.

**Rule:**
- **Copied unchanged:** classes 1–3 (water body, channel, quarry) and 255 (outside) are copied from the v1 mask. Identity is asserted in code.
- **Class 4, recomputed on the v2 DEM:**
  - the local-pit rule (≥ 2 m below the 7 × 7 median) and the building-canyon rule (≥ 50% cover and pit ≥ 1 m), on v2 z;
  - the sink rule, using the original sink depth reduced by the A31 raise (`max(0, fill − (z_v2 − z_v1))`);
  - bridges, unchanged.

| Class | v1 cells | v2 cells |
|---|---:|---:|
| 0 plausible flood | 1,052,843 | 1,063,296 |
| 1 water body | 27,955 | 27,955 |
| 2 channel | 29,379 | 29,379 |
| 3 quarry | 1,948 | 1,948 |
| 4 DEM artefact | 63,535 | **53,082** |
| 255 outside | 1,235,540 | 1,235,540 |

**Differences:** 17,763 cells changed, all between classes 0 and 4.
- **Artefact → plausible:** 14,108 cells (pits removed by the fill).
- **Plausible → artefact:** 3,655 cells. Of these, 3,498 are secondary pits next to raised cells: raising a deep pit lifts the neighbourhood median, which exposes adjacent low cells. Another 167 are building canyons.

**Why the class-4 count falls only 16%.** 41,341 of the v2 class-4 cells qualify only through the sink rule. They are raw-DEM sinks that the A06 terrain conditioning had already filled flat, and they are mostly dry. What matters for display falls much further:

| Display impact | v1 mask, v1 run | v2 mask, v2 run |
|---|---:|---:|
| Class-4 cells ≥ 1 m deep | 8,902 | 6,352 |
| Class-4 cells ≥ 3 m deep | 931 | **215** (−77%) |
| Class-4 maximum depth | 9.49 m | 5.39 m |

**UI rule (unchanged):** draw classes 1 and 2 as water, hide class 3, show class 4 only where depth is ≥ 1 m, labelled "DEM pit — uncertain", and cap the colour scale at 3 m.

**Note:** the intermediate file `a31_deep_cells_v2/display_mask_citywide_30m_v2.npz`, from the A31 re-classification run with the unadjusted v1 sink depth, was removed to avoid confusion. Use only the A32 file above.
