// B70 performance probe for the Mapbox 3D city (real GPU headless Chrome): first load to interactive, FPS (idle, pan,
// 30 m citywide playback, 30 m street-level playback, 7-tab tour with per-switch time), JS heap after the tour, and
// Chrome process RAM by process type (browser / renderer / GPU process; the GPU process RAM is the GPU-memory proxy).
// Usage: node tools/ui/perf_probe.mjs [baseUrl] [out.json] [tier]
//   tier: auto (default) | low | medium | high  -> stored as the manual Performance setting before load
//   TG_CHROME_ARGS="--use-adapter-luid=0,<low>" pins a GPU adapter (LUIDs under HKLM\SOFTWARE\Microsoft\DirectX).
import { execFileSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { launch, METER, sleep } from './cdp.mjs';

const BASE = process.argv[2] ?? 'http://localhost:5173/';
const OUT = process.argv[3];
const TIER = process.argv[4] ?? 'auto';
const RUN = process.env.TG_PERF_RUN ?? 'evt-20261116T122337Z-8844d4fa'; // Dec 2015, citywide 30 m v2
const TABS = ['Flood Simulation', 'Emergency Support', 'Road Routing', 'What-if Simulation', 'Reservoir Monitoring', 'Digital Twin (3D City)', 'Situation Overview'];

const b = await launch({ port: 9396, width: 1600, height: 1000, gpu: true, args: [...(process.env.TG_CHROME_ARGS ?? '').split(' ').filter(Boolean), ...(await import('./cdp.mjs')).gpuArgsFor(), '--enable-precise-memory-info'] });
const q = (s) => `document.querySelector(${JSON.stringify(s)})`;
const results = { base: BASE, tier: TIER, run: RUN, at: new Date().toISOString() };
/** Working set (MB) of this probe's Chrome process tree, by process type (browser / renderer / gpu-process / ...). */
function chromeRam(rootPid) {
  const ps = `$all = Get-CimInstance Win32_Process -Filter "Name='chrome.exe'"; $keep = @{ ${rootPid} = $true }; $grew = $true; while ($grew) { $grew = $false; foreach ($p in $all) { if (-not $keep.ContainsKey([int]$p.ProcessId) -and $keep.ContainsKey([int]$p.ParentProcessId)) { $keep[[int]$p.ProcessId] = $true; $grew = $true } } }; foreach ($p in $all) { if ($keep.ContainsKey([int]$p.ProcessId)) { $t = if ($p.CommandLine -match '--type=([a-z-]+)') { $Matches[1] } else { 'browser' }; '{0}|{1}' -f $t, $p.WorkingSetSize } }`;
  try {
    const out = execFileSync('powershell', ['-NoProfile', '-Command', ps], { encoding: 'utf8' });
    const by = {};
    for (const line of out.split(String.fromCharCode(10)).map((x) => x.trim()).filter(Boolean)) { const [t, ws] = line.split('|'); by[t] = (by[t] ?? 0) + Number(ws) / 1048576; }
    const r = Object.fromEntries(Object.entries(by).map(([k, v]) => [k, Math.round(v)]));
    r.total = Object.values(r).reduce((x, y) => x + y, 0);
    return r;
  } catch { return null; }
}
const measure = async (fn) => { await b.evaluate('window.__tgMeter.start(); true'); await fn(); return b.evaluate('window.__tgMeter.stop()'); };
const tierInfo = () => b.evaluate('window.__tgPerf ? window.__tgPerf.state() : null');
try {
  // manual tier before the first load (the app reads it from localStorage)
  await b.goto(`${BASE}?tab=overview`);
  await b.evaluate(`(() => { try { localStorage.setItem('tg-perf', ${JSON.stringify(TIER)}); } catch {} return 1; })()`);
  const t0 = Date.now();
  await b.goto(`${BASE}?tab=overview&run=${RUN}&frame=50`);
  await b.waitFor(`!!window.__tgMap && window.__tgMap.loaded() && !!window.__tgWater && window.__tgWater.frame === 50 && /Frame \\d+\\//.test(document.body.innerText)`, 120000);
  results.firstLoadToInteractiveMs = Date.now() - t0;
  await sleep(8000);
  await b.evaluate(METER);
  results.gpu = await b.evaluate(`(() => { const gl = document.createElement('canvas').getContext('webgl2'); const d = gl.getExtension('WEBGL_debug_renderer_info'); return gl.getParameter(d.UNMASKED_RENDERER_WEBGL); })()`);
  results.tierAtStart = await tierInfo();
  results.idle = await measure(() => sleep(5000));
  const r = await b.evaluate(`(() => { const x = (document.querySelector('.tg-stage .mapboxgl-canvas') || document.querySelector('.cesium-widget canvas')).getBoundingClientRect(); return { cx: x.x + x.width / 2, cy: x.y + x.height / 2 }; })()`);
  results.pan = await measure(async () => { for (let i = 0; i < 3; i += 1) { await b.drag(r.cx - 160, r.cy, r.cx + 160, r.cy + 40, 45, 16); await b.drag(r.cx + 160, r.cy + 40, r.cx - 160, r.cy, 45, 16); } });
  await sleep(2000);
  const frameNo = () => b.evaluate(`Number((document.body.innerText.match(/Frame (\\d+)\\//) || [])[1] || 0)`);
  let f0 = await frameNo();
  results.playback = await measure(async () => { await b.click(q('button.tg-play')); await sleep(10000); await b.click(q('button.tg-play[aria-pressed="true"]')); });
  results.playback.framesAdvanced = (await frameNo()) - f0;
  await b.evaluate(`window.__tgMap.jumpTo({ center: [80.2196, 12.9786], zoom: 15.4, pitch: 65, bearing: 28 }), 1`);
  await b.waitFor(`window.__tgWater && window.__tgWater.level === 0 && !window.__tgMap.isMoving()`, 30000).catch(() => null);
  await sleep(4000);
  f0 = await frameNo();
  results.street30 = await measure(async () => { await b.click(q('button.tg-play')); await sleep(8000); await b.click(q('button.tg-play[aria-pressed="true"]')); });
  results.street30.framesAdvanced = (await frameNo()) - f0;
  await b.evaluate(`window.__tgMap.jumpTo({ center: [80.225, 13.035], zoom: 11.3, pitch: 45, bearing: -12 }), 1`);
  await sleep(4000);
  const switches = [];
  results.tabSwitch = await measure(async () => {
    for (const label of TABS) {
      const ms = await b.evaluate(`(async () => { const t0 = performance.now(); [...document.querySelectorAll('.tg-nav button')].find((x) => x.getAttribute('aria-label') === ${'${'}JSON.stringify(label)${'}'}).click();
        for (let i = 0; i < 400; i += 1) { await new Promise((r) => requestAnimationFrame(r)); const c = document.querySelector('.tg-stage .mapboxgl-canvas') || document.querySelector('.cesium-widget canvas'); if (c && c.width > 300 && document.querySelector('.tg-nav button[aria-current="page"]')?.getAttribute('aria-label') === ${'${'}JSON.stringify(label)${'}'}) break; }
        await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))); return Math.round(performance.now() - t0); })()`.replaceAll('${JSON.stringify(label)}', JSON.stringify(label)));
      switches.push({ tab: label, ms });
      await sleep(3000);
    }
  });
  results.tabSwitch.switches = switches;
  results.tabSwitch.medianMs = [...switches].map((s) => s.ms).sort((a, c) => a - c)[Math.floor(switches.length / 2)];
  await sleep(3000);
  await b.send('HeapProfiler.collectGarbage').catch(() => null);
  await sleep(1500);
  results.jsHeapMB = await b.evaluate(`performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1048576) : null`);
  results.chromeRamMB = chromeRam(b.pid);
  results.tierAtEnd = await tierInfo();
  results.consoleErrors = b.errors.length;
  results.consoleErrorSamples = [...new Set(b.errors.map((e) => e.slice(0, 200)))].slice(0, 8);
  const fmt = (m) => m ? `${m.fps} fps (p95 ${m.p95ms} ms)` : '-';
  console.log(JSON.stringify({ gpu: results.gpu?.slice(0, 40), tier: TIER, load: results.firstLoadToInteractiveMs, idle: fmt(results.idle), pan: fmt(results.pan), playback: `${fmt(results.playback)} adv ${results.playback.framesAdvanced}`, street30: `${fmt(results.street30)} adv ${results.street30.framesAdvanced}`, tabs: `${fmt(results.tabSwitch)} median ${results.tabSwitch.medianMs} ms`, heapMB: results.jsHeapMB, ram: results.chromeRamMB, tierStart: results.tierAtStart, tierEnd: results.tierAtEnd, errors: results.consoleErrors }));
  if (OUT) writeFileSync(OUT, JSON.stringify(results, null, 1));
} finally {
  b.close();
}
