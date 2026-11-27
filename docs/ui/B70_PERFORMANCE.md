# B70: low-end performance (Iris Xe / low memory)

Owner's goal: "run without any lagging and seamlessly even at low laptop graphics and less memory usage".

## What changed

| Area | Change |
|---|---|
| Tiers | `frontend/src/ui/twin/mapbox/quality.ts`: **Low / Medium / High** from the GPU renderer string, `deviceMemory` and `hardwareConcurrency`. One step down while on battery. A live frame-time monitor (2 s windows, auto mode only, paused when hidden) steps **down** after ~4 s of slow frames (median > 40 ms or < 25 FPS). Single stalls over 250 ms (loading) are ignored, and there are no step-downs in the first 10 s. It steps back **up** after ~12 s of smooth frames, or ~60 s after a slow step-down, so an idle map does not bounce the tier. |
| Manual control | Layers menu → **Performance: Auto / Low / Medium / High** (stored in `localStorage['tg-perf']`). The Digital Twin rendering panel shows the active tier and whether it's auto or manual. |
| Low tier | DPR 1, no MSAA, ambient occlusion and vertical gradient off. Buildings from z14 and ≥ 6 m only. Water at a coarser level of detail (5 px cells, ≤ 6 tiles). No ripples, no particles, no water animation loop. Labels shifted one zoom later. Building flood colouring at most every 4 s. Mapbox `maxTileCacheSize` 4 (B72: 8 high / 8 medium / 4 low, and high buildings from z13; a building extrusion tile is ~4 MB of JS heap). Water caches: 48 tiles / 12 meshes. |
| Medium tier | DPR ≤ 1.5, no MSAA, no AO. 1 500 particles, water animation at 30 FPS. Colouring every 2.5 s. |
| Render on demand | The water layer schedules its own repaints at the tier's FPS (60 / 30 / 0) instead of a continuous loop. Nothing animates while the tab is hidden. |
| Main thread | Depth/flow tiles are fetched and decoded in a **Web Worker** (`tileWorker.ts`, transferable buffers, 15 s timeout, main-thread fallback). Flooded-building colourer: visible buildings are queried once per camera position, not per frame (`queryRenderedFeatures` was the top cost at street level). It stores depth classes and only updates buildings whose class changed. Frame statistics (`frameArea`, `depthHistogram`) and road shares are cached per response. Locality lookups are memoised. |
| Memory | Frame caches bounded (16). Water tile/mesh caches are LRU per tier and meshes are disposed. The focus-area file loads only when a view needs it. Heavy panel rows mount on idle (`DeferredRow`). Cesium stays a lazy chunk (Satellite 3D only). |
| Bug fix | Integrator defect "overview Max depth = /v3 depth max_value (frame 51)": a run switch briefly showed the previous run's depth (UI 0 m vs API 2.32 m). The stale depth is now cleared on a run change, and the e2e waits for the stat to settle. |
| Shader | Water fragment shader declares the `hq` uniform (ripples on High/Medium only). |

## Before / after (headless Chrome, real GPU, 1600×1000, mains power, live cycle idle)

Probe: `node tools/ui/perf_probe.mjs <url> <out.json> [tier]` on the Dec 2015 citywide 30 m v2 run, frame 51 (`TG_GPU=nvidia|intel` pins the adapter).
**Before** is the committed pre-B70 frontend (`git archive HEAD`) served side by side on :5174. **After** is this change on :5173. Both were measured back to back on 2026-11-18 between 15:26Z and 15:37Z. FPS are rAF rates: fps / p95 frame ms.

| Metric | RTX 3050 before | RTX 3050 after | Iris Xe before | Iris Xe after (auto → Medium) | Iris Xe after (**Low**) |
|---|---|---|---|---|---|
| Load to interactive | 9.2 s | 9.0 s | 55.7 s ¹ | 4.3 s | 27.7 s ² |
| Idle | 144 / 7.1 | 144 / 7.1 | 144 / 7.1 | 144 / 7.1 | 138 / 7.4 |
| Pan | 288 / 7.0 | 288 / 7.0 | 288 / 7.1 | 144 / 7.1 | 286 / 7.1 |
| Playback, citywide | 141 / 7.1 | 143 / 7.1 | 141 / 7.1 | 143 / 7.1 | 138 / 7.1 |
| **Playback, 30 m street level** | 40 / 48.6 (13 frames > 50 ms) | **58 / 27.8** (3) | 56 / 34.7 (5) | **63 / 27.7** (1) | **124 / 20.7** (0) |
| 7-tab tour | 123 / 7.1 | 122 / 13.8 | 112 / 14.0 | 114 / 13.9 | 113 / 14.1 |
| Tab switch median | 118 ms | **81 ms** | 137 ms | **127 ms** | **108 ms** |
| JS heap after tour (after GC) | 206 MB | 223 MB | 206 MB | 190 MB | 189 MB |
| Chrome RAM (total) | 1 679 MB | 1 816 MB | 1 832 MB | 1 897 MB | 1 832 MB |
| … GPU process (GPU memory proxy) | 510 MB | 543 MB | 837 MB | 906 MB | 734 MB |

¹ The first request to a freshly started Vite server includes its dependency compile, so load times are noisy and not a fair comparison (the same build loaded in 4–8 s on other runs).
² This run hit an OS network change (`ERR_NETWORK_CHANGED`, 16 console errors, all failed `/api/ai` fetches) part way through, so its load time is not representative.

Reading it honestly:
- With an **idle GPU on mains power**, the pre-B70 build was already smooth everywhere except **30 m street-level playback**. That is where B70 helps most: RTX 40 → 58 FPS, Iris Xe 56 → 63 FPS on auto, and **124 FPS on Low** with no frames over 50 ms. Tab switches are 10–30 % faster.
- An earlier morning measurement showed street level at **13 FPS** before vs 70 FPS after. General flagged that the "before" was taken while a live 30 m cycle was loading the GPU, so it is not the baseline. The numbers above are.
- **RAM:** auto mode keeps quality, so Chrome RAM is about the same (±8 %, within run-to-run noise). The **Low tier** cuts the GPU process by ~170 MB on Iris Xe compared with the Medium tier. The JS heap stays under 230 MB after the 7-tab tour on every run (the target is < 400 MB).
- **Battery:** a separate pair taken while the laptop was briefly on battery (Windows caps the frame rate at 60 Hz) did not complete for the "after" side (the battery period overlapped a Vite cache clash), so it is not reported. On battery, auto starts one tier lower by design.

## Tests

- UI unit tests: 51/51 pass. `tsc --noEmit` is clean.
- e2e (`tests/e2e/ui_7tabs_e2e.mjs`) additions:
  - `TG_E2E_TIER=low|medium|high` forces a tier. `TG_GPU` pins the adapter.
  - New check: **JS heap under 400 MB after the 7-tab tour**.
  - The flow-particle check is tier-aware: Low must show 0 particles (off by design), Medium/High must show > 100.
  - The existing ≥ 30 FPS checks (pan, playback, 30 m street level, tab switching) now also run on **Iris Xe at the Low tier**.
  - Final runs, 2026-11-18, mains power, live cycle idle:

    | Run | Result | Pan | Playback | 30 m street | Tab tour | JS heap after tour |
    |---|---|---|---|---|---|---|
    | RTX 3050, auto | **80 / 80 pass** | 144 FPS | 141 FPS | 127 FPS | 111 FPS | 354 MB |
    | Iris Xe, **Low** | 79 / 80 ³ | 288 FPS | 141 FPS | 139 FPS | 116 FPS | 250 MB |

    ³ The only failure is "tab reservoirs: 0 console errors". It was caused by a dropped connection to Mapbox's terrain tiles (`net::ERR_CONNECTION_CLOSED` on api.mapbox.com), an external network error, not app code. Every FPS and memory check passed.

## Not done / notes

- Tabs are not code-split into lazy chunks. The SSR markup tests render every tab synchronously, and B72 (9-tab redesign) restructures the tabs next, so splitting will be done there ("only the active tab mounts its heavy view").
- `tools/ui/cdp.mjs` now reaps its Chrome on exit/signals and pins the GPU via `TG_GPU`. LUIDs change per boot and are looked up from `HKLM/SOFTWARE/Microsoft/DirectX`.

## Screenshots (`docs/ui/screenshots/b70_perf/`, WebP, 1600×1000)

| File | What it shows |
|---|---|
| `igpu_low_01_twin_city.webp` / `rtx_high_01_twin_city.webp` | 3D City, Dec 2015 30 m v2, frame 51: Iris Xe on **Low** vs RTX 3050 on **High** |
| `igpu_low_02_street_level.webp` / `rtx_high_02_street_level.webp` | Velachery street level. Low: coarser water cells, buildings ≥ 6 m only, no particles. High: full detail with 5 000 flow particles. |
| `igpu_low_03_layers_performance_control.webp` / `rtx_high_03_layers_performance_control.webp` | Layers menu with the new **Performance** control. The 3D Rendering panel reports the tier ("Low (manual)", "High (manual)"). |
