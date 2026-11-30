# A47: 72 h Dec 2023 (Michaung) replay (OD-2026-11-29c)

The canonical 2023 run (`evt-20261124T125827Z-2ea578e2`, 48 h) held only 129.4 mm of the event's 279.1 mm (A40). The 149.7 mm on 4 Dec UTC fell outside it. A47 is a new 72 h replay through the service; the 48 h run is untouched. Lane B switches the canonical run (B99).

**Request:** `POST /v3/simulations {"mode":"event","event_key":"2023-12-03","duration_hours":72,"resolution":"citywide","frame_interval_minutes":30,"cell_m":30,"grid_version":"v2"}`, submitted 2026-11-30 06:43Z between live cycles.

| | 72 h replay (new) | 48 h canonical (old) |
|---|---|---|
| run_id | `evt-20261130T064333Z-bda747ad` | `evt-20261124T125827Z-2ea578e2` |
| Window (UTC) | 2 Dec 00:00 – 5 Dec 00:00 | 2 Dec 00:00 – 4 Dec 00:00 |
| Rain in window | **279.1 mm (100 %)** | 129.4 mm (46 %) |
| Max depth | 12.31 m | 7.07 m |
| Flooded area | **365.6 km²** | 252.4 km² |
| Buildings affected | 93,451 | 70,846 |
| Population exposed | 1,837,484 | 1,404,590 |
| Roads blocked | 3,498.6 km | 1,742.0 km |
| Peak time | 4 Dec 21:00 | 4 Dec 00:00 (the last frame) |
| Runtime (solve) | 1,107.8 s (1,044.3 s) | 457.4 s (437.6 s) |
| Steps; mass balance | 84,241; 1.8e-4 | 41,111; 1.5e-5 |
| Peak VRAM | 285.1 MB (CUDA) | 285.1 MB |
| Frames / frames_available | 145 / true | 97 / true |
| B78 frame stats: largest wet area | 317.3 km² at frame 132 (4 Dec 18:00), max depth 6.86 m | 234.7 km² at frame 96 |

- **Event rain by UTC day:** 23.7, 105.7 and 149.7 mm (`shared/events.json`, IMERG daily with an ERA5 hourly shape).
- **SAR:** not re-scored. There is no Sentinel-1 scene over the CMA between 2023-12-01 and 2024-01-15 (A39), so none falls in this window.

Evidence: `A47_EVIDENCE.json` (`python -m pipelines.a47_2023_72h.evidence <run_id>`).
