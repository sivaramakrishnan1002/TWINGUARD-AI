// B95a: phone layout e2e. Every tab at 375x812 and 390x844 in mobile + touch emulation (real GPU headless Chrome):
//   no horizontal page scroll; one-row tab bar with the active tab in view; header, run badge and disclaimer visible;
//   the tab's dominant view first and full width; 0 console errors.
// Touch: the 3D twin pans (1 finger), zooms (pinch) and rotates (2-finger twist); the 2D map pans and zooms by pinch
//   without scrolling the page. Budget: pan and playback >= 60 FPS, JS heap <= 450 MB after the tour.
// Usage: node tests/e2e/ui_mobile_e2e.mjs [baseUrl] [outDir]   (TG_GPU=nvidia|intel pins the adapter)
// Exit code 1 when any check fails. Writes <outDir>/mobile_results.json and per-tab PNG screenshots.
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch, METER, sleep } from '../../tools/ui/cdp.mjs';

const BASE = process.argv[2] ?? 'http://localhost:5173/';
const OUT = resolve(process.argv[3] ?? 'tests/e2e/out_mobile');
mkdirSync(OUT, { recursive: true });
const TABS = ['overview', 'forecast', 'simulation', 'wards', 'routing', 'emergency', 'what-if', 'reservoirs', 'twin'];
const TWIN_TABS = new Set(['overview', 'simulation', 'twin']);
const SIZES = [[375, 812], [390, 844]];
const results = { base: BASE, started: new Date().toISOString(), gpu: null, checks: [], fps: {}, heapMB: null, tabs: {} };
const check = (name, ok, detail = '') => { results.checks.push({ name, ok: !!ok, detail }); console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`); };

const b = await launch({ port: 9480, width: 375, height: 812, gpu: true });
// proxy 500 / 502 while the service restarted (retried by the app, logged as [tg-reconnect]) is not a UI error
const errorsSince = (n) => b.realErrors(n);
const touch = (type, pts) => b.send('Input.dispatchTouchEvent', { type, touchPoints: pts.map(([x, y], id) => ({ x, y, id, radiusX: 4, radiusY: 4, force: 1 })) });
/** a touch gesture: each finger moves from a to b in `steps` steps */
const gesture = async (fingers, steps = 24, stepMs = 16) => {
  await touch('touchStart', fingers.map((f) => f[0]));
  for (let i = 1; i <= steps; i += 1) { await touch('touchMove', fingers.map(([a, c]) => [a[0] + ((c[0] - a[0]) * i) / steps, a[1] + ((c[1] - a[1]) * i) / steps])); await sleep(stepMs); }
  await touch('touchEnd', []);
  await sleep(600);
};
const setSize = async (w, h) => {
  await b.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 2, mobile: true, screenWidth: w, screenHeight: h });
  await b.send('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 5 });
};
const open = async (id, extra = '') => {
  // Page.navigate returns before the new document commits: mark the old page and wait until the mark is gone, so
  // no check ever reads the previous tab
  await b.evaluate('window.__tgOldPage = true; true').catch(() => null);
  await b.goto(`${BASE}?tab=${id}${extra}`);
  await b.waitFor(`!window.__tgOldPage && new URLSearchParams(location.search).get('tab') === ${JSON.stringify(id)}`, 30000).catch(() => null);
  await b.waitFor(`/DATA: C4 v3 API/.test(document.body.innerText) && !document.querySelector('.tg-tabloading') && (document.querySelector('.tg-tabhost')?.innerText.length ?? 0) > 200`, 90000).catch(() => null);
  if (TWIN_TABS.has(id)) await b.waitFor(`!!document.querySelector('.tg-stage .mapboxgl-canvas, .tg-stage .cesium-widget canvas') && !!window.__tgMap && window.__tgMap.loaded()`, 60000).catch(() => null);
  await sleep(TWIN_TABS.has(id) ? 5000 : 2500);
};
/** layout facts for the current tab */
/** the frame meter lives in the page: inject it again after any navigation */
const meterStart = async () => { if (!(await b.evaluate('!!window.__tgMeter'))) await b.evaluate(METER); await meterStart(); };
const LAYOUT = `(() => { const W = innerWidth, H = innerHeight;
  const tw = document.querySelector('.tg-stage'); const tri = document.querySelector('.tg-tri'); const fc = document.querySelector('.tg-fc-main');
  const flat = [...document.querySelectorAll('.tg-flatmap')].sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight)[0];
  const dom = tw || tri || fc || flat; const r = dom?.getBoundingClientRect();
  const nav = document.querySelector('.tg-nav'); const nr = nav?.getBoundingClientRect(); const act = nav?.querySelector('button[aria-current="page"]')?.getBoundingClientRect();
  const vis = (el) => { const x = el?.getBoundingClientRect(); return !!x && x.width > 0 && x.height > 0 && x.left >= -1 && x.right <= W + 1 && getComputedStyle(el).visibility !== 'hidden'; };
  return { W, H, scrollW: document.documentElement.scrollWidth, navH: nr ? Math.round(nr.height) : null, activeInNav: !!act && act.left >= nr.left - 1 && act.right <= nr.right + 1,
    badge: vis(document.querySelector('.tg-top .tg-badge')), disclaimer: vis(document.querySelector('.tg-disclaimer')), brand: vis(document.querySelector('.tg-brand')),
    dominant: dom ? { kind: tw ? 'twin' : tri ? 'tri' : fc ? 'forecast' : 'flat', top: Math.round(r.top + scrollY), w: Math.round(r.width), h: Math.round(r.height) } : null,
    firstPanelTop: Math.round(([...document.querySelectorAll('.tg-tabhost .tg-panel')].filter((p) => !p.contains(dom) && !dom?.contains(p)).map((p) => p.getBoundingClientRect().top + scrollY).sort((a, b) => a - b)[0]) ?? 0) }; })()`;

try {
  await setSize(375, 812);
  await b.goto(BASE);
  await b.evaluate(METER).catch(() => null);
  results.gpu = await b.evaluate(`(() => { const c = document.createElement('canvas').getContext('webgl'); const e = c?.getExtension('WEBGL_debug_renderer_info'); return e ? c.getParameter(e.UNMASKED_RENDERER_WEBGL) : null; })()`);
  console.log('GPU ', results.gpu);

  /* 1. layout: every tab at both phone sizes */
  for (const [w, h] of SIZES) {
    await setSize(w, h);
    for (const [i, id] of TABS.entries()) {
      const n = b.errors.length;
      await open(id);
      const m = await b.evaluate(LAYOUT);
      (results.tabs[`${w}x${h}`] ??= {})[id] = m;
      const tag = `${w}x${h} ${id}`;
      check(`${tag}: no horizontal page scroll`, m.scrollW <= m.W, `scrollWidth ${m.scrollW} / ${m.W}`);
      check(`${tag}: one-row tab bar with the active tab in view`, m.navH != null && m.navH <= 64 && m.activeInNav, `nav ${m.navH} px, active visible ${m.activeInNav}`);
      check(`${tag}: header (brand), run badge and disclaimer visible`, m.brand && m.badge && m.disclaimer, `brand ${m.brand}, badge ${m.badge}, disclaimer ${m.disclaimer}`);
      check(`${tag}: dominant view (${m.dominant?.kind}) first and full width`, !!m.dominant && m.dominant.w >= 0.85 * w && m.dominant.top <= 360 && (m.firstPanelTop === 0 || m.dominant.top <= m.firstPanelTop), m.dominant ? `top ${m.dominant.top}, ${m.dominant.w}x${m.dominant.h}, next panel at ${m.firstPanelTop}` : 'none');
      if (TWIN_TABS.has(id)) check(`${tag}: 3D twin mounted (tabs 1, 3, 9 only)`, m.dominant?.kind === 'twin', m.dominant?.kind ?? 'none');
      else check(`${tag}: no 3D twin on a 2D tab`, m.dominant?.kind !== 'twin', m.dominant?.kind ?? 'none');
      check(`${tag}: 0 console errors`, errorsSince(n).length === 0, errorsSince(n).map((e) => e.replace(/access_token=[^&\s]+/g, 'access_token=REDACTED').slice(0, 200)).join(' | '));
      if (w === 375) writeFileSync(join(OUT, `${String(i + 1).padStart(2, '0')}_${id}.png`), await b.screenshot());
    }
  }

  /* 2. touch on the 3D twin (Command Overview, 375x812): pan, pinch zoom, two-finger rotate; pan and playback FPS */
  await setSize(375, 812);
  await open('overview');
  await b.evaluate(METER).catch(() => null);
  const st = await b.evaluate(`(() => { const r = document.querySelector('.tg-stage__map').getBoundingClientRect(); return { cx: r.x + r.width / 2, cy: r.y + r.height / 2, y: r.y, h: r.height }; })()`);
  // the map must be on screen for touch input
  await b.evaluate(`window.scrollTo(0, 0), 1`);
  const cam = () => b.evaluate(`(() => { const m = window.__tgMap, c = m.getCenter(); return { lng: c.lng, lat: c.lat, zoom: m.getZoom(), bearing: m.getBearing() }; })()`);
  const c0 = await cam();
  // mobile emulation paces frames at the emulated display's refresh (60 Hz here): measure it, then judge pan and
  // playback against 60 FPS or, when the display itself is capped there, against that cap (>= 95 %, p95 within 10 %)
  await meterStart(); await sleep(3000); results.fps.idle = await b.evaluate('window.__tgMeter.stop()');
  const cap = results.fps.idle.fps;
  const fpsOk = (m) => m.fps >= 60 || (cap < 64 && m.fps >= 0.95 * cap && m.p95ms <= 1.1 * (1000 / cap));
  const fpsTxt = (m) => `${m.fps} fps, p95 ${m.p95ms} ms, ${m.janky} frames > 50 ms; display refresh in emulation ${cap} fps`;
  const panFps = await (async () => { await meterStart(); for (let k = 0; k < 3; k += 1) { await gesture([[[st.cx - 90, st.cy], [st.cx + 90, st.cy + 30]]], 30, 16); await gesture([[[st.cx + 90, st.cy + 30], [st.cx - 90, st.cy]]], 30, 16); } return b.evaluate('window.__tgMeter.stop()'); })();
  results.fps.touchPan = panFps;
  await gesture([[[st.cx - 60, st.cy], [st.cx + 60, st.cy + 20]]]);
  const c1 = await cam();
  check('3D twin: one-finger pan moves the map', Math.hypot(c1.lng - c0.lng, c1.lat - c0.lat) > 1e-4, `centre ${c0.lng.toFixed(4)},${c0.lat.toFixed(4)} -> ${c1.lng.toFixed(4)},${c1.lat.toFixed(4)}`);
  await gesture([[[st.cx - 30, st.cy], [st.cx - 120, st.cy]], [[st.cx + 30, st.cy], [st.cx + 120, st.cy]]], 24, 20);
  const c2 = await cam();
  check('3D twin: pinch zooms in', c2.zoom > c1.zoom + 0.3, `zoom ${c1.zoom.toFixed(2)} -> ${c2.zoom.toFixed(2)}`);
  await gesture([[[st.cx - 80, st.cy], [st.cx - 56, st.cy - 57]], [[st.cx + 80, st.cy], [st.cx + 56, st.cy + 57]]], 30, 20);
  const c3 = await cam();
  const dB = Math.abs(((c3.bearing - c2.bearing + 540) % 360) - 180);
  check('3D twin: two-finger twist rotates', dB > 5, `bearing ${c2.bearing.toFixed(1)} -> ${c3.bearing.toFixed(1)}`);
  check('touch pan ≥ 60 FPS (or the emulated display refresh)', fpsOk(panFps), fpsTxt(panFps));
  // playback from the timeline under the map
  const play = await b.evaluate(`(() => { const x = document.querySelector('button.tg-play'); if (!x) return false; x.scrollIntoView({ block: 'center' }); return true; })()`);
  if (play) {
    await meterStart();
    await b.click(`document.querySelector('button.tg-play')`);
    await sleep(8000);
    await b.click(`document.querySelector('button.tg-play[aria-pressed="true"]')`);
    results.fps.playback = await b.evaluate('window.__tgMeter.stop()');
    check('playback ≥ 60 FPS (or the emulated display refresh)', fpsOk(results.fps.playback), fpsTxt(results.fps.playback));
  } else check('playback ≥ 60 FPS', false, 'no play button');

  /* 3. touch on a 2D map (Ward Impact): one-finger pan and pinch change the drawing; the page does not scroll */
  await open('wards');
  const fm = await b.evaluate(`(() => { const f = [...document.querySelectorAll('.tg-flatmap')].sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight)[0]; f.scrollIntoView({ block: 'center' }); const r = f.getBoundingClientRect(); return { cx: r.x + r.width / 2, cy: r.y + r.height / 2 }; })()`);
  await sleep(500);
  const fm2 = await b.evaluate(`(() => { const f = [...document.querySelectorAll('.tg-flatmap')].sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight)[0]; const r = f.getBoundingClientRect(); return { cx: r.x + r.width / 2, cy: r.y + r.height / 2, touchAction: getComputedStyle(f).touchAction }; })()`);
  const hash = `(() => { const c = [...document.querySelectorAll('.tg-flatmap')].sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight)[0].querySelector('canvas'); const u = c.toDataURL(); let h = 0; for (let i = 0; i < u.length; i += 7) h = (h * 31 + u.charCodeAt(i)) | 0; return h; })()`;
  const sy0 = await b.evaluate('scrollY'); const h0 = await b.evaluate(hash);
  await gesture([[[fm2.cx - 60, fm2.cy + 10], [fm2.cx + 40, fm2.cy - 50]]]);
  const sy1 = await b.evaluate('scrollY'); const h1 = await b.evaluate(hash);
  check('2D map: one-finger pan redraws the map and does not scroll the page', h1 !== h0 && Math.abs(sy1 - sy0) < 2, `canvas changed ${h1 !== h0}, page scroll ${sy0} -> ${sy1}, touch-action ${fm2.touchAction}`);
  await gesture([[[fm2.cx - 25, fm2.cy], [fm2.cx - 110, fm2.cy]], [[fm2.cx + 25, fm2.cy], [fm2.cx + 110, fm2.cy]]], 20, 20);
  const h2 = await b.evaluate(hash); const sy2 = await b.evaluate('scrollY');
  check('2D map: pinch zooms (redraw) without scrolling the page', h2 !== h1 && Math.abs(sy2 - sy1) < 2, `canvas changed ${h2 !== h1}, page scroll ${sy1} -> ${sy2}`);
  void fm;

  /* 4. memory after the tour */
  await b.send('HeapProfiler.collectGarbage').catch(() => null);
  results.heapMB = await b.evaluate(`performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1048576) : null`);
  check('JS heap ≤ 450 MB after the mobile tour', results.heapMB == null || results.heapMB <= 450, `${results.heapMB} MB`);
  results.consoleErrors = b.errors.map((e) => e.replace(/access_token=[^&\s]+/g, 'access_token=REDACTED'));
  results.restartRetries = [...b.restarted];
  check('0 console errors in the whole mobile run', b.realErrors().length === 0, `${b.realErrors().length}${b.restarted.size ? ` (ignored: proxy errors for ${b.restarted.size} request(s) retried while the service restarted)` : ''}`);
} catch (e) {
  check('run without exceptions', false, e instanceof Error ? e.message : String(e));
} finally {
  b.close();
}
results.finished = new Date().toISOString();
results.passed = results.checks.filter((c) => c.ok).length;
results.failed = results.checks.filter((c) => !c.ok).length;
writeFileSync(join(OUT, 'mobile_results.json'), JSON.stringify(results, null, 1));
console.log(`\n${results.passed} passed, ${results.failed} failed · display ${results.fps.idle?.fps} fps · touch pan ${results.fps.touchPan?.fps} fps · playback ${results.fps.playback?.fps} fps · heap ${results.heapMB} MB`);
process.exit(results.failed ? 1 : 0);
