# B67 screenshots (2026-11-17, live run sim-20261117T102708Z-757954bb, manual cycle 10:27Z with B66 + B68)

| File | View |
| --- | --- |
| `01_overview_live_spread_banner.webp` | Overview: spread banner on the real live run. All three models forecast 0.0 mm for the 72 h window (dry spell), so it reads "Forecast models agree"; ECMWF drives the run; members: driest skipped (same model as headline), median ICON 60 m 0.02 km² flooded with "Open run" |
| `02_emergency_live_header_chip.webp` | Another tab: the "Models agree" chip in the live header |

The "disagree" state (amber `role="alert"` banner, e.g. "Forecast models disagree: ECMWF 148 mm, UK Met Office 38 mm, ICON 0.4 mm.
This run uses the wettest model (ECMWF).") has not occurred on a live cycle yet; it is covered by `tests/ui/product/spread.test.mjs`
using the C4 v3 contract example.
