# A39: canonical flood runs against Sentinel-1 SAR flood extents (v1.2 baseline)

**Scope:** flood *extent* only. Nothing here validates depths. These scores are the **baseline** that A41 (drainage) and A42 (tide) must not worsen.

- Evidence: `A39_SAR_SCORES.json`
- Code: `run.py` (classification and scoring) and `acquisitions.py` (scene search)
- Tests: `tests/flood_engine/test_a39_scores.py`

## Which events can be scored

Sentinel-1 revisits Chennai every 12 days on the descending relative orbit 92, so the scenes available after each event are limited. Full list: `A39_ACQUISITIONS.json`.

| Event (canonical run) | Model window (UTC) | First SAR after the window | Gap to the model's last frame | Scored |
|---|---|---|---|---|
| Dec 2015 (`evt-20261116T122337Z-8844d4fa`) | 30 Nov 00:00 – 2 Dec 00:00 | 6 Dec 2015 00:31 (S1A) | 96.5 h | yes |
| Nov 2021 (`evt-20261124T040247Z-1cdb5d3e`) | 10 Nov 00:00 – 12 Nov 00:00 | 16 Nov 2021 00:26 (S1A) | 96.4 h | yes |
| Dec 2023, Michaung (`evt-20261124T125827Z-2ea578e2`) | 2 Dec 00:00 – 4 Dec 00:00 | **none** until 15 Jan 2024 | – | **no** |

There are no scenes in `COPERNICUS/S1_GRD` over the CMA between 1 Dec 2023 and 15 Jan 2024. The nearest is 30 Nov 2023, before the event.

## Method

**SAR flood map.** Built in Earth Engine (`twinguard-ee`) directly on the 30 m scoring grid (`citywide_30m_v2`, EPSG:32644) with `ee.data.computePixels`:

- **Post image:** the first IW VV (dB) acquisition after the model window, orbit 92 descending.
- **Reference:** the median of the same orbit, 1 Feb – 30 Apr of the event year (dry season). The pre-event November images are already wet: Nov 2015 had its own floods, and the monsoon set in late in Oct 2021.
- **Speckle:** a 50 m circular focal mean on both images.
- **Flood rule:** post ≤ −15 dB **and** post − reference ≤ −3 dB.
- **Not scored:** permanent water (JRC GSW 1.4 occurrence ≥ 50 %), slope > 5° (Copernicus GLO-30) and cells with no SAR data.
- **Built-up (ESA WorldCover class 50):** SAR misses water between buildings (double bounce and shadow). These cells are left out of the main score and reported per class as indicative only.

**Model side.**

- **Frame:** the canonical run's frame nearest the SAR time. That is the last frame (2 Dec 00:00 or 12 Nov 00:00), because the SAR comes about 4 days later. The run's peak frame is reported as a sensitivity.
- **Wet:** depth ≥ 0.10 m.
- **Not scored:** cells outside the active domain, and the A32 display-mask water bodies and channels.

**Scores:** POD = H/(H+M), FAR = F/(H+F), CSI = H/(H+M+F), bias = (H+F)/(H+M).

## Baseline (main score: outside built-up land)

| Event | Scored cells | SAR flooded | Model wet | POD | FAR | CSI | Bias |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Dec 2015** | 565,547 | 13.9 km² | 252.5 km² | 0.888 | 0.951 | **0.049** | 18.1 |
| **Nov 2021** | 565,547 | 3.8 km² | 123.3 km² | 0.522 | 0.984 | **0.016** | 32.6 |

**Including built-up cells (indicative only):** CSI 0.031 (2015) and 0.0095 (2021).

**Per land-cover class:** in `A39_SAR_SCORES.json`. The highest CSI is in herbaceous wetland (0.36 in 2015) and bare land; the lowest is in tree cover and built-up land.

### Maps

Model (nearest frame) against SAR: hits in blue, misses in red, false alarms in orange, built-up cells grey.

- [Dec 2015](../../docs/figures/a39_sar_validation/a39_2015-12-01_model_vs_sar.webp)
- [Nov 2021](../../docs/figures/a39_sar_validation/a39_2021-11-11_model_vs_sar.webp)

### Sensitivity (main score)

**SAR thresholds:** re-applied to the cached smoothed backscatter.

| Post / change (dB) | 2015 CSI | 2015 SAR km² | 2021 CSI | 2021 SAR km² |
|---|---:|---:|---:|---:|
| −15 / −3 (baseline) | 0.050 | 14.2 | 0.016 | 3.9 |
| −14 / −2 | 0.072 | 21.0 | 0.025 | 6.2 |
| −16 / −3 | 0.034 | 9.7 | 0.012 | 2.8 |
| −15 / −4 | 0.045 | 12.8 | 0.013 | 3.1 |
| −18 / −3 | 0.012 | 3.4 | 0.007 | 1.3 |

**Model wet threshold:**

| Wet threshold | 2015 CSI | 2015 model km² | 2021 CSI | 2021 model km² |
|---|---:|---:|---:|---:|
| 0.05 m | 0.045 | 280 | 0.014 | 151 |
| 0.10 m (baseline) | 0.049 | 252 | 0.016 | 123 |
| 0.30 m | 0.060 | 177 | 0.022 | 52 |
| 0.50 m | 0.074 | 113 | 0.021 | 25 |

**Peak frame instead of the nearest:**
- 2015: the same frame (96), because the run is still at its peak when it ends.
- 2021: frame 50, CSI 0.014.

## What the numbers say

- **Misses are few.** Most water SAR still sees four days later lies inside the model's wet area (POD 0.89 in 2015).
- **False alarms dominate in every variant** (FAR ≥ 0.92). The model's last frame shows about 250 km² of shallow water outside built-up land. By the time of the SAR pass, only 4–21 km² still showed as open water. Three things combine:
  1. a ~96 h gap: the model ends at 48 h, and the water receded before the satellite passed;
  2. the engine has no drainage or infiltration recession beyond its loss rates (no storm drains; A41 adds a drainage sink);
  3. SAR under-detects shallow water under trees and crops.
- **This is a timing-limited comparison**, not a measure of peak-extent skill. No SAR scene exists near the peak of any canonical event.

## Limits

- Extent only; there is no depth validation.
- One SAR scene per event, about four days after the model window; the 2023 event is not scored.
- Built-up land (45 % of active cells) is excluded from the main score.
- The change-detection thresholds are literature-typical, not calibrated; the sensitivity tables above show their effect.
- The reference is a dry-season median, so seasonal paddy flooding in November or December can count as flood.
