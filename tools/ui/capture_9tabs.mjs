// B72: capture all nine tabs at 1920x1080 (real GPU headless Chrome) and report per tab whether the 3D twin is
// mounted and how many console errors appeared.
// Usage: node tools/ui/capture_9tabs.mjs [baseUrl] [outDir] [query]   (TG_GPU=nvidia|intel pins the adapter)
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch, sleep } from './cdp.mjs';

const BASE = process.argv[2] ?? 'http://localhost:5173/';
const OUT = resolve(process.argv[3] ?? 'docs/ui/screenshots/b72_9tabs');
const QUERY = process.argv[4] ?? '';
export const TABS9 = [
  ['overview', 'Command Overview'], ['forecast', 'Live Forecast & Weather'], ['simulation', 'Flood Simulation'], ['wards', 'Ward Impact'],
  ['routing', 'Road Network & Routing'], ['emergency', 'Emergency & Shelters'], ['what-if', 'What-if Scenario Lab'], ['reservoirs', 'Reservoirs & Rivers'],
  ['twin', 'Digital Twin Studio & Data'],
];
mkdirSync(OUT, { recursive: true });
const b = await launch({ port: 9401, width: 1920, height: 1080, gpu: true });
const out = [];
try {
  for (const [i, [id, label]] of TABS9.entries()) {
    const e0 = b.errors.length;
    await b.goto(`${BASE}?tab=${id}${QUERY ? `&${QUERY}` : ''}`);
    await sleep(id === 'overview' || id === 'simulation' || id === 'twin' ? 14000 : 8000);
    const info = await b.evaluate(`(() => ({ twin: !!document.querySelector('.tg-stage .mapboxgl-canvas, .tg-stage .cesium-widget canvas'), flat: document.querySelectorAll('.tg-flatmap').length, active: document.querySelector('.tg-nav button[aria-current="page"]')?.getAttribute('aria-label') }))()`);
    const name = `${String(i + 1).padStart(2, '0')}_${id}`;
    writeFileSync(join(OUT, `${name}.png`), await b.screenshot());
    out.push({ tab: id, label, ...info, consoleErrors: b.errors.slice(e0).map((x) => x.replace(/access_token=[^&\s]+/g, 'access_token=REDACTED').slice(0, 300)) });
    console.log(name, JSON.stringify(info), `errors ${b.errors.length - e0}`);
  }
  writeFileSync(join(OUT, 'capture.json'), JSON.stringify(out, null, 1));
} finally {
  b.close();
}
