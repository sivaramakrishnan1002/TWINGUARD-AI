# A40: GPM IMERG V07 rainfall via Earth Engine (events and live window)

Source: `NASA/GPM_L3/IMERG_V07`, band `precipitation` (the half-hour mean rate, mm/h), through the Earth Engine project `twinguard-ee`. Every product here is labelled **OBSERVED_SATELLITE**: satellite precipitation estimates, not rain-gauge observations.

```
python -m pipelines.a40_imerg.extract events   # 3 canonical windows, 72 h from each event start
python -m pipelines.a40_imerg.extract live     # rolling last 72 h ending at the newest image
python -m pipelines.a40_imerg.compare          # comparison and latency -> A40_IMERG_EVIDENCE.json
```

## Stored format

Each window is one file, `data/features/v3/imerg/<name>.npz` (git-ignored):

| Array | Meaning |
|---|---|
| `time_start_utc` [T] | Half-hour start times (UTC) |
| `lon`, `lat` [P] | IMERG 0.1° lattice points covering the model domain (30 points for the CMA) |
| `rate_mm_h` [T, P] | Half-hour mean rate per lattice point; NaN = no data. A half-hour total is `rate × 0.5` mm. |
| `cma_mean_mm_h` [T] | Area-weighted mean over the CMA boundary (EE `reduceRegion` at native scale) |
| `status` [T] | `permanent` (Final run) or `provisional` (near-real-time) |
| `meta` | JSON: source_mode, collection, window, run, image count, newest image and its age |

To use it on model cells, give each cell the value of its nearest lattice point, as `forcing.map_to_grid` does for Open-Meteo.

## Which IMERG run Earth Engine provides (checked 2026-11-29)

- **Final run (`permanent`):** up to 2025-09-30 23:30 UTC. All three canonical events are Final run, with all 144 half-hours present.
- **Near-real-time (`provisional`):** from 2025-10-01. The newest image (2026-11-28 03:30 UTC) was ingested about 20 h after its start time, and was 34.3 h old at extraction.
- **Live window:** a "last 72 h" window holds about 1.5 days less than a true last 72 h. In the test window, 14 of 144 half-hours were missing.
- **Conclusion:** IMERG in EE suits event replays and verifying earlier cycles, not real-time forcing of a 3-hourly live cycle.

## Against the event inputs

The event inputs (`shared/events.json`) are IMERG daily CMA means given an ERA5 hourly shape (the A06 method).

| Event | 72 h total, IMERG V07 vs input | Hourly correlation | Peak hour, IMERG vs input |
|---|---|---:|---|
| Dec 2015 | 353.1 vs 351.5 mm (×1.004) | 0.48 | h37 vs h47 |
| Nov 2021 | 127.5 vs 125.9 mm (×1.013) | 0.93 | h19 vs h21 |
| Dec 2023 | 279.3 vs 279.1 mm (×1.001) | 0.69 | h45 vs h44 |

- **Daily totals** agree within 1–2 %, as expected from how the inputs were built.
- **Hourly timing** is where they differ. The ERA5 shape puts the Dec 2015 peak 10 hours after IMERG's.
- **The 2023 run window:** the canonical 2023 run (48 h, 2 Dec 00Z – 4 Dec 00Z) contains 129.4 mm of the 279.1 mm. The 149.7 mm that fell on 4 Dec (UTC) is outside the run.
