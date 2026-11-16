# B60 Mapbox 3D city twin: screenshots and e2e (2026-11-16)

`node tests/e2e/ui_7tabs_e2e.mjs http://localhost:5173/ <outDir>` against the dev stack (API :8000, Vite :5173).

| GPU | Result | FPS (idle / pan / playback / 30 m street-level playback / tab switching) |
| --- | --- | --- |
| RTX 3050 Laptop (`e2e_results_rtx.json`) | **72 passed, 0 failed** | 143.8 / 285.6 / 134 / 58.7 / 118 |
| Intel Iris Xe (`--use-adapter-luid`, `e2e_results_igpu.json`) | **72 passed, 0 failed** | 143.7 / 288 / 136.3 / 137.5 / 112.6 |

Checks include: map painted on first load, in every mode (3D City, 2D Map, Satellite 3D = Cesium) and on all 7 tabs; buildings
rendered with heights; the 30 m run's 3D water drawn from B59 depth tiles at city and street level (level 0) and following the
timeline; /v3 value asserts; live / replay switch; search; what-if; route; reservoirs; layouts at 1366x768 and 1920x1080;
0 console errors; no key in /api/ai requests. In one earlier RTX run the 30 m playback dropped to ~18 fps while another
process was using the GPU (Lane B's CUDA engine cycles); the recorded runs above had the GPU to themselves.

| File | View |
| --- | --- |
| `00_overview_live_run.webp` | Overview on the latest live run (live-first default) |
| `01_overview.webp` ... `07_digital_twin.webp` | All 7 tabs on the Mapbox 3D city, Dec 2015 replay, frame 51 (T+25 h) |
| `08_30m_velachery_street_level.webp` | 30 m run at street level: buildings with heights, full-resolution water, 3-state roads |
| `09_overview_30m_v2_default.webp` | Default 30 m replay on the pit-filled v2 grid (evt-20261116T122337Z-8844d4fa), v2 (A32) mask |
| `10_digital_twin_30m_v2_adyar.webp` | Digital Twin tab, v2 run, Adyar river / Mylapore close-up; Run grid "30 m v2 (pit-filled)" |
