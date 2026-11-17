# B67: live forecast-model spread banner (and B68 members)

Lane B's B66 (C4 v3 `LiveForecastSpread`) records, for each live cycle, the Open-Meteo models fetched (ECMWF IFS HRES,
UK Met Office Global 10 km, DWD ICON Global) with their 72 h rainfall averaged over the city domain, which one drives the
run, and whether they agree (`disagree` when max / max(min, 1 mm) > 3 or the range > 50 mm). B68 (CR-023) adds 60 m
"members" driven by the driest and median models. The ECMWF-driven 30 m live run stays the headline.

UI (`frontend/src/ui/product/ForecastSpread.tsx`):
- **Overview banner** (top of the page, live runs only): when the models disagree, a prominent amber warning, e.g.
  "Forecast models disagree: ECMWF 148 mm, UK Met Office 38 mm, ICON 0.4 mm. This run uses the wettest model (ECMWF)."; when
  they agree, a quiet info line. Per-model chips show the 72 h total and max hourly rate, the driving model highlighted
  ("drives this run"); excluded models read "unavailable" with the reason. The forecast window and MODEL_FORECAST are stated.
- **Members row**: driest / median runs at 60 m with flooded area and max depth and an "Open run" link; skipped members show
  the reason; "Other-model runs (60 m): none for this cycle" when there are none.
- **Live header chip** on every tab: "Models agree" / "Models disagree" with the full sentence as tooltip.
- Data: the run's `live.forecast_spread` / `live.members`, else `/v3/live/status` `latest` when it is the run on screen.
  Null (runs before B66, the A06 pilot, replays): no banner, no chip.

Tests: `tests/ui/product/spread.test.mjs` (sentence for disagree / agree / excluded model, banner markup and roles, members,
no banner without a spread or on a replay). Screenshots: `docs/ui/screenshots/b67_forecast_spread/`.
