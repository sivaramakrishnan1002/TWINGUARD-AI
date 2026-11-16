import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const frontendRoot = path.join(root, 'frontend');
const require = createRequire(path.join(frontendRoot, 'package.json'));
const { createServer } = require('vite');
const server = () => createServer({ configFile: path.join(frontendRoot, 'vite.config.ts'), root: frontendRoot, appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false, watch: { ignored: () => true } }, envDir: path.join(frontendRoot, 'node_modules/.tg-test-env') });

/** TGV3 frame: magic, version 1, kind, reserved, header length, JSON header, zero padding to 8, payload. */
function tgv3(kind, header, payload) {
  const h = Buffer.from(JSON.stringify(header), 'utf8');
  let head = Buffer.concat([Buffer.from('TGV3'), Buffer.from([1, kind, 0, 0]), Buffer.alloc(4), h]);
  head.writeUInt32LE(h.length, 8);
  head = Buffer.concat([head, Buffer.alloc((8 - (head.length % 8)) % 8)]);
  const out = Buffer.concat([head, Buffer.from(payload.buffer, payload.byteOffset, payload.byteLength)]);
  return out.buffer.slice(out.byteOffset, out.byteOffset + out.byteLength);
}
const grid = { crs: 'EPSG:32644', origin_x_m: 390000, origin_y_m: 1471620, cell_size_m: 120, rows: 2, cols: 3 };

test('B60 TGV3: depth frames decode mm to metres; 65535 (outside) and 0 (dry) read as 0', async () => {
  const vite = await server();
  try {
    const { parseTgv3, tgvDepthMetres } = await vite.ssrLoadModule('/src/ui/twin/mapbox/tgv3.ts');
    const f = parseTgv3(tgv3(1, { format: 'TGV3', kind: 'depth', grid }, new Uint16Array([0, 150, 65535, 3000, 12410, 1])));
    assert.equal(f.kind, 1);
    assert.equal(f.offset % 8, 0, 'payload is 8-byte aligned');
    assert.deepEqual([...tgvDepthMetres(f)].map((v) => +v.toFixed(3)), [0, 0.15, 0, 3, 12.41, 0.001]);
    assert.throws(() => parseTgv3(new ArrayBuffer(16)), /not a TGV3/);
  } finally { await vite.close(); }
});

test('B60 client: 30 m grids read depth.bin every 4th cell and ask incidents from warning; 120 m stays JSON', async () => {
  const vite = await server();
  try {
    const { createHttpApi } = await vite.ssrLoadModule('/src/ui/api/client.ts');
    const big = { ...grid, cell_size_m: 30, rows: 1760, cols: 1370 };
    const runs = { big: { run_id: 'evt-20261115T062921Z-8b50c455', grid: big }, small: { run_id: 'evt-20261108T152128Z-59eba744', grid: { ...grid, rows: 440, cols: 343 } } };
    const calls = [];
    const api = createHttpApi(async (url) => {
      calls.push(String(url));
      const id = Object.values(runs).find((r) => String(url).includes(r.run_id));
      if (String(url).endsWith(`/simulations/${id.run_id}`)) return new Response(JSON.stringify({ ...id, state: 'completed', frames: [] }), { status: 200 });
      if (String(url).includes('/depth.bin')) return new Response(tgv3(1, { format: 'TGV3', kind: 'depth', valid_time_utc: '2015-12-01T01:00:00Z', grid }, new Uint16Array([0, 1500, 65535, 400, 0, 2250])), { status: 200 });
      if (String(url).includes('/incidents')) return new Response(JSON.stringify({ run_id: id.run_id, source_mode: 'SIMULATED', incidents: [] }), { status: 200 });
      return new Response(JSON.stringify({ run_id: id.run_id, rows: 1, cols: 1, grid, values: [[0.5]], max_value: 0.5 }), { status: 200 });
    });
    const d = await api.depth(runs.big.run_id, 50);
    assert.ok(calls.some((u) => u.includes('/depth.bin?frame_index=50&layer=depth_mean&stride=4')), calls.join(' | '));
    assert.deepEqual(d.values, [[0, 1.5, null], [0.4, 0, 2.25]]);
    assert.equal(d.max_value, 2.25);
    assert.equal(d.display_stride, 4);
    await api.incidents(runs.big.run_id, 50, 'watch');
    assert.ok(calls.some((u) => u.includes('/incidents?frame_index=50&min_severity=warning')));
    await api.depth(runs.small.run_id, 50);
    assert.ok(calls.some((u) => u.includes(`/simulations/${runs.small.run_id}/depth?frame_index=50`)), '120 m run keeps the JSON frame');
    await api.incidents(runs.small.run_id, 50, 'watch');
    assert.ok(calls.some((u) => u.includes(`${runs.small.run_id}/incidents?frame_index=50&min_severity=watch`)));
  } finally { await vite.close(); }
});

test('B60 grid version: 30 m citywide runs read grid.grid_version (stored runs without it are v1)', async () => {
  const vite = await server();
  try {
    const R = await vite.ssrLoadModule('/src/ui/product/runs.ts');
    const mk = (cell, extra = {}, request = { mode: 'event', resolution: 'citywide', cell_m: cell }) => ({ run_id: 'evt-20261115T062921Z-8b50c455', label: 'Chennai floods, Dec 2015', state: 'completed', request, grid: { ...grid, cell_size_m: cell, ...extra }, frames: [] });
    assert.equal(R.gridVersion(mk(30)), 'v1');
    assert.equal(R.gridVersion(mk(30, { grid_name: 'citywide_30m_v2', grid_version: 'v2' })), 'v2');
    assert.equal(R.gridVersion(mk(120)), null, '120 m runs have no 30 m grid version');
    assert.match(R.runTitle(mk(30, { grid_version: 'v2' })), /citywide 30 m v2/);
    assert.equal(R.gridVersionLabel('v2'), 'v2 (pit-filled)');
  } finally { await vite.close(); }
});
