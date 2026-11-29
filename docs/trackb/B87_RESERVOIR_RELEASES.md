# B87 — CFM-DSS reservoir releases: publication check

*29 Nov 2026, Lane B. Result: **outflow is shown on the public dashboard, but not ingested.** The labelled A28 rule (`A28-RES-STORAGE-v1`, ASSUMPTION) stays as the live reservoir inflow. Ingesting needs an owner decision (below).*

## What was checked

- **Check performed:** one anonymous HTTPS GET of the public dashboard page `https://chennaifloodmonitor.tn.gov.in/HomePage/Dashboard`.
  - Returned HTTP 200; server `Date: Sun, 29 Nov 2026 09:40:29 GMT`; 2,169,569 bytes of HTML.
  - The HTML was read for endpoint names and table definitions only.
  - No data endpoint was called, and nothing was stored.
- **Endpoints the page references for reservoirs:**
  - `GetLast15daysWaterLevel`, `GetMonthlyWaterLevelOfReservoir`, `GetSeasonalWaterLevelOfReservoir` and `GetYearlyWaterLevelOfReservoir` (level and storage; the first two are the B41 connector's routes);
  - `GetStorageLevels`, `GetLatestStoragelevelDate` and `GetTankDataByDate`;
  - `GetHistoricalDataForReservoir` (parameters `reservoirid`, `startdate`, `enddate`).
- **What the page script does with `GetHistoricalDataForReservoir`:** it draws a table with the columns:
  - Date
  - Time
  - Water Level
  - **Total Inflow**
  - **Total Outflow**
  - Storage

  The script reads the row fields `date`, `time`, `waterlevel`, `inflow_total`, `outflow_total` and `storage`. The flows are converted for display as `cusec` = raw value and `m³/s` = raw × 0.02832, so the raw unit appears to be cusecs.
- **Searched for and not found:** "surplus" and "release" do not appear in the page. "spill" appears 4 times.

## What this does and does not establish

- **Established:** CFM-DSS publishes a per-reservoir "Total Outflow" (and "Total Inflow") figure with a date and a time-of-day column, through the dashboard's history table.
- **Not established:**
  - whether "Total Outflow" is a controlled release, spill or surplus, total discharge, or includes drinking-water draw-off;
  - whether it is an instantaneous rate or an interval mean;
  - the timezone and measurement time;
  - the publication cadence;
  - coverage (which reservoirs, which dates, including the canonical 2015/2021/2023 events);
  - the terms for automated reading.

  B39 (`TN_RESERVOIR_SOURCE_VERIFICATION.md`) already warned not to relabel a published "outflow" as a "release" without owner confirmation. That still applies.
- **Not done:** the history endpoint was not called. It is an undocumented dashboard route that takes a request token scraped from the page. Reading it from this project goes beyond the reviewed level and storage routes, so it needs an explicit owner decision. The automated request was refused in the Lane B session for that reason, and it was not attempted another way.

## Decision for now

- **Live mode:** unchanged. The live run keeps the A28 storage rule. Its inflow stays labelled **ASSUMPTION** and is never shown as an observed release.
- **Code:** no new code and no API change, so `reservoir_releases.py` and its tests were not written.
- **Owner decision (to record as an M item):**
  1. Is the project allowed to read `GetHistoricalDataForReservoir` occasionally? A proposal: at most once a day, within the existing CFM-DSS budget, with source and freshness labels.
  2. What does "Total Outflow" mean (release, spill, total discharge)? This would come from CFM-DSS or WRD, or the owner can accept it labelled "published outflow (meaning unconfirmed)".

  If both are answered, B87 continues contract-first:
  - a `ReservoirOutflow` draft to the Integrator (`PUBLISHED_SNAPSHOT`, cusecs and m³/s, date + time, `meaning_unconfirmed`);
  - the ingest;
  - its use as an A28 override in the live inflow, labelled as published.
