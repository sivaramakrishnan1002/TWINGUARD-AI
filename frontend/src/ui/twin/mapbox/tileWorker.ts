/// <reference lib="webworker" />
/**
 * B70: fetch and decode B59 depth / flow tiles off the main thread (TGV3 -> Float32Array metres or m/s); the buffers are
 * transferred back, not copied. Messages: { id, url, kind: 'depth' | 'flow' } -> { id, status, grid?, depth? | u?, v? }.
 */
import { parseTgv3, tgvDepthMetres, tgvFlow } from './tgv3';

self.onmessage = async (e: MessageEvent<{ id: number; url: string; kind: 'depth' | 'flow' }>) => {
  const { id, url, kind } = e.data;
  try {
    const r = await fetch(url);
    if (r.status === 204) { postMessage({ id, status: 204 }); return; }
    if (!r.ok) { postMessage({ id, status: r.status }); return; }
    const f = parseTgv3(await r.arrayBuffer());
    if (kind === 'depth') {
      const depth = tgvDepthMetres(f);
      (self as unknown as Worker).postMessage({ id, status: 200, grid: f.header.grid, depth }, [depth.buffer]);
    } else {
      const { u, v } = tgvFlow(f);
      (self as unknown as Worker).postMessage({ id, status: 200, grid: f.header.grid, u, v }, [u.buffer, v.buffer]);
    }
  } catch (err) {
    postMessage({ id, status: 0, error: String(err) });
  }
};
