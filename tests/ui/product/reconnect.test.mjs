// A proxy 500 / 502 while the service restarts (/v3/status unreachable too) is retried once with a "reconnecting"
// state; a 500 from a running service is returned as is; 503 (a real "unavailable") is never retried.
import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const frontendRoot = path.join(root, 'frontend');
const require = createRequire(path.join(frontendRoot, 'package.json'));
const { createServer } = require('vite');

/** a scripted fetch: each call takes the next answer for its path kind (status probe vs other requests) */
function fakeFetch(script) {
  const calls = [];
  const f = async (input) => {
    const url = String(input);
    calls.push(url);
    const kind = /\/v3\/status/.test(url) ? 'status' : 'api';
    const next = script[kind].shift();
    if (next === 'down') throw new TypeError('Failed to fetch');
    return new Response(next === 200 ? '{"status":"found"}' : '', { status: next });
  };
  return { f, calls };
}

test('withReconnect: retry once while the service restarts; pass through real server errors and 503', async () => {
  const vite = await createServer({ configFile: path.join(frontendRoot, 'vite.config.ts'), root: frontendRoot, appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false, watch: { ignored: () => true } }, envDir: path.join(frontendRoot, 'node_modules/.tg-test-env') });
  const info = console.info; const logged = [];
  console.info = (m) => logged.push(m);
  try {
    const { withReconnect, onServiceState } = await vite.ssrLoadModule('/src/ui/api/client.ts');
    const states = []; const off = onServiceState((s) => states.push(s));
    // 1. proxy 500 on /routes, /v3/status down -> reconnecting, retried once -> 200, ok
    let fx = fakeFetch({ api: [500, 200], status: ['down'] });
    let r = await withReconnect(fx.f, 5)('/api/ai/v3/routes', { method: 'POST', body: '{}' });
    assert.equal(r.status, 200);
    assert.deepEqual(fx.calls, ['/api/ai/v3/routes', '/api/ai/v3/status', '/api/ai/v3/routes']);
    assert.deepEqual(states, ['reconnecting', 'ok']);
    assert.match(logged[0], /^\[tg-reconnect\] .*\/api\/ai\/v3\/routes$/);
    // 2. 502 and the service still down after the retry: the 502 is returned, state stays reconnecting
    states.length = 0;
    fx = fakeFetch({ api: [502, 502], status: [502] });
    r = await withReconnect(fx.f, 5)('/api/ai/v3/roads', {});
    assert.equal(r.status, 502);
    assert.deepEqual(states, ['reconnecting', 'reconnecting']);
    // 3. a 500 from a running service (status answers) is a real error: no retry, no state change
    states.length = 0;
    fx = fakeFetch({ api: [500], status: [200] });
    r = await withReconnect(fx.f, 5)('/api/ai/v3/routes', {});
    assert.equal(r.status, 500);
    assert.equal(fx.calls.length, 2);
    assert.deepEqual(states, []);
    // 4. 503 (cleared frames etc.) is never retried and does not probe the status
    fx = fakeFetch({ api: [503], status: [] });
    r = await withReconnect(fx.f, 5)('/api/ai/v3/simulations/x/roads.bin', {});
    assert.equal(r.status, 503);
    assert.deepEqual(fx.calls, ['/api/ai/v3/simulations/x/roads.bin']);
    off();
  } finally {
    console.info = info;
    await vite.close();
  }
});
