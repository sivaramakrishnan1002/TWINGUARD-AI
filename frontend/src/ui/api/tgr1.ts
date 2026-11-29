/**
 * B82: TGR1 per-edge road states (GET /v3/simulations/{id}/roads.bin, contract B81).
 * Layout: 'TGR1', uint8 version, 3 reserved bytes, uint32 LE header length H, H bytes of UTF-8 header JSON,
 * zero padding to a multiple of 8, uint8 state[edge_count], uint16 LE depth_cm[edge_count] (65535 = null).
 * Edge order is the static network's (network_version) and equals the road tiles' edge_index.
 */
export const EDGE_STATES = ['ASSESSED_PASSABLE', 'ASSESSED_BLOCKED', 'UNKNOWN', 'NOT_IN_RUN_DOMAIN'] as const;
export type EdgeStateName = (typeof EDGE_STATES)[number];
export const S_PASSABLE = 0, S_BLOCKED = 1, S_UNKNOWN = 2, S_NOT_IN_DOMAIN = 3;

export interface RoadStatesHeader {
  format: 'TGR1';
  network_version: string;
  edge_count: number;
  run_id: string;
  frame_index: number | null;
  valid_time_utc: string | null;
  grid_name?: string | null;
  blocked_depth_threshold_m?: number;
  states?: string[];
  counts?: Partial<Record<EdgeStateName, number>>;
  depth_nodata?: number;
  source_mode?: string;
}
export interface RoadStates { header: RoadStatesHeader; state: Uint8Array; depthCm: Uint16Array }

export function parseTgr1(buf: ArrayBuffer): RoadStates {
  const u8 = new Uint8Array(buf);
  if (u8.length < 12 || String.fromCharCode(u8[0], u8[1], u8[2], u8[3]) !== 'TGR1') throw new Error('roads.bin: not a TGR1 payload');
  if (u8[4] !== 1) throw new Error(`roads.bin: unsupported TGR1 version ${u8[4]}`);
  const dv = new DataView(buf);
  const h = dv.getUint32(8, true);
  if (12 + h > u8.length) throw new Error(`roads.bin: truncated header (${u8.length} bytes, header ${h})`);
  const header = JSON.parse(new TextDecoder().decode(u8.subarray(12, 12 + h))) as RoadStatesHeader;
  const n = header.edge_count;
  const s0 = Math.ceil((12 + h) / 8) * 8;
  if (s0 + n * 3 > u8.length) throw new Error(`roads.bin: truncated (${u8.length} bytes for ${n} edges)`);
  const state = u8.slice(s0, s0 + n);
  // depth_cm is uint16 LE; its offset (s0 + n) may be odd, so read it through a DataView-free copy
  const depthCm = new Uint16Array(n);
  const d0 = s0 + n;
  for (let i = 0; i < n; i += 1) depthCm[i] = u8[d0 + 2 * i] | (u8[d0 + 2 * i + 1] << 8);
  return { header, state, depthCm };
}

/** state counts from the payload itself (the header's counts are checked against these in the unit test) */
export function countStates(s: Uint8Array): [number, number, number, number] {
  const c: [number, number, number, number] = [0, 0, 0, 0];
  for (let i = 0; i < s.length; i += 1) c[s[i] & 3] += 1;
  return c;
}
