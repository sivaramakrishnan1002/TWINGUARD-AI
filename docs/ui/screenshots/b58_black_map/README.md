# Black centre map (owner report, 2026-11-12): fix evidence

**Symptom.** In the owner's Chrome and in the built-in browser pane, the centre map was black in all modes; only labels and
overlays drew and "Loading map tiles · N" stayed up. Imagery and terrain requests returned 200.

**What was found.**
- Reproduced reliably only in a page that is not being painted (the hidden built-in pane): Chrome gives it no animation
  frames, so Cesium neither renders nor requests globe tiles. In request-render mode nothing asked for a new frame once the
  page became visible again, so the map could stay black until the user interacted with it.
- In that state the globe could also sit with an empty load queue and `globe.tilesLoaded` false under the CMA clip;
  re-enabling the clip (which invalidates the globe surface) made the tiles load at once.
- Could not reproduce in a painting window: headless Chrome pinned to the Intel Iris Xe and to the RTX 3050, at DPR 1 / 1.25 /
  1.5, in all 3 modes, rendered the globe and imagery for both the B56 build and this fix.
- Tried and dropped: attaching the clip disabled until the first tiles load. Enabling it later invalidates every tile, so
  the city blanked out again on first load (seen on the RTX on 12 Nov).

**Fix (frontend/src/ui/twin/Twin3D.tsx).**
- Re-render (and resize) when the page becomes visible, gains focus or is shown again.
- A 45 s watchdog after a clip or terrain change, and on wake: if the globe's load queue is empty but it is still not loaded
  for ~2 s, re-enable the clip (at most 3 times; logs `[TwinGuard] globe tiles stalled ...`). Public Cesium API only;
  no effect when tiles load normally.

**Test.** `tests/e2e/ui_7tabs_e2e.mjs` now checks "map not black" on first load, after each 3D / 2D / Satellite switch and on
every tab: the frame is read back in Cesium's postRender and needs an imagery layer, >= 15 % lit pixels, and either loaded
globe tiles or a clearly painted frame (>= 30 %). `tools/ui/cdp.mjs` takes `TG_CHROME_ARGS` (e.g.
`--use-adapter-luid=0,61337` pins the Intel adapter; LUIDs are in HKLM\SOFTWARE\Microsoft\DirectX).

**Run (2026-11-14, Intel Iris Xe, laptop on battery):** 65 passed, 1 failed (`e2e_results_igpu.json`). All not-black checks
pass (first load 47 % lit; 2D 63-67 %, Satellite 70 %, 3D 24 %; tabs 23-91 %). The failure is the known tab-switch
smoothness on the iGPU (16.7-22 fps; 104 fps on the RTX 3050 in B56). The RTX 3050 could not be selected while on battery;
it rendered all 3 modes in the 12 Nov probes.

| File | View |
| --- | --- |
| `after_igpu_overview_live_first_load.webp` | First load, live run, 3D, Intel iGPU: imagery, roads, Google credit |
| `after_igpu_overview_replay_t25h.webp` | Overview, Dec 2015 replay at T+25 h |
| `after_igpu_emergency.webp` | Emergency tab close-up |
| `after_igpu_digital_twin.webp` | Digital Twin tab |
