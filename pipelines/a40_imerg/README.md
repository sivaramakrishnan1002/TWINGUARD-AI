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

## A48: daily archive for live-cycle verification

```
python -m pipelines.a40_imerg.extract window --start 2026-11-17 [--end <UTC ISO>] [--refresh-provisional]
```

This fills `data/features/v3/imerg/archive/YYYY-MM-DD.npz`, one file per UTC day, in the format and lattice above, and updates `archive/index.json` with each day's half-hours, coverage, run, status counts and first/last time.

- **Idempotent:** a re-run fetches only half-hours a day file does not hold yet.
- **`--refresh-provisional`:** also re-fetches provisional half-hours, which NASA later replaces with the Final run.
- **Lattice guard:** a day file whose lattice would change is refused.
- **Default end:** just after the newest image.

**First fill (2026-11-29):** 17 Nov 00:00 – 28 Nov 04:00 UTC, 520 of 536 half-hours, all provisional (near-real-time).

| Days | Coverage |
|---|---|
| 17–23 Nov | complete (48/48) |
| 24 Nov | 46/48 |
| 25 Nov | 38/48 |
| 26 Nov | 45/48 |
| 27 Nov | 47/48 |
| 28 Nov | 8 half-hours, up to the newest image |

The newest image was about 35 h old. A second run fetched nothing. Evidence: `A48_ARCHIVE_EVIDENCE.json`.

## A49: keeping the archive current

```
python -m pipelines.a40_imerg.refresh [--append-days 4]
```

One pass does the following:

1. **Lock:** takes `archive/.refresh.lock`. A lock older than 2 h is treated as stale. A second concurrent run exits with "skipped" and code 0.
2. **Append:** fills the last `--append-days` days up to just after the newest image. Only missing half-hours are fetched, so images that arrive late fill earlier gaps.
3. **Upgrade:** finds every archived day that still holds provisional half-hours and checks Earth Engine for Final (`permanent`) images that day. If they exist, it re-fetches the day.
4. **Log:** appends one JSON line to `archive/refresh.log.jsonl` with the appended count, upgraded days, newest image and its age, seconds, and any error.

**First run (2026-11-30 06:33Z):** appended 47 half-hours, filling 27 and 28 Nov to 48/48 and adding 29 Nov to 02:30Z, in 102 s. Nothing could be upgraded yet. The newest image was 27.6 h old.

### Scheduling (documented only, not created)

Creating the task needs the coordinator's or owner's word. A daily run shortly after IMERG's usual ingest time is enough.

On Windows Task Scheduler, from the repository root, run once as the owner:

```
schtasks /Create /TN "TwinGuard IMERG refresh" /SC DAILY /ST 06:00 /F /TR "cmd /c cd /d D:\TIWNGUARD && .venv\Scripts\python.exe -m pipelines.a40_imerg.refresh >> data\features\v3\imerg\archive\refresh.stdout.log 2>&1"
```

- **Earth Engine credentials:** they come from the user's `~/.config/earthengine/credentials` (one-time `earthengine authenticate`), so the task must run as that user.
- **Re-runs:** the lock makes overlapping runs safe. Two runs a day (for example 06:00 and 18:00) shorten the gap after late ingests.
- **Linux or a container:** use the same command from cron, for example `0 6 * * * cd /repo && python -m pipelines.a40_imerg.refresh`.
