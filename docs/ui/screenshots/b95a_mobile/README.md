# B95a: phone layout (375 × 812, checked at 390 × 844)

Screenshots: `NN_<tab>.webp`, the top of each of the 9 tabs at 375 × 812 (device pixel ratio 2, mobile and touch emulation, RTX 3050, live API, 29 Nov 2026). `mobile_results.json` holds every check from `tests/e2e/ui_mobile_e2e.mjs` for that run.

- **Code:** `frontend/src/ui/product/mobile.css` applies at ≤ 640 px only, after `product.css`, so the desktop layout is unchanged. The header becomes the brand plus one row of status chips that scrolls sideways (run badge first). The tab bar is one sticky row that scrolls sideways, and the active tab is kept in view. The tab's dominant view comes first, with its panels stacked below. On the 3D map the toolbar moves out of the map area. On Command Overview the forecast timeline sits right under the map.
- **Touch:** the 3D twin uses Mapbox's own gestures (pan, pinch, twist and pitch). The 2D maps (`flatmap.tsx`) gained two-finger pinch-zoom with pan, and use `touch-action: none` so a map gesture never scrolls the page.
- **Results, 29 Nov:** `ui_mobile_e2e.mjs` passed 117/117 on the RTX 3050 and on the Iris Xe. Heap was 103 MB and 82 MB, with 0 console errors. Touch pan ran at 120 FPS. Playback ran at the emulated display's 60 Hz cap (58.6 and 59.2 FPS, p95 about 17 ms, no frames over 50 ms).
- **Desktop check:** `ui_7tabs_e2e.mjs` gave 111/111 on the Iris Xe. The RTX gave 110/111; its one failure was a server HTTP 500 from `POST /v3/routes` during the Routing layout pass (B81 had just gone live). The laptop was on battery during these runs, with the display at 60 Hz.
