/**
 * B82: a small Mapbox Vector Tile decoder for the citywide road tiles (B81 /v3/static/road-tiles, layer "roads",
 * LineString features, id = edge_index, property road_class_index). Only what the 2D Routing map needs: polylines in
 * lon/lat, each with its edge index and road class. The 3D twin reads the same tiles through Mapbox GL itself.
 */
export interface RoadTile {
  key: string;
  /** per line part: start offset into `coords` (in points), the edge index and the road class index */
  partStart: Uint32Array;
  partEdge: Int32Array;
  partCls: Uint8Array;
  /** lon, lat pairs */
  coords: Float32Array;
}

class Reader {
  pos = 0;
  constructor(readonly b: Uint8Array, readonly end = b.length) {}
  varint(): number {
    let r = 0; let s = 1; let x: number;
    do { x = this.b[this.pos++]; r += (x & 0x7f) * s; s *= 128; } while (x >= 0x80);
    return r;
  }
  skip(wire: number) {
    if (wire === 0) this.varint();
    else if (wire === 1) this.pos += 8;
    else if (wire === 2) this.pos += this.varint();
    else if (wire === 5) this.pos += 4;
    else throw new Error(`mvt: unsupported wire type ${wire}`);
  }
  sub(): Reader { const n = this.varint(); const r = new Reader(this.b, this.pos + n); r.pos = this.pos; this.pos += n; return r; }
  str(): string { const n = this.varint(); const s = new TextDecoder().decode(this.b.subarray(this.pos, this.pos + n)); this.pos += n; return s; }
}
const zz = (n: number) => (n % 2 === 1 ? -(n + 1) / 2 : n / 2);

/** integer value of a Value message (int / uint / sint / double / float), else null */
function valueOf(r: Reader): number | null {
  let v: number | null = null;
  while (r.pos < r.end) {
    const tag = r.varint(); const f = tag >> 3; const w = tag & 7;
    if (f === 4 || f === 5) v = r.varint();
    else if (f === 6) v = zz(r.varint());
    else if (f === 3 && w === 1) { v = new DataView(r.b.buffer, r.b.byteOffset + r.pos, 8).getFloat64(0, true); r.pos += 8; }
    else if (f === 2 && w === 5) { v = new DataView(r.b.buffer, r.b.byteOffset + r.pos, 4).getFloat32(0, true); r.pos += 4; }
    else r.skip(w);
  }
  return v;
}

/** decode the "roads" layer of tile z/x/y into lon/lat polylines */
export function decodeRoadTile(buf: ArrayBuffer | Uint8Array, z: number, x: number, y: number, layerName = 'roads'): RoadTile {
  const b = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  const t = new Reader(b);
  const starts: number[] = []; const edges: number[] = []; const clss: number[] = []; const xy: number[] = [];
  const n2 = 2 ** z;
  while (t.pos < t.end) {
    const tag = t.varint();
    if (tag >> 3 !== 3 || (tag & 7) !== 2) { t.skip(tag & 7); continue; }
    const L = t.sub();
    let name = ''; let extent = 4096; const keys: string[] = []; const values: (number | null)[] = []; const feats: Reader[] = [];
    while (L.pos < L.end) {
      const lt = L.varint(); const f = lt >> 3;
      if (f === 1) name = L.str();
      else if (f === 2) feats.push(L.sub());
      else if (f === 3) keys.push(L.str());
      else if (f === 4) values.push(valueOf(L.sub()));
      else if (f === 5) extent = L.varint();
      else L.skip(lt & 7);
    }
    if (name !== layerName) continue;
    const clsKey = keys.indexOf('road_class_index'); const idKey = keys.indexOf('edge_index');
    const lonOf = (px: number) => ((x + px / extent) / n2) * 360 - 180;
    const latOf = (py: number) => { const m = Math.PI * (1 - (2 * (y + py / extent)) / n2); return (Math.atan(Math.sinh(m)) * 180) / Math.PI; };
    for (const F of feats) {
      let id = -1; let cls = 255; let geom: Reader | null = null; let type = 0;
      while (F.pos < F.end) {
        const ft = F.varint(); const f = ft >> 3;
        if (f === 1) id = F.varint();
        else if (f === 2) { const T = F.sub(); while (T.pos < T.end) { const k = T.varint(); const v = T.varint(); if (k === clsKey) cls = values[v] ?? 255; else if (k === idKey && id < 0) id = values[v] ?? -1; } }
        else if (f === 3) type = F.varint();
        else if (f === 4) geom = F.sub();
        else F.skip(ft & 7);
      }
      if (type !== 2 || !geom) continue;
      let cx = 0; let cy = 0;
      while (geom.pos < geom.end) {
        const ci = geom.varint(); const cmd = ci & 7; const cnt = ci >> 3;
        for (let k = 0; k < cnt; k += 1) {
          if (cmd === 7) continue;
          cx += zz(geom.varint()); cy += zz(geom.varint());
          if (cmd === 1) { starts.push(xy.length / 2); edges.push(id); clss.push(cls); }
          xy.push(lonOf(cx), latOf(cy));
        }
      }
    }
  }
  return { key: `${z}/${x}/${y}`, partStart: Uint32Array.from([...starts, xy.length / 2]), partEdge: Int32Array.from(edges), partCls: Uint8Array.from(clss), coords: Float32Array.from(xy) };
}

/** XYZ tiles covering a lon/lat box at zoom z */
export function tilesFor(bbox: [number, number, number, number], z: number): [number, number, number][] {
  const n = 2 ** z;
  const tx = (lon: number) => Math.max(0, Math.min(n - 1, Math.floor(((lon + 180) / 360) * n)));
  const ty = (lat: number) => { const r = (lat * Math.PI) / 180; return Math.max(0, Math.min(n - 1, Math.floor(((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n))); };
  const out: [number, number, number][] = [];
  for (let x = tx(bbox[0]); x <= tx(bbox[2]); x += 1) for (let y = ty(bbox[3]); y <= ty(bbox[1]); y += 1) out.push([z, x, y]);
  return out;
}
