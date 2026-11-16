/**
 * TGV3 binary frames (B59/B61): 'TGV3', uint8 version, uint8 kind (1 depth, 2 flow, 3 mask), uint16 reserved,
 * uint32 header length H, H bytes of UTF-8 JSON header, zero padding to a multiple of 8, then the little-endian
 * row-major payload (north row first).
 * Depth: uint16 mm, 0 dry, 65535 outside the domain. Flow: three int16 planes u, v, wse at 0.01, -32768 missing.
 * Mask: uint8 classes (A31: 0 plausible flood, 1 water body, 2 channel, 3 quarry, 4 DEM artefact, 255 outside).
 */
export interface TgvGrid { crs: string; origin_x_m: number; origin_y_m: number; cell_size_m: number; rows: number; cols: number }
export interface TgvHeader {
  format: 'TGV3'; kind: 'depth' | 'flow' | 'mask'; run_id?: string; frame_index?: number | null; valid_time_utc?: string | null;
  grid: TgvGrid; window?: { row0: number; col0: number; stride: number; rows: number; cols: number };
  tile?: { level: number; ty: number; tx: number; size: number }; hide_classes?: number[];
}
export interface TgvFrame { header: TgvHeader; kind: 1 | 2 | 3; payload: ArrayBuffer; offset: number }

export function parseTgv3(buf: ArrayBuffer): TgvFrame {
  const dv = new DataView(buf);
  const magic = String.fromCharCode(dv.getUint8(0), dv.getUint8(1), dv.getUint8(2), dv.getUint8(3));
  if (magic !== 'TGV3') throw new Error('not a TGV3 frame');
  const kind = dv.getUint8(5) as 1 | 2 | 3;
  const h = dv.getUint32(8, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 12, h))) as TgvHeader;
  let offset = 12 + h;
  offset += (8 - (offset % 8)) % 8;
  return { header, kind, payload: buf, offset };
}

/** Depth in metres (Float32, 0 = dry or outside) from a TGV3 depth frame. */
export function tgvDepthMetres(f: TgvFrame): Float32Array {
  const n = f.header.grid.rows * f.header.grid.cols;
  const u = new Uint16Array(f.payload, f.offset, n);
  const out = new Float32Array(n);
  for (let i = 0; i < n; i += 1) { const v = u[i]; out[i] = v === 65535 ? 0 : v / 1000; }
  return out;
}

/** u, v (m/s) planes from a TGV3 flow frame; NaN where missing. */
export function tgvFlow(f: TgvFrame): { u: Float32Array; v: Float32Array } {
  const n = f.header.grid.rows * f.header.grid.cols;
  const p = new Int16Array(f.payload, f.offset, n * 3);
  const u = new Float32Array(n); const v = new Float32Array(n);
  for (let i = 0; i < n; i += 1) { const a = p[i]; const b = p[n + i]; u[i] = a === -32768 ? Number.NaN : a / 100; v[i] = b === -32768 ? Number.NaN : b / 100; }
  return { u, v };
}
