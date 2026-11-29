import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const frontendRoot = path.join(root, 'frontend');
const require = createRequire(path.join(frontendRoot, 'package.json'));
const { createServer } = require('vite');

const frames = (n, start = '2015-11-30T00:00:00Z') => Array.from({ length: n }, (_, i) => ({ index: i, valid_time_utc: new Date(Date.parse(start) + i * 1800000).toISOString(), elapsed_minutes: i * 30 }));
const run = (id, state, request, created, n = 49) => ({ run_id: id, state, mode: request.mode, request, source_mode: 'SIMULATED', label: 'Chennai floods, Dec 2015', created_at: created, frames: frames(n), frame_interval_minutes: 30, provenance: { engine_version: 'x', run_id: id, inputs: [] } });

test('runs are labelled by resolution, sorted citywide first, and focus runs get a citywide context run', async () => {
  const vite = await createServer({ configFile: path.join(frontendRoot, 'vite.config.ts'), root: frontendRoot, appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false, watch: { ignored: () => true } }, envDir: path.join(frontendRoot, 'node_modules/.tg-test-env') });
  try {
    const R = await vite.ssrLoadModule('/src/ui/product/runs.ts');
    const focus = run('evt-20261110T042654Z-52149f5f', 'completed', { mode: 'event', event_key: '2015-12-01', duration_hours: 24, resolution: 'focus', focus_area: 'VELACHERY' }, '2026-11-10T04:26:54Z');
    const city48 = run('evt-20261108T152128Z-59eba744', 'completed', { mode: 'event', event_key: '2015-12-01', duration_hours: 48, resolution: 'citywide' }, '2026-11-08T15:21:28Z', 97);
    const city6 = run('evt-20261108T092757Z-95df136d', 'completed', { mode: 'event', event_key: '2015-12-01', duration_hours: 6, resolution: 'citywide' }, '2026-11-08T09:27:57Z', 13);
    const other = run('evt-20261108T150215Z-4f19092b', 'completed', { mode: 'event', event_key: '2023-12-03', duration_hours: 48, resolution: 'citywide' }, '2026-11-08T15:02:15Z', 97);
    const failed = run('sim-20261108T152438Z-54e95bb8', 'failed', { mode: 'custom', duration_hours: 6, resolution: 'citywide' }, '2026-11-11T00:00:00Z', 0);

    assert.equal(R.runTitle(city48), 'Chennai floods, Dec 2015 · citywide 120 m · 48 h');
    assert.equal(R.runTitle(focus), 'Velachery focus 30 m · Chennai floods, Dec 2015 · 24 h');
    assert.equal(R.isFocusRun(focus), true);
    assert.equal(R.isFocusRun(city48), false);

    const sorted = R.sortRuns([failed, focus, city6, city48, other]).map((r) => r.run_id);
    assert.deepEqual(sorted, [city48.run_id, other.run_id, city6.run_id, focus.run_id, failed.run_id], 'completed citywide (newest first), then focus, then failed');

    assert.equal(R.contextRunFor(focus, [focus, city6, city48, other])?.run_id, city48.run_id, 'same event, covers the focus duration');
    assert.equal(R.contextRunFor(city48, [focus, city48]), null, 'citywide runs need no context');
    assert.equal(R.nearestFrameByTime(city48, '2015-12-01T00:00:00Z'), 48);
  } finally {
    await vite.close();
  }
});

test('B75 run catalogue: today live forecast + members, one canonical run per past flood, recent scenarios only', async () => {
  const vite = await createServer({ configFile: path.join(frontendRoot, 'vite.config.ts'), root: frontendRoot, appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false, watch: { ignored: () => true } }, envDir: path.join(frontendRoot, 'node_modules/.tg-test-env') });
  try {
    const R = await vite.ssrLoadModule('/src/ui/product/runs.ts');
    const mk = (id, kind, extra = {}) => ({ run_id: id, state: 'completed', run_kind: kind, mode: 'event', request: { mode: 'event', resolution: 'citywide' }, created_at: '2026-11-10T00:00:00Z', frames: [], ...extra });
    const g = (cell, v) => ({ grid: { cell_size_m: cell, grid_version: v } });
    const runs = [
      mk('sim-live-new', 'LIVE_FORECAST', { created_at: '2026-11-20T06:00:00Z', ...g(30, 'v2') }),
      mk('sim-live-old', 'LIVE_FORECAST', { created_at: '2026-11-19T06:00:00Z', ...g(30, 'v2') }),
      mk('sim-member', 'LIVE_FORECAST', { created_at: '2026-11-20T06:05:00Z', ...g(60, null) }),
      mk('evt-2015-120', 'REPLAY', { request: { mode: 'event', event_key: '2015-12-01', resolution: 'citywide' }, ...g(120, null) }),
      mk('evt-2015-30v2', 'REPLAY', { request: { mode: 'event', event_key: '2015-12-01', resolution: 'citywide' }, ...g(30, 'v2') }),
      mk('evt-2015-30v1', 'REPLAY', { request: { mode: 'event', event_key: '2015-12-01', resolution: 'citywide' }, ...g(30, null) }),
      mk('evt-2015-focus', 'REPLAY', { request: { mode: 'event', event_key: '2015-12-01', resolution: 'focus', focus_area: 'VELACHERY' }, ...g(30, null) }),
      mk('evt-2021', 'REPLAY', { request: { mode: 'event', event_key: '2021-11-11', resolution: 'citywide' }, ...g(120, null) }),
      mk('evt-2021-failed', 'REPLAY', { state: 'failed', request: { mode: 'event', event_key: '2021-11-11', resolution: 'citywide' } }),
      mk('evt-2023', 'REPLAY', { request: { mode: 'event', event_key: '2023-12-03', resolution: 'citywide' }, ...g(120, null) }),
      mk('whatif-1', 'WHAT_IF', { created_at: '2026-11-11T03:00:00Z', ...g(120, null) }),
      mk('custom-failed', 'CUSTOM', { state: 'failed' }),
    ];
    const live = { latest: { run_id: 'sim-live-new', members: [{ role: 'driest', model: 'icon_global', label: 'DWD ICON Global', cell_size_m: 60, state: 'completed', run_id: 'sim-member' }] } };
    const cat = R.runCatalogue(runs, 'sim-live-new', live, null, Date.parse('2026-11-11T12:00:00Z'));
    assert.deepEqual(cat.live.map((r) => r.run_id), ['sim-live-new', 'sim-member'], 'today\'s live run and its member, no old live forecasts');
    assert.deepEqual(cat.events.map((e) => e.run.run_id), ['evt-2015-30v2', 'evt-2021', 'evt-2023'], 'one canonical run per past flood: finest grid, v2 preferred, no focus or failed runs');
    assert.deepEqual(cat.scenarios.map((r) => r.run_id), ['whatif-1'], 'completed scenarios only');
    assert.equal(R.runCatalogue(runs, 'sim-live-new', live, null, Date.parse('2026-11-13T00:00:00Z')).scenarios.length, 0, 'recent_user: last 24 h only (contract)');
    // B76: when the API serves view=catalogue, its roles and order are used as is
    const apiCat = { runs: [{ ...runs[4], catalogue_role: 'canonical_event', featured_label: 'Chennai floods · Dec 2015' }, { ...runs[0], catalogue_role: 'live_latest', featured_label: 'Live forecast · 11:30 IST' }, { ...runs[10], catalogue_role: 'recent_user' }], default_baseline_run_id: 'sim-live-new' };
    const c2 = R.runCatalogue(runs, 'sim-live-new', live, apiCat);
    assert.deepEqual([...c2.ids].sort(), ['evt-2015-30v2', 'sim-live-new', 'whatif-1']);
    assert.equal(R.catalogueLabel(runs[4], c2), 'Chennai floods · Dec 2015 · 30 m v2');
    assert.ok(!cat.ids.has('sim-live-old') && !cat.ids.has('evt-2015-120') && !cat.ids.has('evt-2015-focus'));
    assert.match(R.catalogueLabel(runs[2], cat), /^Live member · driest: DWD ICON Global/);
    assert.match(R.catalogueLabel(runs[4], cat), /^Chennai floods, Dec 2015 · 30 m v2$/);
  } finally {
    await vite.close();
  }
});

test('B80: stale what-if baselines (frames_available=false) are not picked when a viewable what-if exists', async () => {
  const vite = await createServer({ configFile: path.join(frontendRoot, 'vite.config.ts'), root: frontendRoot, appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false, watch: { ignored: () => true } }, envDir: path.join(frontendRoot, 'node_modules/.tg-test-env') });
  try {
    const R = await vite.ssrLoadModule('/src/ui/product/runs.ts');
    const live = (id, ok) => ({ ...run(id, 'completed', { mode: 'live' }, '2026-11-24T12:46:05Z'), run_kind: 'LIVE_FORECAST', frames_available: ok, frames_removed_reason: ok ? null : 'live_retention' });
    const wi = (id, base, pct, created) => ({ ...run(id, 'completed', { mode: 'what_if', what_if: { base_run_id: base, rainfall_scale_pct: pct } }, created), run_kind: 'WHAT_IF', frames_available: true, frames_removed_reason: null });
    const staleBase = live('sim-stale', false); const freshBase = live('sim-fresh', true);
    const staleWi = wi('whatif-new', 'sim-stale', 130, '2026-11-24T13:02:23Z');
    const okWi = wi('whatif-old', 'sim-fresh', 120, '2026-11-20T10:00:00Z');
    const all = [staleBase, freshBase, staleWi, okWi];
    assert.equal(R.framesOk(staleBase), false);
    assert.equal(R.framesOk(freshBase), true);
    assert.equal(R.framesOk({ ...freshBase, frames_available: undefined }), true, 'older API without the flag: assume frames exist');
    assert.equal(R.pickWhatIf([], [staleWi, okWi], all)?.run_id, 'whatif-old', 'prefers a what-if whose baseline still has frames');
    assert.equal(R.pickWhatIf([], [staleWi], all)?.run_id, 'whatif-new', 'with only stale ones, still shows one (summary comparison)');
    assert.equal(R.pickWhatIf([], [], all), null);
    assert.match(R.framesGoneText(staleBase, 'Baseline'), /cleared by the automatic clean-up \(only the newest 4 live forecasts keep them\)/);
    assert.equal(R.framesGoneText(freshBase, 'Baseline'), '');
    // Integrator rule: queued / running / failed runs also report frames_available=false, but with reason null
    const running = { ...freshBase, state: 'running', frames_available: false, frames_removed_reason: null };
    assert.equal(R.framesOk(running), false, 'requests are gated on frames_available');
    assert.doesNotMatch(R.framesGoneText(running, 'Baseline'), /clean-up/, 'the clean-up note only for live_retention');
    assert.match(R.framesGoneText(running, 'Baseline'), /running/);
  } finally {
    await vite.close();
  }
});
