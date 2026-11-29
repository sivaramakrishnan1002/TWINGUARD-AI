// B83: the overview's frame max depth / wet area use the API's full-resolution per-frame values (B78) when present,
// and fall back to the loaded raster (a labelled 1-in-N sample for 30 m citywide runs) only when they are null.
import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const frontendRoot = path.join(root, 'frontend');
const require = createRequire(path.join(frontendRoot, 'package.json'));
const { createServer } = require('vite');

const grid = (cell) => ({ crs: 'EPSG:32644', origin_x_m: 390000, origin_y_m: 1471620, cell_size_m: cell, rows: 2, cols: 2 });
/** a 2x2 sampled raster on 120 m cells (a 30 m run read with stride 4): max 1.2 m, 2 wet cells = 0.0288 km² */
const sampled = { run_id: 'evt-a', frame_index: 50, valid_time_utc: '2015-12-01T01:00:00Z', unit: 'm', layer: 'depth_mean', rows: 2, cols: 2, grid: grid(120), values: [[0, 1.2], [0.5, null]], max_value: 1.2, display_stride: 4 };
const run = (stats) => ({ run_id: 'evt-a', state: 'completed', mode: 'event', source_mode: 'SIMULATED', frames: [{ index: 49, valid_time_utc: '2015-12-01T00:30:00Z' }, { index: 50, valid_time_utc: '2015-12-01T01:00:00Z', ...stats }] });

test('B83 frameStats: true per-frame values when /v3 has them, labelled sample otherwise', async () => {
  const vite = await createServer({ configFile: path.join(frontendRoot, 'vite.config.ts'), root: frontendRoot, appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false, watch: { ignored: () => true } }, envDir: path.join(frontendRoot, 'node_modules/.tg-test-env') });
  try {
    const { frameStats } = await vite.ssrLoadModule('/src/ui/product/tabs.tsx');
    // B78 fields present: exact, regardless of the sampled raster (2015 frame 50 on :8000: 2.63 m, 155.5569 km²)
    const exact = frameStats(run({ max_depth_m: 2.63, wet_cells: 172841, wet_area_km2: 155.5569 }), 50, sampled);
    assert.deepEqual(exact, { max: 2.63, area: 155.5569, exact: true, stride: 1 });
    // null fields (cleared runs, user runs from before B78): the raster, flagged with its stride so the UI labels it
    const lower = frameStats(run({ max_depth_m: null, wet_cells: null, wet_area_km2: null }), 50, sampled);
    assert.equal(lower.exact, false);
    assert.equal(lower.stride, 4);
    assert.equal(lower.max, 1.2);
    assert.ok(Math.abs(lower.area - 0.03) < 0.006, `sampled area ${lower.area}`);
    // an older API without the fields behaves like null
    assert.equal(frameStats(run({}), 50, sampled).exact, false);
    // half the fields is not enough to claim exact values
    assert.equal(frameStats(run({ max_depth_m: 2.63, wet_area_km2: null }), 50, sampled).exact, false);
    // a frame the run does not list, and no raster: nothing is invented
    assert.deepEqual(frameStats(run({ max_depth_m: 2.63, wet_area_km2: 155.5569 }), 7, null), { max: null, area: null, exact: false, stride: 1 });
  } finally {
    await vite.close();
  }
});
