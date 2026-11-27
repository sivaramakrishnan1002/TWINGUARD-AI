// B72: capture all nine tabs at 1920x1080 (real GPU headless Chrome) and report per tab whether the 3D twin is
// mounted and how many console errors appeared.
// Usage: node tools/ui/capture_9tabs.mjs [baseUrl] [outDir] [query]   (TG_GPU=nvidia|intel pins the adapter)
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch, sleep } from './cdp.mjs';

const BASE = process.argv[2] ?? 'http://localhost:5173/';
const OUT = resolve(process.argv[3] ?? 'docs/ui/screenshots/b72_9tabs');
let QUERY = process.argv[4] ?? '';
export const TABS9 = [
  ['overview', 'Command Overview'], ['forecast', 'Live Forecast & Weather'], ['simulation', 'Flood Simulation'], ['wards', 'Ward Impact'],
  ['routing', 'Road Network & Routing'], ['emergency', 'Emergency & Shelters'], ['what-if', 'What-if Scenario Lab'], ['reservoirs', 'Reservoirs & Rivers'],
  ['twin', 'Digital Twin Studio & Data'],
];
mkdirSync(OUT, { recursive: true });
// B72: capture only against the live API (never a saved-results / connecting state)
const st = await fetch(`${BASE}api/ai/v3/live/status`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
if (!st?.latest) { console.error('capture: /v3/live/status has no latest live run (API down?): not capturing'); process.exit(2); }
// "peak": today's live run at its peak frame (the header stays LIVE FORECAST; real flooding on screen)
if (QUERY === 'peak') {
  const run = await fetch(`${BASE}api/ai/v3/simulations/${st.latest.run_id}`).then((r) => r.json());
  const pk = Date.parse(run.summary?.peak_time_utc ?? run.frames.at(-1).valid_time_utc);
  const f = run.frames.reduce((b, x) => (Math.abs(Date.parse(x.valid_time_utc) - pk) < Math.abs(Date.parse(b.valid_time_utc) - pk) ? x : b), run.frames[0]);
  QUERY = `frame=${f.index}`;
  console.log(`capture: live run ${run.run_id} at its peak frame ${f.index} (${f.valid_time_utc})`);
}
/** Per tab, an action before the shot (what a user would do to see the view filled). */
const ACTION = {
  reservoirs: `(() => { const x = [...document.querySelectorAll('button')].find((y) => /Fetch published snapshot/.test(y.textContent)); if (x) x.click(); return 1; })()`,
};
/** Per tab, what must be on screen before the shot (besides the live API chip and a rendered tab). */
const READY = {
  overview: `!!document.querySelector('.tg-risk--big') && !!document.querySelector('.tg-stage .mapboxgl-canvas, .tg-stage .cesium-widget canvas')`,
  forecast: `!!document.querySelector('.tg-modelcard, .tg-fc-main .tg-empty')`,
  simulation: `!!document.querySelector('.tg-stage .mapboxgl-canvas, .tg-stage .cesium-widget canvas') && /Frame \\d+\\//.test(document.body.innerText)`,
  wards: `document.querySelectorAll('.tg-table--rank tbody tr').length > 0`,
  routing: `!!document.querySelector('.tg-routecmp__card') || /no route|unreachable|unavailable/i.test(document.querySelector('.tg-status')?.textContent ?? '')`,
  emergency: `document.querySelectorAll('.tg-alerts--scroll .tg-alert').length > 0 || /No generated incidents/.test(document.body.innerText)`,
  'what-if': `document.querySelectorAll('.tg-tri figure').length === 3`,
  reservoirs: `document.querySelectorAll('.tg-rescards button').length > 0 || /Reservoir snapshot needs|Unavailable/.test(document.body.innerText)`,
  twin: `!!document.querySelector('.tg-stage .mapboxgl-canvas, .tg-stage .cesium-widget canvas')`,
};
const b = await launch({ port: 9401, width: 1920, height: 1080, gpu: true });
const out = [];
try {
  for (const [i, [id, label]] of TABS9.entries()) {
    const e0 = b.errors.length;
    await b.goto(`${BASE}?tab=${id}${QUERY ? `&${QUERY}` : ''}`);
    const ok = await b.waitFor(`/DATA: C4 v3 API/.test(document.body.innerText) && !document.querySelector('.tg-tabloading') && (document.querySelector('.tg-tabhost')?.innerText.length ?? 0) > 300 && (${READY[id]})`, 90000).then(() => true).catch(() => false);
    if (!ok) console.error(`capture: ${id} did not finish rendering in 90 s`);
    if (ACTION[id]) { await b.evaluate(ACTION[id]); await b.waitFor(`document.querySelectorAll('.tg-chart').length > 0 || /Unavailable/.test(document.body.innerText)`, 60000).catch(() => null); }
    await sleep(id === 'overview' || id === 'simulation' || id === 'twin' ? 9000 : 3000);
    const info = await b.evaluate(`(() => ({ badge: document.querySelector('.tg-top .tg-badge')?.textContent, twin: !!document.querySelector('.tg-stage .mapboxgl-canvas, .tg-stage .cesium-widget canvas'), flat: document.querySelectorAll('.tg-flatmap').length, active: document.querySelector('.tg-nav button[aria-current="page"]')?.getAttribute('aria-label') }))()`);
    const name = `${String(i + 1).padStart(2, '0')}_${id}`;
    writeFileSync(join(OUT, `${name}.png`), await b.screenshot());
    out.push({ tab: id, label, ...info, consoleErrors: b.errors.slice(e0).map((x) => x.replace(/access_token=[^&\s]+/g, 'access_token=REDACTED').slice(0, 300)) });
    console.log(name, JSON.stringify(info), `errors ${b.errors.length - e0}`);
  }
  writeFileSync(join(OUT, 'capture.json'), JSON.stringify(out, null, 1));
} finally {
  b.close();
}
