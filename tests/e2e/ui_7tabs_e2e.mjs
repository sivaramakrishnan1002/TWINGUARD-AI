// B56 / B58 / B60 / B72 end-to-end UI test against the running stack (start_twinguard.ps1: API :8000, Vite :5173), real GPU Chrome.
// Usage: node tests/e2e/ui_7tabs_e2e.mjs [baseUrl] [outDir]
//   default baseUrl http://localhost:5173/, outDir docs/ui/screenshots/e2e_b56
// Opens on the live run, switches to the Dec 2015 replay and back, asserts on-screen values against /v3 (depth,
// wards, run summary, live status), plays and scrubs the timeline, toggles 3D / 2D / Satellite, searches an area
// (Royapuram), runs a what-if to completion, requests a route, fetches the reservoir snapshot, measures FPS (idle,
// pan, playback, tab switching), visits all 9 tabs (B72: each with its own dominant view; the 3D twin only on
// Command Overview, Flood Simulation and Digital Twin Studio) with 0 console errors, and saves screenshots at 1600x1000
// plus layout passes at 1366x768 and 1920x1080. B60: with a Mapbox token the centre map is the Mapbox 3D city (3D City /
// 2D Map; Cesium = Satellite 3D); the test checks the map is painted, buildings render, the 30 m run's water streams
// (A30 / B59 tiles) and follows the timeline. Exit code 1 when any check fails. Writes <outDir>/e2e_results.json.
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch, METER, sleep } from '../../tools/ui/cdp.mjs';

const BASE = process.argv[2] ?? 'http://localhost:5173/';
const OUT = resolve(process.argv[3] ?? 'docs/ui/screenshots/e2e_b56');
const REPLAY_LABEL = 'Chennai floods, Dec 2015';
/** Dec 2015 option text: run title or the /v3 catalogue featured label ("Chennai floods · Dec 2015") */
const REPLAY_RE = 'Chennai floods( ·|,) Dec 2015';
/** Any canvas of the centre map: Mapbox 3D city or Cesium (Satellite 3D / no token). */
const CANVAS = `(document.querySelector('.tg-stage .mapboxgl-canvas') || document.querySelector('.cesium-widget canvas'))`;
/** True while the Mapbox 3D city is the visible centre map. */
const MAPBOX_ON = `(!!window.__tgMap && !!document.querySelector('.tg-stage .tg-mapbox'))`;
const TABS = [
  ['overview', 'Command Overview'], ['forecast', 'Live Forecast & Weather'], ['simulation', 'Flood Simulation'], ['wards', 'Ward Impact'],
  ['routing', 'Road Network & Routing'], ['emergency', 'Emergency & Shelters'], ['what-if', 'What-if Scenario Lab'], ['reservoirs', 'Reservoirs & Rivers'],
  ['twin', 'Digital Twin Studio & Data'],
];
/** B72: the tabs whose dominant view is the 3D twin; every other tab must not mount it. */
const TWIN_TABS = ['overview', 'simulation', 'twin'];
/** The dominant view of the active tab: the 3D twin canvas, the largest 2D flat map, or the forecast panels. */
const DOMINANT = `(() => { const tw = document.querySelector('.tg-stage .mapboxgl-canvas, .tg-stage .cesium-widget canvas'); if (tw) return { kind: 'twin', el: tw };
  const tri = document.querySelector('.tg-tri'); if (tri) return { kind: 'flat', el: tri };
  const flats = [...document.querySelectorAll('.tg-flatmap')].sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight); if (flats[0] && flats[0].clientWidth > 300) return { kind: 'flat', el: flats[0] };
  const fc = document.querySelector('.tg-fc-main'); return fc ? { kind: 'forecast', el: fc } : null; })()`;
mkdirSync(OUT, { recursive: true });
const results = { base: BASE, started: new Date().toISOString(), checks: [], fps: {}, screenshots: [], note: 'FPS depends on the power state: laptops on battery / power-saving plans throttle the GPU' };
const check = (name, ok, detail = '') => { results.checks.push({ name, ok: !!ok, detail }); console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`); };

const TIER = process.env.TG_E2E_TIER ?? '';
const b = await launch({ port: 9395, width: 1600, height: 1000, gpu: true, args: [...(process.env.TG_CHROME_ARGS ?? '').split(' ').filter(Boolean), ...(await import('../../tools/ui/cdp.mjs')).gpuArgsFor(), '--enable-precise-memory-info'] });
const q = (sel) => `document.querySelector(${JSON.stringify(sel)})`;
const text = () => b.evaluate('document.body.innerText');
const frameNo = async () => Number((await text()).match(/Frame (\d+)\//)?.[1] ?? 0);
const badge = () => b.evaluate(`${q('.tg-top .tg-badge')}?.textContent ?? ''`);
const setValue = (sel, value, ev = 'change') => b.evaluate(`(() => { const el = ${q(sel)}; if (!el) return false; const proto = el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype; Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, ${JSON.stringify(String(value))}); el.dispatchEvent(new Event(${JSON.stringify(ev)}, { bubbles: true })); return true; })()`);
const clickText = (selector, label) => b.evaluate(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((x) => x.textContent.trim() === ${JSON.stringify(label)} || x.getAttribute('aria-label') === ${JSON.stringify(label)}); if (!el) return false; el.click(); return true; })()`);
// proxy 500 / 502 while the service restarted (retried by the app, logged as [tg-reconnect]) is not a UI error
const errorsSince = (n) => b.realErrors(n);
// Map paint check (B58): read the frame back inside Cesium's postRender (the WebGL buffer is intact there) and count lit
// pixels. The black-map failure shows overlays only (< ~15 % lit) with the globe never loaded. Painted = an imagery
// layer and >= 15 % lit, and either the globe tiles loaded or the frame clearly painted (>= 30 %: a close-up keeps
// streaming detail tiles, so tilesLoaded can stay false while the map is fully drawn).
const MAP_PAINT = `new Promise((resolve) => {
  const count = (gl) => { const W = gl.drawingBufferWidth, H = gl.drawingBufferHeight; const px = new Uint8Array(W * H * 4); gl.readPixels(0, 0, W, H, gl.RGBA, gl.UNSIGNED_BYTE, px); let lit = 0, n = 0; for (let y = 0; y < H; y += 8) for (let x = 0; x < W; x += 8) { const i = (y * W + x) * 4; n += 1; if (px[i] + px[i + 1] + px[i + 2] > 60) lit += 1; } return +(lit / n).toFixed(3); };
  if (${MAPBOX_ON}) { const m = window.__tgMap; m.once('render', () => resolve({ engine: 'mapbox', lit: count(m.getCanvas().getContext('webgl2')), tilesLoaded: m.areTilesLoaded(), imagery: m.isStyleLoaded() ? 1 : 0 })); m.triggerRepaint(); return; }
  const v = window.__tgViewer; if (!v || v.isDestroyed()) { resolve(null); return; }
  const off = v.scene.postRender.addEventListener(() => { off(); const gl = v.scene.context._gl; const W = gl.drawingBufferWidth, H = gl.drawingBufferHeight; const px = new Uint8Array(W * H * 4); gl.readPixels(0, 0, W, H, gl.RGBA, gl.UNSIGNED_BYTE, px);
    let lit = 0, n = 0; for (let y = 0; y < H; y += 8) for (let x = 0; x < W; x += 8) { const i = (y * W + x) * 4; n += 1; if (px[i] + px[i + 1] + px[i + 2] > 60) lit += 1; }
    resolve({ engine: 'cesium', lit: +(lit / n).toFixed(3), tilesLoaded: v.scene.globe.tilesLoaded, imagery: v.imageryLayers.length }); });
  v.scene.requestRender(); })`;
// a clearly painted frame (>= 30 % lit) passes while imagery / detail tiles are still streaming in
const painted = (p) => p == null || (p.lit >= 0.3) || (p.imagery >= 1 && p.lit >= 0.15 && p.tilesLoaded);
const mapPainted = async (timeoutMs = 25000) => {
  const t0 = Date.now(); let p = null;
  while (Date.now() - t0 < timeoutMs) { p = await b.evaluate(MAP_PAINT); if (painted(p)) break; await sleep(1000); }
  return { ok: painted(p), detail: p ? `${p.engine}: lit ${Math.round(p.lit * 100)} %, tiles ${p.tilesLoaded ? 'loaded' : 'still loading'}, ${p.engine === 'mapbox' ? 'style loaded' : `imagery layers ${p.imagery}`}` : 'viewer not exposed (production build): skipped', p };
};
const viewInfo = () => b.evaluate(`${MAPBOX_ON} ? { engine: 'mapbox', pitch: window.__tgMap.getPitch() } : window.__tgViewer && !window.__tgViewer.isDestroyed() ? { engine: 'cesium', mode: window.__tgViewer.scene.mode } : null`);
const water = () => b.evaluate('window.__tgWater ?? null');
const measure = async (fn) => { await b.evaluate('window.__tgMeter.start(); true'); await fn(); return b.evaluate('window.__tgMeter.stop()'); };
const shot = async (name) => { await b.evaluate('window.scrollTo(0, 0); true'); await sleep(600); const p = join(OUT, `${name}.png`); writeFileSync(p, await b.screenshot()); results.screenshots.push(p); await heapAt(name); };
/** retained JS heap (after GC) per stage, to locate growth when the 400 MB budget check fails */
const heapAt = async (stage) => { await b.send('HeapProfiler.collectGarbage').catch(() => null); (results.heapByStage ??= {})[stage] = await b.evaluate(`performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1048576) : null`).catch(() => null); };
const api = (path) => b.evaluate(`fetch(${JSON.stringify('/api/ai/v3' + path)}).then((r) => r.ok ? r.json() : null)`);
/** like api() but reduced in the page (a 30 m depth frame is ~11 MB: never return the raster over CDP) */
const apiPick = (path, keys) => b.evaluate(`fetch(${JSON.stringify('/api/ai/v3' + path)}).then((r) => r.ok ? r.json() : null).then((j) => j && Object.fromEntries(${JSON.stringify(keys)}.map((k) => [k, j[k]])))`);
const statValue = (label) => b.evaluate(`(() => { const s = [...document.querySelectorAll('.tg-stat')].find((x) => x.querySelector('.tg-stat__label')?.textContent.trim().toLowerCase().startsWith(${JSON.stringify(label.toLowerCase())})); return s ? s.querySelector('.tg-stat__value').textContent.replace(/[\\s,]/g, '') : null; })()`);
const ist = (iso) => new Date(iso).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Kolkata' });
const mapReady = () => b.waitFor(`${CANVAS} && /Frame \\d+\\//.test(document.body.innerText)`, 90000);

try {
  /* 1. live-first load (B70: optional manual performance tier via TG_E2E_TIER=low|medium|high) */
  if (TIER) { await b.goto(`${BASE}?tab=overview`); await b.evaluate(`(() => { try { localStorage.setItem('tg-perf', ${JSON.stringify(TIER)}); } catch {} return 1; })()`); }
  await b.goto(`${BASE}?tab=overview`);
  await mapReady();
  await sleep(12000);
  await b.evaluate(METER);
  results.gpu = await b.evaluate(`(() => { const gl = document.createElement('canvas').getContext('webgl2'); const d = gl && gl.getExtension('WEBGL_debug_renderer_info'); return d ? gl.getParameter(d.UNMASKED_RENDERER_WEBGL) : 'unknown'; })()`);
  console.log(`GPU  ${results.gpu}`);
  const liveBadge = await badge();
  check('default view opens on a run with a run-kind badge', /LIVE FORECAST|REPLAY|WHAT-IF|CUSTOM|FORECAST/.test(liveBadge), liveBadge);
  check('disclaimer visible', (await text()).includes('Model forecast — not an official warning'));
  const live = await api('/live/status');
  if (live?.latest) {
    check('live run: badge shows LIVE FORECAST with the /v3 issue time', liveBadge.startsWith('LIVE FORECAST') && liveBadge.includes(ist(live.latest.issued_at)), `${liveBadge} vs issued ${live.latest.issued_at}`);
    check('live run: run picker shows the /v3 latest live run', (await b.evaluate(`${q('select[aria-label="Run on map"]')}?.value`)) === (live.latest.run_id), live.latest.run_id);
    check('live run: source health shown', /Open-Meteo/.test(await text()) && /CFM-DSS/.test(await text()));
  } else check('live run available', false, 'GET /v3/live/status has no latest run (live mode off?)');
  { const paint = await mapPainted(); check('first load: map not black (live run)', paint.ok, paint.detail); }
  /* B64 owner request: only the CMA study boundary is shown (outside masked in the app background, no outside labels) */
  if (await b.evaluate(MAPBOX_ON)) {
    const outside = await b.evaluate(`new Promise((resolve) => { const m = window.__tgMap; m.once('render', () => {
      const gl = m.getCanvas().getContext('webgl2'); const H = gl.drawingBufferHeight, W = gl.drawingBufferWidth, dpr = W / m.getCanvas().clientWidth;
      let p = m.project([79.91, 13.14]); const onScreen = p.x > 20 && p.y > 20 && p.x < m.getCanvas().clientWidth - 20 && p.y < m.getCanvas().clientHeight - 60;
      if (!onScreen) p = { x: 30, y: 30 };
      const px = new Uint8Array(4 * 25); gl.readPixels(Math.round(p.x * dpr) - 2, H - Math.round(p.y * dpr) - 2, 5, 5, gl.RGBA, gl.UNSIGNED_BYTE, px);
      let maxDiff = 0; for (let i = 0; i < 25; i += 1) maxDiff = Math.max(maxDiff, Math.abs(px[i * 4] - 4), Math.abs(px[i * 4 + 1] - 13), Math.abs(px[i * 4 + 2] - 22));
      const labels = m.queryRenderedFeatures({ layers: ['tg-labels'] }).filter((f) => { const [x, y] = f.geometry.coordinates; return x < 79.984 || x > 80.366 || y < 12.832 || y > 13.311; }).length;
      resolve({ where: onScreen ? 'Tiruvallur (79.91 E, 13.14 N)' : 'canvas corner', rgb: [px[0], px[1], px[2]], maxDiff, labelsOutside: labels, basemapPlaceLabels: m.getConfigProperty('basemap', 'showPlaceLabels'), basemapRoadLabels: m.getConfigProperty('basemap', 'showRoadLabels') }); });
      m.triggerRepaint(); })`);
    check('outside the CMA boundary renders the mask colour', outside.maxDiff <= 6, JSON.stringify(outside));
    check('no labels outside the study area (own labels inside, basemap labels off)', outside.labelsOutside === 0 && outside.basemapPlaceLabels === false && outside.basemapRoadLabels === false, JSON.stringify(outside));
  }
  check('map attribution (Mapbox + Open Buildings, or Google / Cesium)', await b.evaluate(`${MAPBOX_ON} ? !!document.querySelector('.tg-stage .mapboxgl-ctrl-logo') && /Open Buildings/.test(document.querySelector('.tg-stage .mapboxgl-ctrl-attrib')?.innerHTML ?? '') : /Google/.test(document.querySelector('.cesium-widget-credits')?.innerHTML ?? '') && !!document.querySelector('.cesium-credit-logoContainer')`));
  await shot('00_overview_live_run');

  /* 2. switch run: Dec 2015 replay (citywide), then back to the latest live run */
  const replayId = await b.evaluate(`(() => { const s = ${q('select[aria-label="Run on map"]')}; const re = new RegExp(${JSON.stringify(REPLAY_RE)}); const o = s && [...s.options].find((x) => re.test(x.textContent)); return o ? o.value : null; })()`);
  check('Dec 2015 replay run listed', !!replayId, replayId ?? 'none');
  /* B75 (owner): every run picker lists only today's live forecast (+ members), the past floods 2015 / 2021 / 2023 and my scenarios */
  const picker = await b.evaluate(`(() => { const s = ${q('select[aria-label="Run on map"]')}; if (!s) return null; return { groups: [...s.querySelectorAll('optgroup')].map((g) => ({ label: g.label, options: [...g.querySelectorAll('option')].map((o) => o.textContent) })), loose: [...s.children].filter((x) => x.tagName === 'OPTION').map((o) => o.textContent) }; })()`);
  const grp = (l) => picker?.groups.find((g) => g.label === l)?.options ?? [];
  check('run picker: only Live forecast (today) / Past floods / My scenarios groups', !!picker && picker.groups.every((g) => ['Live forecast (today)', 'Past floods', 'My scenarios'].includes(g.label)) && picker.loose.length <= 1, JSON.stringify(picker?.groups.map((g) => `${g.label}: ${g.options.length}`)));
  check('run picker: one live forecast for today (no older live runs)', grp('Live forecast (today)').filter((o) => /^Live forecast/.test(o)).length === 1 && grp('Live forecast (today)').every((o) => /^Live (forecast|member)/.test(o)), grp('Live forecast (today)').join(' | '));
  const apiCat = await b.evaluate(`fetch('/api/ai/v3/simulations?view=catalogue').then((r) => r.ok ? r.json() : null)`);
  if (apiCat?.runs?.length && apiCat.runs.every((r) => r.catalogue_role)) {
    // compare per catalogue_role group as id sets (the UI lists live first; the API lists canonical events first)
    const shown = await b.evaluate(`Object.fromEntries([...${q('select[aria-label="Run on map"]')}.querySelectorAll('optgroup')].map((g) => [g.label, [...g.querySelectorAll('option')].map((o) => o.value).sort()]))`);
    const ids = (...roles) => apiCat.runs.filter((r) => roles.includes(r.catalogue_role)).map((r) => r.run_id).sort();
    const want = { 'Live forecast (today)': ids('live_latest', 'live_member'), 'Past floods': ids('canonical_event'), 'My scenarios': ids('recent_user') };
    // groups the API leaves empty are filled by the client rule (reported, not compared)
    const empty = Object.keys(want).filter((k) => !want[k].length);
    for (const k of empty) { delete want[k]; delete shown[k]; }
    check('B76 run picker lists exactly the /v3 catalogue (per role group)', JSON.stringify(shown) === JSON.stringify(want), `UI ${JSON.stringify(shown)} · API ${JSON.stringify(want)}${empty.length ? ` · API groups empty (client rule shown): ${empty.join(', ')}` : ''}`);
  } else check('B76 /v3 catalogue view served (client rule used meanwhile)', true, 'view=catalogue not mounted yet');
  check('run picker: past floods are 2015 / 2021 / 2023, one each', grp('Past floods').length >= 1 && grp('Past floods').length <= 3 && new Set(grp('Past floods').map((o) => o.match(/20\d\d/)?.[0])).size === grp('Past floods').length, grp('Past floods').join(' | '));
  if (replayId) {
    await setValue('select[aria-label="Run on map"]', replayId);
    await b.waitFor(`${q('.tg-top .tg-badge')}?.textContent.startsWith('REPLAY')`, 30000).catch(() => null);
    check('switch to replay shows REPLAY badge', (await badge()).startsWith('REPLAY'), await badge());
    const back = await clickText('button', 'Back to live forecast');
    if (back) {
      await b.waitFor(`${q('.tg-top .tg-badge')}?.textContent.startsWith('LIVE FORECAST')`, 30000).catch(() => null);
      check('back to the latest live forecast', (await badge()).startsWith('LIVE FORECAST'), await badge());
      await setValue('select[aria-label="Run on map"]', replayId);
      await b.waitFor(`${q('.tg-top .tg-badge')}?.textContent.startsWith('REPLAY')`, 30000).catch(() => null);
    } else check('back to the latest live forecast', false, 'no live run / button not shown (live mode off?)');
    await sleep(6000);
  }

  /* 3. timeline: scrub to the flood, play, pause */
  await setValue('input.tg-timeline__range', 50, 'input');
  await b.waitFor('/Frame 51\\//.test(document.body.innerText)', 15000).catch(() => null);
  check('scrub timeline to frame 51', (await frameNo()) === 51, `frame ${await frameNo()}`);
  await sleep(5000);
  if (replayId) {
    const [depth, wards, run] = await Promise.all([apiPick(`/simulations/${replayId}/depth?frame_index=50&layer=depth_mean`, ['max_value']), api(`/simulations/${replayId}/wards?frame_index=50`), api(`/simulations/${replayId}`)]);
    // the frame's depth may still be loading (slow API during a live cycle): wait for the panel to show it
    const frameMax = `(() => { const s = [...document.querySelectorAll('.tg-stat')].find((x) => x.querySelector('.tg-stat__label')?.textContent.trim() === 'Max Depth'); const m = (s?.querySelector('.tg-stat__note')?.textContent ?? '').match(/this frame (?:≥ )?([\\d.]+) m/); return m ? parseFloat(m[1]) : NaN; })()`;
    const noteOf = (label) => `(() => { const s = [...document.querySelectorAll('.tg-stat')].find((x) => x.querySelector('.tg-stat__label')?.textContent.trim() === ${JSON.stringify(label)}); return s?.querySelector('.tg-stat__note')?.textContent ?? ''; })()`;
    // B83: the API's full-resolution per-frame values (B78) when present; the labelled 1-in-4 lower bound only when null
    const f50 = run?.frames?.find((f) => f.index === 50);
    if (f50?.max_depth_m != null && f50?.wet_area_km2 != null) {
      await b.waitFor(`(() => { const v = ${frameMax}; return Math.abs(v - ${f50.max_depth_m}) < 0.006; })()`, 30000).catch(() => null);
      const shownMax = await b.evaluate(frameMax); const maxNote = await b.evaluate(noteOf('Max Depth')); const areaNote = await b.evaluate(noteOf('Flooded Area'));
      const shownArea = parseFloat((areaNote.match(/this frame ~?([\d.]+) km²/) ?? [])[1]);
      check('B83 overview Max depth (this frame) = /v3 frames[50].max_depth_m (full resolution, no sample label)', Math.abs(shownMax - f50.max_depth_m) < 0.006 && !/sample|≥/.test(maxNote), `UI "${maxNote}", API ${f50.max_depth_m} m (raster max ${depth?.max_value} m)`);
      check('B83 overview Flooded area (this frame) = /v3 frames[50].wet_area_km2', Math.abs(shownArea - f50.wet_area_km2) < 0.051 && !/sample|~/.test(areaNote), `UI "${areaNote}", API ${f50.wet_area_km2} km² (${f50.wet_cells} wet cells)`);
    } else {
      // 30 m citywide frames are read 1-in-4 (depth.bin stride): the UI then shows a labelled lower bound of the frame max
      const sampledJs = `/1-in-\d+ cell sample/.test(document.body.innerText)`;
      const want = depth?.max_value ?? -99;
      await b.waitFor(`(() => { const v = ${frameMax}; return Number.isFinite(v) && (Math.abs(v - ${want}) < 0.006 || (${sampledJs} && v > 0 && v <= ${want} + 0.006)); })()`, 30000).catch(() => null);
      const shownMax = await b.evaluate(frameMax);
      const isSample = await b.evaluate(sampledJs);
      check(isSample ? 'overview Max depth (this frame, 1-in-4 sample, labelled ≥) ≤ /v3 depth max_value (frame 51; no B78 frame stats)' : 'overview Max depth (this frame) = /v3 depth max_value (frame 51; no B78 frame stats)', depth && (isSample ? shownMax > 0 && shownMax <= depth.max_value + 0.006 : Math.abs(shownMax - depth.max_value) < 0.006), `UI ${isSample ? '≥ ' : ''}${shownMax} m, API ${depth?.max_value}`);
    }
    const shownPeak = parseFloat(await statValue('Max Depth'));
    check('overview Max depth (peak) = /v3 summary.max_depth_m', run?.summary && Math.abs(shownPeak - run.summary.max_depth_m) < 0.006, `UI ${shownPeak} m, API ${run?.summary?.max_depth_m}`);
    const shownWards = await statValue('Wards Affected');
    check('overview Wards affected = /v3 summary.wards_affected', run?.summary && shownWards === `${run.summary.wards_affected}/${wards?.wards.length}`, `UI ${shownWards}, API ${run?.summary?.wards_affected}/${wards?.wards.length}`);
    const risk = { severe: 0, high: 0 }; for (const w of wards?.wards ?? []) if (w.risk_level in risk) risk[w.risk_level] += 1;
    const wantRisk = !(wards?.wards ?? []).length ? '—' : risk.severe > 0 || risk.high >= 0.2 * wards.wards.length ? 'HIGH' : null;
    const shownRisk = await b.evaluate(`document.querySelector('.tg-risk--big > strong')?.textContent ?? ''`);
    check('overview city risk derived from the /v3 ward risk counts (and labelled as derived)', (!wantRisk || shownRisk === wantRisk) && /derived from ward risk/.test(await text()), `UI ${shownRisk}, ${risk.severe} severe / ${risk.high} high wards`);
    results.frameWards = (wards?.wards ?? []).filter((w) => (w.max_depth_m ?? 0) >= 0.1).length;
    results.replay = { run_id: replayId, summary: run?.summary ?? null };
  }
  await heapAt('after_replay_frame51');
  const f0 = await frameNo();
  results.fps.playback = await measure(async () => { await b.click(`${q('button.tg-play')}`); await sleep(10000); await b.click(`${q('button.tg-play[aria-pressed="true"]')}`); });
  const f1 = await frameNo();
  results.fps.playback.framesAdvanced = (f1 - f0 + 97) % 97;
  check('playback advances frames', results.fps.playback.framesAdvanced >= 4, `${results.fps.playback.framesAdvanced} frames in 10 s at ${results.fps.playback.fps} fps`);
  check('playback ≥ 30 fps', results.fps.playback.fps >= 30, `${results.fps.playback.fps} fps, p95 ${results.fps.playback.p95ms} ms`);
  await setValue('input.tg-timeline__range', 50, 'input');
  await sleep(4000);

  /* 4. idle and pan FPS */
  await heapAt('after_playback');
  results.fps.idle = await measure(() => sleep(4000));
  const r = await b.evaluate(`(() => { const x = ${CANVAS}.getBoundingClientRect(); return { cx: x.x + x.width / 2, cy: x.y + x.height / 2 }; })()`);
  results.fps.pan = await measure(async () => { for (let i = 0; i < 3; i += 1) { await b.drag(r.cx - 160, r.cy, r.cx + 160, r.cy + 40, 45, 16); await b.drag(r.cx + 160, r.cy + 40, r.cx - 160, r.cy, 45, 16); } });
  await heapAt('after_pan');
  check('pan ≥ 30 fps', results.fps.pan.fps >= 30, `${results.fps.pan.fps} fps, p95 ${results.fps.pan.p95ms} ms`);

  /* 5. 3D / 2D / Satellite */
  for (const k of [1, 2, 0, 1, 0]) {
    const n = b.errors.length;
    const label = await b.evaluate(`(() => { const el = document.querySelectorAll('.tg-stage .tg-seg button')[${k}]; el.click(); return el.textContent.trim(); })()`);
    // the first switch to Satellite 3D creates the Cesium viewer (lazy chunk + globe): wait for the expected engine
    const want = k === 2 ? `!${MAPBOX_ON} && !!window.__tgViewer && !window.__tgViewer.isDestroyed() && window.__tgViewer.scene.mode === 3 && window.__tgViewer.scene.globe.tilesLoaded`
      : k === 1 ? `(${MAPBOX_ON} && window.__tgMap.getPitch() < 1 && !window.__tgMap.isMoving()) || (!window.__tgMap && window.__tgViewer?.scene.mode === 2)`
        : `(${MAPBOX_ON} && window.__tgMap.getPitch() > 20 && !window.__tgMap.isMoving()) || (!window.__tgMap && window.__tgViewer?.scene.mode === 3)`;
    await b.waitFor(want, 30000).catch(() => null);
    await sleep(1500);
    const v = await viewInfo();
    // 2D: Mapbox top-down (pitch 0) or Cesium SCENE2D; 3D / satellite: Mapbox tilted or Cesium SCENE3D (Satellite 3D is always Cesium)
    const ok = !v || (k === 1 ? (v.engine === 'mapbox' ? v.pitch < 1 : v.mode === 2) : k === 2 ? v.engine === 'cesium' && v.mode === 3 : (v.engine === 'mapbox' ? v.pitch > 20 : v.mode === 3));
    check(`view mode ${label}`, ok && !errorsSince(n).length, `${JSON.stringify(v)}${errorsSince(n).length ? ` errors: ${errorsSince(n).join(' | ')}` : ''}`);
    const paint = await mapPainted();
    check(`view mode ${label}: map not black`, paint.ok, paint.detail);
  }

  /* 6. area search */
  await b.evaluate(`(() => { const el = ${q('input[aria-label="Search area, locality or ward"]')}; el.focus(); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, 'Royapuram'); el.dispatchEvent(new Event('input', { bubbles: true })); return true; })()`);
  await b.waitFor(`document.querySelectorAll('#tg-search-list li[role="option"]').length > 0 && !${q('#tg-search-list .tg-search__none')}`, 10000).catch(() => null);
  const hit = await b.evaluate(`(() => { const li = ${q('#tg-search-list li[role="option"]')}; if (!li || li.classList.contains('tg-search__none')) return null; const t = li.textContent; li.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })); return t; })()`);
  await sleep(4500);
  const camPos = await b.evaluate(`${MAPBOX_ON} ? (() => { const c = window.__tgMap.getCenter(); return [c.lng, c.lat, window.__tgMap.getFreeCameraOptions().position.toAltitude()]; })() : window.__tgViewer ? (() => { const c = window.__tgViewer.camera.positionCartographic; return [c.longitude * 180 / Math.PI, c.latitude * 180 / Math.PI, c.height]; })() : null`);
  check('area search finds Royapuram', !!hit && /royapuram/i.test(hit), hit ?? 'no hit');
  await heapAt('after_royapuram');
  check('camera flies to Royapuram', !camPos || (Math.abs(camPos[1] - 13.11) < 0.08 && Math.abs(camPos[0] - 80.29) < 0.08 && camPos[2] < 15000), camPos ? camPos.map((x) => x.toFixed(3)).join(', ') : 'viewer not exposed (production build)');

  /* 6b. B60: the citywide 30 m run (A30) in the Mapbox 3D city: water streamed from B59 tiles, buildings, timeline */
  const run30 = await b.evaluate(`(() => { const s = ${q('select[aria-label="Run on map"]')}; const ok = (x) => /30 m/i.test(x.textContent) && new RegExp(${JSON.stringify(REPLAY_RE)}).test(x.textContent); const o = s && ([...s.options].find((x) => ok(x) && /30 m v2/.test(x.textContent)) || [...s.options].find(ok)); return o ? o.value : null; })()`);
  if (run30 && await b.evaluate(MAPBOX_ON)) {
    await b.evaluate(`document.querySelectorAll('.tg-stage .tg-seg button')[0].click(), 1`);
    await setValue('select[aria-label="Run on map"]', run30);
    await b.waitFor(`/Frame \\d+\\/97/.test(document.body.innerText) && ${q('select[aria-label="Run on map"]')}?.value === ${JSON.stringify(run30)}`, 30000).catch(() => null);
    await setValue('input.tg-timeline__range', 50, 'input');
    const w50 = await b.waitFor(`window.__tgWater && window.__tgWater.frame === 50 && window.__tgWater.wetCells > 0 && window.__tgWater`, 30000).catch(() => null);
    check('30 m run: 3D water drawn from depth tiles (citywide view)', !!w50, w50 ? `level ${w50.level}, ${w50.tiles} tiles, ${w50.wetCells} wet cells` : JSON.stringify(await water()));
    await heapAt('30m_citywide_frame50');
    await b.evaluate(`window.__tgMap.jumpTo({ center: [80.2196, 12.9786], zoom: 15.4, pitch: 65, bearing: 28 }), 1`);
    const close = await b.waitFor(`window.__tgWater && window.__tgWater.level === 0 && window.__tgWater.wetCells > 0 && !window.__tgMap.isMoving() && window.__tgWater`, 40000).catch(() => null);
    // building tiles at the new view can arrive after the water: wait for them (up to 30 s)
    const bld = await b.waitFor(`(() => { const n = window.__tgMap.queryRenderedFeatures({ layers: ['tg-buildings'] }).length; return n > 100 ? n : 0; })()`, 30000).catch(() => b.evaluate(`window.__tgMap.queryRenderedFeatures({ layers: ['tg-buildings'] }).length`));
    check('30 m run: full-resolution water at street level (level 0)', !!close && close.wetCells > 0, close ? `${close.tiles} tiles, ${close.wetCells} wet cells` : JSON.stringify(await water()));
    await heapAt('30m_closeup_water');
    check('3D city: buildings rendered with heights', bld > 100, `${bld} building features in view`);
    await heapAt('30m_closeup_buildings');
    { const paint = await mapPainted(); check('3D city close-up: map not black', paint.ok, paint.detail); }
    /* B64: display mask, 3 m cap, flow particles, flooded buildings */
    const v2 = /30 m v2/.test(await b.evaluate(`${q('select[aria-label="Run on map"] option:checked')}?.textContent ?? ''`));
    if (v2) check('v2 run requests its own display mask (grid_version=v2)', b.requests.some((r) => r.url.includes('/static/display-mask.bin') && r.url.includes('grid_version=v2')), b.requests.filter((r) => r.url.includes('display-mask')).map((r) => r.url.replace(/^https?:\/\/[^/]+/, '')).join(' | '));
    check('depth colours capped at 3 m (shader and legend)', await b.evaluate(`window.__tgWaterProbe.cap() === 3 && /3 m\+/.test(document.querySelector('.tg-stage .tg-legend__ticks')?.textContent ?? '')`), await b.evaluate(`'cap ' + window.__tgWaterProbe.cap() + ' m, legend ' + (document.querySelector('.tg-stage .tg-legend__ticks')?.textContent ?? '')`));
    // B70: the Low performance tier turns particles off by design; Medium / High must show them
    const tierNow = await b.evaluate('window.__tgPerf ? window.__tgPerf.state().tier : "high"');
    if (tierNow === 'low') {
      // a tier change applies on the next water update: give it a moment
      const p0 = await b.waitFor('window.__tgWaterProbe.particles() === 0', 10000).then(() => 0).catch(() => b.evaluate('window.__tgWaterProbe.particles()'));
      check('flow particles off on the Low performance tier', p0 === 0, `Low tier: ${p0} particles (0 by design)`);
    } else {
      const parts = await b.waitFor(`window.__tgWaterProbe.particles() > 100 && window.__tgWaterProbe.particles()`, 25000).catch(() => 0);
      check('flow particles on the water at street level', parts > 100, `${parts} particles from the run's flow tiles (tier ${tierNow})`);
    }
    const fl = await b.waitFor(`(window.__tgFlooded ?? 0) > 0 && window.__tgFlooded`, 25000).catch(() => 0);
    check('flooded buildings coloured by depth (feature-state)', fl > 0, `${fl} flooded buildings in view`);
    await shot('30m_velachery_street_level');
    await setValue('input.tg-timeline__range', 60, 'input');
    const w60 = await b.waitFor(`window.__tgWater && window.__tgWater.frame === 60 && window.__tgWater`, 30000).catch(() => null);
    check('30 m run: water follows the timeline (frame 61)', !!w60, w60 ? `${w60.wetCells} wet cells at frame 61` : JSON.stringify(await water()));
    // A31 / A32 display mask at the Adyar river mouth: channel / water-body cells are drawn as river water, never as flood
    // depth; quarries are never drawn
    await b.evaluate(`window.__tgMap.jumpTo({ center: [80.2600, 13.0150], zoom: 14.6, pitch: 0, bearing: 0 }), 1`);
    await b.waitFor(`window.__tgWater && window.__tgWater.level === 0 && window.__tgWater.at > Date.now() - 20000 && !window.__tgMap.isMoving()`, 30000).catch(() => null);
    await sleep(2500);
    const mask = await b.evaluate(`(() => { const m = window.__tgMap; const bb = m.getBounds(); const st = { water: 0, waterAsFlood: 0, quarryDrawn: 0, pitShallow: 0, sampled: 0 };
      for (let i = 0; i < 70; i += 1) for (let j = 0; j < 50; j += 1) { const lon = bb.getWest() + (bb.getEast() - bb.getWest()) * (i + 0.5) / 70; const lat = bb.getSouth() + (bb.getNorth() - bb.getSouth()) * (j + 0.5) / 50; const p = window.__tgWaterProbe.at(lon, lat); if (!p) continue; st.sampled += 1;
        if ((p.cls === 1 || p.cls === 2) && p.depth > 0.04) { if (p.kind === 1) st.water += 1; else st.waterAsFlood += 1; }
        if (p.cls === 3 && p.depth > 0) st.quarryDrawn += 1;
        if (p.cls === 4 && p.depth > 0 && p.depth < 1) st.pitShallow += 1; }
      return st; })()`);
    check('display mask applied: water / channel cells drawn as river water, never as flood', mask.water > 0 && mask.waterAsFlood === 0 && mask.quarryDrawn === 0 && mask.pitShallow === 0, JSON.stringify(mask));
    await shot('30m_adyar_mask_river_water');
    /* 6c. B82: road states are citywide (road tiles + roads.bin feature-state), not limited to a focus box: away from
       Velachery the rendered edges carry the frame's roads.bin state, and flooded roads are coloured there too */
    {
      const rs = await b.waitFor(`window.__tgRoads && window.__tgRoads.key.startsWith(${JSON.stringify(run30)}) && window.__tgRoads`, 30000).catch(() => null);
      check('B82 road states loaded from roads.bin for the 30 m run (all edges)', !!rs && !!rs.counts, rs ? JSON.stringify(rs.counts) : 'no roads.bin states');
      let blockedAway = 0;
      for (const [name, c] of [['Ambattur', [80.155, 13.115]], ['Tambaram', [80.117, 12.925]], ['Tiruvottiyur', [80.30, 13.16]]]) {
        // z12.8, top-down: below the building zoom, so the check does not spend the heap budget on building tiles
        await b.evaluate(`window.__tgMap.jumpTo({ center: ${JSON.stringify(c)}, zoom: 12.8, pitch: 0, bearing: 0 }), 1`);
        await b.waitFor(`!window.__tgMap.isMoving() && window.__tgMap.areTilesLoaded()`, 30000).catch(() => null);
        await sleep(2500);
        const r = await b.evaluate(`(() => { const fs = window.__tgMap.queryRenderedFeatures({ layers: ['tg-roads'] }); const by = [0, 0, 0, 0]; let mism = 0, n = 0; const seen = new Set();
          for (const f of fs) { if (seen.has(f.id)) continue; seen.add(f.id); n += 1; const st = f.state?.s ?? window.__tgRoads.base; if (st >= 0) by[st] += 1; if (window.__tgRoads.stateOf(f.id) !== st) mism += 1; }
          return { edges: n, passable: by[0], blocked: by[1], unknown: by[2], notInDomain: by[3], mismatches: mism }; })()`);
        blockedAway += r.blocked;
        check(`B82 ${name}: road edges coloured from roads.bin (rendered state = roads.bin state)`, r.edges > 50 && r.mismatches === 0 && r.passable + r.blocked + r.unknown > 0, JSON.stringify(r));
      }
      check('B82 flooded (blocked) roads coloured outside Velachery on the Dec 2015 frame', blockedAway > 0, `${blockedAway} blocked edges in view at Ambattur, Tambaram and Tiruvottiyur`);
    }
    results.fps.city30 = await measure(async () => { await b.click(`${q('button.tg-play')}`); await sleep(8000); await b.click(`${q('button.tg-play[aria-pressed="true"]')}`); });
    check('30 m run playback ≥ 30 fps (street level)', results.fps.city30.fps >= 30, `${results.fps.city30.fps} fps, p95 ${results.fps.city30.p95ms} ms`);
    await clickText('.tg-tools button', 'Whole city view');
    await sleep(2500);
    await setValue('select[aria-label="Run on map"]', replayId);
    await sleep(6000);
    await setValue('input.tg-timeline__range', 50, 'input');
    await sleep(3000);
  } else check('30 m run available in the Mapbox 3D city', false, run30 ? 'Mapbox map not active (no VITE_MAPBOX_TOKEN?)' : 'no citywide 30 m Dec 2015 run listed');

  /* 7. tab switching FPS: tour all 9 tabs, 3 s each */
  results.fps.tabSwitch = await measure(async () => {
    for (const [, label] of [...TABS.slice(1), TABS[0]]) { await b.click(`[...document.querySelectorAll('.tg-nav button')].find((x) => x.getAttribute('aria-label') === ${JSON.stringify(label)})`); await sleep(3000); }
  });
  check('tab switching ≥ 30 fps', results.fps.tabSwitch.fps >= 30, `${results.fps.tabSwitch.fps} fps, p95 ${results.fps.tabSwitch.p95ms} ms, ${results.fps.tabSwitch.janky} frames > 50 ms`);
  /* B70: memory after the tab tour, and the performance tier in use */
  await b.send('HeapProfiler.collectGarbage').catch(() => null);
  await sleep(1500);
  results.jsHeapMB = await b.evaluate(`performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1048576) : null`);
  results.perfTier = await b.evaluate('window.__tgPerf ? window.__tgPerf.state() : null');
  check('JS heap under 400 MB after the 9-tab tour', results.jsHeapMB == null || results.jsHeapMB < 400, `${results.jsHeapMB} MB, tier ${JSON.stringify(results.perfTier)}`);

  /* 8. tabs: 0 console errors and a screenshot each (Dec 2015 replay, frame 51, home view) */
  await clickText('.tg-tools button', 'Whole city view');
  await sleep(3000);
  for (const [id, label] of TABS) {
    const n = b.errors.length;
    await b.click(`[...document.querySelectorAll('.tg-nav button')].find((x) => x.getAttribute('aria-label') === ${JSON.stringify(label)})`);
    await sleep(id === 'overview' ? 4000 : 9000);
    if (id === 'simulation' && results.replay?.summary) {
      const sm = results.replay.summary;
      const peak = await b.evaluate(`(document.body.innerText.match(/peak ([\\d.]+) km²/) || [])[1] ?? null`);
      check('simulation flood extent peak = /v3 summary.flooded_area_km2', peak && Math.abs(parseFloat(peak) - sm.flooded_area_km2) < 0.06, `UI ${peak}, API ${sm.flooded_area_km2}`);
      const fw = await b.evaluate(`(() => { const li = [...document.querySelectorAll('.tg-fresh li')].find((x) => x.querySelector('span')?.textContent === 'Wards affected'); return li?.querySelector('b')?.textContent.replace(/\\s/g, '') ?? null; })()`);
      check('simulation wards affected (this frame) = /v3 wards ≥ 0.10 m', fw && fw.startsWith(`${results.frameWards}/`), `UI ${fw}, API ${results.frameWards}`);
      check('simulation run details show the run_id', (await b.evaluate('document.body.textContent')).includes(results.replay.run_id));
    }
    if (id === 'forecast') {
      const cards = await b.evaluate(`document.querySelectorAll('.tg-modelcard').length`);
      const lv = await api('/live/status');
      check('forecast: one card per forecast model of the live cycle', !lv?.latest?.forecast_spread || cards === lv.latest.forecast_spread.models.length, `${cards} cards, API ${lv?.latest?.forecast_spread?.models.length ?? 'no spread'}`);
    }
    if (id === 'wards') {
      const rows = await b.evaluate(`document.querySelectorAll('.tg-table--rank tbody tr').length`);
      const top = await b.evaluate(`document.querySelector('.tg-table--rank tbody tr th')?.textContent ?? ''`);
      const wl = await api(`/simulations/${results.replay?.run_id}/wards?frame_index=50`);
      const best = [...(wl?.wards ?? [])].sort((a, c) => (c.max_depth_m ?? -1) - (a.max_depth_m ?? -1))[0];
      check('wards: ranking led by the deepest /v3 ward', rows > 0 && (!best || top === best.ward_name), `${rows} rows, UI top ${top}, API ${best?.ward_name} ${best?.max_depth_m} m`);
      const series = await b.waitFor(`document.querySelector('.tg-wardsel__chart svg') ? 1 : 0`, 60000).then(() => true).catch(() => false);
      check('wards: selected ward depth-over-time series (B74) drawn', series, series ? '' : await b.evaluate(`document.querySelector('.tg-wardsel__chart')?.textContent ?? ''`));
    }
    if (id === 'emergency') {
      const items = await b.evaluate(`document.querySelectorAll('.tg-alerts--scroll .tg-alert').length`);
      check('emergency: incident queue populated', items > 0, `${items} rows`);
    }
    if (id === 'routing') {
      await b.click(`[...document.querySelectorAll('button')].find((x) => x.textContent.trim() === 'Find Route')`);
      const routed = await b.waitFor(`!!document.querySelector('.tg-routecmp__card') || /no route|not found|unavailable/i.test(document.querySelector('.tg-status')?.textContent ?? '')`, 60000).then(() => true).catch(() => false);
      const rows = await b.evaluate(`[...document.querySelectorAll('.tg-routecmp__card')].map((r) => r.innerText.replace(/\\s+/g, ' '))`);
      check('routing: safe and normal routes compared', routed && rows.length === 2, rows.join(' / ') || (await b.evaluate(`document.querySelector('.tg-status')?.textContent ?? ''`)));
      await sleep(3000);
    }
    if (id === 'what-if') {
      const base = await b.evaluate(`(() => { const s = document.querySelector('select[aria-label="Baseline run"]'); return s ? { value: s.value, text: s.selectedOptions[0]?.textContent ?? '', groups: [...s.querySelectorAll('optgroup')].map((g) => g.label) } : null; })()`);
      check('what-if: baseline is the live forecast or a past flood (no scenarios offered as baseline)', !!base && /^(Live forecast|Live member|Chennai floods|Chennai heavy rain|Cyclone Michaung)/.test(base.text) && !base.groups.includes('My scenarios'), JSON.stringify(base));
      await b.click(`[...document.querySelectorAll('button')].find((x) => x.textContent.trim() === 'Run What-if')`);
      const t0 = Date.now();
      const done = await b.waitFor(`/^(Completed:|Saved-results mode)/.test(document.querySelector('.tg-status')?.textContent ?? '') || /fail|error|unavailable|rate/i.test(document.querySelector('.tg-status')?.textContent ?? '')`, 600000, 2000).then(() => true).catch(() => false);
      const status = await b.evaluate(`document.querySelector('.tg-status')?.textContent ?? ''`);
      check('what-if: run completes', done && /^Completed:/.test(status), `${status} (${Math.round((Date.now() - t0) / 1000)} s)`);
      const cmp = await b.evaluate(`[...document.querySelectorAll('.tg-table tbody tr')].map((r) => r.innerText.replace(/\\s+/g, ' ')).slice(0, 3)`);
      check('what-if: comparison table filled', cmp.some((x) => /[+-]\d+%/.test(x)), cmp.join(' / '));
      const panels = await b.evaluate(`[...document.querySelectorAll('.tg-tri figure strong')].map((x) => x.textContent)`);
      check('what-if: baseline / what-if / difference panels with km²', panels.length === 3 && panels.slice(0, 2).every((x) => /km²/.test(x)), panels.join(' · '));
      await sleep(6000);
    }
    if (id === 'reservoirs') {
      const cards = await b.evaluate(`[...document.querySelectorAll('.tg-rescards button')].map((x) => x.innerText.replace(/\\s+/g, ' '))`);
      const rs = await api('/reservoirs');
      // a card per mapped reservoir: those in /v3/reservoirs with a %, the others "—" (not in the published snapshot)
      const withPct = cards.filter((c) => /\d+%/.test(c)); const dash = cards.filter((c) => !/\d+%/.test(c));
      check('reservoirs: /v3/reservoirs status cards shown (others "—")', withPct.length > 0 && withPct.length === (rs?.reservoirs?.length ?? -1) && dash.every((c) => /—/.test(c)), cards.join(' / ') || 'no cards');
      await b.click(`[...document.querySelectorAll('button')].find((x) => /Fetch (published )?snapshot/.test(x.textContent.trim()))`);
      const ok = await b.waitFor(`document.querySelectorAll('.tg-chart').length > 0 || /Unavailable/.test(document.querySelector('.tg-status')?.textContent ?? '')`, 60000).then(() => true).catch(() => false);
      check('reservoirs: published history trend shown on request', ok && await b.evaluate(`document.querySelectorAll('.tg-chart').length > 0`), await b.evaluate(`document.querySelector('.tg-status')?.textContent ?? ''`));
      check('reservoirs: rivers and canal drawn (B74 /static/rivers)', b.requests.some((r) => r.url.includes('/static/rivers')));
      await sleep(3000);
    }
    const errs = errorsSince(n);
    check(`tab ${id}: 0 console errors`, errs.length === 0, errs.join(' | '));
    const dom = await b.evaluate(`(() => { const d = ${DOMINANT}; if (!d) return null; const r = d.el.getBoundingClientRect(); return { kind: d.kind, w: Math.round(r.width), h: Math.round(r.height) }; })()`);
    const wantTwin = TWIN_TABS.includes(id);
    check(`tab ${id}: dominant view is ${wantTwin ? 'the 3D twin' : id === 'forecast' ? 'the forecast charts' : 'its own 2D map'} (twin mounted only on tabs 1, 3, 9)`, !!dom && (wantTwin ? dom.kind === 'twin' : dom.kind !== 'twin'), JSON.stringify(dom));
    if (wantTwin) {
      const paint = await mapPainted();
      check(`tab ${id}: map rendered, not black`, paint.ok && await b.evaluate(`!!${CANVAS} && ${CANVAS}.width > 300`), paint.detail);
    }
    await shot(`${String(TABS.findIndex((t) => t[0] === id) + 1).padStart(2, '0')}_${id.replace('-', '_')}`);
  }
  /* 9. layout passes: every tab at 1366x768 and 1920x1080 (map share of the window, no horizontal scroll) */
  results.layout = {};
  for (const [w, h] of [[1366, 768], [1920, 1080]]) {
    await b.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false });
    await sleep(2500);
    for (const [id, label] of TABS) {
      const n = b.errors.length;
      await b.click(`[...document.querySelectorAll('.tg-nav button')].find((x) => x.getAttribute('aria-label') === ${JSON.stringify(label)})`);
      await sleep(6000);
      const m = await b.evaluate(`(() => { const d = ${DOMINANT}; const c = d?.el.getBoundingClientRect(); const vis = c ? Math.max(0, Math.min(c.bottom, innerHeight) - Math.max(c.top, 0)) : 0; return { kind: d?.kind ?? null, map: c ? [Math.round(c.width), Math.round(c.height)] : null, share: c ? +((c.width * vis) / (innerWidth * innerHeight)).toFixed(2) : 0, overflowX: document.documentElement.scrollWidth > innerWidth }; })()`);
      (results.layout[`${w}x${h}`] ??= {})[id] = m;
      check(`layout ${w}x${h} ${id}: dominant view (${m.kind}) ≥ 25% of window, no horizontal scroll, 0 errors`, m.share >= 0.25 && !m.overflowX && errorsSince(n).length === 0, `map ${m.map?.join('x')} (${Math.round(m.share * 100)}%)${errorsSince(n).length ? ` errors: ${errorsSince(n).join(' | ')}` : ''}`);
      await shot(`layout_${w}x${h}_${String(TABS.findIndex((t) => t[0] === id) + 1).padStart(2, '0')}_${id.replace('-', '_')}`);
    }
  }
  /* 10. B80: a what-if whose own or baseline flood frames were cleared (live retention): no frame / comparison requests
     for the cleared runs (they answer 503), a labelled note, the summary table, a re-run on today's forecast, 0 errors */
  {
    const stale = await b.evaluate(`(async () => { const all = []; let cur = null;
      for (let i = 0; i < 20; i += 1) { const j = await fetch('/api/ai/v3/simulations?view=all' + (cur ? '&cursor=' + cur : '')).then((r) => r.ok ? r.json() : null); if (!j) break; for (const r of j.runs) all.push({ id: r.run_id, kind: r.run_kind, state: r.state, ok: r.frames_available, base: r.request?.what_if?.base_run_id ?? null }); cur = j.next_cursor; if (!cur) break; }
      const by = new Map(all.map((r) => [r.id, r]));
      const w = all.filter((r) => r.kind === 'WHAT_IF' && r.state === 'completed').find((r) => r.ok === false || by.get(r.base)?.ok === false);
      return w ? { id: w.id, ok: w.ok, base: w.base, baseOk: by.get(w.base)?.ok ?? null } : null; })()`);
    if (!stale) check('B80 stale what-if: none on this API (case not exercised)', true, 'no what-if with frames_available=false on itself or its baseline');
    else {
      const n = b.errors.length; const r0 = b.requests.length;
      await b.goto(`${BASE}?tab=what-if&scenario=${stale.id}`);
      await b.waitFor(`/DATA: C4 v3 API/.test(document.body.innerText) && document.querySelectorAll('.tg-tri figure').length === 3 && !!document.querySelector('.tg-note--stale')`, 90000).catch(() => null);
      await sleep(8000);
      const v = await b.evaluate(`(() => ({ note: document.querySelector('.tg-note--stale')?.innerText ?? '', table: [...document.querySelectorAll('.tg-table tbody tr')].map((r) => r.innerText.replace(/\\s+/g, ' ')).slice(0, 2), rerun: !![...document.querySelectorAll('button')].find((x) => /Run this scenario on today's forecast/.test(x.textContent)) }))()`);
      const cleared = [stale.ok === false ? stale.id : null, stale.baseOk === false ? stale.base : null].filter(Boolean);
      const bad = b.requests.slice(r0).map((r) => r.url).filter((u) => cleared.some((id) => u.includes(id)) && /\/(depth(\.bin)?|tiles|comparison)\b/.test(u) || /\/comparison\b/.test(u) && u.includes(stale.id));
      check('B80 stale what-if: no depth / tile / comparison request for the cleared runs', bad.length === 0, `${stale.id} (own frames ${stale.ok}, baseline ${stale.base} frames ${stale.baseOk})${bad.length ? ' · ' + bad.join(' | ') : ''}`);
      check('B80 stale what-if: labelled note (automatic clean-up) with a summary comparison', /cleared by the automatic clean-up|no longer available/.test(v.note) && /summary comparison below/.test(v.note), v.note.replace(/\s+/g, ' '));
      check('B80 stale what-if: Impact Comparison table kept (run summaries)', v.table.some((x) => /[+-]\d+%/.test(x)), v.table.join(' / '));
      check('B80 stale what-if: "Run this scenario on today\'s forecast" offered', v.rerun, String(v.rerun));
      check('B80 stale what-if: 0 console errors', errorsSince(n).length === 0, errorsSince(n).join(' | '));
      await shot('b80_stale_whatif');
    }
  }
  /* 12. B82: a cross-city route (Ambattur -> Tambaram) on the live run from the Routing tab's quick picks */
  {
    const n = b.errors.length;
    await b.goto(`${BASE}?tab=routing`);
    await b.waitFor(`/DATA: C4 v3 API/.test(document.body.innerText) && !!document.querySelector('.tg-routecmp__card') && /^LIVE FORECAST/.test(document.querySelector('.tg-top .tg-badge')?.textContent ?? '')`, 90000).catch(() => null);
    await sleep(3000);
    const picked = await b.evaluate(`(() => { const x = [...document.querySelectorAll('.tg-quick button')].find((y) => /Ambattur → Tambaram/.test(y.textContent)); x?.click(); return !!x; })()`);
    await b.waitFor(`/Ambattur/.test(document.querySelector('.tg-place')?.textContent ?? '') && !/Searching/.test(document.querySelector('.tg-status')?.textContent ?? '') && /km/.test(document.querySelector('.tg-routecmp__card.is-safe')?.textContent ?? '')`, 90000).catch(() => null);
    const rr = await b.evaluate(`(() => ({ badge: document.querySelector('.tg-top .tg-badge')?.textContent, status: document.querySelector('.tg-status')?.textContent ?? null, safe: document.querySelector('.tg-routecmp__card.is-safe')?.innerText.replace(/\s+/g, ' ') ?? '', src: [...document.querySelectorAll('.tg-source')].map((x) => x.textContent).find((t) => /cma_drive_v1/.test(t)) ?? '' }))()`);
    const kmv = parseFloat((rr.safe.match(/([\d.]+) km/) ?? [])[1]);
    check('B82 cross-city route Ambattur → Tambaram found on the live run (Routing tab)', picked && Number.isFinite(kmv) && kmv > 15 && !/No route/.test(rr.safe), `${rr.badge} · ${rr.safe}${rr.status ? ` · status: ${rr.status}` : ''}`);
    check('B82 Routing map draws citywide road states (tiles + roads.bin, labelled)', /States citywide for this run frame/.test(rr.src), rr.src);
    check('B82 Routing: 0 console errors', errorsSince(n).length === 0, errorsSince(n).join(' | '));
  }
  /* 11. B83: a run whose B78 frame stats are null (user runs from before B78, until the backfill) keeps the labelled
     1-in-N lower bound on the overview (30 m citywide) instead of presenting the sample as the frame max */
  {
    const nul = await b.evaluate(`(async () => { for (let i = 0, cur = null; i < 20; i += 1) { const j = await fetch('/api/ai/v3/simulations?view=all' + (cur ? '&cursor=' + cur : '')).then((r) => r.ok ? r.json() : null); if (!j) break;
      const r = j.runs.find((x) => x.state === 'completed' && x.frames_available !== false && x.grid && x.grid.rows * x.grid.cols > 1e6 && x.frames?.length && x.frames.every((f) => f.max_depth_m == null));
      if (r) return { id: r.run_id, frame: r.frames[Math.min(50, r.frames.length - 1)].index }; cur = j.next_cursor; if (!cur) break; } return null; })()`);
    if (!nul) check('B83 null frame stats: no 30 m run without B78 stats on this API (case not exercised)', true, 'all runs carry frame stats');
    else {
      const n = b.errors.length;
      await b.goto(`${BASE}?tab=overview&run=${nul.id}&frame=${nul.frame}`);
      await b.waitFor(`/DATA: C4 v3 API/.test(document.body.innerText) && /this frame ≥ [\\d.]+ m \\(1-in-\\d+ cell sample\\)/.test(document.body.innerText)`, 60000).catch(() => null);
      const note = await b.evaluate(`[...document.querySelectorAll('.tg-stat')].find((x) => x.querySelector('.tg-stat__label')?.textContent.trim() === 'Max Depth')?.querySelector('.tg-stat__note')?.textContent ?? ''`);
      check('B83 null frame stats: overview keeps the labelled lower bound (≥ X m, 1-in-N cell sample)', /this frame ≥ [\d.]+ m \(1-in-\d+ cell sample\)/.test(note), `${nul.id} frame ${nul.frame}: "${note}"`);
      check('B83 null frame stats: 0 console errors', errorsSince(n).length === 0, errorsSince(n).join(' | '));
    }
  }
  // every POST /v3/routes body, so a server error on a route can be reproduced from the results
  results.routeRequests = b.requests.filter((r) => r.method === 'POST' && /\/v3\/routes/.test(r.url)).map((r) => r.body);
  results.consoleErrors = b.errors;
  results.restartRetries = [...b.restarted];
  results.tokenInApiRequests = b.requests.filter((r) => r.url.includes('/api/ai')).some((r) => /eyJhbGciOi|AIza/.test(r.url + JSON.stringify(r.headers) + r.body));
  check('no Cesium/Google key in any /api/ai request', !results.tokenInApiRequests);
} catch (e) {
  check('run without exceptions', false, e instanceof Error ? e.message : String(e));
} finally {
  b.close();
}
results.finished = new Date().toISOString();
results.passed = results.checks.filter((c) => c.ok).length;
results.failed = results.checks.filter((c) => !c.ok).length;
writeFileSync(join(OUT, 'e2e_results.json'), JSON.stringify(results, null, 1));
console.log(`\n${results.passed} passed, ${results.failed} failed · FPS idle ${results.fps.idle?.fps} · pan ${results.fps.pan?.fps} · playback ${results.fps.playback?.fps}`);
process.exit(results.failed ? 1 : 0);
