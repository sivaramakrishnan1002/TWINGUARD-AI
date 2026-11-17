import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const frontendRoot = path.join(root, 'frontend');
const require = createRequire(path.join(frontendRoot, 'package.json'));
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createServer } = require('vite');
const server = () => createServer({ configFile: path.join(frontendRoot, 'vite.config.ts'), root: frontendRoot, appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false, watch: { ignored: () => true } }, envDir: path.join(frontendRoot, 'node_modules/.tg-test-env') });

// C4 v3 LiveForecastSpread example (docs/api/ai-service.yaml) with the three B66 models
const spread = (agreement, totals) => ({
  window_utc: ['2026-11-17T04:00:00Z', '2026-11-20T04:00:00Z'], horizon_hours: 72, driving_model: 'ecmwf_ifs', driving_label: 'ECMWF IFS HRES', agreement, source_mode: 'MODEL_FORECAST', disclaimer: 'Model forecast — not an official warning',
  models: [
    { model: 'ecmwf_ifs', label: 'ECMWF IFS HRES', status: 'ok', domain_mean_total_mm: totals[0], domain_max_hourly_mm: 21.4, used_by_run: true },
    { model: 'ukmo_global_deterministic_10km', label: 'UK Met Office Global 10 km', status: totals[1] == null ? 'excluded' : 'ok', reason: totals[1] == null ? 'no data for the window' : null, domain_mean_total_mm: totals[1], domain_max_hourly_mm: 6.1, used_by_run: false },
    { model: 'icon_global', label: 'DWD ICON Global', status: 'ok', domain_mean_total_mm: totals[2], domain_max_hourly_mm: 0.2, used_by_run: false },
  ],
});
const liveRun = (s, members = null) => ({ run_id: 'sim-20261117T121617Z-0a1b2c3d', run_kind: 'LIVE_FORECAST', state: 'completed', mode: 'live', source_mode: 'SIMULATED', created_at: '2026-11-17T12:16:17Z', frames: [], provenance: { inputs: [] }, live: { cycle: 'scheduled', forecast_spread: s, members } });

test('B67 spread sentence: disagree names every model and where the driving model sits', async () => {
  const vite = await server();
  try {
    const F = await vite.ssrLoadModule('/src/ui/product/ForecastSpread.tsx');
    const s = F.spreadSentence(spread('disagree', [148.2, 38, 0.4]));
    assert.equal(s.headline, 'Forecast models disagree: ECMWF 148 mm, UK Met Office 38 mm, ICON 0.4 mm.');
    assert.equal(s.detail, 'This run uses the wettest model (ECMWF).');
    assert.equal(s.position, 'wettest');
    const a = F.spreadSentence(spread('agree', [12, null, 9.5]));
    assert.equal(a.headline, 'Forecast models agree: ECMWF 12 mm, UK Met Office (unavailable), ICON 9.5 mm.');
    assert.equal(F.modelShort({ model: 'x', label: 'UK Met Office Global 10 km' }), 'UK Met Office');
    const dry = F.spreadSentence(spread('agree', [0, 0, 0]));
    assert.equal(dry.detail, 'This run uses ECMWF.', 'all-dry cycle: no wettest / driest ranking');
    assert.equal(dry.position, null);
  } finally { await vite.close(); }
});

test('B67 banner: shown only for live runs with a spread; members listed with flooded area', async () => {
  const vite = await server();
  try {
    const F = await vite.ssrLoadModule('/src/ui/product/ForecastSpread.tsx');
    const members = [{ role: 'driest', model: 'icon_global', label: 'DWD ICON Global', cell_size_m: 60, state: 'completed', run_id: 'sim-20261117T122930Z-1c2d3e4f', domain_mean_total_mm: 0.4, summary: { flooded_area_km2: 0.3, max_depth_m: 0.21 } }, { role: 'median', model: 'ukmo_global_deterministic_10km', cell_size_m: 60, state: 'skipped', skipped_reason: 'cycle budget' }];
    const data = (run) => ({ run, runId: run?.run_id ?? '', live: null, setRunId: () => undefined });
    const html = renderToStaticMarkup(React.createElement(F.ForecastSpreadBanner, { data: data(liveRun(spread('disagree', [148.2, 38, 0.4]), members)) }));
    assert.match(html, /role="alert"/);
    assert.match(html, /data-agreement="disagree"/);
    assert.match(html, /Forecast models disagree: ECMWF 148 mm, UK Met Office 38 mm, ICON 0.4 mm\./);
    assert.match(html, /drives this run/);
    assert.match(html, /Driest · ICON 60 m.*0\.30 km² flooded · max 0\.21 m/);
    assert.match(html, /skipped: cycle budget/);
    const chip = renderToStaticMarkup(React.createElement(F.ForecastSpreadChip, { data: data(liveRun(spread('disagree', [148.2, 38, 0.4]))) }));
    assert.match(chip, />Models disagree</);
    assert.equal(renderToStaticMarkup(React.createElement(F.ForecastSpreadBanner, { data: data(liveRun(null)) })), '', 'no spread (before B66): no banner');
    const replay = { ...liveRun(spread('disagree', [148.2, 38, 0.4])), run_kind: 'REPLAY', mode: 'event' };
    assert.equal(renderToStaticMarkup(React.createElement(F.ForecastSpreadBanner, { data: data(replay) })), '', 'replay runs: no banner');
    assert.match(renderToStaticMarkup(React.createElement(F.ForecastSpreadBanner, { data: data(liveRun(spread('agree', [12, 10, 9]))) })), /role="note"[^>]*data-agreement="agree".*none for this cycle/);
  } finally { await vite.close(); }
});
