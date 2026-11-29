// B82: the TGR1 road-state parser (roads.bin) and the line-only MVT decoder for the citywide road tiles, on hand-built
// payloads (no network): header, padding, an odd edge count (unaligned uint16 depths), null depths; MVT ids, classes,
// zigzag deltas and the tile -> lon/lat transform.
import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const frontendRoot = path.join(root, 'frontend');
const require = createRequire(path.join(frontendRoot, 'package.json'));
const { createServer } = require('vite');
const viteFor = () => createServer({ configFile: path.join(frontendRoot, 'vite.config.ts'), root: frontendRoot, appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false, watch: { ignored: () => true } }, envDir: path.join(frontendRoot, 'node_modules/.tg-test-env') });

function tgr1(states, depths, extra = {}) {
  const header = new TextEncoder().encode(JSON.stringify({ format: 'TGR1', network_version: 'cma_drive_v1', edge_count: states.length, run_id: 'sim-x', frame_index: 50, valid_time_utc: null, depth_nodata: 65535, ...extra }));
  const s0 = Math.ceil((12 + header.length) / 8) * 8;
  const buf = new Uint8Array(s0 + states.length * 3);
  buf.set([84, 71, 82, 49, 1, 0, 0, 0]);
  new DataView(buf.buffer).setUint32(8, header.length, true);
  buf.set(header, 12);
  buf.set(states, s0);
  depths.forEach((d, i) => { buf[s0 + states.length + 2 * i] = d & 255; buf[s0 + states.length + 2 * i + 1] = d >> 8; });
  return buf.buffer;
}

test('B82 parseTgr1: header, padded state block, unaligned uint16 depths, null depth', async () => {
  const vite = await viteFor();
  try {
    const { parseTgr1, countStates } = await vite.ssrLoadModule('/src/ui/api/tgr1.ts');
    const states = [0, 1, 2, 3, 1]; // odd count: depth_cm starts at an odd offset
    const r = parseTgr1(tgr1(states, [0, 412, 65535, 7, 300], { counts: { ASSESSED_PASSABLE: 1, ASSESSED_BLOCKED: 2, UNKNOWN: 1, NOT_IN_RUN_DOMAIN: 1 } }));
    assert.equal(r.header.edge_count, 5);
    assert.equal(r.header.network_version, 'cma_drive_v1');
    assert.deepEqual([...r.state], states);
    assert.deepEqual([...r.depthCm], [0, 412, 65535, 7, 300]);
    assert.deepEqual(countStates(r.state), [1, 2, 1, 1]);
    assert.deepEqual(countStates(r.state), [r.header.counts.ASSESSED_PASSABLE, r.header.counts.ASSESSED_BLOCKED, r.header.counts.UNKNOWN, r.header.counts.NOT_IN_RUN_DOMAIN]);
    assert.throws(() => parseTgr1(new Uint8Array([1, 2, 3, 4, 1, 0, 0, 0, 0, 0, 0, 0]).buffer), /not a TGR1/);
    assert.throws(() => parseTgr1(tgr1(states, [0, 0, 0, 0, 0]).slice(0, 40)), /truncated|TGR1/);
  } finally { await vite.close(); }
});

/* a minimal protobuf writer for the MVT test tile */
const varint = (n) => { const o = []; do { let b = n % 128; n = Math.floor(n / 128); if (n > 0) b |= 128; o.push(b); } while (n > 0); return o; };
const key = (f, w) => varint(f * 8 + w);
const bytes = (f, arr) => [...key(f, 2), ...varint(arr.length), ...arr];
const str = (f, s) => bytes(f, [...new TextEncoder().encode(s)]);
const zig = (n) => (n < 0 ? -2 * n - 1 : 2 * n);
const packed = (f, ns) => bytes(f, ns.flatMap(varint));
function line(id, cls, pts) {
  // MoveTo 1, LineTo (n-1), zigzag deltas
  const g = [1 | (1 << 3), zig(pts[0][0]), zig(pts[0][1]), 2 | ((pts.length - 1) << 3)];
  for (let i = 1; i < pts.length; i += 1) g.push(zig(pts[i][0] - pts[i - 1][0]), zig(pts[i][1] - pts[i - 1][1]));
  return bytes(2, [...key(1, 0), ...varint(id), ...packed(2, [0, cls]), ...key(3, 0), ...varint(2), ...packed(4, g)]);
}
const value = (n) => bytes(4, [...key(5, 0), ...varint(n)]);

test('B82 decodeRoadTile: ids, classes, deltas and tile -> lon/lat', async () => {
  const vite = await viteFor();
  try {
    const { decodeRoadTile, tilesFor } = await vite.ssrLoadModule('/src/ui/product/mvt.ts');
    // layer "roads", key road_class_index, values [0: 7, 1: 10]; edge 123456 (2 points) and edge 9 (3 points)
    const layer = [...key(15, 0), ...varint(2), ...str(1, 'roads'), ...line(123456, 0, [[0, 0], [4096, 4096]]), ...line(9, 1, [[2048, 0], [2048, 1024], [1024, 1024]]), ...str(3, 'road_class_index'), ...value(7), ...value(10), ...key(5, 0), ...varint(4096)];
    const other = [...str(1, 'buildings'), ...key(5, 0), ...varint(4096)];
    const tile = new Uint8Array([...bytes(3, other), ...bytes(3, layer)]);
    const z = 13, x = 5922, y = 3796;
    const t = decodeRoadTile(tile, z, x, y);
    assert.deepEqual([...t.partEdge], [123456, 9]);
    assert.deepEqual([...t.partCls], [7, 10]);
    assert.deepEqual([...t.partStart], [0, 2, 5]);
    const lon = (px) => ((x + px / 4096) / 2 ** z) * 360 - 180;
    const lat = (py) => { const m = Math.PI * (1 - (2 * (y + py / 4096)) / 2 ** z); return (Math.atan(Math.sinh(m)) * 180) / Math.PI; };
    const near = (a, b) => Math.abs(a - b) < 1e-5;
    assert.ok(near(t.coords[0], lon(0)) && near(t.coords[1], lat(0)), 'first point = tile NW corner');
    assert.ok(near(t.coords[2], lon(4096)) && near(t.coords[3], lat(4096)), 'second point = tile SE corner');
    assert.ok(near(t.coords[8], lon(1024)) && near(t.coords[9], lat(1024)), 'delta-decoded third point of edge 9');
    // this tile is in Chennai (about 80.2 E, 13.07 N)
    assert.ok(t.coords[0] > 80 && t.coords[0] < 80.4 && t.coords[1] > 12.8 && t.coords[1] < 13.3);
    // tiles covering a box contain the box's corners
    const cover = tilesFor([80.2, 13.0, 80.3, 13.1], 13);
    assert.ok(cover.some(([, a, b]) => a === x && b === y));
  } finally { await vite.close(); }
});
